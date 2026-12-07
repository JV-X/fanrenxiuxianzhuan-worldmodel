"""仅使用参考模拟器制样并训练环境场候选。"""

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
from mlx.utils import tree_flatten
import numpy as np
from safetensors.numpy import save_file

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.model_stage_a import (
    FIELD_NAMES, FIELD_SHAPE, FORMAT, INPUTS, LEARNED_FIELDS, SCALES, StageAModel, _fill_fields, feature_series,
    WeatherTransition, smoke_basis,
)
from worldmodel.ml.stage_a_terrain import DRIFT_CLASSES, FLOW_CLASSES, INPUTS as TERRAIN_INPUTS, Tree, features
from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.schema.world_state import Entity, Weather, WorldKey, WorldState
from worldmodel.sim import stage_a_environment as reference
from worldmodel.sim.environment_geometry import geometry_for


def _fixture(rng, seed, kind):
    coord = tuple(map(int, rng.integers(-6, 7, size=2)))
    flat = None if kind == "natural" else 0.
    world = WorldState(WorldKey(seed), flat_ground=flat)
    chunk = world.chunk(coord)
    west, south = np.array(coord) * 128
    if kind == "slope":
        z, x = np.indices(chunk.height.shape, dtype=float)
        width = rng.uniform(1., 8.)
        angle = rng.uniform(0., np.pi)
        projection = np.cos(angle) * (x - 16) + np.sin(angle) * (z - 16)
        chunk.height[:] = rng.uniform(8., 65.) * np.exp(-.5 * (projection / width)**2)
    if kind in ("shelter", "channel"):
        positions = [(64., 64.)] if kind == "shelter" else [(64., 51.), (64., 77.)]
        for i, (x, z) in enumerate(positions):
            jitter = 10. if kind == "shelter" else 4.
            x, z = np.asarray([x, z]) + rng.uniform(-jitter, jitter, 2)
            half = (float(rng.uniform(4. if kind == "shelter" else 16., 29.)),
                    float(rng.uniform(2., 18.)), float(rng.uniform(2., 9. if kind == "shelter" else 5.)))
            world.add(Entity(f"block-{i}", "rock", tuple(map(float, (west + x, half[1] + rng.uniform(-1., 4.), south + z))),
                             static=True, half=half))
    if kind in ("lake", "shelter", "natural"):
        row, col = rng.integers(3, 25, 2)
        height, width = rng.integers(2, 8, 2)
        chunk.water_depth[row:row + height, col:col + width] = rng.uniform(.015, 2.)
    return world, coord, chunk


