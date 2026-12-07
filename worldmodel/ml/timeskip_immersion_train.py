"""用逐步浸水轨迹训练离屏物件的温度、含水和表面冰。"""

import argparse
import json
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from safetensors.numpy import load_file, save_file

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.model_timeskip_t import FORMAT, TimeInput, TimeSkipModel, entity_conditions, entity_state
from worldmodel.ml.model_timeskip_t_train import Predictor
from worldmodel.ml.wet_offline_head import ImmersedContact, features, immersion_delta
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import TICK_RATE
from worldmodel.schema.world_state import Ambient, Entity
from worldmodel.sim.stage_c_matter import Contact, _apply_water


def _progress(fraction, mode):
    if mode == 1:
        return fraction**2
    if mode == 2:
        return fraction**.65
    if mode == 3:
        return fraction**2 * (3. - 2. * fraction)
    return fraction


def _trajectory(seed, index):
    rng = np.random.default_rng(seed)
    name = tuple(MATERIALS)[index % len(MATERIALS)]
    material = MATERIALS[name]
    wind, light, humidity = (float(rng.uniform(*bounds)) for bounds in ((.2, 18.), (.05, .85), (.2, .95)))
    immersion = float(rng.uniform(.02, 1.))
    air_start = float(rng.uniform(-14., 34.))
    water_change = float(rng.uniform(.2, 20.)) * (1. if index // len(MATERIALS) % 2 else -1.)
    air_change = float(rng.uniform(.1, 9.)) * np.sign(water_change)
    water_start = air_start + float(rng.uniform(-10., 14.))
    air_mode, water_mode = (int(rng.integers(0, 4)) for _ in range(2))
    duration = int(rng.integers(900, 2881))
    ice = .03 * float(rng.random()) if index % 3 == 0 else 0.
    entity = Entity("immersed", name, (0., .5, 0.), static=True, temp=float(rng.uniform(-25., 90.)),
                    wetness=float(rng.uniform(0., 1.)), surface_ice=ice)
    initial = entity_state(entity)
    first_air = Ambient(wind=(wind, 0., 0.), light=light, humidity=humidity, temp=air_start)
    contact = Contact(first_air, material, 0., immersion, 0., water_start)
    checkpoints = sorted({max(2, round(duration * ratio)) for ratio in (.004, .02, .08, .21, .48, .72, 1.)})
    wanted = iter(checkpoints)
    finish = next(wanted)
    for tick in range(1, duration + 1):
        fraction = tick / duration
        air = air_start + _progress(fraction, air_mode) * air_change
        water = water_start + _progress(fraction, water_mode) * water_change
        contact.air = Ambient(wind=(wind, 0., 0.), light=light, humidity=humidity, temp=air)
        contact.water_temp = water
        _apply_water(entity, contact)
        if tick == finish:
            condition = entity_conditions(first_air, 0., immersion, water_start, material, air - air_start)
            yield initial, condition, tick, water, (entity.temp, entity.wetness, entity.surface_ice)
            finish = next(wanted, None)


def datasets(training_count, development_count):
    subsets, provenance = [], []
    for pool, split, count in ((SeedPool.TRAINING, "training", training_count),
                               (SeedPool.DEVELOPMENT, "development", development_count)):
        rows = []
        for index in range(count):
            seed = seed_for(pool, 4_385_000 + index)
            rows.extend(_trajectory(seed, index))
            provenance.append({"seed": seed, "split": split,
                               "layout_family": f"timeskip-water-contact-{split}-{index % 4}"})
        state, condition, ticks, water, target = (np.asarray(x, dtype=np.float32) for x in zip(*rows, strict=True))
        subsets.append((TimeInput(state, condition, ticks), water, target))
    return *subsets, audit_against_frozen(provenance)


def fit(training, development, epochs, width, seed):
    mean, scale = fit_normalizer(features(*training[:2]))
    net = Predictor(len(mean), ImmersedContact.outputs, width)
    optimizer = optim.Adam(.001)
    random = np.random.default_rng(seed)

    def loss(data, state, condition, water, target):
        change = immersion_delta(state, condition, water, net(data), mx, training=True)
        temp = state[:, 0] + change[:, 0]
        wetness = mx.clip(state[:, 1] + change[:, 1], 0., 1.)
        ice = mx.clip(state[:, 5] + change[:, 2], 0., .03)
        errors = mx.stack(((temp - target[:, 0]) / 1.3, (wetness - target[:, 1]) / .04,
                           (ice - target[:, 2]) / .006), axis=1)
        return mx.mean(mx.log1p(errors.square()))

    def arrays(raw, water, target):
        data = (features(raw, water) - mean) / scale
        return tuple(mx.array(value) for value in (data, raw.state, raw.condition, water, target))

    update = nn.value_and_grad(net, loss)
    train, dev = arrays(*training), arrays(*development)
    best, weights = float("inf"), {}
    trace = []
    count = len(training[0].state)
    for epoch in range(1, epochs + 1):
        for indices in np.array_split(random.permutation(count), max(1, count // 256)):
            rows = mx.array(indices)
            _, gradients = update(*(values[rows] for values in train))
            optimizer.update(net, gradients)
            mx.eval(net.parameters(), optimizer.state)
        score = float(loss(*dev).item())
        trace.append(score)
        if score < best:
            best = score
            weights = {f"wet.{index}.{part}": np.asarray(getattr(layer, part), dtype=np.float16)
                       for index, layer in enumerate((net.first, net.second, net.third))
                       for part in ("weight", "bias")}
        if epoch == 1 or epoch % 25 == 0 or epoch == epochs:
            print(json.dumps({"epoch": epoch, "development_loss": score}), flush=True)
    return weights | {"wet.mean": mean, "wet.scale": scale}, trace


def evaluate(previous, candidate, development):
    raw, water, target = development
    slots = (0, 1, 5)
    modes = {
        "old": previous._predict_entity(raw)[:, slots],
        "learned": candidate._predict_entity(raw, water)[:, slots],
        "zero": raw.state[:, slots],
    }

    def errors(mask):
        return {mode: np.abs(values[mask] - target[mask]).mean(axis=0).tolist() for mode, values in modes.items()}

    subsets = {"all": raw.ticks > 0., "cooling": water < raw.condition[:, 6], "warming": water > raw.condition[:, 6],
               "over_30s": raw.ticks > 30 * TICK_RATE}
    return {name: {"samples": int(mask.sum()), **errors(mask)} for name, mask in subsets.items()}


def main():
    parser = argparse.ArgumentParser(description="学习池水温度变化对离屏物件的影响")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--training-count", type=int, default=2304)
    parser.add_argument("--development-count", type=int, default=432)
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--width", type=int, default=64)
    parser.add_argument("--seed", type=int, default=93)
    args = parser.parse_args()
    if min(args.training_count, args.development_count) < 2 * len(MATERIALS) or not 8 <= args.width <= 128 or (
        args.epochs < 1
    ):
        parser.error("每个数据集至少需要两轮材质，网络宽度须在 8 至 128 之间，且至少训练一轮")
    previous = TimeSkipModel.load(args.source)
    if previous.immersion is not None:
        parser.error("请提供未包含浸水学习头的 TimeSkip-T 权重")
    if args.output.exists():
        raise FileExistsError(args.output)
    training, development, audit = datasets(args.training_count, args.development_count)
    print(json.dumps({"audit": audit}), flush=True)
    with mx.stream(mx.cpu):
        mx.random.seed(args.seed)
        weights, trace = fit(training, development, args.epochs, args.width, args.seed)
    args.output.mkdir(parents=True)
    checkpoint = args.output / "time-skip.safetensors"
    save_file(load_file(args.source) | weights, checkpoint, metadata={"format": FORMAT})
    result = {"audit": audit, "development_loss": trace, "fields": ["temp_c", "wetness", "surface_ice_m"],
              "metrics": evaluate(previous, TimeSkipModel.load(checkpoint), development)}
    (args.output / "wet-development.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["metrics"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
