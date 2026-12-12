"""在两区开发水路上定位离屏积水与跨区流水的回放开销。"""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter_ns
from types import SimpleNamespace

import numpy as np

from worldmodel.exams import grader, m2_grader
from worldmodel.ml.model_timeskip_t import TimeSkipModel
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, TICK_RATE
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import DEFAULT_STAGES, Simulator
from worldmodel.sim.stage_c_matter import step as matter_step
from worldmodel.sim.stage_c_water import MIN_DEPTH, _heights, _reference_evolve, _reference_outflow, move_water
from worldmodel.sim.timeskip_ref import restore

_SOURCE = (0, 0)
_RECEIVER = (1, 0)
_LAYOUT = "m2-development-recall-water-gully"
_SLOT_LAYOUT = "m2-development-recall-water-closed-slot"
_SUBJECT = "flooded-brazier"
_SLOT_COLUMNS = 9
_AREA = SURFACE_CELL_M**2
_ASSETS = Path(__file__).resolve().parents[2] / "assets"


def development_seed(index, *, closed_slot=False):
    return m2_grader.m2_seed_for("development", (6_300_000 if closed_slot else 6_200_000) + index)


def _audit(seeds, layout):
    m1 = (case for group in grader.load_manifest()["groups"] for case in group["cases"])
    m2 = (case for paper in m2_grader.load_manifest(draft=True)["papers"] for case in paper["cases"])
    frozen = [*m1, *m2]
    if set(seeds) & {case["seed"] for case in frozen} or any(case["layout_family"] == layout for case in frozen):
        raise ValueError("开发水路与考卷的种子或布局重叠")
    return {"split": "development", "layout_family": layout, "seeds": seeds, "exam_cases_checked": len(frozen)}


def _scene(seed, closed_slot):
    rng = np.random.default_rng(seed)
    row = int(rng.integers(7, 25))
    world = WorldState(WorldKey(seed), flat_ground=0.)
    world.tick = world.day_ticks // 4
    source = world.chunk(_SOURCE)
    receiver = world.chunk(_RECEIVER)
    # 高岸把地表水限制在一个有边界落差的水沟内，落差大于上游单次加水深度。
    source.height.fill(40.)
    source.height[row:row + 2] = np.linspace(rng.uniform(20., 27.), rng.uniform(3., 5.), SURFACE_CELLS + 1)
    receiver.height.fill(40.)
    receiver.height[row:row + 2] = np.interp(
        np.arange(SURFACE_CELLS + 1), (0, 8, 12, SURFACE_CELLS), (-.1, rng.uniform(-3., -2.), 12., 35.),
    )
    inlet_z = (row + .5) * SURFACE_CELL_M
    x = CHUNK_SIZE_M + .5 * SURFACE_CELL_M
    z = inlet_z + (16. if closed_slot else 0.)
    height, _ = receiver.ground(x, z)
    world.add(Entity(_SUBJECT, "dry_wood", (x, height + .075, z), half=(.2, .075, .2),
                     static=True, solid=False, temp=420., burning=True, fire_intensity=.75,
                     fuel=.025 if closed_slot else 1.))
    return world, row, inlet_z, float(rng.uniform(22., 29.))


