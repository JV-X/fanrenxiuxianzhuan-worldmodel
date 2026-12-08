import json
from collections.abc import Callable, Iterable
from pathlib import Path
from tempfile import NamedTemporaryFile

from worldmodel.schema.protocol import (
    Action, Event, PriorEntity, StepContext, world_from_dict, world_to_dict,
)
from worldmodel.schema.units import ChunkCoord
from worldmodel.schema.world_state import ChunkState, TerrainChunk, WorldState

type Stage = Callable[[WorldState, StepContext], None]
type Stages = tuple[Stage, Stage, Stage, Stage]
_M1_SAVE_VERSION = 1
_M2_SAVE_VERSION = 2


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
        self.world.offscreen_coords = self.records.offscreen.keys()
        self.world.passive_snapshot = self._passive_snapshot
        self.time_skip = restore if time_skip is None else time_skip
        self.set_stages(DEFAULT_STAGES if stages is None else stages)

    def _passive_snapshot(self, coord: ChunkCoord) -> ChunkState | None:
        saved = self.records.offscreen.get(coord)
        return saved.chunk if saved is not None else None

    def set_stages(self, stages: Stages) -> None:
        if len(stages) != 4 or any(not callable(stage) for stage in stages):
            raise ValueError("environment, physics, matter and records stages are required")
        self.stages = tuple(stages)

    def run_tick(self, world: WorldState, context: StepContext) -> None:
        if context.records is None:
            context.records = self.records
        context.previous = {
            key: PriorEntity.capture(entity) for key, entity in world.entities.items()
        }
        world.tick += 1
        for stage in self.stages:
            stage(world, context)

    def step(self, actions: Iterable[Action] = ()) -> tuple[Event, ...]:
        from worldmodel.sim.timeskip_ref import deliver_pending

        context = StepContext(tuple(actions), records=self.records)
        deliver_pending(self.world, self.records, context)
        self.records.prepare_effect_targets(self.world, context)
        self.records.record_actions(self.world.tick + 1, context.actions)
        self.run_tick(self.world, context)
        self.records.mark_effects(self.world, context)
        return tuple(context.events)

    def unload(self, coord: ChunkCoord, *, discard_clean: bool = False) -> None:
        from worldmodel.sim.timeskip_ref import unload

        unload(self.world, self.records, coord, discard_clean=discard_clean)

    def restore(self, coord: ChunkCoord, *, terrain: TerrainChunk | None = None):
        if coord in self.records.offscreen:
            self.time_skip(self.world, self.records, coord, self.run_tick)
        return self.world.chunk(coord, terrain=terrain)

    def save(self, path: Path, *, runtime: dict | None = None) -> None:
        version = _M2_SAVE_VERSION if self.records.cultivation is not None else _M1_SAVE_VERSION
        data = {
            "save_version": version,
            "world": world_to_dict(self.world),
            "records": self.records.to_dict(),
        }
        if runtime is not None:
            data["runtime"] = runtime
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
        if version not in (_M1_SAVE_VERSION, _M2_SAVE_VERSION):
            raise ValueError("unsupported simulator save version")
        try:
            records_data = data["records"]
            if not isinstance(records_data, dict) or (
                ("cultivation" in records_data) != (version == _M2_SAVE_VERSION)
            ):
                raise ValueError("存档版本与修仙流水不匹配")
            world = world_from_dict(data["world"], generator=generator)
            simulator = cls(world, stages=stages, time_skip=time_skip)
            simulator.records = WorldRecords.from_dict(records_data, world)
            world.offscreen_coords = simulator.records.offscreen.keys()
        except (KeyError, TypeError) as error:
            raise ValueError("invalid simulator save") from error
        return simulator
