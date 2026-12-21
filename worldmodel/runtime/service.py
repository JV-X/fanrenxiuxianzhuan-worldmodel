"""用 UTF-8 NDJSON 在标准输入输出上驱动世界模拟器。"""

import argparse
from collections.abc import Mapping
from contextlib import nullcontext, redirect_stdout
from dataclasses import asdict, fields
from functools import partial
from importlib import import_module
import json
from math import atan2, hypot, isfinite, tau
from pathlib import Path
import sys
from time import perf_counter_ns, thread_time_ns

import numpy as np

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.manager import ChunkManager
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.runtime.step_schedule import step_schedule
from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.cultivation_ledger import CultivationLedger, identity_key
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.ledger import EntityRender
from worldmodel.schema.protocol import action_from_dict, coordinate, entity_from_dict
from worldmodel.schema.units import AIR_CELLS, CHUNK_SIZE_M, Position, SURFACE_CELLS, TICK_RATE, chunk_at
from worldmodel.schema.world_state import (
    GENERATOR_VERSION, SURFACE_SHAPE, Entity, TerrainChunk, WorldKey, WorldState, finite_number,
)
from worldmodel.sim.cultivation_environment import sample_field, sample_spirit
from worldmodel.sim.engine import DEFAULT_STAGES, Simulator
from worldmodel.sim.environment_geometry import geometry_for
from worldmodel.sim.m2_runtime import CultivationRuntime
from worldmodel.sim.stage_a_environment import _macro_wind, _regional_wind
from worldmodel.sim.stage_c_water import initialize_streamed_soil_wetness
from worldmodel.sim.stage_d_records import _follows_player, render_entity
from worldmodel.sim.timeskip_ref import refresh_chunk_weather, restore


PLAYER = "player"
STAGES = "ABCD"
REFERENCE = "reference"
REFERENCE_BACKENDS = dict(zip(STAGES, DEFAULT_STAGES, strict=True), G=generate_chunk, T=restore)
ACTIVE_RADIUS = 2
RETAINED_TERRAIN_CHUNKS = 96
MAX_STEP_BATCH = 240
MAX_AMBIENT_PROBES = 16
_IDLE_REPLAY_BUDGET_NS = 16_000_000
QUERY_OPS = {
    "chunk_data", "chunk_surface", "local_ambient", "m2_identity", "m2_environment", "m2_geography", "m2_state",
    "m2_water_optics",
}
PLAYTEST_LAYOUT = "s3-v1"
ENTITY_FIELDS = tuple(field.name for field in fields(Entity))
RENDER_FIELDS = tuple(field.name for field in fields(EntityRender))


def _number(value, name):
    if not finite_number(value):
        raise ValueError(f"{name} 必须是 ±2**53 内的有限数")
    return float(value)


def _position(value) -> Position:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError("position 必须包含 x、y、z 三个坐标")
    return tuple(_number(part, "position") for part in value)


def _radius(value):
    if type(value) is not int or not 0 <= value <= ACTIVE_RADIUS:
        raise ValueError(f"active_radius 必须是 0 至 {ACTIVE_RADIUS} 的整数")
    return value


def _path(request):
    path = request.get("path")
    if not isinstance(path, str) or not path or "\x00" in path:
        raise ValueError("path 必须是非空文件路径")
    return Path(path)


def _window(position, active_radius):
    cx, cz = chunk_at(position[0], position[2])
    return {
        (cx + dx, cz + dz)
        for dx in range(-active_radius, active_radius + 1)
        for dz in range(-active_radius, active_radius + 1)
    }


def _sync_window(simulator, chunks, radius, *, newly_loaded=()):
    world = simulator.world
    position = world.entities[PLAYER].pos
    active = _window(position, radius)
    existing = world.chunks.keys()
    fresh = active.intersection(newly_loaded)
    resident = (simulator.streamed_water.set_window(world, active, newly_loaded)
                if simulator.records.cultivation is not None else active)
    for coord in sorted(existing - resident):
        simulator.unload(coord, discard_clean=True)
    for coord in sorted(active - existing):
        if coord not in simulator.records.offscreen:
            fresh.add(coord)
        simulator.restore(coord, terrain=chunks.get_loaded(coord))
    for coord in sorted(active & simulator.campaign_placements.keys()):
        simulator.restore(coord, terrain=chunks.get_loaded(coord))
    scene = world.cultivation_runtime
    caves = scene.components.get("caves") if scene is not None else None
    if caves is not None:
        caves.bind(world, active)
    if fresh and (world.tick or world.cultivation_field is not None):
        refresh = getattr(simulator.stages[0], "refresh", None)
        surface = getattr(simulator.stages[2], "surface", None)
        initialize = getattr(surface, "initialize_streamed", initialize_streamed_soil_wetness)
        coords = sorted(fresh)
        if refresh is None:
            refresh_chunk_weather(world, coords, initialize=initialize)
        else:
            refresh(world, coords)
            for coord in coords:
                initialize(world.chunks[coord])


def _bind_m2_candidates(simulator):
    scene = simulator.world.cultivation_runtime
    if scene is None:
        return
    environment, _, matter, records = simulator.stages
    atmosphere = scene.components.get('atmosphere')
    if atmosphere is not None:
        bind = getattr(environment, 'bind', None)
        if bind is None:
            atmosphere.set_outgoing_candidate()
        else:
            bind(atmosphere)
    candidate = getattr(records, 'ecology_candidate', None)
    if candidate is not None:
        candidate.bind_runtime(scene)
    else:
        ecology = scene.components.get('ecology')
        if ecology is not None:
            ecology.select_intent = None
            ecology.sense_signals = None
        society = scene.components.get('society')
        if society is not None:
            society.sense_signals = None
    scene.matter_thermal = getattr(matter, 'thermal', None)
    relics = scene.components.get('relics')
    if relics is not None:
        relics.blend_channels = getattr(matter, 'blend_channels', None)


