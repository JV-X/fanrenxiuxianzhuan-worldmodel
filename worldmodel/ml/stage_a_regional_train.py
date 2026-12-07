"""从隔离的教师轨迹学习区块空气层的区域风修正。"""

import argparse
import json
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
from mlx.utils import tree_flatten
import numpy as np
from safetensors.numpy import load_file

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.model_stage_a import FIELD_SHAPE, INPUTS, StageAModel, _fill_fields
from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.ml.stage_a_regional import CELL_COUNT, PREFIX, REGIONAL_INPUTS, WIND_ALONG, WIND_SCALE, regional_features
from worldmodel.ml.stage_a_train import _fixture, _save
from worldmodel.sim import stage_a_environment as reference
from worldmodel.sim.environment_geometry import geometry_for


def samples(model, split, worlds, passes, *, start):
    pool = SeedPool.TRAINING if split == "training" else SeedPool.DEVELOPMENT
    rows, baselines, targets, provenance = [], [], [], []
    cases = ("field", "lake", "slope", "shelter", "channel", "natural")
    inputs = np.empty((*FIELD_SHAPE, INPUTS), dtype=np.float32)
    flat = inputs.reshape(-1, INPUTS)
    for index in range(worlds):
        seed = seed_for(pool, start + index)
        rng = np.random.default_rng(seed)
        case = cases[index % len(cases)]
        world, coord, chunk = _fixture(rng, seed, case)
        geometry = geometry_for(world)
        geometry.sync(world)
        provenance.append({"seed": seed, "split": split, "layout_family": f"regional-wind-{split}-{case}"})
        for _ in range(passes):
            world.tick = int(rng.integers(world.day_ticks))
            sun, warmth = reference._sun_and_moon(world.tick, world.day_ticks)
            world.weather.rain = float(rng.uniform()) if rng.random() < .6 else 0.
            world.weather.storm = float(rng.uniform()) if world.weather.rain and rng.random() < .4 else 0.
            wind = rng.uniform(-33., 33., 3)
            wind[1] *= .1
            world.weather.wind = tuple(wind)
            chunk.base_temp = float(rng.uniform(-15., 41.))
            chunk.base_humidity = float(rng.uniform(.2, .98))
            chunk.humidity[:] = np.clip(chunk.base_humidity + rng.uniform(-.2, .3, FIELD_SHAPE), 0., 1.)
            chunk.fog[:] = rng.uniform(0., .4, FIELD_SHAPE) if rng.random() < .35 else 0.
            _, _, wind, _, bearing = _fill_fields(inputs, world, geometry, coord, chunk, sun, warmth, model.terrain)
            prediction = model.fields(flat)[:, WIND_ALONG]
            reference._publish_weather(world, geometry, chunk, coord, sun, warmth)
            east, _, north = np.moveaxis(wind, -1, 0)
            speed = np.hypot(east, north)
            ux = np.divide(east, speed, out=np.full_like(speed, np.cos(bearing)), where=speed > 0.)
            uz = np.divide(north, speed, out=np.full_like(speed, np.sin(bearing)), where=speed > 0.)
            expected = chunk.wind[..., 0] * ux + chunk.wind[..., 2] * uz
            rows.append(regional_features(flat))
            baselines.append(prediction.reshape(-1, CELL_COUNT))
            targets.append(expected.reshape(-1, CELL_COUNT).astype(np.float32))
    return tuple(np.concatenate(parts) for parts in (rows, baselines, targets)), provenance


def _evaluate(baseline, expected, observed):
    def metrics(value):
        difference = np.abs(value - expected)
        return {
            "mae_mps": float(difference.mean()),
            "rmse_mps": float(np.sqrt(np.mean(np.square(difference)))),
            "p99_mps": float(np.quantile(difference, .99)),
        }

    return {"candidate": metrics(observed), "prior_model": metrics(baseline), "zero_wind": metrics(0.)}


