import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, replace
from math import hypot
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter_ns
from typing import TYPE_CHECKING

from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.cultivation_ledger import CultivationStep
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.protocol import (
    Action, Event, PriorEntity, StepContext, entity_from_dict, world_from_dict, world_to_dict,
)
from worldmodel.schema.units import ChunkCoord, chunk_at
from worldmodel.schema.world_state import ChunkState, Entity, TerrainChunk, WorldState
from worldmodel.sim.cultivation_environment import sample_spirit
from worldmodel.sim.m2_replay_checkpoint import ReplayCheckpoints
from worldmodel.sim.m2_streaming import StreamedWater

if TYPE_CHECKING:
    from worldmodel.sim.m2_runtime import SceneAction


type Stage = Callable[[WorldState, StepContext], None]
type Stages = tuple[Stage, Stage, Stage, Stage]
_M1_SAVE_VERSION = 1
_M2_LEDGER_VERSION = 2
_M2_PRACTICE_VERSION = 3
_M2_WORLD_VERSION = 4


def _environment(world: WorldState, context: StepContext) -> None:
    from worldmodel.sim.stage_a_environment import step

    step(world, context)


def _physics(world: WorldState, context: StepContext) -> None:
    from worldmodel.sim.stage_b_physics import step

    step(world, context)


def _matter(world: WorldState, context: StepContext) -> None:
    from worldmodel.sim.stage_c_matter import step

    step(world, context)


def _records(world: WorldState, context: StepContext) -> None:
    from worldmodel.sim.stage_d_records import step

    step(world, context)


DEFAULT_STAGES: Stages = (_environment, _physics, _matter, _records)


