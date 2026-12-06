"""生成隔离的火线和导热训练台，用参考模拟器取得监督标签。"""

import argparse
import json
from collections import defaultdict
from dataclasses import dataclass
from functools import partial
from math import cos, pi, sin
from pathlib import Path
from shutil import copyfile
from time import perf_counter_ns

import numpy as np

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.heat_transfer import (
    CONDUCT_INPUTS, EXPERTS, FIRE_SEARCH_M, MODEL_FORMAT, WIDTH,
    _load_network, conduct_features, fire_features,
)
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.stage_c_matter import _conduct_heat, _radiant_heat


@dataclass(frozen=True)
class Bench:
    features: np.ndarray
    targets: np.ndarray
    conditions: tuple[str, ...]


def _fire_row(seed, rng, index, development, *, spatial_fire=False):
    world = WorldState(WorldKey(seed), flat_ground=0.)
    chunk = world.chunk((0, 0))
    condition = ("dry", "rain", "patchy_rain", "ditch", "saturated_soil", "long_path")[index % 6]
    heading = rng.uniform(.2, 2 * pi - .2) if development else int(rng.integers(4)) * pi / 2
    distance = rng.uniform(11., FIRE_SEARCH_M - 2.) if condition == "long_path" else rng.uniform(.5, 13.)
    if not development and condition in ("ditch", "saturated_soil") and rng.random() < .35:
        distance = rng.uniform(.5, 5.)
    spatial_training = spatial_fire and not development
    if spatial_training and condition != "long_path" and rng.random() < .25:
        distance = rng.uniform(.55, 3.25)
    lateral = rng.uniform(-9., 9.)
    along = rng.uniform(-22., 40.)
    unit = cos(heading), sin(heading)
    elevation = float(rng.uniform(.4, 4.)) if development else float(rng.uniform(.8, 3.))
    if not development and condition in ("ditch", "saturated_soil") and rng.random() < .55:
        elevation = float(rng.uniform(1.55, 2.95))
    origin = (float(rng.uniform(52., 72.)), elevation, float(rng.uniform(52., 72.)))
    height_change = float(rng.uniform(-.3, .5))
    if spatial_training and condition in ("ditch", "saturated_soil") and rng.random() < .45:
        height_change = float(rng.uniform(-1.4, 1.4))
    target_height = origin[1] + height_change
    if spatial_training:
        target_height = max(.3, target_height)
    position = (origin[0] + distance * unit[0], target_height, origin[2] + distance * unit[1])
    chunk.wind[:] = along * unit[0] - lateral * unit[1], 0., along * unit[1] + lateral * unit[0]
    if condition == "rain":
        chunk.rain[:] = rng.uniform(.08, .98)
    elif condition == "patchy_rain":
        rows, cols = np.indices(chunk.rain.shape[1:])
        weight = np.clip((rows + cols) / (2 * len(rows)) if development else cols / len(cols), 0., 1.)
        chunk.rain[:] = rng.uniform(0., .1) + weight * rng.uniform(.35, .9)
    if condition in ("ditch", "saturated_soil"):
        x = int((origin[0] + position[0]) / 8.)
        z = int((origin[2] + position[2]) / 8.)
        if spatial_training and rng.random() < .45:
            x += int(rng.integers(-1, 2))
            z += int(rng.integers(-1, 2))
        if condition == "ditch":
            upper = .6 if spatial_training and rng.random() < .65 else 1.1
            chunk.water_depth[z - 1:z + 2, x - 1:x + 2] = rng.uniform(.02, upper)
        else:
            lower = .88 if spatial_training and rng.random() < .7 else .8
            chunk.soil_wetness[z - 1:z + 2, x - 1:x + 2] = rng.uniform(lower, 1.)
    source = Entity("source", "dry_wood", origin, burning=True, fire_intensity=float(rng.uniform(.03, 1.)))
    target = Entity("target", "live_wood", position)
    world.add(source)
    world.add(target)
    air = world.ambient(origin)
    feature = fire_features(world, source, target, air, air.rain, spatial=spatial_fire)
    label = _radiant_heat(world, source, target, air, air.rain, ())
    return feature, (label,), condition