class ClosedWaterSlot:
    """仅在固定空气的试验里复用同一套出水、渗漏和冻融计算。"""

    def __init__(self, chunk, ground, row, inlet_z):
        self.inlet_z = inlet_z
        self.ground = ground[row:row + 1, :_SLOT_COLUMNS]
        cells = (slice(row, row + 1), slice(_SLOT_COLUMNS))
        fields = ("water_depth", "base_water_depth", "water_flow", "soil_wetness", "ice", "water_temp")
        self.cells = SimpleNamespace(**{field: getattr(chunk, field)[cells] for field in fields})
        self.temperature = np.full_like(self.ground, chunk.temp[1, 0, 0])
        self.rain = np.zeros_like(self.ground)

    @staticmethod
    def inert_world(world):
        return set(world.chunks) == {_RECEIVER} and all(
            entity.static and not entity.solid and not entity.burning and entity.integrity <= 0.
            and not (entity.attached_to or entity.container_id or entity.support_parent)
            for entity in world.entities.values()
        )

    @classmethod
    def prepare(cls, world, row, inlet_z):
        chunk = world.chunks[_RECEIVER]
        ground = _heights(chunk)
        slot = ground[row, :_SLOT_COLUMNS]
        # 水不能流上高岸。左侧的离屏上游在影子里只能读取到生成器的平地。
        if (world.flat_ground is None or _SOURCE not in world.offscreen_coords
                or not (slot[0] + 1e-6 < world.flat_ground and slot[-1] + 1e-6 < ground[row, _SLOT_COLUMNS])
                or np.any(ground[row - 1, :_SLOT_COLUMNS] <= slot + 1e-6)
                or np.any(ground[row + 1, :_SLOT_COLUMNS] <= slot + 1e-6)):
            return None
        outside = np.ones_like(ground, dtype=bool)
        outside[row, :_SLOT_COLUMNS] = False
        if (chunk.base_water_depth.any() or chunk.rain.any() or np.any(chunk.temp[1] != chunk.temp[1, 0, 0])
                or any(getattr(chunk, field)[outside].any()
                       for field in ("water_depth", "water_flow", "soil_wetness", "ice"))):
            return None
        return cls(chunk, ground, row, inlet_z)

    def accepts(self, context):
        return all(x == CHUNK_SIZE_M + .5 * SURFACE_CELL_M and z == self.inlet_z
                   for (x, _, z), _ in context.incoming_water)

    def step(self, world, context):
        world.tick += 1
        cells = self.cells
        water = cells.water_depth
        if water.any():
            level = self.ground + water
            best_drop = np.zeros_like(water)
            direction = np.full(water.shape, -1, dtype=np.int8)
            for index, (source, target) in enumerate(((slice(1, None), slice(-1)), (slice(-1), slice(1, None)))):
                drop = level[:, source] - level[:, target]
                allowed = (drop > best_drop[:, source]) & (self.ground[:, target] <= self.ground[:, source] + 1e-6)
                np.copyto(best_drop[:, source], drop, where=allowed)
                np.copyto(direction[:, source], index, where=allowed)
            amount = _reference_outflow(cells, water, best_drop, direction)
            delta = -amount
            delta[:, :-1] += np.where(direction[:, 1:] == 0, amount[:, 1:], 0.)
            delta[:, 1:] += np.where(direction[:, :-1] == 1, amount[:, :-1], 0.)
            water += delta
            np.maximum(water, 0., out=water)
        for _, amount in context.incoming_water:
            water[0, 0] += amount
        context.incoming_water.clear()
        _reference_evolve(cells, self.temperature, self.rain)
        context.records.expire(world.tick)


class WaterReplayTrace(TimeSkipModel):
    def advance_gap(self, world, records, requested_end):
        enough_time = requested_end - world.tick >= 2
        advanced = super().advance_gap(world, records, requested_end)
        if not advanced and enough_time and any(
            (chunk.water_depth - chunk.base_water_depth > MIN_DEPTH).any() for chunk in world.chunks.values()
        ):
            self.rejected_gaps_with_mobile_water += 1
        return advanced

    def __call__(self, world, records, coord, run_tick):
        self.rejected_gaps_with_mobile_water = 0
        return super().__call__(world, records, coord, run_tick)


@dataclass
class Observation:
    summary: dict
    depths: np.ndarray
    flow: np.ndarray
    wetness: np.ndarray
    water_temp: np.ndarray
    ice: np.ndarray
    entities: tuple
    events: tuple
    crossings: tuple


@dataclass
class Route:
    final: Observation
    mid: Observation | None
    restores: list[dict]


