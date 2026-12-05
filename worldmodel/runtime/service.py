"""用 UTF-8 NDJSON 在标准输入输出上驱动世界模拟器。"""

import argparse
from collections.abc import Mapping
from contextlib import redirect_stdout
from dataclasses import asdict, fields
from importlib import import_module
import json
from math import isfinite
from pathlib import Path
import sys

from worldmodel.chunks.manager import ChunkManager
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.protocol import action_from_dict
from worldmodel.schema.units import Position, TICK_RATE, chunk_at
from worldmodel.schema.world_state import GENERATOR_VERSION, Entity, WorldKey, WorldState, finite_number
from worldmodel.sim.engine import DEFAULT_STAGES, Simulator
from worldmodel.sim.stage_d_records import render_entity


PLAYER = "player"
STAGES = "ABCD"
REFERENCE = "reference"
ACTIVE_RADIUS = 2
MAX_STEP_BATCH = 240
ENTITY_FIELDS = tuple(field.name for field in fields(Entity))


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


def _sync_window(simulator, chunks, radius):
    position = simulator.world.entities[PLAYER].pos
    active = _window(position, radius)
    existing = simulator.world.chunks.keys()
    for coord in sorted(existing - active):
        simulator.unload(coord)
    for coord in sorted(active - existing):
        simulator.restore(coord, terrain=chunks.get_loaded(coord))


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


class SimulationService:
    def __init__(self, *, backends: Mapping | None = None, preload_p99_seconds: float = 0.):
        self._backends = {
            stage: {**(backends or {}).get(stage, {}), REFERENCE: operator}
            for stage, operator in zip(STAGES, DEFAULT_STAGES, strict=True)
        }
        self._selected = dict.fromkeys(STAGES, REFERENCE)
        self._simulator = None
        self._chunks = None
        self._active_radius = ACTIVE_RADIUS
        self._preload_p99_seconds = preload_p99_seconds
        self._collision_prefetched = True

    def close(self):
        if self._chunks is not None:
            self._chunks.close()
            self._chunks = None
        self._simulator = None

    def _stages(self, selection):
        return tuple(self._backends[stage][selection[stage]] for stage in STAGES)

    def _adopt(self, simulator, chunks, radius):
        self.close()
        self._simulator = simulator
        self._chunks = chunks
        self._active_radius = radius
        self._collision_prefetched = True

    def start(self, request):
        seed = request.get("seed", seed_for(SeedPool.DEVELOPMENT, 0))
        key = WorldKey(seed, request.get("generator_version", GENERATOR_VERSION))
        radius = _radius(request.get("active_radius", ACTIVE_RADIUS))
        flat_ground = request.get("flat_ground")
        if flat_ground is not None:
            flat_ground = _number(flat_ground, "flat_ground")
        position = _position(request.get("position", [64., 0., 64.]))
        world = WorldState(key, flat_ground=flat_ground)
        simulator = Simulator(world, stages=self._stages(self._selected))
        chunks = ChunkManager(key, p99_seconds=self._preload_p99_seconds)
        try:
            terrain = chunks.visit(position)
            simulator.restore(terrain.coord, terrain=terrain)
            player = Entity(PLAYER, "flesh", position, mass=70., half=(.32, .875, .32), kind=PLAYER)
            if "position" not in request:
                x, _, z = position
                player.pos = (x, world.surface(x, z).height + player.half[1], z)
            world.add(player)
            if radius:
                chunks.wait_for_preload(timeout=10)
            _sync_window(simulator, chunks, radius)
        except Exception:
            chunks.close()
            raise
        self._adopt(simulator, chunks, radius)

    def load(self, request):
        radius = _radius(request.get("active_radius", self._active_radius))
        simulator = Simulator.load(_path(request), stages=self._stages(self._selected))
        player = simulator.world.entities.get(PLAYER)
        if player is None or player.kind != PLAYER:
            raise ValueError("存档中缺少玩家")
        chunks = ChunkManager(simulator.world.key, p99_seconds=self._preload_p99_seconds)
        try:
            chunks.visit(player.pos)
            if radius:
                chunks.wait_for_preload(timeout=10)
            _sync_window(simulator, chunks, radius)
        except Exception:
            chunks.close()
            raise
        self._adopt(simulator, chunks, radius)

    def teleport(self, request):
        simulator, chunks = self._simulator, self._chunks
        position = _position(request.get("position"))
        radius = _radius(request.get("active_radius", self._active_radius))
        terrain = chunks.visit(position)
        if radius:
            chunks.wait_for_preload(timeout=10)
        simulator.restore(terrain.coord, terrain=terrain)
        player = simulator.world.entities[PLAYER]
        moved = _move_family(simulator.world.entities, player, position)
        player.vel = player.acc = (0., 0., 0.)
        player.support_parent = None
        for entity_id in moved:
            simulator.records.render.pop(entity_id, None)
        _sync_window(simulator, chunks, radius)
        self._active_radius = radius
        self._collision_prefetched = True

    def step(self, request):
        ticks = request.get("ticks", 1)
        if type(ticks) is not int or not 1 <= ticks <= MAX_STEP_BATCH:
            raise ValueError(f"ticks 必须是 1 至 {MAX_STEP_BATCH} 的整数")
        raw_actions = request.get("actions", [])
        if not isinstance(raw_actions, list):
            raise ValueError("actions 必须是动作对象数组")
        actions = tuple(action_from_dict(action) for action in raw_actions)
        simulator, chunks = self._simulator, self._chunks
        events = []
        self._collision_prefetched = True
        for index in range(ticks):
            events.extend(simulator.step(actions if index == 0 else ()))
            position = simulator.world.entities[PLAYER].pos
            x, _, z = position
            self._collision_prefetched &= chunks.collision_ready(x, z)
            chunks.visit(position)
            _sync_window(simulator, chunks, self._active_radius)
        return events

    def switch_module(self, request):
        stage, backend = request.get("stage"), request.get("backend")
        if not isinstance(stage, str) or stage not in self._backends:
            raise ValueError("stage 必须是 A、B、C 或 D")
        if not isinstance(backend, str) or backend not in self._backends[stage]:
            raise ValueError(f"阶段 {stage} 没有注册此后端")
        selected = {**self._selected, stage: backend}
        self._simulator.set_stages(self._stages(selected))
        self._selected = selected

    def snapshot(self, events=()):
        simulator = self._simulator
        world, records = simulator.world, simulator.records
        player = world.entities[PLAYER]
        x, _, z = player.pos
        entities = sorted(world.entities.values(), key=lambda entity: entity.id)
        render = {}
        for entity in entities:
            signals = records.render.get(entity.id)
            if signals is None:
                signals = render_entity(world, entity)
            render[entity.id] = asdict(signals)
        return {
            "tick": world.tick,
            "tick_rate": TICK_RATE,
            "seed": world.key.seed,
            "generator_version": world.key.generator_version,
            "player": _entity_snapshot(player),
            "entities": [_entity_snapshot(entity) for entity in entities],
            "current_chunk": chunk_at(x, z),
            "active_chunks": sorted(world.chunks),
            "collision_ready": self._chunks.collision_ready(x, z),
            "collision_prefetched": self._collision_prefetched,
            "ambient": asdict(world.ambient(player.pos)),
            "surface": asdict(world.surface(x, z)),
            "render": render,
            "events": [asdict(event) for event in events],
            "transients": [asdict(event) for event in records.transients.values()],
            "modules": self._selected,
        }

    def handle(self, request):
        op = request.get("op")
        events = ()
        if op == "start":
            self.start(request)
        elif op == "load":
            self.load(request)
        else:
            if self._simulator is None:
                raise ValueError("请先用 start 开局或用 load 读取存档")
            if op == "step":
                events = self.step(request)
            elif op == "teleport":
                self.teleport(request)
            elif op == "save":
                self._simulator.save(_path(request))
            elif op == "switch_module":
                self.switch_module(request)
            elif op != "snapshot":
                raise ValueError("未知或缺少 op")
        return self.snapshot(events)