def samples(split, worlds, weather_count, *, start=8_200_000, layout="stage-a", include_terrain=True):
    pool = SeedPool.TRAINING if split == "training" else SeedPool.DEVELOPMENT
    scenes = ("field", "lake", "slope", "shelter", "channel", "natural")
    source = []
    rows, targets, terrain_rows, terrain_labels = [], [], [], []
    for i in range(worlds):
        seed = seed_for(pool, start + i)
        rng = np.random.default_rng(seed)
        scene = scenes[i % len(scenes)]
        source.append({"seed": seed, "split": split, "layout_family": f"{layout}-{split}-{scene}"})
        world, coord, chunk = _fixture(rng, seed, scene)
        geometry = geometry_for(world)
        geometry.sync(world)
        for j in range(weather_count):
            world.tick = int(rng.integers(0, world.day_ticks))
            sun, warmth = reference._sun_and_moon(world.tick, world.day_ticks)
            world.weather.rain = float(rng.uniform()) if rng.random() < .6 else 0.
            world.weather.storm = float(rng.uniform()) if world.weather.rain and rng.random() < .4 else 0.
            angle = rng.uniform(-np.pi, np.pi)
            speed = float(rng.uniform(0., 15.)) if rng.random() < .72 else float(rng.uniform(15., 45.))
            world.weather.wind = (speed * np.cos(angle), float(rng.uniform(-4., 6.)), speed * np.sin(angle))
            chunk.base_humidity = float(rng.uniform(.2, .98))
            chunk.base_temp = float(rng.uniform(-12., 37.))
            chunk.humidity[:] = np.clip(chunk.base_humidity + rng.uniform(-.3, .55, size=FIELD_SHAPE), 0., 1.)
            if rng.random() < .35:
                chunk.fog[:] = rng.uniform(0., .8, FIELD_SHAPE)
            else:
                chunk.fog[:] = 0.
            inputs = np.empty((*FIELD_SHAPE, INPUTS), dtype=np.float32)
            _, _, wind, _, bearing = _fill_fields(inputs, world, geometry, coord, chunk, sun, warmth, None)
            reference._publish_weather(world, geometry, chunk, coord, sun, warmth)
            east, _, north = np.moveaxis(wind, -1, 0)
            planar = np.hypot(east, north)
            ux = np.divide(east, planar, out=np.full_like(planar, np.cos(bearing)), where=planar > 0.)
            uz = np.divide(north, planar, out=np.full_like(planar, np.sin(bearing)), where=planar > 0.)
            target = np.stack((chunk.temp, chunk.rain, chunk.storm, chunk.light, chunk.humidity-inputs[..., 11],
                               chunk.fog-inputs[..., 12], chunk.wind[..., 0]*ux+chunk.wind[..., 2]*uz,
                               chunk.wind[..., 2]*ux-chunk.wind[..., 0]*uz, chunk.wind[..., 1]), axis=-1)
            indices = rng.choice(np.prod(FIELD_SHAPE), 196, replace=False)
            rare = np.flatnonzero((inputs[..., 15] != 1.).ravel() | (inputs[..., 16] != 0.).ravel())
            if len(rare):
                indices = np.concatenate((indices, rng.choice(rare, min(128, len(rare)), replace=False)))
            rows.append(inputs.reshape(-1, INPUTS)[indices])
            targets.append(target.reshape(-1, len(FIELD_NAMES))[indices])
        if not include_terrain:
            continue
        grid = geometry.grids[coord]
        for direction in np.unique(np.r_[0, 6, 12, 18, rng.choice(24, 6, replace=False)]):
            geometry_input = features(grid, direction).reshape(-1, TERRAIN_INPUTS)
            angle = direction * np.pi / 12.
            flow, drift = geometry._flow(grid, (np.cos(angle), np.sin(angle)))
            terrain_rows.append(geometry_input)
            terrain_labels.append(np.column_stack((np.searchsorted(FLOW_CLASSES, flow.ravel()),
                                                   np.searchsorted(DRIFT_CLASSES, drift.ravel()))))
    return (np.concatenate(rows), np.concatenate(targets).astype(np.float32), source,
            np.concatenate(terrain_rows) if terrain_rows else None,
            np.concatenate(terrain_labels) if terrain_labels else None)


def _save(weights, output, pool):
    metadata = {"format": FORMAT, "spatial_pool": "2" if pool else "1"}
    with NamedTemporaryFile(dir=output.parent, suffix=".safetensors", delete=False) as temporary:
        staged = Path(temporary.name)
    try:
        save_file(weights, staged, metadata=metadata)
        staged.replace(output)
    finally:
        staged.unlink(missing_ok=True)