def _m2_generator(source, generator, tick, *, seafloor=True):
    bind = getattr(source, 'for_m2', None)
    if bind is not None:
        return bind(seafloor=seafloor, tick=tick, generate=generator)
    from worldmodel.chunks.m2_geography import decorate_m2_generator

    return decorate_m2_generator(generator, seafloor=seafloor)


def _warm_air_geometry(world, *, stage_a=None):
    """预热活动窗口的空气几何与初始风向缓存，不改动任何世界状态。"""
    if not world.chunks:
        return
    geometry = geometry_for(world)
    geometry.sync(world)
    wind = world.weather.wind
    if not any(wind):
        wind = _macro_wind(world.key.seed)
    base_wind = np.asarray(wind)
    middle = AIR_CELLS // 2
    terrain = getattr(stage_a, "terrain", None)
    for coord in sorted(world.chunks):
        grid = geometry.grids[coord]
        regional = _regional_wind(base_wind, grid.regional_flow)
        reference = regional if regional.ndim == 1 else regional[middle, middle]
        bearing = atan2(reference[2], reference[0])
        direction = round(24 * bearing / tau) % 24
        tilt = round(min(24.0, hypot(reference[0], reference[2]) * 0.60) / 2) * 2
        if terrain is not None:
            from worldmodel.ml.model_stage_a import _roof_cover

            _roof_cover(world, geometry, grid, direction, tilt)
            terrain.predict(geometry, grid, direction)
        else:
            geometry.at(world, coord, direction, tilt)


def _move_family(entities, player, position):
    offset = tuple(new - old for new, old in zip(position, player.pos, strict=True))
    children = {}
    for entity in entities.values():
        for parent in {entity.attached_to, entity.container_id} - {None}:
            children.setdefault(parent, []).append(entity)
    moved = {player.id}
    pending = [player]
    player.pos = position
    while pending:
        parent = pending.pop()
        for entity in children.get(parent.id, ()):
            if entity.id in moved:
                continue
            moved.add(entity.id)
            entity.pos = tuple(
                coordinate + delta for coordinate, delta in zip(entity.pos, offset, strict=True)
            )
            entity.vel = entity.acc = (0., 0., 0.)
            pending.append(entity)
    return moved


def _entity_snapshot(entity):
    return {field: getattr(entity, field) for field in ENTITY_FIELDS}



def _m2_entity(raw: object) -> Entity:
    if not isinstance(raw, dict):
        raise ValueError("M2 场景实体须为对象")
    entity = entity_from_dict(raw)
    if not entity.id.startswith("m2:") or not isinstance(entity.kind, str) or entity.kind == PLAYER:
        raise ValueError("附加实体须为带 m2: 前缀的非玩家实体")
    if not isinstance(entity.stance, str):
        raise ValueError("附加实体的姿态必须为字符串")
    for relation in ("attached_to", "container_id", "support_parent"):
        parent = getattr(entity, relation)
        if parent is not None and (not isinstance(parent, str) or not parent):
            raise ValueError(f"{relation} 必须是实体编号或空值")
    if any(type(getattr(entity, name)) is not bool for name in ("static", "solid", "burning", "sealed")):
        raise ValueError("附加实体的静态、实体、燃烧和密封标记必须为布尔值")
    return entity


def _validate_m2_associations(entities: tuple[Entity, ...]) -> None:
    parents = {}
    for entity in entities:
        links = [parent for parent in (entity.attached_to, entity.container_id, entity.support_parent)
                 if parent is not None]
        if len(links) > 1:
            raise ValueError(f"实体 {entity.id} 只能有一个父节点")
        if links:
            parents[entity.id] = links[0]

    validated = set()
    for identity in parents:
        current = identity
        path = set()
        while current in parents and current not in validated:
            if current in path:
                raise ValueError(f"实体 {current} 的父节点成环")
            path.add(current)
            current = parents[current]
        validated.update(path)


def _flat_chunk(_key, coord, *, height):
    return TerrainChunk(
        coord, np.full((SURFACE_CELLS + 1, SURFACE_CELLS + 1), height),
        np.zeros(SURFACE_SHAPE), (), (), (),
    )