def _invalid_constant(value):
    raise ValueError(f"JSON 不支持 {value}")


def _json_float(value):
    number = float(value)
    if not isfinite(number):
        return _invalid_constant(value)
    return number


def serve(service, source, target):
    for line in source:
        reply = {"ok": False}
        try:
            request = json.loads(line, parse_constant=_invalid_constant, parse_float=_json_float)
            if not isinstance(request, dict):
                raise ValueError("每行必须是一个 JSON 对象")
            for field in ("id", "op"):
                if field in request:
                    reply[field] = request[field]
            successful = {**reply, "ok": True, "snapshot": service.handle(request)}
            encoded = json.dumps(successful, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        except (ValueError, TypeError, OverflowError, OSError, RecursionError) as error:
            reply["error"] = str(error)
            encoded = json.dumps(reply, ensure_ascii=True, separators=(",", ":"))
        target.write(encoded + "\n")
        target.flush()


def _load_backends(specifications):
    backends = {}
    for specification in specifications:
        try:
            public, callable_path = specification.split("=", 1)
            stage, name = public.split(":", 1)
            module, attribute = callable_path.split(":", 1)
            if stage not in STAGES or len(stage) != 1 or not name or name == REFERENCE:
                raise ValueError("阶段必须为 A 至 D，且名称不能是 reference")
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
    parser.add_argument("--preload-p99-seconds", type=float, default=0.)
    args = parser.parse_args()
    if not isfinite(args.preload_p99_seconds) or args.preload_p99_seconds < 0:
        parser.error("--preload-p99-seconds 必须是非负有限秒数")
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    output = sys.stdout
    with redirect_stdout(sys.stderr):
        try:
            backends = _load_backends(args.backend)
        except ValueError as error:
            parser.error(str(error))
        service = SimulationService(backends=backends, preload_p99_seconds=args.preload_p99_seconds)
        try:
            serve(service, sys.stdin, output)
        finally:
            service.close()


if __name__ == "__main__":
    main()
