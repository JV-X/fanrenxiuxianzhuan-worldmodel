"""从隔离的逐步燃烧轨迹训练离屏燃尽和燃烧过程。"""

import argparse
import json
from pathlib import Path

import numpy as np
from safetensors import safe_open
from safetensors.numpy import load_file, save_file

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.model_timeskip_t import TimeInput, TimeSkipModel, entity_conditions, entity_state
from worldmodel.ml.timeskip_burn import MATERIALS_TRAINED, SteadyBurn, clock_basis, features, trajectory_basis
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import TICK_RATE
from worldmodel.schema.world_state import Ambient, Entity
from worldmodel.sim.stage_c_matter import Contact, _apply_water, _burn


def trace(seed, index):
    random = np.random.default_rng(seed)
    kind = MATERIALS_TRAINED[index % len(MATERIALS_TRAINED)]
    material = MATERIALS[kind]
    air = Ambient(wind=(float(random.uniform(0., 15.)), 0., 0.), humidity=float(random.uniform(.15, .9)),
                  light=float(random.uniform(.05, .95)), temp=float(random.uniform(-12., 40.)))
    wetness = float(random.uniform(0., .08)) if index % 4 == 0 else 0.
    flame = Entity("subject", kind, (0., .5, 0.), static=True, temp=float(material.ignition + random.uniform(30., 395.)),
                   wetness=wetness, fire_intensity=1. if index % 4 == 1 else float(random.uniform(.3, 1.)),
                   burning=True, fuel=float(random.uniform(.005, .56)))
    flame.char_level = 1. - flame.fuel
    state = np.asarray([entity_state(flame)])
    condition = np.asarray([entity_conditions(air, 0., 0., air.temp, material)])
    observation = features(state, condition)[0]
    contact = Contact(air, material, 0., 0., 0., air.temp)
    anchors = []
    horizon = 120 * TICK_RATE
    checkpoints = set(range(1, 31, 3)) | {37, 44, 54, 68, 90, 125, 170, 220, 290, 380, 500, 640, 810, 990, 1200}
    for tick in range(1, horizon + 1):
        _apply_water(flame, contact)
        if _burn(flame, contact):
            return observation, state[0, 4], tick, TimeInput(state, condition, np.array([horizon])), anchors
        if tick in checkpoints:
            anchors.append((tick, flame.temp, flame.fire_intensity, flame.fuel, flame.char_level, flame.integrity))
    return observation, state[0, 4], None, TimeInput(state, condition, np.array([horizon])), anchors


def datasets(train_count, dev_count):
    groups, provenance = [], []
    for pool, split, count in ((SeedPool.TRAINING, "training", train_count),
                               (SeedPool.DEVELOPMENT, "development", dev_count)):
        rows = []
        for index in range(count):
            seed = seed_for(pool, 4_427_000 + index)
            rows.append(trace(seed, index))
            provenance.append({"seed": seed, "split": split,
                               "layout_family": f"timeskip-burn-clock-{split}-{index % 3}"})
        groups.append(rows)
    return *groups, audit_against_frozen(provenance)


def fit_arrays(rows):
    trajectory_inputs, targets = [], []
    for observation, fuel, _duration, _raw, anchors in rows:
        for tick, *response in anchors:
            trajectory_inputs.append((observation, fuel, tick))
            targets.append(response)
    observations, fuel, ticks = zip(*trajectory_inputs, strict=True)
    trajectory = trajectory_basis(np.stack(observations), np.asarray(fuel), np.asarray(ticks))
    return trajectory, np.asarray(targets)


def fit(rows):
    burned = [item for item in rows if item[2] is not None]
    obs, fuel, expected, *_ = zip(*burned, strict=True)
    basis = clock_basis(np.stack(obs), np.asarray(fuel))
    clock = np.linalg.lstsq(basis, expected, rcond=1e-5)[0]
    trajectory, targets = fit_arrays(rows)
    coefficients = np.linalg.lstsq(trajectory, targets, rcond=1e-4)[0]
    return SteadyBurn(clock.astype(np.float32), coefficients.astype(np.float32))


def evaluate(previous, candidate, rows):
    test = [item for item in rows if item[2] is not None]
    obs, fuel, tick, raw, _ = zip(*test, strict=True)
    expected = np.asarray(tick)
    after = np.rint(candidate.remaining_ticks(np.stack(obs), np.asarray(fuel)))
    old = []
    for start in raw:
        result = previous._predict_entity(start)
        if result[0, 4] > 0.:
            old.append(start.ticks[0])
        else:
            old.append(previous._transition_ticks(start, result).get(0, (start.ticks[0], 0.))[0])
    basis, target = fit_arrays(rows)
    error = abs(after - expected)
    return {
        "samples": len(rows), "burns_out": len(test), "expected_without_burnout": len(rows) - len(test),
        "existing_mean_tick_error": float(np.mean(abs(np.asarray(old) - expected))),
        "learned_mean_tick_error": float(np.mean(error)), "learned_p99_tick_error": float(np.quantile(error, .99)),
        "same_tick": int(np.count_nonzero(error == 0.)),
        "trajectory_mae": np.abs(basis @ candidate.trajectory - target).mean(axis=0).tolist(),
    }


def main():
    parser = argparse.ArgumentParser(description="学习干燥火源的离屏燃烧进度")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--training-count", type=int, default=1200)
    parser.add_argument("--development-count", type=int, default=300)
    args = parser.parse_args()
    if min(args.training_count, args.development_count) < 12:
        parser.error("训练及开发应分别包含至少十二例")
    previous = TimeSkipModel.load(args.source)
    if previous.burn is not None or args.output.exists():
        parser.error("请提供未补训燃尽时钟的权重和空白输出目录")
    with safe_open(str(args.source), framework="numpy") as source:
        metadata = source.metadata()
    training, development, audit = datasets(args.training_count, args.development_count)
    model = fit(training)
    args.output.mkdir(parents=True)
    checkpoint = args.output / "time-skip.safetensors"
    save_file(load_file(args.source) | {"burn.clock": model.clock, "burn.trajectory": model.trajectory},
              checkpoint, metadata=metadata)
    result = {"audit": audit, "new_parameters": model.parameters, **evaluate(previous, model, development)}
    (args.output / "burn-development.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
