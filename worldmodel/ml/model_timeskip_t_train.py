"""训练离屏终态和连续快进一致性。"""

import argparse
import json
from pathlib import Path
from time import perf_counter_ns

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from safetensors.numpy import load_file, save_file

from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.ml.model_timeskip_t import (
    ENTITY_FIELDS, ENTITY_SCALES, FORMAT, MAX_NETWORK_WIDTH, SURFACE_FIELDS, SURFACE_SCALES,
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


def _initialize_capacity(tensors, *, surface_only=False):
    return {name: tensor for name, tensor in tensors.items()
            if name == "climate" or name.startswith(("passive.", "wet."))
            or (surface_only and name.startswith(("entity.", "burn.")))}


def _inherit(net, source, kind):
    first, middle, last = net.first, net.second, net.third
    previous = source[f"{kind}.0.bias"].size
    if previous > first.bias.size:
        raise ValueError("扩容后的网络宽度不能小于原网络")
    for index, layer in enumerate((first, middle, last)):
        weight = np.array(layer.weight)
        bias = np.array(layer.bias)
        former = source[f"{kind}.{index}.weight"]
        if index == 1:
            weight[:previous, previous:] = 0.
        elif index == 2:
            weight[:, previous:] = 0.
        weight[:former.shape[0], :former.shape[1]] = former
        bias[:former.shape[0]] = source[f"{kind}.{index}.bias"]
        layer.weight, layer.bias = mx.array(weight), mx.array(bias)


def _fit(kind, train, dev, width, epochs, rng, *, source=None, focused=False):
    x = encode(train.initial, train.full_condition, train.ticks, np)
    mean, std = fit_normalizer(x)
    net = Predictor(x.shape[1], train.initial.shape[1], width)
    if source is not None:
        mean, std = (source[f"{kind}.{key}"] for key in ("mean", "scale"))
        _inherit(net, source, kind)
    scale = mx.array(ENTITY_SCALES if kind == "entity" else SURFACE_SCALES)
    center, std_device = mx.array(mean), mx.array(std)
    optimizer = optim.Adam(learning_rate=.00035 if source is not None else .0014)
    emphasis = 1.
    if focused:
        emphasis = mx.array([1., 1., 1.5, 1., 4., 1., 1., 1.5] if kind == "entity" else [1., 4., 1.])

    def raw(state, condition, ticks):
        return net((encode(state, condition, ticks, mx) - center) / std_device) * scale

    def advance(state, cond, ticks):
        return project(state, cond, raw(state, cond, ticks), ticks, kind, mx)

    def discrepancy(first, second):
        delta = mx.abs((first - second) / scale)
        return mx.mean(emphasis * mx.where(delta < .3, delta.square() / .6, delta - .15))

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
        semigroup = focused or epoch >= max(2, epochs // 2)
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

    if kind == "entity":
        spent = (raw.state[:, 7] > .5) & (raw.state[:, 4] > 0.)
        expected_empty = cases.terminal[:, 4] <= 0.
        masks = {"already_burning": spent, "low_fuel": spent & (raw.state[:, 4] <= .2),
                 "burns_out": spent & expected_empty}
    else:
        air = raw.condition[:, 0]
        end_air = air + raw.condition[:, 4]
        wet = raw.condition[:, 2] > 0.
        masks = {"crosses_freezing": wet & ((air < 0.) != (end_air < 0.)),
                 "still_water": wet & (raw.condition[:, 3] == 0.)}
    critical = {name: {"samples": int(mask.sum()), "model_mae": errors(actual[mask], cases.terminal[mask]),
                       "split_mae": errors(joined[mask], cases.terminal[mask]),
                       "zero_mae": errors(zeros[mask], cases.terminal[mask])}
                for name, mask in masks.items() if mask.any()}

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
    return {"samples": len(cases.initial), "model_mae": errors(actual, cases.terminal), "critical": critical,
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


def train(output, train_count, dev_count, epochs, width, seed, device, *, initialize_from=None, focused=False,
          surface_only=False):
    if not 8 <= width <= MAX_NETWORK_WIDTH or epochs < 2 or min(train_count, dev_count) < 8:
        raise ValueError("离屏模型宽度、训练轮数或试验规模无效")
    if output.exists():
        raise FileExistsError(output)
    if surface_only and initialize_from is None:
        raise ValueError("只训练地表时需要已有的完整离屏权重")
    baseline, source = None, None
    if initialize_from is not None:
        baseline = TimeSkipModel.load(initialize_from)
        source = load_file(initialize_from)
    training, development, audit = build_datasets(train_count, dev_count, focused=focused, surface_only=surface_only)
    print(json.dumps({"source_audit": audit, "sample_cases": [train_count, dev_count]}, ensure_ascii=False), flush=True)
    weights, traces = {}, {}
    rng = np.random.default_rng(seed)
    with mx.stream(device):
        mx.random.seed(seed)
        for kind in training:
            learned, trace = _fit(kind, training[kind], development[kind], width, epochs, rng,
                                  source=source, focused=focused)
            weights.update(learned)
            traces[kind] = trace
    if source is None:
        weights["climate"], climate_report = _fit_climate()
    else:
        weights.update(_initialize_capacity(source, surface_only=surface_only))
        climate_report = {"inherited_from": str(initialize_from)}
    output.mkdir(parents=True)
    file = output / "time-skip.safetensors"
    metadata = {"format": FORMAT}
    if focused or baseline is not None and baseline.warm_ice_guard:
        metadata["surface_ice_guard"] = "warm"
    save_file(weights, file, metadata=metadata)
    model = TimeSkipModel.load(file)
    report = {"isolation": audit, "parameters": model.parameters, "weight_bytes": file.stat().st_size,
              "train_scenes": train_count, "development_scenes": dev_count, "epochs": traces,
              "climate": climate_report, "focused": focused,
              **{key: _check(model, development[key], key) for key in development}}
    if baseline is not None:
        report["baseline"] = {key: _check(baseline, development[key], key) for key in development}
    (output / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"weight_bytes": report["weight_bytes"], "parameters": report["parameters"],
                      **{kind: report[kind]["model_mae"] for kind in development}},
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
    parser.add_argument("--initialize-from", type=Path)
    parser.add_argument("--focused", action="store_true", help="加入低燃料燃烧和近冰点水面的补充轨迹")
    parser.add_argument("--surface-only", action="store_true", help="只训练地表网络，沿用现有实体及环境权重")
    args = parser.parse_args()
    train(args.output, args.training_count, args.development_count, args.epochs, args.width, args.seed,
          getattr(mx, args.device), initialize_from=args.initialize_from, focused=args.focused,
          surface_only=args.surface_only)


if __name__ == "__main__":
    main()
