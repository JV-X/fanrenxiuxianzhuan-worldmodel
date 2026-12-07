"""在未用于拟合的开发世界回放水路与冻融。"""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from time import perf_counter_ns

import numpy as np

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.ml.surface_matter import SurfaceMatterModel
from worldmodel.ml.surface_matter_data import _sources
from worldmodel.schema.ledger import WorldRecords
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.world_state import WorldKey, WorldState
from worldmodel.sim.stage_c_water import _surface_rain, initialize_streamed_soil_wetness, move_water


def _world(seed, offset, scene):
    world = WorldState(WorldKey(seed), flat_ground=0.)
    a, b = world.chunk((-7, 2)), world.chunk((-6, 2))
    rng = np.random.default_rng(seed)
    row = 6 + offset % 15
    if scene == "ravine":
        a.height.fill(17.)
        b.height.fill(17.)
        a.height[row:row + 2, 23:] = np.linspace(13., 3., 10)
        b.height[row:row + 2, :9] = np.linspace(2.9, 0., 9)
        a.water_depth[row, 26:32] = rng.uniform(.15, .5, 6)
        a.temp[1].fill(15. + rng.uniform(0., 10.))
        b.temp[1].fill(15.)
    elif scene == "snow":
        a.water_depth[row - 2:row + 3, 10:15] = rng.uniform(.3, 1.)
        a.base_water_depth[:] = a.water_depth
        a.temp[1].fill(-rng.uniform(5., 15.))
        a.water_flow[row, 12] = (rng.uniform(1., 4.), 0.)
    else:
        a.rain[1].fill(rng.uniform(.15, .8))
        a.roof[1, 2:5, 4:7] = 1.
        a.temp[1].fill(rng.uniform(10., 31.))
    return world, row


def _travel(world, row, scene, model, timings):
    records = WorldRecords()
    a, b = world.chunks[(-7, 2)], world.chunks[(-6, 2)]
    snapshots = []
    for tick in range(1, 193):
        world.tick = tick
        if scene == "snow" and tick == 97:
            a.temp[1].fill(12.)
        if scene == "rain" and tick == 97:
            a.rain[1].fill(0.)
        start = perf_counter_ns()
        model(world, StepContext(records=records))
        timings.append(perf_counter_ns() - start)
        if tick in (48, 96, 144, 192):
            snapshots.append({
                "water": float(sum(chunk.water_depth.sum() for chunk in world.chunks.values())),
                "crossed": float(sum(event.strength for event in records.crossings if event.kind == "water")),
                "runoff_cell": float(b.water_depth[row, 5]),
                "calm_ice": float(a.ice[row, 11]), "fast_ice": float(a.ice[row, 12]),
                "soil": float(a.soil_wetness[12, 12]),
            })
    return snapshots


def evaluate(path):
    development = [
        {"seed": seed_for(SeedPool.DEVELOPMENT, 1_400_000 + index), "split": "development",
         "layout_family": f"surface-replay-{index % 3}"}
        for index in range(12)
    ]
    audit = audit_against_frozen((*_sources("training", SeedPool.TRAINING), *development))
    learned = SurfaceMatterModel.load(path)
    operators = {"reference": move_water, "candidate": learned.move_water, "zero": SurfaceMatterModel.zero().move_water}
    timings = defaultdict(list)
    cases = defaultdict(list)
    for index, row in enumerate(development):
        scene = ("ravine", "snow", "rain")[index % 3]
        result = {}
        for name, operator in operators.items():
            world, cell = _world(row["seed"], index, scene)
            result[name] = _travel(world, cell, scene, operator, timings[name])
        cases[scene].append(result)

    metrics = {}
    for scene, items in cases.items():
        dimensions = {"ravine": ("water", "crossed", "runoff_cell"),
                      "snow": ("calm_ice", "fast_ice"), "rain": ("soil",)}[scene]
        metrics[scene] = {
            "worlds": len(items),
            "model_mae": {
                name: float(np.mean([abs(actual[name] - expected[name]) for item in items
                                     for actual, expected in zip(item["candidate"], item["reference"], strict=True)]))
                for name in dimensions
            },
            "zero_mae": {
                name: float(np.mean([abs(actual[name] - expected[name]) for item in items
                                     for actual, expected in zip(item["zero"], item["reference"], strict=True)]))
                for name in dimensions
            },
            "example": items[0],
        }
    return {"provenance": audit, "surface_step_latency": {key: latency_ms(values) for key, values in timings.items()},
            "worlds": metrics, "samples_per_world": 4, "steps_per_world": 192}


def evaluate_streamed(path):
    development = [
        {"seed": seed_for(SeedPool.DEVELOPMENT, 1_410_000 + index), "split": "development",
         "layout_family": "surface-streamed-rain-courtyard" if index % 2 else "surface-streamed-rain-hamlet"}
        for index in range(32)
    ]
    audit = audit_against_frozen((*_sources("training", SeedPool.TRAINING), *development))
    learned = SurfaceMatterModel.load(path)
    candidate_errors, zero_errors, times = [], [], []
    dry_under_cover = preserved = 0
    for index, source in enumerate(development):
        rng = np.random.default_rng(source["seed"])
        world = WorldState(WorldKey(source["seed"]), flat_ground=0.)
        chunk = world.chunk((index - 16, 14))
        chunk.rain[1] = rng.uniform(.12, .82, chunk.rain[1].shape)
        chunk.rain[1, 0, :4] = 0.
        chunk.roof[1, 2:5, 3:9] = 1.
        chunk.soil_wetness[-3:, -4:] = .9
        start = chunk.soil_wetness.copy()
        initialize_streamed_soil_wetness(chunk)
        expected = chunk.soil_wetness.copy()
        chunk.soil_wetness[:] = start
        before = perf_counter_ns()
        learned.initialize_streamed(chunk)
        times.append(perf_counter_ns() - before)
        actual = chunk.soil_wetness
        exposed = _surface_rain(chunk) > 0.
        candidate_errors.extend(np.abs(expected[exposed] - actual[exposed]))
        zero_errors.extend(np.abs(expected[exposed] - start[exposed]))
        dry_under_cover += int(np.array_equal(actual[~exposed], start[~exposed]))
        existing = start > .8
        preserved += int(np.array_equal(actual[existing], start[existing]))
    return {
        "provenance": audit,
        "worlds": len(development),
        "exposed_cells": len(candidate_errors),
        "candidate_wetness_mae": float(np.mean(candidate_errors)),
        "zero_wetness_mae": float(np.mean(zero_errors)),
        "candidate_wetness_max_error": float(np.max(candidate_errors)),
        "protected_cells_preserved_worlds": dry_under_cover,
        "existing_wetness_preserved_worlds": preserved,
        "initialization_latency": latency_ms(times),
    }


def main():
    parser = argparse.ArgumentParser(description="复核地表候选在连跑世界中的行为")
    parser.add_argument("weights", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--streamed-only", action="store_true", help="复核探索时新区域的雨水初始湿度")
    args = parser.parse_args()
    validation = evaluate_streamed if args.streamed_only else evaluate
    report = json.dumps(validation(args.weights), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")


if __name__ == "__main__":
    main()
