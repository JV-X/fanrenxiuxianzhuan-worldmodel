"""在独立审计的参考工况上训练受热蒸发候选。"""

import argparse
import json
from pathlib import Path
from time import perf_counter_ns

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from mlx.utils import tree_flatten
from safetensors.numpy import save_file

from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.ml.wet_heat import (
    FORMAT,
    INPUT_DIM,
    MATERIAL_NAMES,
    WetHeatModel,
    _OUTPUT_SCALES,
    _capacity_basis,
    _features,
)
from worldmodel.ml.wet_heat_data import datasets

_FIELDS = ("evaporation", "temperature", "steam", "water_temperature")
_BENCHMARK_BATCH = 512


def _fit_capacity(data):
    visible = data.capacity_targets < 1.
    doses = data.capacity_inputs[visible]
    knots = np.linspace(0., np.log1p(doses.max()), 49, dtype=np.float64)[:-1]
    basis = _capacity_basis(doses, knots)
    # 全部水都蒸干时，观察不到额外热量的蒸发能力。用还可观察的标签拟合。
    # 继续沿用学得的尾段斜率，让上层的水分余量截断负责蒸发饱和。
    weights = np.linalg.lstsq(basis, data.capacity_targets[visible], rcond=None)[0]
    return knots, weights


def _prepare(data, probe):
    capacity = probe._capacity(data.inputs[:, 0])
    features = _features(data.inputs, capacity)
    targets = np.arcsinh(data.targets[:, 1:4] / _OUTPUT_SCALES).astype(np.float32)
    active = data.inputs[:, 0] > 0.
    return features[active], targets[active]


def _model(network, evaporation, center, scale, gain):
    fp16 = {key: np.asarray(value, dtype=np.float16) for key, value in tree_flatten(network.parameters())}
    learned = {key: value.astype(np.float32) for key, value in fp16.items()}
    return WetHeatModel(*evaporation, center, scale, learned, gain), fp16


def _report(model, data):
    active = data.inputs[:, 0] > 0.
    prediction = np.zeros_like(data.targets[:, :4])
    prediction[active] = model.updates(data.inputs[active])
    zero = np.zeros_like(prediction)
    regions = {"all": np.ones(len(data.inputs), dtype=bool)}
    regions.update({category: data.categories == category for category in np.unique(data.categories)})
    per_region = {}
    for label, members in regions.items():
        actual, predicted, baseline = data.targets[members, :4], prediction[members], zero[members]
        per_region[label] = {
            "cases": int(members.sum()),
            "model_mae": dict(zip(_FIELDS, np.mean(abs(actual - predicted), axis=0).tolist(), strict=True)),
            "zero_mae": dict(zip(_FIELDS, np.mean(abs(actual - baseline), axis=0).tolist(), strict=True)),
        }
        if label in ("above_dry_line", "below_dry_line"):
            initial = data.inputs[members, 1]
            expected_dry = initial - actual[:, 0] <= 1e-8
            per_region[label].update({
                "model_correct": int(((initial - predicted[:, 0] <= 1e-8) == expected_dry).sum()),
                "zero_correct": int(((initial - baseline[:, 0] <= 1e-8) == expected_dry).sum()),
            })
    times = []
    for index in np.flatnonzero(active)[:1000]:
        before = perf_counter_ns()
        model.updates(data.inputs[index])
        times.append(perf_counter_ns() - before)
    return {"by_case": per_region, "single_entity_prediction": latency_ms(times)}


def train(output, training_count, development_count, epochs, width, seed):
    if output.exists():
        raise FileExistsError(output)
    if min(training_count, development_count) < 256 or not 1 <= width <= 128 or epochs < 1:
        raise ValueError("湿热制样至少各 256 条，且网络尺寸和训练轮数必须有效")
    splits, audit = datasets(training_count, development_count)
    training, development = splits["training"], splits["development"]
    evaporation = _fit_capacity(training)
    # 热量账本反映材质的温升比例。每类只用训练样本的教师观测拟合。
    gain = np.array([training.targets[training.materials == material, -1].mean()
                     for material in range(len(MATERIAL_NAMES))], dtype=np.float32)
    features, targets = _prepare(training, WetHeatModel(*evaporation, None, None, None))
    center, scale = fit_normalizer(features)
    dev_x, dev_y = _prepare(development, WetHeatModel(*evaporation, None, None, None))
    rng = np.random.default_rng(seed)
    with mx.stream(mx.cpu):
        mx.random.seed(seed)
        network = SparseMoE(INPUT_DIM, len(_OUTPUT_SCALES), width=width)
        optimizer = optim.Adam(learning_rate=1.5e-3)
        x, y = mx.array((features - center) / scale), mx.array(targets)
        dev_x, dev_y = mx.array((dev_x - center) / scale), mx.array(dev_y)

        def loss(model, x_batch, y_batch):
            estimate, _, balance = model(x_batch)
            error = mx.abs(estimate - y_batch)
            return mx.mean(mx.where(error < .2, 2.5 * error.square(), error - .1)) + .006 * balance

        improve = nn.value_and_grad(network, loss)
        best = float("inf")
        history = []
        for epoch in range(epochs):
            indices = rng.permutation(len(x))
            for start in range(0, len(indices), _BENCHMARK_BATCH):
                selection = mx.array(indices[start:start + _BENCHMARK_BATCH])
                _, gradients = improve(network, x[selection], y[selection])
                optimizer.update(network, gradients)
                mx.eval(network.parameters(), optimizer.state)
            validation = float(loss(network, dev_x, dev_y).item())
            if validation < best:
                best = validation
                model, weights = _model(network, evaporation, center, scale, gain)
            history.append(validation)
            print(json.dumps({"epoch": epoch + 1, "development_loss": validation}), flush=True)
    output.mkdir(parents=True)
    weights.update(dict(knots=evaporation[0], evaporation_weights=evaporation[1], gain=gain,
                        input_mean=center, input_scale=scale))
    weights_path = output / "wet-heat.safetensors"
    save_file(weights, weights_path, metadata={"format": FORMAT, "width": str(width), "experts": str(network.experts)})
    report = {
        "data_isolation": audit, "training_count": training_count, "development_count": development_count,
        "best_development_loss": best, "development_history": history,
        "parameters": sum(value.size for key, value in weights.items() if key not in ("input_mean", "input_scale", "knots")),
        "weight_bytes": weights_path.stat().st_size,
        **_report(WetHeatModel.load(weights_path), development),
    }
    (output / "wet-heat.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description="训练实体受热湿热抵消模型")
    parser.add_argument("output", type=Path)
    parser.add_argument("--training-count", type=int, default=18_000)
    parser.add_argument("--development-count", type=int, default=4_000)
    parser.add_argument("--epochs", type=int, default=36)
    parser.add_argument("--width", type=int, default=40)
    parser.add_argument("--seed", type=int, default=21)
    args = parser.parse_args()
    train(args.output, args.training_count, args.development_count, args.epochs, args.width, args.seed)


if __name__ == "__main__":
    main()