def learned_fields(training, development, output, epochs, width, device, extras, pool):
    data, target = training
    dev, expected = development
    mean, scale = fit_normalizer(data)
    active = list(LEARNED_FIELDS)
    scales = SCALES[active]
    S = mx.array(scales)
    extra_labels = {}
    for column, name in ((1, "rain"), (2, "storm"), (3, "light")):
        feats = feature_series(data, name)
        labels = target[:, column]
        if name == "light":
            floor = labels.min()
            extra_labels["light_floor"] = np.array([floor], dtype=np.float32)
            feats, labels = feats[labels > floor + 1e-6], labels[labels > floor + 1e-6]
        extra_labels[f"linear_{name}"] = np.linalg.lstsq(feats, labels, rcond=None)[0].astype(np.float32)
    with mx.stream(device):
        mx.random.seed(32)
        model = SparseMoE(INPUTS, len(active), width=width)
        optimizer = optim.AdamW(learning_rate=.003)

        def loss(values, target):
            result, _, balance = model(values)
            residual = mx.abs(result - target)
            weights = mx.where(mx.abs(target) > .005, 1., .35)
            return mx.mean(weights * mx.where(residual < .10, 5. * residual.square(), residual - .05)) + .004 * balance

        update = nn.value_and_grad(model, loss)
        rng = np.random.default_rng(32)
        train_x = mx.array((data-mean)/scale)
        train_y = mx.array(target[:, active])/S
        best = float("inf")
        for epoch in range(epochs):
            for group in np.array_split(rng.permutation(len(data)), (len(data)+1023)//1024):
                index = mx.array(group)
                error, grad = update(train_x[index], train_y[index])
                optimizer.update(model, grad)
                mx.eval(model.parameters(), optimizer.state, error)
            guess, routes, _ = model.route(mx.array((dev-mean)/scale))
            prediction = np.array(guess)*scales
            score = float(np.mean(np.abs(prediction-expected[:, active])/scales))
            if score < best:
                best = score
                saved = {"mean": mean, "scale": scale, **extras, **extra_labels}
                saved.update({name: np.array(value, dtype=np.float16) for name, value in tree_flatten(model.parameters())})
                _save(saved, output, pool)
            print(json.dumps({"epoch": epoch + 1, "dev_error": score}), flush=True)
    predictor = StageAModel.load(output).fields
    empirical = predictor(dev)
    zero = np.zeros_like(expected)
    zero[:, :1] = dev[:, :1]
    report = {"mae": dict(zip(FIELD_NAMES, np.mean(np.abs(empirical-expected), axis=0).tolist())),
              "zero_mae": dict(zip(FIELD_NAMES, np.mean(np.abs(zero-expected), axis=0).tolist())),
              "routes": np.bincount(np.array(routes).ravel(), minlength=6).tolist(),
              "parameter_count": sum(int(v.size) for _, v in tree_flatten(model.parameters()))}
    return report


def run(output, train_worlds, dev_worlds, weather_count, epochs, width, device, pool=False):
    output.mkdir(parents=True)
    x, y, train_source, terrain, terrain_target = samples("training", train_worlds, weather_count)
    a, b, dev_source, terrain_dev, terrain_expected = samples("development", dev_worlds, weather_count)
    audit = audit_against_frozen(train_source + dev_source)
    print(json.dumps({"audit": audit, "training_cells": len(x), "development_cells": len(a)}), flush=True)
    extra, spatial_report = train_geometry(terrain, terrain_target, terrain_dev, terrain_expected)
    coefficients, smoke_report = train_smoke()
    extra.update(coefficients)
    transition, transition_report = train_transition()
    extra["weather_transition"] = transition
    report = learned_fields((x, y), (a, b), output / "stage-a.safetensors", epochs, width, device, extra, pool)
    report.update({"terrain": spatial_report, "smoke": smoke_report, "transition": transition_report})
    report.update({"audit": audit, "training_cells": len(x), "development_cells": len(a)})
    (output / "evaluation.json").write_text(json.dumps(report, indent=2) + "\n")


def fit_tree(values, target, *, depth=12):
    rules = []
    rng = np.random.default_rng(45)

    def grow(row, remaining):
        labels = target[row]
        counts = np.bincount(labels, minlength=3)
        node = len(rules)
        kind = int(np.argmax(counts))
        rules.append((-1., 0., 0., 0., kind))
        if remaining == 0 or len(row) < 12 or counts[kind] == len(row):
            return node
        subset = row if len(row) <= 16000 else rng.choice(row, 16000, replace=False)
        selected = values[subset]
        labels = target[subset]
        best = None
        for field in range(values.shape[1]):
            numbers = selected[:, field]
            bounds = np.unique(np.quantile(numbers, np.linspace(.01, .99, 29)))
            for threshold in bounds:
                under = numbers <= threshold
                size = under.sum()
                if size < 5 or size > len(subset)-5:
                    continue
                left = np.bincount(labels[under], minlength=3)
                right = np.bincount(labels[~under], minlength=3)
                cost = -((left @ left) / size + (right @ right) / (len(subset)-size))
                if best is None or cost < best[0]:
                    best = cost, field, threshold
        if best is None:
            return node
        _, field, threshold = best
        under = values[row, field] <= threshold
        left = grow(row[under], remaining - 1)
        right = grow(row[~under], remaining - 1)
        rules[node] = field, threshold, left, right, kind
        return node

    balanced = np.concatenate([np.repeat(np.flatnonzero(target == kind),
                                            max(1, min(32, int(np.sum(target == 1) / (10*max(1, np.sum(target == kind)))))))
                               for kind in range(3)])
    grow(balanced, depth)
    return np.array(rules, dtype=np.float32)


def train_geometry(x, y, a, b):
    extras, report = {}, {}
    for col, name in enumerate(("flow", "drift")):
        rules = fit_tree(x, y[:, col])
        predict = Tree(rules)(a)
        report[name] = {
            "accuracy": float(np.mean(predict == b[:, col])),
            "non_neutral_accuracy": float(np.mean(predict[b[:, col] != 1] == b[b[:, col] != 1, col])),
            "non_neutral_cells": int(np.count_nonzero(b[:, col] != 1)),
            "nodes": len(rules),
        }
        extras[f"terrain_{name}"] = rules
    return extras, report


def smoke_samples(seed):
    rng = np.random.default_rng(seed)
    shape = (4, 100, 64)
    density = rng.uniform(.003, 1., size=shape)
    wind = rng.uniform(-25., 25., size=(*shape, 3))
    roof = rng.choice((0., .5, 1.), size=shape)
    rain = rng.uniform(0., 1., size=shape)
    horizontal = reference._horizontal_flux(density, wind, .018 * reference.DT)[1] / density
    up, down = reference._vertical_flux(density, wind, roof)
    vertical = np.divide(up[:3] * reference.LAYER_GAPS_UP[:3], density[:3])
    vertical[1:] -= np.divide(down[1:3] * reference.LAYER_GAPS_DOWN[1:3], density[1:3])
    basis_h = np.stack((np.ones_like(density), np.maximum(0., wind[..., 0])), axis=-1)
    basis_r = np.stack((np.ones_like(rain), rain), axis=-1)
    return ((basis_h.reshape(-1, 2), horizontal.ravel()),
            (smoke_basis(density, wind, roof)[1:3].reshape(-1, 5), vertical[1:3].ravel()),
            (basis_r.reshape(-1, 2), (1. - reference._smoke_remaining(rain)).ravel()))


def train_smoke():
    training = seed_for(SeedPool.TRAINING, 8_300_000)
    development = seed_for(SeedPool.DEVELOPMENT, 8_300_000)
    audit = audit_against_frozen([
        {"seed": training, "split": "training", "layout_family": "stage-a-smoke-train"},
        {"seed": development, "split": "development", "layout_family": "stage-a-smoke-dev"},
    ])
    report = {"audit": audit}
    coefficients = {}
    for name, (x, y), (a, b) in zip(
        ("horizontal", "vertical", "loss"), smoke_samples(training), smoke_samples(development), strict=True,
    ):
        weight = np.linalg.lstsq(x, y, rcond=None)[0]
        coefficients[f"smoke_{name}"] = weight.astype(np.float64)
        report[name] = {"mae": float(np.mean(np.abs(a @ weight - b))), "zero_mae": float(np.mean(np.abs(b)))}
    return coefficients, report


def transition_samples(seed):
    rng = np.random.default_rng(seed)
    samples = []
    for i in range(2048):
        old_rain, old_storm, rain_target, storm_target = rng.uniform(0., 1., 4)
        old_wind, wind_target = map(tuple, rng.uniform(-20., 20., (2, 3)))
        active = bool(i % 2)
        weather = Weather(rain=old_rain, storm=old_storm, rain_target=rain_target, storm_target=storm_target,
                          weather_until=0, wind=old_wind)
        if active:
            weather.wind_sources["train"] = (wind_target, 0)
        parent = None if active else Weather(wind=wind_target)
        reference._update_weather(weather, 1, (0., 0., 0.), parent)
        samples.append((old_rain, rain_target, weather.rain, old_storm, storm_target, weather.storm,
                        old_wind, weather.wind_target, weather.wind, active))
    return samples


def train_transition():
    train = seed_for(SeedPool.TRAINING, 8_310_000)
    dev = seed_for(SeedPool.DEVELOPMENT, 8_310_000)
    audit = audit_against_frozen([
        {"seed": train, "split": "training", "layout_family": "stage-a-transition-train"},
        {"seed": dev, "split": "development", "layout_family": "stage-a-transition-dev"},
    ])
    rows = transition_samples(train)
    rain = max(abs(result-current) for current, _, result, *_ in rows)
    storm = max(abs(result-current) for _, _, _, current, _, result, *_ in rows)
    speeds, angles = [[], []], []
    for *_, start, target, next_wind, active in rows:
        first, last, result = map(np.linalg.norm, (start, target, next_wind))
        speeds[active].append((result-first) / (last-first))
        angle_before = np.arccos(np.clip(np.dot(start, target) / (first * last), -1., 1.))
        angle_after = np.arccos(np.clip(np.dot(start, next_wind) / (first * result), -1., 1.))
        angles.append(angle_after / angle_before)
    weights = np.array([rain, storm, np.median(speeds[True]), np.median(speeds[False]), np.median(angles)])
    model = WeatherTransition(weights)
    metrics = [[], [], []]
    for nr, tr, er, ns, ts, es, wind, tw, ew, active in transition_samples(dev):
        metrics[0].append(abs(model.rain(nr, tr)-er))
        metrics[1].append(abs(model.storm(ns, ts)-es))
        metrics[2].append(float(np.linalg.norm(np.asarray(model.wind(wind, tw, active))-ew)))
    return weights, {"audit": audit, "mae": np.mean(metrics, axis=1).tolist()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="训练阶段 A 环境字段")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--train-worlds", type=int, default=72)
    parser.add_argument("--dev-worlds", type=int, default=18)
    parser.add_argument("--weather-count", type=int, default=8)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--width", type=int, default=24)
    parser.add_argument("--spatial-pool", action="store_true")
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    args = parser.parse_args()
    run(args.output, args.train_worlds, args.dev_worlds, args.weather_count, args.epochs, args.width,
        getattr(mx, args.device), args.spatial_pool)
