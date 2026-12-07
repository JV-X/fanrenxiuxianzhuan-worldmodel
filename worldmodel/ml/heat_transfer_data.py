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
    CONDUCT_INPUTS, EXPERTS, FIRE_PATH_CONTEXT, FIRE_SEARCH_M, MODEL_FORMAT, WIDTH,
    HeatTransfer, _conduct_context, _decode_conduct, _load_network, _obstruction_basis, conduct_features, fire_features,
    pointwise_fire_features,
)
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.world_state import Ambient, Entity, Surface, WorldKey, WorldState
from worldmodel.sim.stage_c_matter import _conduct_heat, _radiant_heat


@dataclass(frozen=True)
class Bench:
    features: np.ndarray
    targets: np.ndarray
    conditions: tuple[str, ...]
    open_targets: np.ndarray | None = None


def _fire_row(
    seed, rng, index, development, *, spatial_fire=False, pointwise_fire=False,
    saturated_fire=False, saturation_holdout=False,
):
    world = WorldState(WorldKey(seed), flat_ground=0.)
    chunk = world.chunk((0, 0))
    condition = ("dry", "rain", "patchy_rain", "ditch", "saturated_soil", "long_path")[index % 6]
    heading = rng.uniform(.2, 2 * pi - .2) if development else int(rng.integers(4)) * pi / 2
    distance = rng.uniform(11., FIRE_SEARCH_M - 2.) if condition == "long_path" else rng.uniform(.5, 13.)
    if not development and condition in ("ditch", "saturated_soil") and rng.random() < .35:
        distance = rng.uniform(.5, 5.)
    spatial_training = (spatial_fire or pointwise_fire) and not development
    if spatial_training and condition != "long_path" and rng.random() < .25:
        distance = rng.uniform(.55, 3.25)
    lateral = rng.uniform(-9., 9.)
    along = rng.uniform(-22., 40.)
    if (not development and saturated_fire or saturation_holdout) and rng.random() < .35:
        # 扩充持续旺火在中距离和轻至中等顺风时的覆盖。
        wind_scenarios = ((4., 9., 0., 11.), (6., 11., 9., 21.), (9., 16., 20., 36.))
        distance_min, distance_max, along_min, along_max = wind_scenarios[index % len(wind_scenarios)]
        distance = rng.uniform(distance_min, distance_max)
        along = rng.uniform(along_min, along_max)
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
    intensity = float(rng.uniform(.03, 1.))
    if saturation_holdout or (not development and saturated_fire and rng.random() < .45):
        intensity = 1.
    source = Entity("source", "dry_wood", origin, burning=True, fire_intensity=intensity)
    target = Entity("target", "live_wood", position)
    world.add(source)
    world.add(target)
    air = world.ambient(origin)
    label = _radiant_heat(world, source, target, air, air.rain, ())
    if not pointwise_fire:
        feature = fire_features(world, source, target, air, air.rain, spatial=spatial_fire)
        return feature, (label,), condition, None
    feature = pointwise_fire_features(world, source, target, air, air.rain)
    # 同一条路线的两次模拟只改变地面水分，得到无遮挡的独立训练答案。
    chunk.water_depth.fill(0.)
    chunk.soil_wetness.fill(0.)
    open_label = _radiant_heat(world, source, target, air, air.rain, ())
    return feature, (label,), condition, (open_label,)


def _conduct_row(seed, rng, index, development, *, hot_contact=False, precise_contact=False):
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
    if not development and precise_contact:
        sample = rng.random()
        if sample < .34:
            # 补足金属由凉转温、由温转烫的过渡带。
            source_temperature = float(rng.uniform(48., 73.) if target_material == "flesh"
                                       else rng.uniform(283., 317.))
        elif sample < .60:
            target_temperature = source_temperature + float(rng.uniform(-25., 25.))
        elif sample < .71:
            source_temperature = float(rng.uniform(590., 1200.))
            target_temperature = float(np.clip(source_temperature + rng.uniform(-170., 105.), -20., 1200.))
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
    label = sum(doses[target.id]), source_temperature - source.temp, health - target.health
    return feature, label, target_material, None


