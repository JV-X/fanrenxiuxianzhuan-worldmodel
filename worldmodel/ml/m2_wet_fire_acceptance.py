"""用正式服务复验多热区的流水、火事件、离场耗时与冷读档。"""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import zip_longest
import json
from math import fsum, isclose
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns, sleep

import numpy as np

from worldmodel.exams import grader, m2_grader
from worldmodel.ml.backends import register_checkpoints
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.runtime.service import MAX_STEP_BATCH, SimulationService, _load_backends
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, TICK_RATE, chunk_at
from worldmodel.schema.world_state import Entity


_ASSETS = Path(__file__).resolve().parents[2] / "assets"
_FULL_TICKS = 600 * TICK_RATE
_LAYOUT = "m2-acceptance-two-hotspots-water-boundary"
_LANE_CELLS = 3
_ROUTES = ("present", "away", "split", "cold")
_EVENTS = frozenset({"ventilation_close", "ventilation_open", "ignition", "extinguish", "burnout", "fracture"})
_SURFACE = ("height", "water_depth", "water_flow", "water_temp", "ice", "soil_wetness")
_ENTITY = ("kind", "material", "pos", "vel", "static", "solid", "container_id", "attached_to", "support_parent",
           "sealed", "burning", "fire_intensity", "fuel", "char_level", "integrity", "health")


def _at(coord, x, y, z):
    return [coord[0] * CHUNK_SIZE_M + x, y, coord[1] * CHUNK_SIZE_M + z]


@dataclass(frozen=True)
class _Hotspot:
    name: str
    coord: tuple[int, int]
    donor_x: float
    target_x: float
    row: int
    fixture_z: float

    @property
    def z(self):
        return (self.row + .5) * SURFACE_CELL_M

    def identity(self, name):
        return f"m2:wet-acceptance:{self.name}:{name}"

    def pose(self):
        return _at(self.coord, 64., .875, 105.)

    def entities(self):
        def entity(name, material, x, y, z, **fields):
            return asdict(Entity(self.identity(name), material, _at(self.coord, x, y, z), **fields))

        z = self.fixture_z
        return (
            entity("chamber", "metal", 35., .5, z, kind="vented_container", solid=False, static=True,
                   half=(.65, .55, .65)),
            entity("fuel", "dry_wood", 35., .5, z, kind="fuel", solid=False, static=True,
                   half=(.2, .2, .2), container_id=self.identity("chamber"), temp=475.,
                   burning=True, fire_intensity=.85, fuel=.065),
            entity("tender", "flesh", 34., .875, z, kind="character", solid=False, static=True,
                   half=(.32, .875, .32)),
            entity("log", "dry_wood", 51., .5, z + 21., static=True, fuel=.01),
            entity("rock", "rock", 92., .5, z + 41., kind="trial_rock", static=True, integrity=.1, mass=95.),
            entity("rock-fuel", "dry_wood", 92., 1.2, z + 41., kind="rock_fuel", solid=False, static=True,
                   attached_to=self.identity("rock"), half=(.16, .08, .16), temp=470.,
                   burning=True, fire_intensity=.76, fuel=.1),
            entity("projectile", "rock", 63., 1.2, z + 41., kind="projectile", vel=(90., 0., 0.),
                   half=(.28, .28, .28), mass=100.),
        )