def _observe(sim, added, first):
    world, records = sim.world, sim.records
    if set(world.chunks) != {_SOURCE, _RECEIVER} or records.offscreen:
        raise ValueError("水路应当只有上游与下游，观察时两区都必须在场")
    chunks = (world.chunks[_SOURCE], world.chunks[_RECEIVER])
    depths = np.stack([chunk.water_depth for chunk in chunks])
    volume = [float(depth.sum()) * _AREA for depth in depths]
    crossings = tuple(event for event in records.crossings if event.kind == "water")
    if any((event.from_region, event.to_region) != (_SOURCE, _RECEIVER) for event in crossings):
        raise ValueError("开发水路出现反向越界或流入第三个区块")
    event_keys = records.events.keys() | records.transients.keys()
    events = tuple(sorted((tick - first, kind, source, target) for tick, kind, source, target in event_keys))
    entities = tuple((key, replace(entity)) for key, entity in sorted(world.entities.items()))
    return Observation({
        "added_water_m3": added,
        "source_water_m3": volume[0],
        "receiver_water_m3": volume[1],
        "water_lost_from_cells_m3": added - sum(volume),
        "crossing_volume_m3": _AREA * sum(event.strength for event in crossings),
        "crossing_records": len(crossings),
        "crossing_ticks": len({event.tick for event in crossings}),
        "pending_water_crossings": sum(event.key in records.pending_arrivals for event in crossings),
        "receiver_wet_cells": int(np.count_nonzero(depths[1] > MIN_DEPTH)),
        "events": events,
    }, depths, np.stack([chunk.water_flow for chunk in chunks]),
        np.stack([chunk.soil_wetness for chunk in chunks]), np.stack([chunk.water_temp for chunk in chunks]),
        np.stack([chunk.ice for chunk in chunks]), entities, events, crossings)


def compare(reference, trial):
    return {
        "receiver_water_volume_error_m3": abs(trial.summary["receiver_water_m3"] - reference.summary["receiver_water_m3"]),
        "max_cell_water_depth_error_m": float(np.max(np.abs(reference.depths - trial.depths))),
        "max_cell_flow_error_m_per_s": float(np.max(np.abs(reference.flow - trial.flow))),
        "max_cell_soil_wetness_error": float(np.max(np.abs(reference.wetness - trial.wetness))),
        "max_cell_water_temp_error_c": float(np.max(np.abs(reference.water_temp - trial.water_temp))),
        "max_cell_ice_error_m": float(np.max(np.abs(reference.ice - trial.ice))),
        "entity_states_match": reference.entities == trial.entities,
        "event_identities_match": reference.events == trial.events,
        "crossing_identities_match": tuple(e.key for e in reference.crossings) == tuple(e.key for e in trial.crossings),
        "crossing_values_match": reference.crossings == trial.crossings,
    }


def _timed_stages(nanos, closed_slot):
    def timed(name, operator):
        def run(world, context):
            if not context.replaying:
                return operator(world, context)
            start = perf_counter_ns()
            operator(world, context)
            nanos[name] += perf_counter_ns() - start
        return run

    water = timed("water", move_water)

    def matter(world, context):
        matter_step(world, context, move=water)

    def fixed_air(world, context):
        pass

    stages = (fixed_air if closed_slot else DEFAULT_STAGES[0], DEFAULT_STAGES[1], matter, DEFAULT_STAGES[3])
    return tuple(timed(name, stage) for name, stage in zip(("A", "B", "C", "D"), stages, strict=True))