def _conduct_row(seed, rng, index, development, *, hot_contact=False):
    world = WorldState(WorldKey(seed), flat_ground=0.)
    target_material = ("dry_wood", "live_wood", "cloth", "flesh", "rock", "metal")[index % 6]
    source_temperature = float(rng.uniform(-20., 620.))
    target_temperature = float(rng.uniform(-20., 580.) if rng.random() < .55 else rng.uniform(0., 55.))
    if not development:
        sample = rng.random()
        if hot_contact and sample < .28:
            # 补充相互加热后两者都很热、温差可大可小的场景。
            source_temperature = float(rng.uniform(590., 1200.))
            target_temperature = float(np.clip(source_temperature + rng.uniform(-170., 105.), -20., 1200.))
        elif sample < (.60 if hot_contact else .48):
            # 补充金属热源中间温区以及温差接近零的样本。仅由教师输出给出答案。
            source_temperature = float(rng.uniform(280., 323.))
            if rng.random() < .35:
                target_temperature = source_temperature + float(rng.uniform(-12., 12.))
    health = float(rng.uniform(.01, 100.)) if target_material == "flesh" else 100.
    origin = (60., 4., 56.) if development else (57., 1., 53.)
    # 开发布局把物体叠放，训练布局使用水平接触。
    reaching = (origin[0], origin[1] + .98, origin[2]) if development else (origin[0] + 1., origin[1], origin[2])
    source = Entity("source", "metal", origin, temp=source_temperature)
    target = Entity("target", target_material, reaching, temp=target_temperature, health=health)
    world.add(source)
    world.add(target)
    feature = conduct_features(source, target)
    doses = defaultdict(list)
    _conduct_heat(world, (source, target), doses, StepContext())
    return feature, (sum(doses[target.id]), source_temperature - source.temp, health - target.health), target_material


def make_dataset(training, development, *, hot_contact=False, spatial_fire=False, include_conduct=True):
    if min(training, development) < 32:
        raise ValueError("每个用途至少需要 32 个火线与导热样本")
    dataset = {}
    provenance = []
    builders = [("fire", partial(_fire_row, spatial_fire=spatial_fire))]
    if include_conduct:
        builders.append(("conduct", partial(_conduct_row, hot_contact=hot_contact)))
    for mode_index, (mode, builder) in enumerate(builders):
        dataset[mode] = {}
        for split, pool, count in (
            ("training", SeedPool.TRAINING, training),
            ("development", SeedPool.DEVELOPMENT, development),
        ):
            features, targets, conditions = [], [], []
            for shard in range(8):
                seed = seed_for(pool, 2_000_000 + 16 * mode_index + shard)
                rng = np.random.default_rng(seed)
                layout = f"heat-{mode}-{'stacked-diagonal' if split == 'development' else 'horizontal-cardinal'}"
                if spatial_fire and mode == "fire" and split == "training":
                    layout += "-variable-height"
                for index in range(shard, count, 8):
                    feature, label, condition = builder(seed, rng, index, split == "development")
                    features.append(feature)
                    targets.append(label)
                    conditions.append(condition)
                    provenance.append({"split": split, "seed": seed, "layout_family": layout})
            dataset[mode][split] = Bench(
                np.asarray(features, dtype=np.float32), np.asarray(targets, dtype=np.float32), tuple(conditions),
            )
    return dataset, audit_against_frozen(provenance)


def _score(prediction, bench):
    actual = bench.targets
    errors = np.abs(prediction - actual)
    positive = actual > 0.
    predicted = prediction > 0.
    return {
        "mae": errors.mean(axis=0).tolist(),
        "zero_output_mae": actual.mean(axis=0).tolist(),
        "positive_mae": [float(errors[positive[:, i], i].mean()) for i in range(actual.shape[1])],
        "positive_samples": positive.sum(axis=0).tolist(),
        "false_positive": ((~positive) & predicted).sum(axis=0).tolist(),
        "false_negative": (positive & (~predicted)).sum(axis=0).tolist(),
        "maximum_false_positive": np.max(np.where(positive, 0., prediction), axis=0).tolist(),
        "by_condition_mae": {
            condition: errors[np.asarray(bench.conditions) == condition].mean(axis=0).tolist()
            for condition in sorted(set(bench.conditions))
        },
    }