@dataclass(frozen=True)
class _Scene:
    seed: int

    @property
    def donor(self):
        return self.seed % 25 + 19, self.seed % 29 - 37

    @property
    def pose(self):
        return _at(self.donor, 64., .875, 105.)

    @property
    def hotspots(self):
        x, z = self.donor
        return (
            _Hotspot("west", (x - 1, z), 2., 126., 18 + self.seed % 5, 22.),
            _Hotspot("east", (x + 1, z), 126., 2., 12 + self.seed % 5, 25.),
        )

    def setup(self, service, path):
        service.handle({"op": "start", "ruleset": "m2", "flat_ground": 0., "active_radius": 1,
                        "seed": self.seed, "position": self.pose,
                        "m2_entities": [entity for spot in self.hotspots for entity in spot.entities()]})
        service.handle({"op": "save", "path": str(path)})
        data = json.loads(path.read_bytes())
        heights = {tuple(chunk["coord"]): chunk for chunk in data["world"]["chunks"]}
        west, east = self.hotspots
        # 两条水口内侧各有一道浅脊。两侧接缝同高，水位较高的一侧可以回流。
        for region, row in ((west.coord, west.row), (self.donor, east.row)):
            height = np.zeros((SURFACE_CELLS + 1, SURFACE_CELLS + 1))
            height[row - 1:row + _LANE_CELLS, -3] = .35
            heights[region]["height"] = height.tolist()
        path.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
        service.handle({"op": "load", "path": str(path), "active_radius": 1})
        service.handle({"op": "step"})

    def actions(self, ticks):
        by_tick = defaultdict(list)
        for index, spot in enumerate(self.hotspots):
            def action(step, kind, **params):
                by_tick[step + index * 3].append({"kind": kind, **params})

            def water(step, coord, x, volume):
                action(step, "water", position=_at(coord, x, .5, spot.z), amount=volume)

            water(10, self.donor, spot.donor_x, 32. + 8. * index)
            action(2, "close_door", target=spot.identity("chamber"), source=spot.identity("tender"))
            action(15, "open_door", target=spot.identity("chamber"), source=spot.identity("tender"))
            water(ticks // 6, spot.coord, spot.target_x, 16. + 4. * index)
            action(ticks // 2 + 2, "fire", position=_at(spot.coord, 47., .5, spot.fixture_z + 21.),
                   vector=[5., 0., 0.], amount=520.)
            water(ticks * 3 // 4, self.donor, spot.donor_x, 27. - 6. * index)
            water(ticks - min(20 * TICK_RATE, ticks // 5), spot.coord, spot.target_x, 8. + 2. * index)
        return by_tick


def _teleport(service, position, radius):
    return service.handle({"op": "teleport", "position": position, "active_radius": radius})


def _entity_state(entity):
    return {name: getattr(entity, name) for name in _ENTITY}


def _observe(service, coord, surfaces, entities):
    world = service._simulator.world
    chunk = world.chunks[coord]
    surfaces[coord] = {field: getattr(chunk, field).copy() for field in _SURFACE}
    entities[coord] = {entity.id: _entity_state(entity) for entity in world.entities.values()
                       if entity.id.startswith("m2:wet-acceptance:") and chunk_at(entity.pos[0], entity.pos[2]) == coord}


def _observe_history(service):
    records = service._simulator.records
    water = tuple(event for event in records.crossings if event.kind == "water")
    fire = tuple(sorted(key for key in records.events if key[1] in _EVENTS))
    return water, fire


def _water_difference(reference, actual):
    for left, right in zip_longest(reference, actual):
        if (left is None or right is None or left.key != right.key or left.position != right.position
                or not isclose(left.strength, right.strength, rel_tol=1e-12, abs_tol=1e-15)):
            return {"expected": None if left is None else asdict(left), "observed": None if right is None else asdict(right)}
    return None


def _compare_state(reference, actual):
    def value(left, right):
        if type(left) is float:
            return isclose(left, right, rel_tol=1e-12, abs_tol=1e-9)
        if isinstance(left, tuple):
            return len(left) == len(right) and all(value(a, b) for a, b in zip(left, right, strict=True))
        return left == right

    return reference.keys() == actual.keys() and all(
        reference[coord].keys() == actual[coord].keys()
        and all(value(expected, actual[coord][entity][field])
                for entity, state in reference[coord].items() for field, expected in state.items())
        for coord in reference
    )


def _surface_errors(reference, actual):
    return {field: max(float(np.max(np.abs(reference[coord][field] - actual[coord][field]))) for coord in reference)
            for field in _SURFACE}


def _travel_hotspots(service, scene, hotspots, step, samples, cold_samples=None, *, trace=None):
    surfaces, entities = {}, {}
    _observe(service, scene.donor, surfaces, entities)
    for index, spot in enumerate(hotspots):
        status = _checkpoint_status(service, spot) if trace is not None else None
        start = perf_counter_ns()
        arrived = _teleport(service, spot.pose(), 0)
        elapsed = perf_counter_ns() - start
        samples.append(elapsed)
        if cold_samples is not None and index == 0:
            cold_samples.append(elapsed)
        if trace is not None:
            trace.append({"tick": step, "ms": elapsed / 1e6, "first_after_cold_load": cold_samples is not None and index == 0,
                          **status})
        if arrived["tick"] != step or arrived["current_chunk"] != spot.coord:
            raise ValueError("热区回访改变了世界时钟或地点")
        _observe(service, spot.coord, surfaces, entities)
    water, fire = _observe_history(service)
    return water, fire, surfaces, entities


def _trace_residency(service, hotspots):
    """每一步只检查活动字典，预算影子用自己的世界状态，不计入整区驻留。"""
    simulator = service._simulator
    advance = simulator.run_tick
    live = simulator.world
    resident = dict.fromkeys((spot.name for spot in hotspots), 0)
    targets = tuple((spot.name, spot.coord) for spot in hotspots)

    def traced(world, context):
        advance(world, context)
        if world is live:
            for name, coord in targets:
                resident[name] += coord in live.chunks

    simulator.run_tick = traced
    return resident


def _offscreen_hotspots(service, hotspots):
    return [spot.name for spot in hotspots if spot.coord in service._simulator.records.offscreen]


def _checkpoint_status(service, spot):
    simulator = service._simulator
    saved = simulator.records.offscreen.get(spot.coord)
    checkpoints = getattr(simulator, "replay_checkpoints", None)
    job = checkpoints.jobs.get(spot.coord) if checkpoints is not None else None
    tick = simulator.world.tick
    return {"hotspot": spot.name, "offscreen": saved is not None,
            "offscreen_ticks": None if saved is None else tick - saved.tick,
            "checkpoint_lag_ticks": None if job is None else tick - job.world.tick}


class _PacedClock:
    def __init__(self, *, phase=0):
        self.origin = perf_counter_ns() + phase
        self.lag = []

    def next(self, tick, service):
        due = self.origin + tick * 1_000_000_000 // TICK_RATE
        service.advance_offscreen_idle(due - 1_000_000)
        remaining = due - perf_counter_ns()
        if remaining > 0:
            sleep(remaining / 1e9)
        self.lag.append(max(0, perf_counter_ns() - due))


def _sample_steps(service, stop, actions, mid, hotspots, clock=None):
    tick_samples = []
    thread_samples = [] if clock is not None else None
    timing_options = {"step_timings": tick_samples, "defer_offscreen_replay": clock is not None}
    if thread_samples is not None:
        timing_options["step_thread_timings"] = thread_samples
    offscreen = Counter()
    water_steps = []
    sample_count = 0
    cursor = 0
    boundaries = sorted({*actions, stop + 1} | ({mid} if mid is not None else set()))
    for boundary in boundaries:
        # 行动所在的那一拍仍经正式入口执行。连续空拍允许协议批量提交。
        while cursor < boundary - 1:
            advance = min(1 if clock is not None else MAX_STEP_BATCH, boundary - 1 - cursor)
            if clock is not None:
                clock.next(cursor + 1, service)
            service.handle({"op": "step", "ticks": advance}, **timing_options)
            cursor += advance
            sample_count += 1
            offscreen.update(spot.name for spot in hotspots if spot.coord in service._simulator.records.offscreen)
        if boundary <= stop:
            requests = actions.get(boundary, [])
            is_water = any(request["kind"] == "water" for request in requests)
            if clock is not None:
                clock.next(boundary, service)
            if is_water:
                before = [_checkpoint_status(service, spot) for spot in hotspots]
            service.handle({"op": "step", "actions": requests}, **timing_options)
            cursor = boundary
            sample_count += 1
            offscreen.update(spot.name for spot in hotspots if spot.coord in service._simulator.records.offscreen)
            if is_water:
                water_steps.append({"tick": boundary + 1, "step_ms": tick_samples[-1] / 1e6,
                                    "offscreen_before": [spot["hotspot"] for spot in before if spot["offscreen"]],
                                    "checkpoints_before": before, "offscreen_after": _offscreen_hotspots(service, hotspots)})
            if mid == boundary:
                yield "mid", (cursor + 1, tick_samples)
    if len(tick_samples) != stop or service._simulator.world.tick != stop + 1:
        raise ValueError("热区测量漏掉了世界步")
    if thread_samples is not None and len(thread_samples) != stop:
        raise ValueError("热区测量漏掉了线程计时")
    yield "end", (tick_samples, offscreen, sample_count, water_steps, thread_samples)


def _cold_rounds(scene, ticks, factory, path, trace):
    hotspots = scene.hotspots
    samples = {"return": [], "cold": [], "load": [], "load_and_return": []}
    observations, checkpoints = [], []
    for start_spot in range(len(hotspots)):
        factory_start = perf_counter_ns()
        service = factory()
        try:
            frame = service.handle({"op": "load", "path": str(path), "active_radius": 0})
            load_ns = perf_counter_ns() - factory_start
            samples["load"].append(load_ns)
            if frame["tick"] != ticks + 1:
                raise ValueError("冷读档改变了世界时钟")
            order = hotspots[start_spot:] + hotspots[:start_spot]
            checkpoints.append(_checkpoint_status(service, order[0]))
            observations.append(_travel_hotspots(service, scene, order, ticks + 1, samples["return"], samples["cold"],
                                                 trace=trace))
            samples["load_and_return"].append(load_ns + samples["cold"][-1])
        finally:
            service.close()
    return observations, samples, checkpoints


def _once(scene, ticks, mode, factory, *, legacy_fallback, pace_phase=None):
    returns, cold_returns, loads, combined, saves = [], [], [], [], []
    cold_checkpoints = []
    return_calls = []
    legacy = None
    hotspots = scene.hotspots
    with TemporaryDirectory() as directory:
        path = Path(directory, "wet-fire.json")
        service = factory()
        try:
            scene.setup(service, path)
            modules = dict(service.snapshot()["modules"])
            resident = _trace_residency(service, hotspots)
            if mode != "present":
                _teleport(service, scene.pose, 0)
            on_departure = _offscreen_hotspots(service, hotspots)
            clock = None if pace_phase is None else _PacedClock(phase=pace_phase)
            for phase, data in _sample_steps(service, ticks, scene.actions(ticks),
                                            ticks // 2 if mode == "split" else None, hotspots, clock):
                if phase == "mid":
                    now, _ = data
                    _travel_hotspots(service, scene, hotspots, now, returns, trace=return_calls)
                    _teleport(service, scene.pose, 0)
                else:
                    step_times, offscreen, checkpoint_count, water_steps, thread_times = data
            at_terminal = _offscreen_hotspots(service, hotspots)
            if mode == "present":
                surfaces, entities = {}, {}
                for coord in (scene.donor, *(spot.coord for spot in hotspots)):
                    _observe(service, coord, surfaces, entities)
                water, fire = _observe_history(service)
                observations = [(water, fire, surfaces, entities)]
            elif mode != "cold":
                observations = [_travel_hotspots(service, scene, hotspots, ticks + 1, returns, trace=return_calls)]
            else:
                start = perf_counter_ns()
                service.handle({"op": "save", "path": str(path)})
                saves.append(perf_counter_ns() - start)
        finally:
            service.close()

        if mode == "cold":
            observations, cold_samples, cold_checkpoints = _cold_rounds(scene, ticks, factory, path, return_calls)
            returns = cold_samples["return"]
            cold_returns = cold_samples["cold"]
            loads = cold_samples["load"]
            combined = cold_samples["load_and_return"]
            if legacy_fallback:
                data = json.loads(path.read_bytes())
                stored = len(data.pop("m2_replay_checkpoints", ()))
                path.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
                legacy_calls = []
                legacy_observations, legacy_samples, legacy_checkpoints = _cold_rounds(scene, ticks, factory, path,
                                                                                     legacy_calls)
                legacy = legacy_observations, legacy_samples, legacy_checkpoints, legacy_calls, stored

    report = {
        "step_latency": latency_ms(step_times), "return_latency": latency_ms(returns),
        "cold_first_return_latency": latency_ms(cold_returns), "cold_load_latency": latency_ms(loads),
        "cold_load_and_return_latency": latency_ms(combined), "save_latency": latency_ms(saves),
        "all_hotspots_left_window": all(offscreen[spot.name] > 0 or spot.name in on_departure for spot in hotspots),
        "offscreen_checkpoints": {spot.name: offscreen[spot.name] for spot in hotspots},
        "checkpoints_count": checkpoint_count,
        "offscreen_at_departure": on_departure, "offscreen_at_return": at_terminal,
        "resident_ticks": resident, "cold_first_returns": cold_checkpoints,
        "water_action_steps": water_steps,
        "return_calls": return_calls, "modules": modules,
        "slowest_steps": [{"tick": tick + 2, "ms": elapsed / 1e6}
                          for tick, elapsed in sorted(enumerate(step_times), key=lambda sample: -sample[1])[:8]],
    }
    if clock is not None:
        report['step_thread_cpu'] = latency_ms(thread_times)
        report['steps_over_8_ms'] = sum(elapsed >= 8_000_000 for elapsed in step_times)
        report['thread_steps_over_8_ms'] = sum(elapsed >= 8_000_000 for elapsed in thread_times)
        for row in report['slowest_steps']:
            row['thread_cpu_ms'] = thread_times[row['tick'] - 2] / 1e6
        report['start_lag'] = latency_ms(clock.lag)
        report['late_by_one_tick'] = sum(lag >= 1e9 / TICK_RATE for lag in clock.lag)
    return report, observations, {"step": step_times, "return": returns, "cold": cold_returns,
                                  "load_and_return": combined}, legacy


def _reference_evidence(scene, observations):
    water, fire, _, entities = observations
    summary = {}
    for spot in scene.hotspots:
        incoming = tuple(event for event in water if event.to_region == spot.coord)
        outgoing = tuple(event for event in water if event.from_region == spot.coord)
        events = [key for key in fire if key[2].startswith(f"m2:wet-acceptance:{spot.name}:")]
        counts = dict(Counter(key[1] for key in events))
        summary[spot.name] = {
            "inbound": len(incoming), "outbound": len(outgoing), "fire": counts,
            "inbound_m3": fsum(event.strength for event in incoming) * SURFACE_CELL_M ** 2,
            "outbound_m3": fsum(event.strength for event in outgoing) * SURFACE_CELL_M ** 2,
            "fragments": len([entity for entity in entities[spot.coord] if ":debris:" in entity]),
            "active_donor_inbound": any(event.from_region == scene.donor for event in incoming),
            "active_donor_outbound": any(event.to_region == scene.donor for event in outgoing),
        }
    return summary, all(all(row["fire"].get(kind, 0) for kind in _EVENTS) and row["fragments"] > 0
                        and row["active_donor_inbound"] and row["active_donor_outbound"] for row in summary.values())


def evaluate(*, ticks=_FULL_TICKS, seed_indices=(100_071, 100_072), modes=_ROUTES,
             service_factory=SimulationService, reference_factory=SimulationService, legacy_fallback=False,
             progress=None, paced=False, parallel_routes=1):
    """对照真正运行的服务，缩短的路线只用于调试。"""
    if type(ticks) is not int or ticks < 192 or ticks % 2:
        raise ValueError("热区总步数须为至少 192 的偶数")
    if len(set(modes)) != len(modes) or not modes or modes[0] != "present" or set(modes) - set(_ROUTES):
        raise ValueError("热区对照必须从在场路线开始")
    if not seed_indices or len(set(seed_indices)) != len(seed_indices):
        raise ValueError("热区种子索引须非空且不可重复")
    m1 = grader.load_manifest()["groups"]
    m2 = m2_grader.load_manifest(draft=True)["papers"]
    exam_cases = [case for paper in (*m1, *m2) for case in paper["cases"]]
    if type(parallel_routes) is not int or not 1 <= parallel_routes <= 8:
        raise ValueError('热区并行路线数须为 1 至 8')
    if parallel_routes > 1 and (not paced or service_factory is not SimulationService
                               or reference_factory is not SimulationService):
        raise ValueError('并行路线要求各自启动有真实时钟的参考服务')
    scenarios = []
    samples = {mode: defaultdict(list) for mode in modes}
    scenes = {}
    for index in seed_indices:
        seed = m2_grader.m2_seed_for("development", index)
        if any(case["seed"] == seed or case["layout_family"] == _LAYOUT for case in exam_cases):
            raise ValueError("性能验收种子或布局与考卷重叠")
        scenes[index] = _Scene(seed)

    def prepare_result(scene, mode):
        return _once(scene, ticks, mode, reference_factory if mode == 'present' else service_factory,
                     legacy_fallback=legacy_fallback, pace_phase=0 if paced else None)

    if parallel_routes > 1:
        tasks = tuple((index, mode) for index in seed_indices for mode in modes)
        with ProcessPoolExecutor(max_workers=min(parallel_routes, len(tasks))) as pool:
            futures = {key: pool.submit(_once, scenes[key[0]], ticks, key[1], SimulationService,
                                        legacy_fallback=legacy_fallback, pace_phase=order * 4_000_000)
                       for order, key in enumerate(tasks)}
            scheduled = {key: future.result() for key, future in futures.items()}
    else:
        scheduled = {}
    for index, scene in scenes.items():
        routes = {}
        for mode in modes:
            result, observations, times, legacy = (scheduled[index, mode] if scheduled else prepare_result(scene, mode))
            for name, values in times.items():
                samples[mode][name].extend(values)
            if mode == "present":
                reference, = observations
                evidence, exercised = _reference_evidence(scene, reference)
                result["reference_crossing_sha256"] = sha256(repr(reference[0]).encode()).hexdigest()
            else:
                differences = [_water_difference(reference[0], row[0]) for row in observations]
                result["same_water_crossings"] = all(difference is None for difference in differences)
                result["first_water_differences"] = differences
                result["same_fire_events"] = all(reference[1] == row[1] for row in observations)
                result["fire_event_differences"] = [{
                    "missing": sorted(set(reference[1]) - set(row[1])),
                    "unexpected": sorted(set(row[1]) - set(reference[1])),
                } for row in observations]
                result["same_important_entity_states"] = all(_compare_state(reference[3], row[3]) for row in observations)
                errors = [_surface_errors(reference[2], row[2]) for row in observations]
                result["maximum_surface_errors"] = {field: max(error[field] for error in errors) for field in _SURFACE}
                result["water_crossing_counts"] = [len(row[0]) for row in observations]
                result["fire_event_counts"] = [len(row[1]) for row in observations]
                if legacy is not None:
                    old_observations, old_samples, old_checkpoints, old_calls, removed = legacy
                    result["legacy_fallback"] = {
                        "removed_checkpoints": removed, "first_returns": old_checkpoints, "return_calls": old_calls,
                        "latency": {name: latency_ms(values) for name, values in old_samples.items()},
                        "same_water_and_fire": all(_water_difference(reference[0], row[0]) is None
                                                   and reference[1] == row[1] for row in old_observations),
                        "same_water_depth_and_entity_state": all(
                            _compare_state(reference[3], row[3])
                            and _surface_errors(reference[2], row[2])["water_depth"] <= 1e-10
                            for row in old_observations
                        ),
                    }
            routes[mode] = result
            if progress is not None:
                progress(index, mode, result)
        scenarios.append({"seed": scene.seed, "seed_index": index, "hotspots": evidence, "routes": routes,
                          "reference_exercises_interactions": exercised})

    stats = {mode: {name: latency_ms(values) for name, values in entries.items()} for mode, entries in samples.items()}
    recalls = [s["routes"][mode] for s in scenarios for mode in modes if mode != "present"]

    def meets(field, bound, *, inclusive):
        values = [row[field]["p99_ms"] for row in recalls if row[field]["count"]]
        return bool(values) and all(value <= bound if inclusive else value < bound for value in values)

    gates = {
        "full_600_second_suite": ticks == _FULL_TICKS and len(seed_indices) >= 2 and set(modes) == set(_ROUTES),
        "genuine_interactions": all(s["reference_exercises_interactions"] for s in scenarios),
        "hotspots_left_window": bool(recalls) and all(row["all_hotspots_left_window"] for row in recalls),
        "cold_archive_contains_offscreen_hotspots": "cold" in modes and all(
            len(s["routes"]["cold"]["cold_first_returns"]) == len(s["hotspots"])
            and all(spot["offscreen"] for spot in s["routes"]["cold"]["cold_first_returns"])
            for s in scenarios
        ),
        "water_and_fire_identity": bool(recalls) and all(row["same_water_crossings"] and row["same_fire_events"]
                                                         for row in recalls),
        "water_depth_and_entity_state": bool(recalls) and all(
            row["same_important_entity_states"] and row["maximum_surface_errors"]["water_depth"] <= 1e-10
            for row in recalls),
        "main_loop_p99_under_8_ms": meets("step_latency", 8., inclusive=False),
        **({'paced_p99_start_lag_under_one_tick': meets('start_lag', 1e3 / TICK_RATE, inclusive=False)} if paced else {}),
        "return_p99_at_most_1_second": meets("return_latency", 1_000., inclusive=True),
        "cold_first_return_p99_at_most_1_second": meets("cold_first_return_latency", 1_000., inclusive=True),
        "cold_load_and_return_p99_at_most_1_second": meets("cold_load_and_return_latency", 1_000., inclusive=True),
    }
    if legacy_fallback:
        old = [scenario["routes"]["cold"]["legacy_fallback"] for scenario in scenarios if "cold" in modes]
        gates["legacy_fallback_water_fire_and_state"] = bool(old) and all(
            row["removed_checkpoints"] == len(row["first_returns"]) > 0
            and all(spot["offscreen"] and spot["checkpoint_lag_ticks"] is None for spot in row["first_returns"])
            and row["same_water_and_fire"] and row["same_water_depth_and_entity_state"] for row in old
        )
        gates["legacy_fallback_p99_at_most_1_second"] = bool(old) and all(
            row["latency"][field]["count"] > 0 and row["latency"][field]["p99_ms"] <= 1_000.
            for row in old for field in ("return", "load_and_return")
        )
    return {"layout_family": _LAYOUT, "world_ticks": ticks, "tick_rate": TICK_RATE,
            "parallel_routes": parallel_routes,
            "timing_scope": {"step": "24 Hz 世界步，含区域同步，排除协议响应组装。",
                             "clock": "真实 24 Hz 起步，保留迟到量。" if paced else "连续无等待执行。",
                             "return": "正式服务 teleport 进入至快照返回。",
                             "cold": "由一台新服务载入存档后第一次 teleport 至快照返回。",
                             "load_and_return": "新服务初始化、读档至第一次回访快照返回的分段计时之和。",
                             "p99": "最近秩分位数，样本不足 100 时 P99 即为最大值。"},
            "scenarios": scenarios, "latency": stats, "gates": gates, "passed": all(gates.values())}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--seed-index", type=int, action="append")
    parser.add_argument("--route", choices=_ROUTES[1:], action="append")
    parser.add_argument("--backend", action="append", default=[], metavar="STAGE:NAME=MODULE:CALLABLE",
                        help="参测路线使用与运行服务相同的后端注册方式，始终在场保留独立参考")
    parser.add_argument("--checkpoint", action="append", default=[], metavar="STAGE:NAME=FILE")
    parser.add_argument('--weights', type=Path, help='参测路线加载目录中的六份 M2 候选权重')
    parser.add_argument("--checkpoint-device", choices=("cpu", "gpu"), default="cpu")
    parser.add_argument("--environment-device", choices=("cpu", "gpu"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--legacy-fallback", action="store_true", help="使用同一份去掉可选检查点的档案另测旧档回退")
    parser.add_argument("--require-pass", action="store_true", help="任何验收未通过时返回非零退出码")
    parser.add_argument('--realtime', action='store_true', help='按真实 24 Hz 时钟执行测量')
    parser.add_argument('--parallel-routes', type=int, default=1, help='参考模式下并行运行的实时时钟路线数')
    args = parser.parse_args()
    try:
        if args.weights is not None and (args.checkpoint or args.backend):
            raise ValueError('--weights 与逐阶段指定的后端不能同时使用')
        path = args.output.resolve() if args.output is not None else None
        if path is not None and (not path.is_relative_to(_ASSETS) or path == _ASSETS):
            raise ValueError("热区复验报告须写到 assets/ 下")
        if path is not None and any(path == Path(spec.partition("=")[2]).resolve() for spec in args.checkpoint):
            raise ValueError("热区复验报告必须使用独立路径")

        def legacy_service():
            backends = register_checkpoints(args.checkpoint, _load_backends(args.backend),
                                           device=args.checkpoint_device, environment_device=args.environment_device)
            if any(len(names) != 1 for names in backends.values()):
                raise ValueError("每个阶段只能指定一个参测后端")
            defaults = {stage: next(iter(names)) for stage, names in backends.items()}
            return SimulationService(backends=backends, default_backends=defaults)

        factory = legacy_service if args.checkpoint or args.backend else SimulationService
        if args.weights is not None:
            from worldmodel.ml.m2_backends import candidate_service
            from worldmodel.ml.m2_candidate_trace import CandidateTrace
            from worldmodel.ml.m2_experts import CLUSTERS

            weights = {name: args.weights / f'{name}.safetensors' for name in CLUSTERS}
            if path is not None and path in (file.resolve() for file in weights.values()):
                raise ValueError('热区复验报告必须使用独立路径')
            source = CandidateTrace(weights)

            def factory():
                return candidate_service(source)[0]

        def progress(index, mode, route):
            steps = route["step_latency"]
            returns = route["return_latency"]
            print(f"种子索引 {index}，{mode} 路线已取 {steps['count']} 个世界步（P99 {steps['p99_ms']:.3f} ms）、"
                  f"{returns['count']} 次回访",
                  file=sys.stderr, flush=True)

        result = evaluate(ticks=args.seconds * TICK_RATE, seed_indices=tuple(args.seed_index or (100_071, 100_072)),
                          modes=("present", *args.route) if args.route else _ROUTES,
                          legacy_fallback=args.legacy_fallback, progress=progress,
                          service_factory=factory,
                          paced=args.realtime, parallel_routes=args.parallel_routes)
        report = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2)
        if path is not None:
            path.write_text(report + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(report)
    return int(args.require_pass and not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
