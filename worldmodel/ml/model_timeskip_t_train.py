"""训练离屏终态和连续快进一致性。"""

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
from worldmodel.ml.model_timeskip_t import (
    ENTITY_FIELDS, ENTITY_SCALES, FORMAT, SURFACE_FIELDS, SURFACE_SCALES,
    TimeInput, TimeSkipModel, encode, project,
)
from worldmodel.ml.model_timeskip_t_data import build_datasets, climate_samples


class Predictor(nn.Module):
    def __init__(self, inputs, outputs, width):
        super().__init__()
        self.first = nn.Linear(inputs, width)
        self.second = nn.Linear(width, width)
        self.third = nn.Linear(width, outputs)

    def __call__(self, features):
        return self.third(nn.silu(self.second(nn.silu(self.first(features)))))


def _fit(kind, train, dev, width, epochs, rng):
    x = encode(train.initial, train.full_condition, train.ticks, np)
    mean, std = fit_normalizer(x)
    net = Predictor(x.shape[1], train.initial.shape[1], width)
    scale = mx.array(ENTITY_SCALES if kind == "entity" else SURFACE_SCALES)
    center, std_device = mx.array(mean), mx.array(std)
    optimizer = optim.Adam(learning_rate=.0014)

    def raw(state, condition, ticks):
        return net((encode(state, condition, ticks, mx) - center) / std_device) * scale

    def advance(state, cond, ticks):
        return project(state, cond, raw(state, cond, ticks), ticks, kind, mx)

    def discrepancy(first, second):
        delta = mx.abs((first - second) / scale)
        return mx.mean(mx.where(delta < .3, delta.square() / .6, delta - .15))

    def loss(initial, mid, terminal, conditions, first, second, ticks, split, rollout):
        # 端点直接监督保留正确方向的梯度。连推则使用运行时值域。
        one = initial + raw(initial, conditions, ticks)
        half = initial + raw(initial, first, split)
        end = mid + raw(mid, second, ticks - split)
        errors = discrepancy(one, terminal) + .35 * (discrepancy(half, mid) + discrepancy(end, terminal))
        if rollout:
            combined = advance(advance(initial, first, split), second, ticks - split)
            errors += .3 * (discrepancy(combined, terminal) + discrepancy(combined, one))
        return errors

    update = nn.value_and_grad(net, loss)
    fields = ("initial", "middle", "terminal", "full_condition", "first_condition", "second_condition",
              "ticks", "split_ticks")
    training = tuple(mx.array(getattr(train, name)) for name in fields)
    development = tuple(mx.array(getattr(dev, name)) for name in fields)
    best = float("inf")
    best_tensors = None
    trace = []
    for epoch in range(1, epochs + 1):
        perm = rng.permutation(len(train.initial))
        semigroup = epoch >= max(2, epochs // 2)
        for start in range(0, len(perm), 192):
            rows = mx.array(perm[start:start + 192])
            _, grads = update(*(values[rows] for values in training), semigroup)
            optimizer.update(net, grads)
            mx.eval(net.parameters(), optimizer.state)
        error = float(loss(*development, True).item())
        trace.append({"epoch": epoch, "development_loss": error, "semigroup": semigroup})
        if error < best:
            best = error
            best_tensors = {
                f"{kind}.{index}.{part}": np.asarray(getattr(layer, part), dtype=np.float16)
                for index, layer in enumerate((net.first, net.second, net.third)) for part in ("weight", "bias")
            }
        if epoch == 1 or epoch % 10 == 0 or epoch == epochs:
            print(json.dumps({"task": kind, **trace[-1]}, ensure_ascii=False), flush=True)
    return best_tensors | {f"{kind}.mean": mean, f"{kind}.scale": std}, trace


def _check(model, cases, kind):
    net = model.entities if kind == "entity" else model.surfaces
    fields = ENTITY_FIELDS if kind == "entity" else SURFACE_FIELDS
    raw = TimeInput(cases.initial, cases.full_condition, cases.ticks)
    actual = model._predict(net, raw, kind)
    half = model._predict(net, TimeInput(cases.initial, cases.first_condition, cases.split_ticks), kind)
    joined = model._predict(net, TimeInput(half, cases.second_condition, cases.ticks - cases.split_ticks), kind)
    zeros = project(raw.state, raw.condition, np.zeros_like(raw.state), raw.ticks, kind, np)

    def errors(left, right):
        return dict(zip(fields, np.mean(abs(left - right), axis=0).tolist(), strict=True))

    by_duration = {}
    for seconds in (0., 30., 120., 300., 600.):
        mask = (cases.ticks == seconds * 24) if seconds else cases.ticks < 30 * 24
        if mask.any():
            by_duration[str(seconds)] = {"samples": int(mask.sum()), "model_mae": errors(actual[mask], cases.terminal[mask]),
                                         "zero_mae": errors(zeros[mask], cases.terminal[mask])}
    times = []
    for row in range(min(len(cases.initial), 1000)):
        sl = slice(row, row + 1)
        sample = TimeInput(raw.state[sl], raw.condition[sl], raw.ticks[sl])
        before = perf_counter_ns()
        model._predict(net, sample, kind)
        times.append(perf_counter_ns() - before)
    return {"samples": len(cases.initial), "model_mae": errors(actual, cases.terminal),
            "zero_mae": errors(zeros, cases.terminal), "split_mae": errors(joined, cases.terminal),
            "direct_vs_split_mae": errors(actual, joined), "by_duration": by_duration,
            "single_input_latency": latency_ms(times)}


def _fit_climate():
    samples, audit = climate_samples()
    inputs, target = samples["training"]
    weights = np.linalg.lstsq(inputs, target, rcond=1e-5)[0].astype(np.float16)
    dev_input, dev_target = samples["development"]
    error = abs(dev_input @ weights.astype(float) - dev_target)
    return weights, {"audit": audit, "model_mae": float(error.mean()), "zero_mae": float(abs(dev_target).mean()),
                     "p99_c": float(np.quantile(error, .99))}


def train(output, train_count, dev_count, epochs, width, seed, device):
    if not 8 <= width <= 512 or epochs < 2 or min(train_count, dev_count) < 8:
        raise ValueError("离屏模型宽度、训练轮数或试验规模无效")
    if output.exists():
        raise FileExistsError(output)
    training, development, audit = build_datasets(train_count, dev_count)
    print(json.dumps({"source_audit": audit, "sample_cases": [train_count, dev_count]}, ensure_ascii=False), flush=True)
    weights, traces = {}, {}
    rng = np.random.default_rng(seed)
    with mx.stream(device):
        mx.random.seed(seed)
        for kind in ("entity", "surface"):
            learned, trace = _fit(kind, training[kind], development[kind], width, epochs, rng)
            weights.update(learned)
            traces[kind] = trace
    weights["climate"], climate_report = _fit_climate()
    output.mkdir(parents=True)
    file = output / "time-skip.safetensors"
    save_file(weights, file, metadata={"format": FORMAT})
    model = TimeSkipModel.load(file)
    report = {"isolation": audit, "parameters": model.parameters, "weight_bytes": file.stat().st_size,
              "train_scenes": train_count, "development_scenes": dev_count, "epochs": traces,
              "climate": climate_report,
              **{key: _check(model, development[key], key) for key in development}}
    (output / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"weight_bytes": report["weight_bytes"], "parameters": report["parameters"],
                      "entity": report["entity"]["model_mae"], "surface": report["surface"]["model_mae"]},
                      ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description="训练 TimeSkip-T 终态与连续快进一致性")
    parser.add_argument("output", type=Path)
    parser.add_argument("--training-count", type=int, default=1800)
    parser.add_argument("--development-count", type=int, default=560)
    parser.add_argument("--epochs", type=int, default=70)
    parser.add_argument("--width", type=int, default=128)
    parser.add_argument("--seed", type=int, default=33)
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    args = parser.parse_args()
    train(args.output, args.training_count, args.development_count, args.epochs, args.width, args.seed,
          getattr(mx, args.device))


if __name__ == "__main__":
    main()