def _fit(mode, dataset, output, epochs, rng):
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten
    from safetensors.numpy import save_file

    from worldmodel.ml.heat_transfer import _decode
    from worldmodel.ml.moe_layers import SparseMoE

    train, development = dataset["training"], dataset["development"]
    mean, scale = fit_normalizer(train.features)
    outputs = train.targets.shape[1]
    inputs = train.features.shape[1]
    active_channels = [values[values > 0.] for values in train.targets.T]
    if any(not len(values) for values in active_channels):
        raise ValueError(f"{mode} 的训练数据缺少发生变化的样本")
    target_scale = np.asarray([np.median(values) for values in active_channels], dtype=np.float32)
    features = mx.array((train.features - mean) / scale)
    targets = mx.array(np.log1p(train.targets / target_scale))
    dev_inputs = mx.array((development.features - mean) / scale)
    network = SparseMoE(inputs, outputs * 2, width=WIDTH, experts=EXPERTS)
    optimizer = optim.AdamW(learning_rate=.002)

    def loss(values, expected):
        raw, _, balance = network(values)
        magnitude, logits = raw[:, :outputs], raw[:, outputs:]
        part = expected > 0.
        classifier = nn.losses.binary_cross_entropy(logits, part, with_logits=True, reduction="none")
        strength = mx.square(magnitude - expected)
        error_cost = 1. + mx.stop_gradient(mx.maximum(expected, mx.maximum(magnitude, 0.)))
        return mx.mean(.6 * classifier * error_cost + mx.where(part, strength, .2 * strength)) + .012 * balance

    grad = nn.value_and_grad(network, loss)
    best = float("inf")
    filename = output / f"{mode}.safetensors"
    for epoch in range(epochs):
        for indices in np.array_split(rng.permutation(len(features)), max(1, len(features) // 256)):
            ix = mx.array(indices)
            value, gradients = grad(features[ix], targets[ix])
            optimizer.update(network, gradients)
            mx.eval(value, network.parameters(), optimizer.state)
        raw, _, _ = network.route(dev_inputs)
        prediction = _decode(np.array(raw), target_scale, using=np)
        error = float(np.mean(np.abs(prediction - development.targets) / target_scale))
        if error < best:
            best = error
            tensors = {key: np.array(value, dtype=np.float16) for key, value in tree_flatten(network.parameters())}
            tensors.update(mean=mean, scale=scale, target_scale=target_scale)
            temporary = filename.with_suffix(".pending.safetensors")
            try:
                save_file(tensors, temporary, metadata={
                    "format": MODEL_FORMAT, "width": str(WIDTH), "inputs": str(inputs), "outputs": str(outputs),
                })
                temporary.replace(filename)
            finally:
                temporary.unlink(missing_ok=True)
        if epoch == 0 or (epoch + 1) % 5 == 0 or epoch + 1 == epochs:
            print(json.dumps({"mode": mode, "epoch": epoch + 1, "development_error": error}, ensure_ascii=False), flush=True)

    predict, _ = _load_network(filename, (inputs,), outputs)
    result = _score(predict(development.features), development)
    count, timings = 300, []
    for index in range(count):
        start = perf_counter_ns()
        sample = index % len(development.features)
        predict(development.features[sample:sample + 1])
        timings.append((perf_counter_ns() - start) / 1e6)
    result["forecast_p99_ms"] = float(np.quantile(timings, .99))
    result["parameter_count"] = sum(value.size for _, value in tree_flatten(network.parameters()))
    return result


def main():
    parser = argparse.ArgumentParser(description="训练阶段 C 火焰传播与物体导热候选")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--train-count", type=int, default=12_000)
    parser.add_argument("--dev-count", type=int, default=2_000)
    parser.add_argument("--epochs", type=int, default=30)
    conduct_options = parser.add_mutually_exclusive_group()
    conduct_options.add_argument("--include-hot-contact", action="store_true",
                                 help="补充高温金属和高温目标同时接触的训练样本")
    conduct_options.add_argument("--reuse-conduct", type=Path, help="复用已有物体导热权重文件，只重新训练火线")
    parser.add_argument("--spatial-fire", action="store_true", help="使用成对的火线路径空间观测")
    args = parser.parse_args()
    if args.epochs < 1:
        parser.error("训练轮次须大于零")
    args.output.mkdir(parents=True, exist_ok=False)
    if args.reuse_conduct:
        _load_network(args.reuse_conduct, (CONDUCT_INPUTS,), 3)
        copyfile(args.reuse_conduct, args.output / "conduct.safetensors")
    dataset, audit = make_dataset(
        args.train_count, args.dev_count, hot_contact=args.include_hot_contact, spatial_fire=args.spatial_fire,
        include_conduct=args.reuse_conduct is None,
    )
    print(json.dumps({"audit": audit}, ensure_ascii=False), flush=True)

    import mlx.core as mx

    result = {
        "audit": audit, "training_per_task": args.train_count, "development_per_task": args.dev_count,
        "include_hot_contact": args.include_hot_contact, "spatial_fire": args.spatial_fire,
    }
    with mx.stream(mx.cpu):
        mx.random.seed(2401)
        rng = np.random.default_rng(2401)
        for mode in dataset:
            result[mode] = _fit(mode, dataset[mode], args.output, args.epochs, rng)
    (args.output / "evaluation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