class SimulationService:
    def __init__(self, *, backends: Mapping | None = None, preload_p99_seconds: float = 0.,
                 default_backends: Mapping[str, str] | None = None, decorate_generators=None, candidate_trace=None,
                 lock_backends=False):
        self._backends = {
            stage: {**(backends or {}).get(stage, {}), REFERENCE: operator}
            for stage, operator in REFERENCE_BACKENDS.items()
        }
        self._layout_generators = ({name: decorate_generators(generator)
                                    for name, generator in self._backends["G"].items()}
                                   if decorate_generators is not None else None)
        self._layout = None
        self._selected = dict.fromkeys(REFERENCE_BACKENDS, REFERENCE)
        for stage, name in (default_backends or {}).items():
            if stage not in self._backends:
                raise ValueError(f"未知模块 {stage!r}")
            self._backend(stage, name)
            self._selected[stage] = name
        self._next_generator = self._selected["G"]
        self._locked_backends = self._selected.copy() if lock_backends else None
        self._simulator = None
        self._chunks = None
        self._active_radius = ACTIVE_RADIUS
        self._preload_p99_seconds = preload_p99_seconds
        self._collision_prefetched = True
        self._last_m2_results = ()
        self._candidate_trace = candidate_trace

    def close(self):
        if self._chunks is not None:
            self._chunks.close()
            self._chunks = None
        self._simulator = None

    def _stages(self, selection):
        return tuple(self._backends[stage][selection[stage]] for stage in STAGES)

    def _backend(self, stage, name):
        if not isinstance(name, str) or name not in self._backends[stage]:
            raise ValueError(f"模块 {stage} 没有注册后端 {name!r}")
        return self._backends[stage][name]

    def _generator(self, name, layout):
        base = self._backend("G", name)
        if layout is None:
            return base
        if layout == PLAYTEST_LAYOUT and self._layout_generators is not None:
            return self._layout_generators[name]
        raise ValueError(f"当前服务不支持存档的区块布局 {layout!r}")

    @staticmethod
    def _stored_layout(runtime, data):
        if "layout" in runtime:
            return runtime["layout"]
        # 最早的 S3 试制包以带编号的试玩物件存档，尚无布局字段。
        world = data.get("world")
        entities = world.get("entities") if isinstance(world, dict) else None
        if isinstance(entities, list):
            for entity in entities:
                if not isinstance(entity, dict) or entity.get("kind") not in {"pine", "crate", "shelter_roof"}:
                    continue
                parts = entity.get("id", "").split(":") if isinstance(entity.get("id"), str) else []
                if len(parts) == 6 and parts[2] == entity["kind"]:
                    return PLAYTEST_LAYOUT
        return None

    def _chunk_manager(self, world):
        generator = world.generator
        if world.flat_ground is not None:
            generator = partial(_flat_chunk, height=world.flat_ground)
        return ChunkManager(
            world.key, p99_seconds=self._preload_p99_seconds, workers=1, generator=generator,
            retained_chunks=RETAINED_TERRAIN_CHUNKS,
        )

    def _adopt(self, simulator, chunks, radius, generator_name, layout):
        scene = simulator.world.cultivation_runtime
        if scene is not None and 'relics' in scene.components:
            from worldmodel.runtime.s5_campaign import bind as bind_campaign

            bind_campaign(scene)
            from os import getenv
            from worldmodel.runtime.s5_campaign import enabled

            if enabled(scene) and (path := getenv("S6_LANDMARKS")):
                from worldmodel.sim.landmark_collision import LandmarkCollision

                world = simulator.world
                barriers = world.landmarks = LandmarkCollision(world, path)
                player = world.entities["player"]
                player.pos = barriers.nearest(player.pos, player.half)
                for actor in scene.components["ecology"].creatures.values():
                    if actor.alive and actor.id.startswith(("m2:story:", "m2:crowd:")):
                        actor.position = barriers.nearest(actor.position)
        self.close()
        self._simulator = simulator
        self._chunks = chunks
        self._selected["G"] = generator_name
        self._layout = layout
        self._active_radius = radius
        self._collision_prefetched = True

    def start(self, request):
        ruleset = request.get("ruleset", "m1")
        if ruleset not in ("m1", "m2"):
            raise ValueError("ruleset 必须为 m1 或 m2")
        if ruleset == "m1" and {"m2_field", "m2_practice", "m2_world", "m2_entities"} & request.keys():
            raise ValueError("修仙场、吐纳和场景配置只可用于 M2 开局")
        campaign = request.get('s5_campaign', False)
        if type(campaign) is not bool or (campaign and ruleset != 'm2'):
            raise ValueError('s5_campaign 只接受 M2 开局的布尔值')
        scene_config = request.get("m2_world", {})
        raw_entities = request.get("m2_entities", [])
        if not isinstance(scene_config, dict) or not isinstance(raw_entities, list):
            raise ValueError("m2_world 必须为对象，m2_entities 必须为对象数组")
        if campaign:
            scene_config = {'magic': {}, 'player_sense': {}, 'sea_weather': {}, 'society': {},
                            **scene_config, 'geography': True}
        geography = scene_config.get("geography", False)
        field_config = request.get("m2_field", {})
        if geography and "m2_field" not in request:
            from worldmodel.chunks.m2_geography import spirit_sources_config

            field_config = {"sources": spirit_sources_config()}
        field = CultivationField.from_dict(field_config) if ruleset == "m2" else None
        seed = request.get("seed", seed_for(SeedPool.DEVELOPMENT, 0))
        key = WorldKey(seed, request.get("generator_version", GENERATOR_VERSION))
        radius = _radius(request.get("active_radius", ACTIVE_RADIUS))
        flat_ground = request.get("flat_ground")
        if flat_ground is not None:
            flat_ground = _number(flat_ground, "flat_ground")
        position = _position(request.get("position", [64., 0., 64.]))
        generator_name = request.get("generator_backend", self._next_generator)
        if self._locked_backends is not None and generator_name != self._locked_backends['G']:
            raise ValueError('发行包开局须使用随包验收的地图模型')
        layout = PLAYTEST_LAYOUT if self._layout_generators is not None else None
        generator = self._generator(generator_name, layout)
        world = WorldState(key, flat_ground=flat_ground, generator=generator)
        if self._candidate_trace is not None:
            self._candidate_trace.begin_world()
        if geography is True:
            world.generator = _m2_generator(self._backend('G', generator_name), generator, lambda: world.tick)
        story_entities = ()
        if campaign:
            from worldmodel.runtime.s5_campaign import layout as populate_campaign

            scene_config, story_entities = populate_campaign(world, position, scene_config)
        entities = tuple(_m2_entity(source) for source in raw_entities)
        placements = tuple(_m2_entity(source) for source in story_entities)
        _validate_m2_associations((*entities, *placements))
        world.tiered_active = radius >= 2
        world.cultivation_field = field
        if ruleset == "m2":
            world.cultivation_practice = CultivationPractice.from_dict(request.get("m2_practice", {}))
            if "m2_world" in request or entities or campaign:
                world.cultivation_runtime = CultivationRuntime.from_dict(world, scene_config)
                caves = world.cultivation_runtime.components.get("caves")
                if caves is not None:
                    from worldmodel.sim.m2_caves import owns_structure

                    if any(owns_structure(entity.id) for entity in entities):
                        raise ValueError("洞府构件编号由洞府配置生成")
                ecology = world.cultivation_runtime.components.get("ecology")
                if ecology is not None and any(entity.id in ecology.creatures for entity in entities):
                    raise ValueError("自然场景实体与生态生物不能重复配置同一身份")
        simulator = Simulator(
            world, stages=self._stages(self._selected), time_skip=self._backend("T", self._selected["T"]),
        )
        for entity in placements:
            region = chunk_at(entity.pos[0], entity.pos[2])
            simulator.campaign_placements.setdefault(region, {})[entity.id] = entity
        if ruleset == "m2":
            simulator.records.cultivation = CultivationLedger()
            _bind_m2_candidates(simulator)
        chunks = self._chunk_manager(world)
        try:
            terrain = chunks.visit(position, ready_radius=radius)
            simulator.restore(terrain.coord, terrain=terrain)
            player = Entity(PLAYER, "flesh", position, mass=70., half=(.32, .875, .32), kind=PLAYER)
            if "position" not in request:
                x, _, z = position
                player.pos = (x, world.surface(x, z).height + player.half[1], z)
            world.add(player)
            for entity in entities:
                world.add(entity)
            initial = (terrain.coord,) if field is not None else ()
            _sync_window(simulator, chunks, radius, newly_loaded=initial)
            _warm_air_geometry(world, stage_a=simulator.stages[0])
            chunks.wait_for_preload(timeout=10)
        except Exception:
            chunks.close()
            raise
        self._adopt(simulator, chunks, radius, generator_name, layout)

    def load(self, request):
        radius = _radius(request.get("active_radius", self._active_radius))
        data = json.loads(_path(request).read_text(encoding="utf-8"))
        runtime = data.get("runtime", {}) if isinstance(data, dict) else None
        if not isinstance(runtime, dict):
            raise ValueError("存档的实时服务配置无效")
        generator_name = runtime.get("generator_backend", REFERENCE)
        stored = runtime.get("modules")
        selection = self._selected
        if stored is not None:
            if not isinstance(stored, dict) or stored.keys() != set(STAGES) | {"T"}:
                raise ValueError("存档的候选配置缺少模块或包含未知模块")
            for stage, name in stored.items():
                self._backend(stage, name)
            selection = {**self._selected, **stored}
        if self._locked_backends is not None and (
            stored is None or {**selection, 'G': generator_name} != self._locked_backends
        ):
            raise ValueError('存档使用了不同的世界模型，请用创建存档时的版本打开')
        layout = self._stored_layout(runtime, data)
        if self._candidate_trace is not None:
            self._candidate_trace.begin_world()
        generator = self._generator(generator_name, layout)
        world_data = data.get("world")
        scene_config = world_data.get("cultivation_runtime") if isinstance(world_data, dict) else None
        clock = None
        if isinstance(scene_config, dict) and scene_config.get("geography") is True:
            seafloor = scene_config.get("geography_seafloor") is True
            clock = [lambda: world_data.get('tick', 0)]
            generator = _m2_generator(self._backend('G', generator_name), generator,
                                      lambda: clock[0](), seafloor=seafloor)
        simulator = Simulator.from_dict(
            data, stages=self._stages(selection), generator=generator, time_skip=self._backend("T", selection["T"]),
        )
        _bind_m2_candidates(simulator)
        if clock is not None:
            clock[0] = lambda: simulator.world.tick
        simulator.world.tiered_active = radius >= 2
        player = simulator.world.entities.get(PLAYER)
        if player is None or player.kind != PLAYER:
            raise ValueError("存档中缺少玩家")
        chunks = self._chunk_manager(simulator.world)
        try:
            chunks.visit(player.pos, ready_radius=radius)
            world = simulator.world
            legacy_m2_start = world.tick == 0 and world.cultivation_field is not None and (
                "cultivation_field" not in data["world"]
            )
            initial = tuple(world.chunks) if legacy_m2_start else ()
            _sync_window(simulator, chunks, radius, newly_loaded=initial)
            _warm_air_geometry(world, stage_a=simulator.stages[0])
            chunks.wait_for_preload(timeout=10)
        except Exception:
            chunks.close()
            raise
        self._adopt(simulator, chunks, radius, generator_name, layout)
        self._selected = {**selection, "G": generator_name}

    def teleport(self, request):
        simulator, chunks = self._simulator, self._chunks
        position = _position(request.get("position"))
        radius = _radius(request.get("active_radius", self._active_radius))
        terrain = chunks.visit(position, ready_radius=radius)
        newly_loaded = ()
        if terrain.coord not in simulator.world.chunks and terrain.coord not in simulator.records.offscreen:
            newly_loaded = (terrain.coord,)
        simulator.restore(terrain.coord, terrain=terrain)
        player = simulator.world.entities[PLAYER]
        moved = _move_family(simulator.world.entities, player, position)
        player.vel = player.acc = (0., 0., 0.)
        player.support_parent = None
        for entity_id in moved:
            simulator.records.render.pop(entity_id, None)
        if simulator.records.cultivation is not None:
            from worldmodel.sim.cold_pond_isolation import invalidate_player_isolation_on_teleport

            invalidate_player_isolation_on_teleport(simulator.world, simulator.records)
        _sync_window(simulator, chunks, radius, newly_loaded=newly_loaded)
        simulator.world.tiered_active = radius >= 2
        self._active_radius = radius
        self._collision_prefetched = True

    def step(self, request, *, timings=None, thread_timings=None, defer_offscreen_replay=False):
        ticks = request.get("ticks", 1)
        if type(ticks) is not int or not 1 <= ticks <= MAX_STEP_BATCH:
            raise ValueError(f"ticks 必须是 1 至 {MAX_STEP_BATCH} 的整数")
        raw_actions = request.get("actions", [])
        if not isinstance(raw_actions, list):
            raise ValueError("actions 必须是动作对象数组")
        actions = tuple(action_from_dict(action) for action in raw_actions)
        simulator, chunks = self._simulator, self._chunks
        world = simulator.world
        raw_events = request.get("m2_events")
        if "m2_events" in request and not isinstance(raw_events, list):
            raise ValueError("m2_events 必须为对象数组")
        scene = world.cultivation_runtime
        if scene is None and "m2_actions" in request:
            raise ValueError("m2_actions 需要已配置的 M2 场景")
        m2_actions = scene.prepare(world, request.get("m2_actions", []), raw_events) if scene else ()
        if scene is not None and world.tick == 0 and 'relics' in scene.components and 'resources' in scene.components:
            from worldmodel.runtime.s5_campaign import opening_events

            if opening := opening_events(world, simulator.records, simulator.campaign_placements):
                raw_events = opening + (raw_events or [])
        meditate = request.get("meditate")
        if "meditate" in request and (world.cultivation_practice is None or type(meditate) is not bool):
            raise ValueError("meditate 只接受 M2 世界的布尔值")
        events, m2_results = [], []
        self._collision_prefetched = True
        for index in range(ticks):
            if thread_timings is not None:
                thread_started = thread_time_ns()
            if timings is not None:
                started = perf_counter_ns()
            trace = self._candidate_trace
            # 大窗口返航可能同步补算数千步，超出单拍调度的计算配额后会被系统长时间限速。
            realtime = defer_offscreen_replay and ticks == 1 and trace is not None and len(world.chunks) <= 9
            with step_schedule(realtime), (nullcontext() if trace is None else trace.in_world_step(world.tick + 1)):
                existing = set(world.chunks)
                natural = (simulator.step(actions, meditate=meditate, m2_events=raw_events, m2_actions=m2_actions,
                                          defer_offscreen_replay=defer_offscreen_replay and ticks == 1)
                           if index == 0 else simulator.step())
                events.extend(natural)
                results = simulator.last_m2_results
                m2_results.extend(results)
                position = world.entities[PLAYER].pos
                x, _, z = position
                relocated = any(result.get("kind") == "teleport" and result.get("applied") for result in results)
                if not relocated:
                    self._collision_prefetched &= chunks.collision_ready(x, z)
                missing = _window(position, self._active_radius) - world.chunks.keys()
                if relocated or any(chunks.get_loaded(coord) is None for coord in missing):
                    # 古阵直接切换窗口，在发布到达快照前同步准备目标碰撞。
                    chunks.visit(position, ready_radius=self._active_radius)
                    if relocated:
                        self._collision_prefetched &= chunks.collision_ready(x, z)
                    _sync_window(simulator, chunks, self._active_radius, newly_loaded=world.chunks.keys() - existing)
                else:
                    _sync_window(simulator, chunks, self._active_radius, newly_loaded=world.chunks.keys() - existing)
                    chunks.visit(position, ready_radius=self._active_radius)
            if timings is not None:
                timings.append(perf_counter_ns() - started)
            if thread_timings is not None:
                thread_timings.append(thread_time_ns() - thread_started)
        self._last_m2_results = tuple(m2_results)
        return events

    def advance_offscreen_idle(self, deadline=None, *, interrupted=None):
        """用等下一条请求的空隙补离屏历史，输入到达时交还同一条执行线程。"""
        simulator = self._simulator
        if simulator is None:
            return
        limit = perf_counter_ns() + _IDLE_REPLAY_BUDGET_NS
        deadline = limit if deadline is None else min(deadline, limit)
        trace = self._candidate_trace
        if simulator.replay_checkpoints.order:
            with (nullcontext() if trace is None else trace.in_world_step(simulator.world.tick)):
                simulator.replay_checkpoints.advance_until(simulator, deadline, interrupted=interrupted)
        forecast = getattr(simulator.stages[0], "forecast", None)
        if (forecast is not None and deadline - perf_counter_ns() >= 6_000_000
                and (interrupted is None or not interrupted())):
            forecast(simulator.world)

    def switch_module(self, request):
        if self._locked_backends is not None:
            raise ValueError('发行包使用随包验收的世界模型')
        stage, backend = request.get("stage"), request.get("backend")
        if not isinstance(stage, str) or stage not in self._backends:
            raise ValueError("stage 必须是 A、B、C、D、G 或 T")
        operator = self._backend(stage, backend)
        if stage == "G":
            self._next_generator = backend
            return
        selected = {**self._selected, stage: backend}
        if stage == "T":
            self._simulator.time_skip = operator
        else:
            self._simulator.set_stages(self._stages(selected))
            _bind_m2_candidates(self._simulator)
            if stage == "A":
                _warm_air_geometry(self._simulator.world, stage_a=operator)
        self._selected = selected

    def snapshot(self, events=(), m2_results=()):
        simulator = self._simulator
        world, records = simulator.world, simulator.records
        player = world.entities[PLAYER]
        x, _, z = player.pos
        visible = simulator.streamed_water.visible
        entities = sorted((entity for entity in world.entities.values()
                           if visible is None or entity.id == PLAYER or _follows_player(world, entity)
                           or chunk_at(entity.pos[0], entity.pos[2]) in visible), key=lambda entity: entity.id)
        render = {}
        for entity in entities:
            signals = records.render.get(entity.id)
            if signals is None:
                signals = render_entity(world, entity)
            render[entity.id] = {name: getattr(signals, name) for name in RENDER_FIELDS}
        snapshot = {
            "tick": world.tick,
            "tick_rate": TICK_RATE,
            "seed": world.key.seed,
            "generator_version": world.key.generator_version,
            "player": _entity_snapshot(player),
            "entities": [_entity_snapshot(entity) for entity in entities],
            "current_chunk": chunk_at(x, z),
            "active_chunks": sorted(world.chunks if visible is None else visible),
            "collision_ready": self._chunks.collision_ready(x, z),
            "base_collision_height": self._chunks.ground_height(x, z),
            "collision_prefetched": self._collision_prefetched,
            "ambient": asdict(world.ambient(player.pos)),
            "surface": asdict(world.surface(x, z)),
            "render": render,
            "events": [asdict(event) for event in events],
            "transients": [asdict(event) for event in records.transients.values()],
            "modules": self._selected,
            "next_generator": self._next_generator,
        }

        if records.cultivation is not None:
            snapshot["ruleset"] = "m2"
            domains = []
            scene = world.cultivation_runtime
            if scene is not None:
                snapshot["m2_results"] = list(m2_results)
                if world.cultivation_practice is not None:
                    domains.append('practice')
                if world.magic_state is not None:
                    domains.append('magic')
                domains.extend(name for name in ('player_sense', 'society', 'relics', 'resources') if name in scene.components)
                observations = ['ecology'] if 'ecology' in scene.components else []
                if 'relics' in scene.components:
                    from worldmodel.runtime.s5_campaign import SWORD_SET, enabled as campaign_enabled

                    if campaign_enabled(scene):
                        from worldmodel.runtime.s5_campaign import garden_state, tripod_state
                        snapshot['tripod'] = tripod_state(world, records.cultivation)
                        snapshot['garden'] = garden_state(world, records.cultivation)
                        observations.append('campaign')
                        relics = scene.components['relics']
                        if array := relics.array_status(world, records.cultivation, SWORD_SET):
                            snapshot['s5_sword_array'] = {'position': player.pos, 'swords': array['swords']}
                if observations:
                    snapshot['m2_observation_domains'] = observations
            snapshot['m2_action_domains'] = domains
            practice = world.cultivation_practice
            if practice is not None:
                snapshot["cultivation"] = {**practice.to_dict(), "mana_cap": practice.mana_cap}
                if world.cultivation_field is not None:
                    snapshot["practice_spirit"] = sample_spirit(world.cultivation_field, world, player.pos)
        if self._layout_generators is not None:
            snapshot["terrain_edits"] = [
                (coord, [(row, col, height) for (row, col), height in heights.items()])
                for coord, heights in records.terrain_deltas.items() if coord in world.chunks
            ]
        return snapshot

    def query(self, request):
        if self._simulator is None:
            raise ValueError("请先用 start 开局或用 load 读取存档")
        world = self._simulator.world
        visible = self._simulator.streamed_water.visible
        visible = world.chunks if visible is None else visible
        if request["op"] == "m2_water_optics":
            from worldmodel.sim.m2_water_optics import water_optics

            if self._simulator.records.cultivation is None:
                raise ValueError("水面光学查询仅用于 M2 世界")
            observer = _position(request["observer"]) if "observer" in request else world.entities[PLAYER].pos
            target = _position(request.get("target"))
            return {"tick": world.tick, "optics": water_optics(world, observer, target)}
        if request["op"] == "m2_geography":
            from worldmodel.chunks.m2_geography import geography_at

            if self._simulator.records.cultivation is None:
                raise ValueError("修仙地理查询仅用于 M2 世界")
            scene = world.cultivation_runtime
            seafloor = scene.geography_seafloor if scene is not None else True
            point = _position(request.get("position"))
            geography = getattr(world.generator, 'geography_at', None)
            return {"tick": world.tick, "geography": (geography(world.key, point) if geography is not None
                                                       else geography_at(world.key, point, seafloor=seafloor))}
        if request["op"] == "m2_state":
            scene = world.cultivation_runtime
            domain = request.get("domain")
            if domain == "signals":
                from worldmodel.sim.m2_signals import entity_signals

                records = self._simulator.records
                if records.cultivation is None:
                    raise ValueError("修仙信号仅用于 M2 世界")
                projected = entity_signals(world, records, visible=visible)
                if "formation_paths" in request:
                    from worldmodel.sim.m2_relics import Relics

                    raw_paths = request["formation_paths"]
                    if not isinstance(raw_paths, list) or not 1 <= len(raw_paths) <= MAX_AMBIENT_PROBES:
                        raise ValueError(f"formation_paths 必须包含 1 至 {MAX_AMBIENT_PROBES} 条路径")
                    relics = (scene.components.get("relics") if scene is not None else None) or Relics()
                    paths = []
                    for pair in raw_paths:
                        if not isinstance(pair, list) or len(pair) != 2:
                            raise ValueError("每条阵面查询路径须包含两个坐标")
                        start, end = map(_position, pair)
                        if any(chunk_at(x, z) not in visible for x, _, z in (start, end)):
                            raise ValueError("阵面查询端点须在活动区块")
                        paths.append({"from": start, "to": end, **relics.occlusion(world, start, end)})
                    projected["formation_paths"] = paths
                return {"tick": world.tick, "scene": projected}
            if scene is None:
                raise ValueError("当前世界未配置 M2 场景")
            if domain == 'campaign':
                from worldmodel.runtime.s5_campaign import interactions

                options = interactions(world, self._simulator.records.cultivation)
                return {'tick': world.tick, 'scene': {'interactions': options}}
            if domain == "caves":
                caves = scene.components.get("caves")
                positions = request.get("positions", [list(world.entities[PLAYER].pos)])
                if caves is None or not isinstance(positions, list) or not 1 <= len(positions) <= MAX_AMBIENT_PROBES:
                    raise ValueError("查询洞府需要已配置的洞府场景和有效的坐标数组")
                return {"tick": world.tick, "scene": caves.describe([_position(point) for point in positions])}
            creature_id = request.get("creature_id")
            if domain == 'ecology' and 'visible_only' in request:
                visible_only = request['visible_only']
                if type(visible_only) is not bool or creature_id is not None:
                    raise ValueError('visible_only 须为布尔值，且不能与单个生物的感知查询同用')
                if visible_only:
                    ecology = scene.components.get('ecology')
                    if ecology is None:
                        raise ValueError('当前场景未配置生物生态')
                    creatures = [asdict(actor) for _, actor in sorted(ecology.creatures.items())
                                 if chunk_at(actor.position[0], actor.position[2]) in visible]
                    return {'tick': world.tick, 'scene': {'creatures': creatures}}
            if domain == "ecology" and creature_id is not None:
                ecology = scene.components.get("ecology")
                if ecology is None:
                    raise ValueError("当前场景未配置生物生态")
                records = self._simulator.records
                return {"tick": world.tick, "perception": ecology.perceive(
                    world, identity_key(creature_id), sounds=records.transients.values(), offscreen=records.offscreen,
                )}
            serialized = scene.to_dict(world)
            if domain is not None:
                if not isinstance(domain, str) or domain not in serialized:
                    raise ValueError("当前场景未配置所请求的领域")
                serialized = serialized[domain]
            return {"tick": world.tick, "scene": serialized}
        if request["op"] == "m2_identity":
            ledger = self._simulator.records.cultivation
            tick = request.get("at_tick", world.tick)
            if ledger is None:
                raise ValueError("修仙身份查询仅用于 M2 世界")
            if type(tick) is not int or not 0 <= tick <= world.tick:
                raise ValueError("at_tick 必须为不大于当前世界步的非负整数")
            identity = identity_key(request.get("identity"))
            return {"tick": tick, "identity": identity, "state": ledger.inspect(identity, tick)}
        if request["op"] in {"chunk_data", "chunk_surface"}:
            coord = coordinate(request.get("coord"))
            active = world.chunks.get(coord)
            if active is None or coord not in visible:
                raise ValueError("区块不在活动范围")
            if request["op"] == "chunk_surface":
                return {"tick": world.tick, "chunk": {
                    "coord": coord,
                    "height": active.height.tolist(),
                    "water_depth": active.water_depth.tolist(),
                    "ice": active.ice.tolist(),
                }}
            terrain = self._chunks.get_loaded(coord)
            if terrain is None:
                raise ValueError("区块的基础地形尚未就绪")
            data = {
                "coord": coord,
                "size_m": CHUNK_SIZE_M,
                "height": active.height.tolist(),
                "base_water_depth": terrain.water_depth.tolist(),
                "initial_ice": None if terrain.initial_ice is None else terrain.initial_ice.tolist(),
                "water_flow": terrain.water_flow.tolist(),
                "biome_weights": terrain.biome_weights.tolist(),
                "river_centerline": terrain.river_centerline,
                "road_centerline": terrain.road_centerline,
                "objects": [asdict(obj) for obj in terrain.objects],
            }
            if world.cultivation_runtime is not None and world.cultivation_runtime.geography:
                from worldmodel.chunks.m2_geography import landmarks_in_chunk

                data["landmarks"] = landmarks_in_chunk(coord)
            return {"chunk": data}

        raw = request.get("positions")
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_AMBIENT_PROBES:
            raise ValueError(f"positions 必须包含 1 至 {MAX_AMBIENT_PROBES} 个坐标")
        positions = [_position(item) for item in raw]
        if any(chunk_at(x, z) not in visible for x, _, z in positions):
            raise ValueError("局地采样点不在活动范围")
        if request["op"] == "m2_environment":
            field = world.cultivation_field
            if field is None:
                raise ValueError("修仙灵场查询仅用于 M2 世界")
            signals = request.get("signals", False)
            if type(signals) is not bool:
                raise ValueError("signals 必须为布尔值")
            samples = [sample_field(field, world, pos) for pos in positions]
            if world.sea_weather is not None:
                for sample, position in zip(samples, positions, strict=True):
                    sample.update(world.sea_weather.sample(position, world.tick, world.day_ticks, world.ambient(position)))
            if signals:
                from worldmodel.sim.m2_signals import field_signals, sample_scent

                thresholds = request.get("thresholds", {})
                channels = {"spirit", "scent", "miasma", "ghost"}
                if not isinstance(thresholds, dict) or thresholds.keys() - channels or any(
                    not finite_number(value) or not 0 <= value <= 1 for value in thresholds.values()
                ):
                    raise ValueError("thresholds 必须为已知场名到 0～1 阈值的映射")
                for sample, position in zip(samples, positions, strict=True):
                    sample["signals"] = field_signals(
                        {**sample, "scent": sample_scent(world, position)}, thresholds=thresholds,
                    )
            return {"tick": world.tick, "field": samples}
        return {"tick": world.tick, "ambient": [asdict(world.ambient(pos)) for pos in positions]}

    def handle(self, request, *, step_timings=None, step_thread_timings=None, defer_offscreen_replay=False):
        op = request.get("op")
        events, m2_results = (), ()
        if op == "start":
            self.start(request)
        elif op == "load":
            self.load(request)
        else:
            if self._simulator is None:
                raise ValueError("请先用 start 开局或用 load 读取存档")
            if op == "step":
                options = {}
                if step_timings is not None:
                    options["timings"] = step_timings
                if step_thread_timings is not None:
                    options["thread_timings"] = step_thread_timings
                if defer_offscreen_replay:
                    options["defer_offscreen_replay"] = True
                events = self.step(request, **options)
                m2_results = self._last_m2_results
            elif op == "teleport":
                self.teleport(request)
            elif op == "save":
                runtime = {
                    "generator_backend": self._selected["G"],
                    "modules": {stage: self._selected[stage] for stage in (*STAGES, "T")},
                }
                if self._layout is not None:
                    runtime["layout"] = self._layout
                self._simulator.save(_path(request), runtime=runtime)
            elif op == "switch_module":
                self.switch_module(request)
            elif op != "snapshot":
                raise ValueError("未知或缺少 op")
        return self.snapshot(events, m2_results) if m2_results else self.snapshot(events)