class _SurfaceProbe:
    def __init__(self, world):
        self.chunks = world.chunks
        self.passive_chunks = world.passive_chunks
        self.entities = world.entities
        self.depth = self.wetness = 0.

    def surface(self, _x, _z):
        return Surface(0., (0., 1., 0.), self.depth, (0., 0.), 0., self.wetness, "soil")

    def ambient(self, _position):
        return Ambient()


def _obstruction_row(probe, source, target, rng, index, *, development):
    # 这里故意用独立的单点控制台。每个案例只改同一位置的三种原始观测。
    condition = ("shallow", "deeper", "damp", "saturated", "mixed")[index % 5]
    probe.depth = float(rng.uniform(0., .55) if condition in ("shallow", "mixed")
                        else rng.uniform(.20, 1.2) if condition == "deeper" else 0.)
    probe.wetness = float(rng.beta(6., 1.) if condition in ("saturated", "mixed")
                          else rng.uniform() if condition == "damp" else 0.)
    clearance = float(rng.uniform(.25, 4.5))
    features = (probe.depth, probe.wetness, clearance)
    return features, _obstruction_answer(probe, source, target, features, development), condition


def _obstruction_answer(probe, source, target, features, development):
    probe.depth, probe.wetness, clearance = features
    if development:
        source.pos = 42., clearance - .12, 73.
        target.pos = 43.7, clearance + .12, 74.7
    else:
        source.pos = 61., clearance, 61.
        target.pos = 63.5, clearance, 61.
    label = _radiant_heat(probe, source, target, Ambient(), 0., ())
    return (float(label == 0.),)


def _boundary_pair(probe, source, target, rng, *, development):
    for _ in range(8):
        axis = int(rng.integers(0, 3))
        low = [float(rng.uniform(0., .85)), float(rng.uniform(0., 1.)), float(rng.uniform(.25, 4.5))]
        high = low.copy()
        low[axis], high[axis] = ((0., 1.2), (0., 1.), (.25, 4.5))[axis]
        low_label = _obstruction_answer(probe, source, target, low, development)
        high_label = _obstruction_answer(probe, source, target, high, development)
        if low_label == high_label:
            continue
        for _ in range(14):
            middle = low.copy()
            middle[axis] = (low[axis] + high[axis]) * .5
            if _obstruction_answer(probe, source, target, middle, development) == low_label:
                low = middle
            else:
                high = middle
        # 问题两侧的距离由制样随机选择，标签仍由参考世界给出。
        offset = float(np.exp(rng.uniform(-7.8, -3.9)))
        low[axis] -= offset
        high[axis] += offset
        return [
            (tuple(point), _obstruction_answer(probe, source, target, point, development), "boundary-pair")
            for point in (low, high)
        ]
    return ()


def make_obstructions(training, development, *, adaptive=False):
    sets, provenance = {}, []
    for split, pool, count in (
        ("training", SeedPool.TRAINING, training),
        ("development", SeedPool.DEVELOPMENT, development),
    ):
        rows = []
        for shard in range(8):
            seed = seed_for(pool, 2_001_100 + shard)
            rng = np.random.default_rng(seed)
            layout = f"single-station-water-{split}" + ("-boundary" if adaptive else "")
            world = WorldState(WorldKey(seed), flat_ground=0.)
            source = Entity("source", "dry_wood", (61., 1., 61.), burning=True, fire_intensity=.75)
            target = Entity("target", "live_wood", (63.5, 1., 61.))
            world.add(source)
            world.add(target)
            probe = _SurfaceProbe(world)
            remaining = len(range(shard, count, 8))
            index = shard
            while remaining:
                samples = ()
                if adaptive and remaining >= 2 and rng.random() < .28:
                    samples = _boundary_pair(probe, source, target, rng, development=split == "development")
                if not samples:
                    samples = [_obstruction_row(probe, source, target, rng, index, development=split == "development")]
                rows.extend(samples)
                provenance.extend({"split": split, "seed": seed, "layout_family": layout} for _ in samples)
                index += 8 * len(samples)
                remaining -= len(samples)
        features, targets, conditions = zip(*rows, strict=True)
        sets[split] = Bench(np.asarray(features, dtype=np.float32), np.asarray(targets, dtype=np.float32), conditions)
    return sets, audit_against_frozen(provenance)