def run_route(seed, ticks, route, model=None, *, closed_slot=False, water_only=False):
    if ticks < 24 or route not in {"present", "away", "split"}:
        raise ValueError("开发路线至少需要 24 步，路线须为 present、away 或 split")
    if water_only and (not closed_slot or model is not None):
        raise ValueError("单槽结算只接收固定空气的逐步参考路线")
    world, row, z, amount = _scene(seed, closed_slot)
    stage_nanos = Counter()
    sim = Simulator(world, stages=_timed_stages(stage_nanos, closed_slot))
    first = world.tick
    counts = Counter()
    restores = []

    def recall(replay, records, coord, run_tick):
        slot = None
        fallback = False

        def counted_tick(shadow, context):
            nonlocal slot, fallback
            has_water = bool(context.incoming_water)
            start = perf_counter_ns() if has_water else 0
            if context.actions or context.heat or context.heat_sources:
                fallback = True
            inert = water_only and not fallback and ClosedWaterSlot.inert_world(shadow)
            if not inert:
                slot = None
            elif slot is None:
                slot = ClosedWaterSlot.prepare(shadow, row, z)
            if slot is not None and not slot.accepts(context):
                fallback = True
            if slot is not None and not fallback:
                water_start = perf_counter_ns()
                slot.step(shadow, context)
                stage_nanos["water_only"] += perf_counter_ns() - water_start
                counts["water_only_ticks"] += 1
                counts["water_only_incoming_ticks"] += int(has_water)
            else:
                run_tick(shadow, context)
                counts["full_pipeline_ticks"] += 1
            if has_water:
                counts["incoming_crossing_ticks"] += 1
                counts["incoming_crossing_nanos"] += perf_counter_ns() - start
        return (restore if model is None else model)(replay, records, coord, counted_tick)

    sim.time_skip = recall

    def leave():
        # 上游保持当步的实体与水量。下游离场时不带上游影子，来水由活动世界记账。
        sim.unload(_SOURCE)
        sim.unload(_RECEIVER)
        sim.restore(_SOURCE)
        if sim.records.offscreen[_RECEIVER].neighbors or set(world.chunks) != {_SOURCE}:
            raise ValueError("离屏期间上游应为唯一活动区")

    def revisit():
        elapsed = world.tick - sim.records.offscreen[_RECEIVER].tick
        stage_nanos.clear()
        counts.clear()
        previous = dict(model.statistics) if model is not None else {}
        start = perf_counter_ns()
        sim.restore(_RECEIVER)
        entry = {
            "elapsed_ticks": elapsed,
            "wall_seconds": (perf_counter_ns() - start) / 1e9,
            "exact_stage_seconds": {name: stage_nanos[name] / 1e9 for name in ("A", "B", "C", "D", "water")},
            "incoming_crossing_ticks": counts["incoming_crossing_ticks"],
            "incoming_crossing_ticks_wall_seconds": counts["incoming_crossing_nanos"] / 1e9,
            "full_pipeline_ticks": counts["full_pipeline_ticks"],
            "water_only_ticks": counts["water_only_ticks"],
            "water_only_incoming_ticks": counts["water_only_incoming_ticks"],
            "water_only_wall_seconds": stage_nanos["water_only"] / 1e9,
        }
        if model is not None:
            entry.update({key: value - previous[key] for key, value in model.statistics.items()})
            entry["rejected_gaps_with_mobile_water"] = model.rejected_gaps_with_mobile_water
        restores.append(entry)

    if route != "present":
        leave()
    added = 0.
    middle = None
    source_x = CHUNK_SIZE_M - .5 * SURFACE_CELL_M
    pulse_offsets = {*range(1, ticks, max(120, ticks // 10)), ticks // 2 + 1,
                     ticks - min(45, ticks // 20)}
    for offset in range(1, ticks + 1):
        actions = ()
        if offset in pulse_offsets:
            actions = (Action("water", position=(source_x, 0., z), amount=amount),)
            added += amount
        sim.step(actions)
        if offset == ticks // 2 and route != "away":
            if route == "split":
                revisit()
            middle = _observe(sim, added, first)
            if route == "split":
                leave()
    if route != "present":
        revisit()
    return Route(_observe(sim, added, first), middle, restores)


def _route_report(control, trial):
    report = {"final": trial.final.summary, "against_present": compare(control.final, trial.final),
              "restores": trial.restores}
    if trial.mid is not None:
        report.update(mid=trial.mid.summary, midpoint_against_present=compare(control.mid, trial.mid))
    return report


def evaluate(weights, ticks, count, *, exact_routes=False):
    seeds = [development_seed(index) for index in range(count)]
    audit = _audit(seeds, _LAYOUT)
    model = WaterReplayTrace.load(weights)
    results = []
    for seed in seeds:
        control = run_route(seed, ticks, "present")
        routes = {route: _route_report(control, run_route(seed, ticks, route, model)) for route in ("away", "split")}
        item = {"seed": seed, "present": control.final.summary, "present_mid": control.mid.summary, "time_skip": routes}
        if exact_routes:
            item["exact_replay"] = {route: _route_report(control, run_route(seed, ticks, route))
                                    for route in ("away", "split")}
        results.append(item)
    return {
        "mode": "development-water-bottleneck",
        "provenance": audit,
        "ticks": ticks,
        "seconds": ticks / TICK_RATE,
        "time_skip_weights_sha256": sha256(weights.read_bytes()).hexdigest(),
        "timing_scope": "当前 T 权重配参考实时阶段，包含回访、各阶段计时和来水计数的开销。water 计时已包含在 C 内。",
        "cases": results,
    }


def evaluate_closed_slot(ticks, count):
    seeds = [development_seed(index, closed_slot=True) for index in range(count)]
    audit = _audit(seeds, _SLOT_LAYOUT)
    results = []
    for seed in seeds:
        control = run_route(seed, ticks, "present", closed_slot=True)
        routes = {}
        for route in ("away", "split"):
            exact = run_route(seed, ticks, route, closed_slot=True)
            trial = run_route(seed, ticks, route, closed_slot=True, water_only=True)
            exact_wall = sum(item["wall_seconds"] for item in exact.restores)
            trial_wall = sum(item["wall_seconds"] for item in trial.restores)
            routes[route] = {
                "exact": _route_report(control, exact),
                "water_only": _route_report(control, trial),
                "against_exact_replay": compare(exact.final, trial.final),
                "recall_speed_ratio": exact_wall / trial_wall,
            }
        results.append({"seed": seed, "present": control.final.summary, "routes": routes})
    return {
        "mode": "development-closed-slot-water-only",
        "provenance": audit,
        "ticks": ticks,
        "seconds": ticks / TICK_RATE,
        "scope": "固定空气、无降雨、单槽单向来水。复用参考水流和冻融计算，逐步保留来水。"
                 "明火、可动实体及作用步骤交回完整流程；其余步骤只结算槽内水。",
        "cases": results,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path, nargs="?", help="当前 TimeSkip-T 权重")
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--cases", type=int, default=2)
    parser.add_argument("--exact-routes", action="store_true", help="额外跑一次、分次离开的逐步参考回访")
    parser.add_argument("--closed-slot", action="store_true", help="固定空气的单槽逐步参考和局部结算对照")
    parser.add_argument("--output", type=Path, help="保存开发报告到 assets/ 下的文件")
    args = parser.parse_args()
    if args.seconds < 1 or args.cases < 1:
        parser.error("时长和开发种子数都必须为正整数")
    if not args.closed_slot and args.weights is None:
        parser.error("瓶颈诊断需要提供 TimeSkip-T 权重")
    if args.closed_slot and (args.weights is not None or args.exact_routes):
        parser.error("单槽试验自带逐步参考对照，无需指定权重或其他回放选项")
    if args.output:
        args.output = args.output.resolve()
        if (not args.output.is_relative_to(_ASSETS) or args.output == _ASSETS
                or (args.weights is not None and args.output == args.weights.resolve())):
            parser.error("报告须位于 assets/ 下且不能覆盖权重")
    ticks = args.seconds * TICK_RATE
    if args.closed_slot:
        result = evaluate_closed_slot(ticks, args.cases)
    else:
        result = evaluate(args.weights, ticks, args.cases, exact_routes=args.exact_routes)
    report = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")


if __name__ == "__main__":
    main()