def _invalid_constant(value):
    raise ValueError(f"JSON 不支持 {value}")


def _json_float(value):
    number = float(value)
    if not isfinite(number):
        return _invalid_constant(value)
    return number


def serve(service, source, target, *, measure_steps=False, idle_replay=False):
    if idle_replay:
        from select import select

        def input_ready():
            return bool(select((source,), (), (), 0)[0])

    for line in source:
        reply = {"ok": False}
        try:
            request = json.loads(line, parse_constant=_invalid_constant, parse_float=_json_float)
            if not isinstance(request, dict):
                raise ValueError("每行必须是一个 JSON 对象")
            for field in ("id", "op"):
                if field in request:
                    reply[field] = request[field]
            op = request.get("op")
            if isinstance(op, str) and op in QUERY_OPS:
                payload = service.query(request)
            else:
                timings = [] if measure_steps and op == "step" else None
                snapshot = service.handle(request, step_timings=timings, defer_offscreen_replay=idle_replay)
                payload = {"snapshot": snapshot}
                if timings is not None:
                    payload["step_ns"] = timings
            successful = {**reply, "ok": True, **payload}
            encoded = json.dumps(successful, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        except (ValueError, TypeError, OverflowError, OSError, RecursionError) as error:
            reply["error"] = str(error)
            encoded = json.dumps(reply, ensure_ascii=True, separators=(",", ":"))
        target.write(encoded + "\n")
        target.flush()
        if idle_replay:
            service.advance_offscreen_idle(interrupted=input_ready)


def _load_backends(specifications):
    backends = {}
    for specification in specifications:
        try:
            public, callable_path = specification.split("=", 1)
            stage, name = public.split(":", 1)
            module, attribute = callable_path.split(":", 1)
            if stage not in REFERENCE_BACKENDS or not name or name == REFERENCE:
                raise ValueError("模块必须为 A、B、C、D、G 或 T，且名称不能是 reference")
            operator = getattr(import_module(module), attribute)
            if not callable(operator):
                raise ValueError("后端必须可调用")
            registered = backends.setdefault(stage, {})
            if name in registered:
                raise ValueError("同阶段后端名称重复")
            registered[name] = operator
        except (ImportError, AttributeError, ValueError) as error:
            raise ValueError(f"无法注册后端 {specification!r}（{error}）") from error
    return backends


def main():
    parser = argparse.ArgumentParser(description="在标准输入输出上运行世界模型 NDJSON 协议")
    parser.add_argument("--backend", action="append", default=[], metavar="STAGE:NAME=MODULE:CALLABLE")
    parser.add_argument("--checkpoint", action="append", default=[], metavar="STAGE:NAME=FILE")
    parser.add_argument("--checkpoint-device", choices=("cpu", "gpu"), default="cpu")
    parser.add_argument("--environment-device", choices=("cpu", "gpu"))
    parser.add_argument("--preload-p99-seconds", type=float, default=0.)
    parser.add_argument("--step-timings", action="store_true", help="在步进响应中附带内部整步耗时")
    args = parser.parse_args()
    if not isfinite(args.preload_p99_seconds) or args.preload_p99_seconds < 0:
        parser.error("--preload-p99-seconds 必须是非负有限秒数")
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    output = sys.stdout
    with redirect_stdout(sys.stderr):
        try:
            from worldmodel.ml.backends import register_checkpoints

            backends = register_checkpoints(args.checkpoint, _load_backends(args.backend),
                                           device=args.checkpoint_device, environment_device=args.environment_device)
        except ValueError as error:
            parser.error(str(error))
        service = SimulationService(backends=backends, preload_p99_seconds=args.preload_p99_seconds)
        try:
            serve(service, sys.stdin, output, measure_steps=args.step_timings)
        finally:
            service.close()


if __name__ == "__main__":
    main()