def make_dataset(
    training, development, *, hot_contact=False, spatial_fire=False, pointwise_fire=False,
    include_fire=True, include_conduct=True, saturated_fire=False, saturation_holdout=False,
):
    if min(training, development) < 32:
        raise ValueError("每个用途至少需要 32 个火线与导热样本")
    dataset = {}
    provenance = []
    builders = []
    if include_fire:
        builders.append((0, "fire", partial(
            _fire_row, spatial_fire=spatial_fire, pointwise_fire=pointwise_fire, saturated_fire=saturated_fire,
            saturation_holdout=saturation_holdout,
        )))
    if include_conduct:
        builders.append((1, "conduct", partial(_conduct_row, hot_contact=hot_contact, precise_contact=pointwise_fire)))
    for mode_index, mode, builder in builders:
        dataset[mode] = {}
        for split, pool, count in (
            ("training", SeedPool.TRAINING, training),
            ("development", SeedPool.DEVELOPMENT, development),
        ):
            features, targets, conditions, open_targets = [], [], [], []
            for shard in range(8):
                seed = seed_for(pool, 2_000_000 + 16 * mode_index + shard)
                if saturation_holdout:
                    seed = seed_for(pool, 2_000_120 + shard)
                rng = np.random.default_rng(seed)
                layout = f"heat-{mode}-{'stacked-diagonal' if split == 'development' else 'horizontal-cardinal'}"
                if (spatial_fire or pointwise_fire) and mode == "fire" and split == "training":
                    layout += "-variable-height"
                if saturation_holdout:
                    layout += "-persistent-fire"
                for index in range(shard, count, 8):
                    feature, label, condition, open_label = builder(seed, rng, index, split == "development")
                    features.append(feature)
                    targets.append(label)
                    conditions.append(condition)
                    if open_label is not None:
                        open_targets.append(open_label)
                    provenance.append({"split": split, "seed": seed, "layout_family": layout})
            dataset[mode][split] = Bench(
                np.asarray(features, dtype=np.float32), np.asarray(targets, dtype=np.float32), tuple(conditions),
                np.asarray(open_targets, dtype=np.float32) if open_targets else None,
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


def _fit_conduct_support(features, targets):
    groups = _conduct_context(features)
    supported = np.full((2, targets.shape[1]), np.inf, dtype=np.float32)
    for column in range(targets.shape[1]):
        for group in range(2):
            eligible = groups[:, column] == group
            if column < 2:
                eligible &= features[:, 2] > 0.
            x, y = features[eligible, 0], targets[eligible, column] > 0.
            if not y.any():
                continue
            # 用训练样本误判最少的分界。运行时只读取训练得到的参数。
            order = np.argsort(x, stable=True)
            x, y = x[order], y[order]
            candidate = np.flatnonzero(np.r_[x[:-1] < x[1:], False]) + 1
            if not len(candidate) or y.all():
                supported[group, column] = np.finfo(np.float32).min
                continue
            false_negative = np.cumsum(y)[candidate - 1]
            false_positive = (~y).sum() - np.cumsum(~y)[candidate - 1]
            split = candidate[np.argmin(false_positive + false_negative)]
            supported[group, column] = .5 * (x[split - 1] + x[split])
    return supported


def _fit_obstruction_basis(bench):
    paired = bench.features[np.asarray(bench.conditions) == "boundary-pair"]
    left, right = paired[::2], paired[1::2]
    widths = np.abs(right - left)
    midpoints = (left + right) * .5
    centers, scales = [], []
    for column in range(bench.features.shape[1]):
        changed = widths[:, column] > 0.
        if not changed.any():
            raise ValueError("训练数据缺少某项路径观测的双侧案例")
        centers.append(np.median(midpoints[changed, column]))
        scales.append(np.quantile(widths[changed, column], .1) * .5)
    return np.asarray((centers, scales), dtype=np.float32)


def _fit(
    mode, dataset, output, epochs, rng, *, classify=False, prioritize_tail=False,
    conduct_support=False, linear_output=False, obstruction_basis=False,
):
    import mlx.core as mx
    import mlx.nn as nn
    import mlx.optimizers as optim
    from mlx.utils import tree_flatten
    from safetensors.numpy import save_file

    from worldmodel.ml.heat_transfer import _decode
    from worldmodel.ml.moe_layers import SparseMoE

    train, development = dataset["training"], dataset["development"]
    basis = _fit_obstruction_basis(train) if obstruction_basis else None
    train_features = _obstruction_basis(train.features, basis) if basis is not None else train.features
    dev_features = _obstruction_basis(development.features, basis) if basis is not None else development.features
    mean, scale = fit_normalizer(train_features)
    outputs = train.targets.shape[1]
    inputs = train_features.shape[1]
    active_channels = [values[values > 0.] for values in train.targets.T]
    if any(not len(values) for values in active_channels):
        raise ValueError(f"{mode} 的训练数据缺少发生变化的样本")
    target_scale = np.asarray([np.median(values) for values in active_channels], dtype=np.float32)
    features = mx.array((train_features - mean) / scale)
    support = _fit_conduct_support(train.features, train.targets) if conduct_support else None
    scaled = train.targets / target_scale
    targets = mx.array(scaled if (conduct_support or linear_output) else np.log1p(scaled))
    dev_inputs = mx.array((dev_features - mean) / scale)
    network = SparseMoE(inputs, outputs if conduct_support else outputs * 2, width=WIDTH, experts=EXPERTS)
    optimizer = optim.AdamW(learning_rate=.002)

    def loss(values, expected):
        raw, _, balance = network(values)
        magnitude = raw[:, :outputs]
        part = expected > 0.
        strength = mx.square(magnitude - expected)
        if conduct_support:
            return mx.mean(mx.where(part, strength, 0.)) + .012 * balance
        classifier = nn.losses.binary_cross_entropy(raw[:, outputs:], part, with_logits=True, reduction="none")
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
        if conduct_support:
            prediction = _decode_conduct(np.array(raw), development.features, target_scale, support)
        else:
            prediction = np.asarray(raw[:, outputs:] > 0.) if classify else _decode(
                np.array(raw), target_scale, using=np, linear=linear_output,
            )
        errors = np.abs(prediction - development.targets) / target_scale
        error = float(np.mean(errors))
        if prioritize_tail:
            error += float(.04 * np.quantile(errors, .997) + .005 * errors.max())
        if error < best:
            best = error
            tensors = {key: np.array(value, dtype=np.float16) for key, value in tree_flatten(network.parameters())}
            tensors.update(mean=mean, scale=scale, target_scale=target_scale)
            if support is not None:
                tensors["support"] = support
            if basis is not None:
                tensors["input_basis"] = basis
            temporary = filename.with_suffix(".pending.safetensors")
            try:
                save_file(tensors, temporary, metadata={
                    "format": MODEL_FORMAT, "width": str(WIDTH), "inputs": str(inputs), "outputs": str(outputs),
                    "encoding": "linear" if linear_output else "log",
                })
                temporary.replace(filename)
            finally:
                temporary.unlink(missing_ok=True)
        if epoch == 0 or (epoch + 1) % 5 == 0 or epoch + 1 == epochs:
            print(json.dumps({"mode": mode, "epoch": epoch + 1, "development_error": error}, ensure_ascii=False), flush=True)

    predict, _ = _load_network(filename, (inputs,), outputs, classify=classify)
    result = _score(predict(development.features), development)
    count, timings = 300, []
    for index in range(count):
        start = perf_counter_ns()
        sample = index % len(development.features)
        predict(development.features[sample:sample + 1])
        timings.append((perf_counter_ns() - start) / 1e6)
    result["forecast_p99_ms"] = float(np.quantile(timings, .99))
    result["parameter_count"] = sum(value.size for _, value in tree_flatten(network.parameters()))
    if conduct_support:
        result["fitted_support"] = [[float(x) if np.isfinite(x) else None for x in row] for row in support]
    return result


def _refine_obstructions(output, base, train_count, dev_count, epochs, *, use_basis=False):
    import mlx.core as mx

    if not HeatTransfer.load(base).pointwise:
        raise ValueError("补训需要已使用沿线路径测量的火线模型")
    for filename in ("fire.safetensors", "conduct.safetensors"):
        copyfile(base / filename, output / filename)
    obstructions, audit = make_obstructions(train_count, dev_count, adaptive=True)
    print(json.dumps({"obstruction_audit": audit}, ensure_ascii=False), flush=True)
    with mx.stream(mx.cpu):
        mx.random.seed(2401)
        metrics = _fit(
            "fire-obstructions", obstructions, output, epochs, np.random.default_rng(2401),
            classify=True, obstruction_basis=use_basis,
        )
    dataset, development_audit = make_dataset(32, dev_count, pointwise_fire=True, include_conduct=False)
    development = dataset["fire"]["development"]
    backend = HeatTransfer.load(output)
    result = {
        "obstruction_audit": audit, "development_audit": development_audit, "obstructions": metrics,
        "fire": _score(backend.fire(development.features), development),
    }
    (output / "evaluation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


def _refine_conduct(output, base, train_count, dev_count, epochs):
    import mlx.core as mx

    model = HeatTransfer.load(base)
    filenames = ["fire.safetensors"]
    if model.pointwise:
        filenames.append("fire-obstructions.safetensors")
    for filename in filenames:
        copyfile(base / filename, output / filename)
    dataset, audit = make_dataset(train_count, dev_count, pointwise_fire=True, include_fire=False)
    print(json.dumps({"conduct_audit": audit}, ensure_ascii=False), flush=True)
    with mx.stream(mx.cpu):
        mx.random.seed(2401)
        result = _fit(
            "conduct", dataset["conduct"], output, epochs, np.random.default_rng(2401), conduct_support=True,
        )
    report = {"conduct_audit": audit, "conduct": result}
    (output / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))


def _refine_open_fire(output, base, train_count, dev_count, epochs):
    import mlx.core as mx

    if not HeatTransfer.load(base).pointwise:
        raise ValueError("补训火线传播量需要已使用沿线路径测量的火线模型")
    for filename in ("fire-obstructions.safetensors", "conduct.safetensors"):
        copyfile(base / filename, output / filename)
    dataset, audit = make_dataset(
        train_count, dev_count, pointwise_fire=True, include_conduct=False, saturated_fire=True,
    )
    holdout, holdout_audit = make_dataset(
        32, dev_count // 2, pointwise_fire=True, include_conduct=False, saturation_holdout=True,
    )
    ordinary, persistent = dataset["fire"]["development"], holdout["fire"]["development"]
    combined = Bench(
        np.concatenate((ordinary.features, persistent.features)),
        np.concatenate((ordinary.targets, persistent.targets)),
        ordinary.conditions + persistent.conditions,
        np.concatenate((ordinary.open_targets, persistent.open_targets)),
    )
    samples = {
        split: Bench(bench.features[:, :FIRE_PATH_CONTEXT], bench.open_targets, bench.conditions)
        for split, bench in (("training", dataset["fire"]["training"]), ("development", combined))
    }
    print(json.dumps({"fire_audit": audit, "persistent_holdout_audit": holdout_audit}, ensure_ascii=False), flush=True)
    with mx.stream(mx.cpu):
        mx.random.seed(2401)
        open_metrics = _fit(
            "fire", samples, output, epochs, np.random.default_rng(2401), prioritize_tail=True, linear_output=True,
        )
    backend = HeatTransfer.load(output)
    result = {
        "fire_audit": audit, "persistent_holdout_audit": holdout_audit, "open_path": open_metrics,
        "fire": _score(backend.fire(ordinary.features), ordinary),
        "persistent_fire": _score(backend.fire(persistent.features), persistent),
    }
    (output / "evaluation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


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
    conduct_options.add_argument("--refine-conduct", type=Path, metavar="BASE",
                                 help="保留已有火线模型，从数据分别训练导热与烫伤的发生和强度")
    fire_options = parser.add_mutually_exclusive_group()
    fire_options.add_argument("--spatial-fire", action="store_true", help="使用成对的火线路径空间观测")
    fire_options.add_argument("--pointwise-fire", action="store_true", help="独立训练火线强度和沿线地表阻断")
    fire_options.add_argument("--refine-obstructions", type=Path, metavar="BASE",
                              help="从已有火线模型目录保留火线强度和导热，补训沿线阻断边界")
    fire_options.add_argument("--refine-open-fire", type=Path, metavar="BASE",
                              help="保留沿线阻断和导热权重，补训持续旺火的传播量")
    parser.add_argument("--learn-obstruction-basis", action="store_true",
                        help="用训练侧双侧样本拟合阻断观测的归一化中心")
    args = parser.parse_args()
    if args.learn_obstruction_basis and not args.refine_obstructions:
        parser.error("拟合阻断观测中心用于阻断补训")
    if args.epochs < 1:
        parser.error("训练轮次须大于零")
    if (args.refine_obstructions or args.refine_open_fire) and args.reuse_conduct:
        parser.error("补训沿线阻断时已同时提供导热权重")
    if args.refine_conduct and (
        args.refine_obstructions or args.refine_open_fire or args.spatial_fire or args.pointwise_fire
    ):
        parser.error("补训导热时已提供火线权重")
    args.output.mkdir(parents=True, exist_ok=False)
    if args.refine_conduct:
        _refine_conduct(args.output, args.refine_conduct, args.train_count, args.dev_count, args.epochs)
        return
    if args.refine_obstructions:
        _refine_obstructions(
            args.output, args.refine_obstructions, args.train_count, args.dev_count, args.epochs,
            use_basis=args.learn_obstruction_basis,
        )
        return
    if args.refine_open_fire:
        _refine_open_fire(args.output, args.refine_open_fire, args.train_count, args.dev_count, args.epochs)
        return
    if args.reuse_conduct:
        _load_network(args.reuse_conduct, (CONDUCT_INPUTS,), 3)
        copyfile(args.reuse_conduct, args.output / "conduct.safetensors")
    dataset, audit = make_dataset(
        args.train_count, args.dev_count, hot_contact=args.include_hot_contact, spatial_fire=args.spatial_fire,
        pointwise_fire=args.pointwise_fire, include_conduct=args.reuse_conduct is None,
    )
    print(json.dumps({"audit": audit}, ensure_ascii=False), flush=True)

    import mlx.core as mx

    result = {
        "audit": audit, "training_per_task": args.train_count, "development_per_task": args.dev_count,
        "include_hot_contact": args.include_hot_contact, "spatial_fire": args.spatial_fire,
        "pointwise_fire": args.pointwise_fire,
    }
    with mx.stream(mx.cpu):
        mx.random.seed(2401)
        rng = np.random.default_rng(2401)
        for mode, samples in dataset.items():
            if mode == "fire" and args.pointwise_fire:
                open_samples = {
                    split: Bench(bench.features[:, :FIRE_PATH_CONTEXT], bench.open_targets, bench.conditions)
                    for split, bench in samples.items()
                }
                result["open_path"] = _fit("fire", open_samples, args.output, args.epochs, rng, prioritize_tail=True)
                obstruction, obstruction_audit = make_obstructions(args.train_count, args.dev_count)
                result["obstruction_audit"] = obstruction_audit
                result["obstructions"] = _fit(
                    "fire-obstructions", obstruction, args.output, args.epochs, rng, classify=True,
                )
            else:
                result[mode] = _fit(mode, samples, args.output, args.epochs, rng, prioritize_tail=args.pointwise_fire)
    if args.pointwise_fire:
        model = HeatTransfer.load(args.output)
        development = dataset["fire"]["development"]
        result["fire"] = _score(model.fire(development.features), development)
    (args.output / "evaluation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