def train(source, output, *, train_worlds, dev_worlds, passes, width, epochs):
    if min(train_worlds, dev_worlds, passes, epochs) < 1 or not 1 <= width <= 512:
        raise ValueError("区域风训练规模或专家宽度无效")
    base = StageAModel.load(source, device=mx.gpu if mx.metal.is_available() else mx.cpu)
    if base.regional is not None or base.pool:
        raise ValueError("区域风补训需要未合并格点的基础模型")
    output.mkdir(parents=True)
    training, train_provenance = samples(base, "training", train_worlds, passes, start=9_230_000)
    development, dev_provenance = samples(base, "development", dev_worlds, passes, start=9_230_000)
    audit = audit_against_frozen(train_provenance + dev_provenance)
    print(json.dumps({"audit": audit, "training_layers": len(training[0]),
                      "development_layers": len(development[0])}), flush=True)
    mean, scale = fit_normalizer(training[0])
    x_train, x_dev = ((parts[0] - mean) / scale for parts in (training, development))
    # 区域预测提供顺风误差修正，其余输出使用各格自己的输入。
    y_train = ((training[2] - training[1]).mean(axis=1) / WIND_SCALE)[:, None]
    rng = np.random.default_rng(5503)
    checkpoint = output / "stage-a.safetensors"
    history, best = [], float("inf")
    original = load_file(source)
    with mx.stream(mx.cpu):
        mx.random.seed(5503)
        model = SparseMoE(REGIONAL_INPUTS, 1, width=width)
        optimizer = optim.Adam(learning_rate=.0006)
        inputs, target, validation = (mx.array(value) for value in (x_train, y_train, x_dev))

        def loss(features, expected):
            result, _, balance = model(features)
            return mx.mean((result - expected).square()) + .001 * balance

        update = nn.value_and_grad(model, loss)
        for epoch in range(1, epochs + 1):
            for offset in np.array_split(rng.permutation(len(inputs)), (len(inputs) + 95) // 96):
                indices = mx.array(offset)
                value, gradients = update(inputs[indices], target[indices])
                optimizer.update(model, gradients)
                mx.eval(value, model.parameters(), optimizer.state)
            forecast, _, _ = model.route(validation)
            observed = development[1] + np.asarray(forecast) * WIND_SCALE
            report = _evaluate(development[1], development[2], observed)
            score = report["candidate"]["rmse_mps"]
            if score < best:
                best = score
                state = {PREFIX + name: np.asarray(value, dtype=np.float16)
                         for name, value in tree_flatten(model.parameters())}
                state.update({PREFIX + "mean": mean, PREFIX + "scale": scale})
                _save(original | state, checkpoint, False)
            history.append({"epoch": epoch, "development_rmse_mps": score})
            print(json.dumps(history[-1]), flush=True)
    model = StageAModel.load(checkpoint, device=mx.cpu).regional
    correction = model.predict(development[0])
    result = _evaluate(development[1], development[2], development[1] + correction[:, None])
    logits = x_dev @ model.weights["router.weight"].T + model.weights["router.bias"]
    routes = np.argpartition(-logits, kth=1, axis=1)[:, :2]
    result.update({
        "audit": audit, "history": history,
        "validation_layers": len(correction), "active_nonzero_layers": int(np.count_nonzero(correction)),
        "regional_parameters": sum(value.size for name, value in model.weights.items() if name not in {"mean", "scale"}),
        "weight_bytes": checkpoint.stat().st_size, "expert_counts": np.bincount(routes.ravel(), minlength=6).tolist(),
    })
    (output / "development.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description="从隔离样本训练阶段 A 的区域风模型")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--train-worlds", type=int, default=72)
    parser.add_argument("--dev-worlds", type=int, default=24)
    parser.add_argument("--passes", type=int, default=8)
    parser.add_argument("--width", type=int, default=352)
    parser.add_argument("--epochs", type=int, default=18)
    args = parser.parse_args()
    train(args.source, args.output, train_worlds=args.train_worlds, dev_worlds=args.dev_worlds,
          passes=args.passes, width=args.width, epochs=args.epochs)


if __name__ == "__main__":
    main()