class Simulator:
    def __init__(self, world: WorldState, *, stages: Stages | None = None, time_skip=None) -> None:
        from worldmodel.schema.ledger import WorldRecords
        from worldmodel.sim.timeskip_ref import restore

        self.world = world
        self.records = WorldRecords()
        self.campaign_placements: dict[ChunkCoord, dict[str, Entity]] = {}
        if self.world.cultivation_runtime is not None:
            from worldmodel.schema.cultivation_ledger import CultivationLedger

            self.records.cultivation = CultivationLedger()
        self.last_m2_results: tuple[dict, ...] = ()
        self.world.offscreen_coords = self.records.offscreen.keys()
        self.world.passive_snapshot = self._passive_snapshot
        self.streamed_water = StreamedWater()
        self.replay_checkpoints = ReplayCheckpoints()
        self.time_skip = restore if time_skip is None else time_skip
        self.set_stages(DEFAULT_STAGES if stages is None else stages)

    def _passive_snapshot(self, coord: ChunkCoord) -> ChunkState | None:
        saved = self.records.offscreen.get(coord)
        return saved.chunk if saved is not None else None

    def set_stages(self, stages: Stages) -> None:
        if len(stages) != 4 or any(not callable(stage) for stage in stages):
            raise ValueError("environment, physics, matter and records stages are required")
        self.stages = tuple(stages)
        self.replay_checkpoints.clear()

    def run_tick(self, world: WorldState, context: StepContext) -> None:
        if context.records is None:
            context.records = self.records
        context.previous = {
            key: PriorEntity.capture(entity) for key, entity in world.entities.items()
        }
        world.tick += 1
        for stage in self.stages:
            stage(world, context)

    def step(self, actions: Iterable[Action] = (), *, meditate: bool | None = None,
             m2_events: list | None = None, m2_actions: "tuple[SceneAction, ...]" = (),
             defer_offscreen_replay=False) -> tuple[Event, ...]:
        from worldmodel.sim.timeskip_ref import deliver_pending

        replay_started = perf_counter_ns() if self.replay_checkpoints.order and not defer_offscreen_replay else None
        scene = self.world.cultivation_runtime
        if m2_actions and scene is None:
            raise ValueError("修仙动作需要已配置的 M2 场景")
        ledger_batch = None
        ledger = self.records.cultivation
        tick = self.world.tick + 1
        if m2_events is not None:
            if ledger is None or not isinstance(m2_events, list):
                raise ValueError("m2_events 仅接受 M2 世界的修仙事件数组")
            ledger_batch = ledger.prepare(tick, m2_events)
            from worldmodel.sim.m2_item_custody import validate_manual_custody

            validate_manual_custody(self.world, self.records.offscreen, ledger_batch.events.values())

        practice = self.world.cultivation_practice
        player = self.world.entities.get("player") if practice is not None else None
        if meditate is not None:
            if practice is None or type(meditate) is not bool:
                raise ValueError("meditate 只接受 M2 世界的布尔值")
            practice.meditating = meditate
        health_before = player.health if player is not None else 0.
        was_meditating = practice is not None and practice.meditating and player is not None

        actions = tuple(actions)
        rejected_flights = ()
        if ledger is not None and actions:
            from worldmodel.sim.m2_signals import filter_natural

            actions = filter_natural(self.world, self.records, actions)
        if scene is not None:
            actions, rejected_flights = scene.restrict_natural(self.world, actions)
        if ledger is not None:
            self.streamed_water.prepare(self, actions)
        cultivation_step = CultivationStep(ledger, tick, ledger_batch) if ledger is not None else None
        context = StepContext(actions, records=self.records, cultivation_step=cultivation_step,
                              render_window=self.streamed_water.visible)
        deliver_pending(self.world, self.records, context)
        self.records.prepare_effect_targets(self.world, context)
        if ledger is None:
            self.records.record_actions(tick, context.actions)
        self.run_tick(self.world, context)
        if cultivation_step is not None:
            cultivation_step.publish()
            self.records.record_actions(tick, context.actions)
        self.records.mark_effects(self.world, context)
        if scene is not None:
            scene.advance_environment(self.world)
        player_breath = None
        if was_meditating:
            field = self.world.cultivation_field
            if player.health <= 0 or player.health < health_before or player.stance != "ground" or hypot(*player.vel) > .15:
                practice.meditating = False
            elif field is not None:
                player_breath = sample_spirit(field, self.world, player.pos)
                if scene is None:
                    practice.breathe(player_breath)
        self.last_m2_results = (
            scene.advance(self.world, self.records, m2_actions, context.events, rejected_flights,
                          health_before=health_before, player_impulse=context.collision_impulses.get("player", 0.),
                          player_breath=player_breath)
            if scene is not None else ()
        )
        if ledger is not None and self.records.isolated_player_regions:
            from worldmodel.sim.cold_pond_isolation import record_player_isolation

            record_player_isolation(self.world, self.records, context, m2_actions=m2_actions, m2_events=m2_events)
        if replay_started is not None and self.replay_checkpoints.order:
            self.replay_checkpoints.pump(self, replay_started)
        return tuple(context.events)

    def unload(self, coord: ChunkCoord, *, discard_clean: bool = False) -> None:
        from worldmodel.sim.timeskip_ref import unload

        unload(self.world, self.records, coord, discard_clean=discard_clean)
        if self.records.cultivation is not None:
            from worldmodel.sim.cold_pond_isolation import begin_player_isolation

            begin_player_isolation(self.world, self.records, coord)
            if self.streamed_water.visible is not None:
                self.replay_checkpoints.nominate(self, coord)

    def restore(self, coord: ChunkCoord, *, terrain: TerrainChunk | None = None):
        saved = self.records.offscreen.get(coord)
        if saved is not None:
            magic = self.world.magic_state
            if magic is None:
                if not self.replay_checkpoints.restore(self, coord):
                    self.time_skip(self.world, self.records, coord, self.run_tick)
            else:
                states = {identity: replace(magic.targets[identity]) for identity in saved.entities.keys() & magic.targets.keys()
                          if magic.targets[identity].frozen > 0. or magic.targets[identity].melted > 0.}
                if states:
                    self.replay_checkpoints.discard(coord)
                    self._restore_magic(coord, states)
                elif not self.replay_checkpoints.restore(self, coord):
                    self.time_skip(self.world, self.records, coord, self.run_tick)
        chunk = self.world.chunk(coord, terrain=terrain)
        if placements := self.campaign_placements.pop(coord, None):
            from worldmodel.sim.m2_item_custody import admit_arrival

            for entity in placements.values():
                if (entity.id not in self.world.entities
                        and admit_arrival(self.world, self.records.cultivation, entity, coord, self.world.tick)):
                    self.world.add(entity)
        return chunk

    def _restore_magic(self, coord: ChunkCoord, states: dict) -> None:
        from worldmodel.sim.m2_magic import MagicState, advance_magic
        from worldmodel.sim.timeskip_ref import restore

        projected = MagicState(targets=states)

        def replay_tick(world, context):
            self.run_tick(world, context)
            world.magic_state = projected
            advance_magic(world)

        # 解冻和固化依赖沿途温度。候选快进未输出这两条状态前，走逐步参考结算。
        restore(self.world, self.records, coord, replay_tick)
        for identity, status in projected.targets.items():
            if identity in self.world.entities:
                self.world.magic_state.targets[identity] = status

    def save(self, path: Path, *, runtime: dict | None = None) -> None:
        version = _M1_SAVE_VERSION
        world_data = world_to_dict(self.world)
        if self.records.cultivation is not None:
            version = _M2_WORLD_VERSION if self.world.cultivation_runtime is not None else _M2_PRACTICE_VERSION
            if self.world.cultivation_field is None:
                world_data["cultivation_field"] = CultivationField.from_dict({}).to_dict()
            if self.world.cultivation_practice is None:
                world_data["cultivation_practice"] = CultivationPractice().to_dict()
        elif any(value is not None for value in (
            self.world.cultivation_field, self.world.cultivation_practice, self.world.cultivation_runtime
        )):
            raise ValueError("M1 存档不能包含 M2 修仙状态")
        data = {
            "save_version": version,
            "world": world_data,
            "records": self.records.to_dict(),
        }
        if runtime is not None:
            data["runtime"] = runtime
        if self.records.cultivation is not None and self.replay_checkpoints.jobs:
            data["m2_replay_checkpoints"] = self.replay_checkpoints.to_dict(self)
        if self.campaign_placements:
            data["m2_campaign_placements"] = [asdict(entity) for coord in sorted(self.campaign_placements)
                                               for entity in self.campaign_placements[coord].values()]
        temporary = None
        try:
            with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
                temporary = Path(file.name)
                json.dump(data, file, allow_nan=False, separators=(",", ":"))
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: Path, *, stages: Stages | None = None, generator=None, time_skip=None):
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls.from_dict(data, stages=stages, generator=generator, time_skip=time_skip)

    @classmethod
    def from_dict(cls, data: dict, *, stages: Stages | None = None, generator=None, time_skip=None):
        from worldmodel.schema.ledger import WorldRecords

        if not isinstance(data, dict) or type(data.get("save_version")) is not int:
            raise ValueError("invalid save version")
        version = data["save_version"]
        if version not in (_M1_SAVE_VERSION, _M2_LEDGER_VERSION, _M2_PRACTICE_VERSION, _M2_WORLD_VERSION):
            raise ValueError("unsupported simulator save version")
        try:
            records_data = data["records"]
            if not isinstance(records_data, dict) or (
                ("cultivation" in records_data) != (version != _M1_SAVE_VERSION)
            ):
                raise ValueError("存档版本与修仙流水不匹配")
            world = world_from_dict(data["world"], generator=generator)
            field, practice = world.cultivation_field, world.cultivation_practice
            if (world.cultivation_runtime is not None) != (version == _M2_WORLD_VERSION):
                raise ValueError("存档版本与修仙场景不匹配")
            if version in (_M2_PRACTICE_VERSION, _M2_WORLD_VERSION):
                if field is None or practice is None:
                    raise ValueError("M2 存档缺少灵场或吐纳状态")
            elif field is not None or practice is not None:
                raise ValueError("存档版本与灵场或吐纳状态不匹配")
            elif version == _M2_LEDGER_VERSION:
                world.cultivation_field = CultivationField.from_dict({})
                world.cultivation_practice = CultivationPractice()
            simulator = cls(world, stages=stages, time_skip=time_skip)
            simulator.records = WorldRecords.from_dict(records_data, world)
            world.offscreen_coords = simulator.records.offscreen.keys()
            if simulator.records.cultivation is not None:
                from worldmodel.sim.m2_item_custody import remember_saved_item_crossings

                remember_saved_item_crossings(world, simulator.records)
            if world.cultivation_runtime is not None:
                world.cultivation_runtime.validate_loaded(world, simulator.records.cultivation)
            if simulator.records.cultivation is not None:
                simulator.replay_checkpoints.load(simulator, data.get("m2_replay_checkpoints", []))
            if version == _M2_WORLD_VERSION:
                from worldmodel.runtime.s5_campaign import enabled, unvisited_legacy_placements

                if "m2_campaign_placements" not in data and enabled(world.cultivation_runtime):
                    migrated = unvisited_legacy_placements(world, simulator.records)
                    for coord in migrated:
                        simulator.replay_checkpoints.discard(coord)
                        del simulator.records.offscreen[coord]
                    if migrated:
                        simulator.records.prune_actions()
                        simulator.records.prune_neighbors()
                        simulator.campaign_placements.update(migrated)
            if "m2_campaign_placements" in data:
                rows = data["m2_campaign_placements"]
                if version != _M2_WORLD_VERSION or not isinstance(rows, list) or not enabled(world.cultivation_runtime):
                    raise ValueError("初次载入陈设仅用于修仙正篇存档")
                identities = set(world.entities)
                for saved in simulator.records.offscreen.values():
                    identities.update(saved.entities)
                for row in rows:
                    entity = entity_from_dict(row)
                    coord = chunk_at(entity.pos[0], entity.pos[2])
                    if (entity.id in identities or not entity.id.startswith("m2:") or not entity.static
                            or entity.attached_to is not None or entity.container_id is not None or entity.burning):
                        raise ValueError("初次载入陈设与当前世界状态不符")
                    identities.add(entity.id)
                    simulator.campaign_placements.setdefault(coord, {})[entity.id] = entity
        except (KeyError, TypeError) as error:
            raise ValueError("invalid simulator save") from error
        return simulator
