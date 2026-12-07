"""训练 S2 阶段 C 的首个接触传热候选。"""

import argparse
import json
from functools import partial
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from mlx.utils import tree_flatten
from safetensors.numpy import save_file

from worldmodel.ml.contact_data import ContactTraces, contact_traces, supplemental_contacts
from worldmodel.ml.datasets import AuditedDataset, fit_normalizer
from worldmodel.ml.model_stage_c import CHANNEL_SCALE, MODEL_FORMAT, STATE_FIELDS, ContactModel, _features

WINDOW_BATCH = 48
STEP_BATCH = 256


def _fields(traces):
    return traces.environment, traces.prior, traces.target, traces.steam, traces.air_delta


def _normalized_error(values, steam, expected, target_steam):
    scale = mx.array(CHANNEL_SCALE)
    error = mx.concatenate((values - expected, (steam - target_steam)[:, None]), axis=-1) / scale
    absolute = mx.abs(error)
    discrepancy = mx.where(absolute < 1., .5 * error.square(), absolute - .5).mean(axis=-1)
    # 独立看待老师没有产汽的样本，防止大事件在总误差中掩盖小的虚假蒸汽。
    false_vapor = (target_steam <= 0.) & (steam > 0.)
    return discrepancy + .18 * mx.where(false_vapor, steam / CHANNEL_SCALE[-1], 0.)


def _world_route_penalty(logits, indices, active):
    experts = logits.shape[-1]
    selected = (indices[..., None] == mx.arange(experts)).mean(axis=1)
    soft = mx.softmax(logits, axis=1)
    # 前向衡量实际选中的专家，反向用软概率给欠用专家提供学习信号。
    assignment = soft + mx.stop_gradient(selected - soft)
    use = (assignment * active[:, None]).sum(axis=0) / mx.maximum(active.sum(), 1)
    return experts * (use - 1. / experts).square().sum() * (active.sum() > 0)


def _routing_loss(model, environment, state, indices, active):
    features = (_features(environment, state, mx) - model.mean) / model.scale
    return _world_route_penalty(model.network.router(features), indices, active)


def _one_step(model, environment, prior, target, steam, air_delta, weight, world, *, world_balance):
    future, vapor, indices, balance, air = model.forward(environment, prior, training=True)
    errors = _normalized_error(future, vapor, target, steam)
    errors += .55 * mx.abs(air - air_delta)
    loss = (errors * weight).sum() / weight.sum() + .01 * balance
    if world_balance:
        loss += world_balance * _routing_loss(model, environment, prior, indices, world)
    return loss


def _rollout(model, environment, prior, target, steam, air_delta, mask, weight, world, *, world_balance):
    state = prior[:, 0]
    losses = mx.zeros((len(state),))
    for tick in range(environment.shape[1]):
        future, vapor, indices, balance, _ = model.forward(
            environment[:, tick], state, training=True, mask=mask[:, tick],
        )
        errors = _normalized_error(future, vapor, target[:, tick], steam[:, tick])
        # 保持单体对空气换热的监督，避免连续训练为了追温度抵消热交换的两部分。
        _, _, _, _, air = model.forward(environment[:, tick], prior[:, tick], training=True)
        errors += .55 * mx.abs(air - air_delta[:, tick])
        regularizer = .012 * balance
        if world_balance:
            regularizer += world_balance * _routing_loss(
                model, environment[:, tick], state, indices, mask[:, tick] & world,
            )
        losses += (errors + regularizer) * mask[:, tick]
        if tick + 1 < environment.shape[1]:
            # 只反馈此子模块负责的状态误差，火线等其余阶段变化从老师轨迹取得。
            state = prior[:, tick + 1] + (future - target[:, tick])
    return (losses * weight).sum() / (mask * weight[:, None]).sum()


def _train_epoch(model, optimizer, traces: ContactTraces, indices, *, rolled, world_rows, world_balance):
    fields = _fields(traces)
    width = WINDOW_BATCH if rolled else STEP_BATCH
    objective = partial(_rollout if rolled else _one_step, world_balance=world_balance)
    loss = nn.value_and_grad(model.network, objective)
    total = 0.
    for offset in range(0, len(indices), width):
        selection = indices[offset:offset + width]
        if rolled:
            batch = tuple(mx.array(values[selection]) for values in (*fields, traces.valid, traces.weight))
            world = selection < world_rows
        else:
            rows, ticks = selection.T
            batch = (*[mx.array(values[rows, ticks]) for values in fields], mx.array(traces.weight[rows]))
            world = rows < world_rows
        value, gradients = loss(model, *batch, mx.array(world))
        optimizer.update(model.network, gradients)
        mx.eval(value, model.network.parameters(), optimizer.state)
        total += value.item() * len(selection)
    return total / len(indices)


def assess(model, traces, *, baseline=None, rolled=False):
    fields = {name: [] for name in (*STATE_FIELDS, "steam")}
    by_case = {}
    active_errors = {name: [] for name in fields}
    routes = {}
    for start in range(0, len(traces.valid), STEP_BATCH):
        window = slice(start, start + STEP_BATCH)
        environment, prior, expected, target_steam = (values[window] for values in _fields(traces)[:4])
        valid = traces.valid[window]
        labels = np.asarray(traces.scenarios[window])
        state = prior[:, 0]
        for tick in range(environment.shape[1]):
            mask = valid[:, tick]
            if not mask.any():
                continue
            before = state[mask] if rolled else prior[mask, tick]
            if baseline == "identity":
                future, steam, indices = before, np.zeros(len(before)), None
            else:
                future, steam, indices, _, _ = model.forward(mx.array(environment[mask, tick]), mx.array(before))
                mx.eval(future, steam, indices)
                future, steam, indices = np.array(future), np.array(steam), np.array(indices)
            actual = np.column_stack((future, steam))
            target = np.column_stack((expected[mask, tick], target_steam[mask, tick]))
            error = np.abs(actual - target)
            change = np.abs(target - np.column_stack((prior[mask, tick], np.zeros(len(before)))))
            for index, (name, errors) in enumerate(zip(fields, error.T, strict=True)):
                fields[name].extend(errors)
                active_errors[name].extend(errors[change[:, index] > CHANNEL_SCALE[index] * .005])
            for name in set(labels[mask]):
                matched = labels[mask] == name
                by_case.setdefault(name, []).extend(error[matched].tolist())
                if indices is not None:
                    count = np.bincount(indices[matched].ravel(), minlength=model.network.experts)
                    routes[name] = routes.get(name, 0) + count
            if rolled and tick + 1 < environment.shape[1]:
                state = prior[:, tick + 1].copy()
                state[mask] += future - expected[mask, tick]
    names = tuple(fields)
    metrics = {name: float(np.mean(values, dtype=np.float64)) for name, values in fields.items()}
    return {
        "mae": metrics,
        "active_mae": {name: float(np.mean(values, dtype=np.float64)) if values else None
                       for name, values in active_errors.items()},
        "active_counts": {name: len(values) for name, values in active_errors.items()},
        "by_scenario": {
            name: dict(zip(names, np.mean(errors, axis=0).tolist(), strict=True))
            for name, errors in sorted(by_case.items())
        },
        "routes": {name: counts.tolist() for name, counts in sorted(routes.items())},
        "normalized_mae": float(np.mean([value / scale for value, scale in zip(
            metrics.values(), CHANNEL_SCALE, strict=True,
        )])),
        "frames": len(fields["wetness"]),
    }


def save_checkpoint(model, path):
    weights = {
        name: np.array(value.astype(mx.float16))
        for name, value in tree_flatten(model.network.parameters())
    }
    weights["input_mean"] = np.array(model.mean)
    weights["input_scale"] = np.array(model.scale)
    with NamedTemporaryFile(dir=path.parent, suffix=".safetensors", delete=False) as temporary:
        staging = Path(temporary.name)
    try:
        save_file(weights, staging, metadata={
            "format": MODEL_FORMAT,
            "width": str(model.width),
        })
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def _combine(left, right):
    horizon = max(left.valid.shape[1], right.valid.shape[1])

    def combine(first, second):
        def pad(data):
            return np.pad(data, [(0, 0), (0, horizon - data.shape[1])] + [(0, 0)] * (data.ndim - 2))
        return np.concatenate((pad(first), pad(second)), axis=0)

    return ContactTraces(
        *(combine(a, b) for a, b in zip(_fields(left), _fields(right), strict=True)),
        combine(left.valid, right.valid), np.concatenate((left.weight, right.weight)),
        left.scenarios + right.scenarios,
    )


def train(manifests, output, *, epochs, rollout_epochs, width, device, seed, bench_count,
          initialize_from=None, world_balance=0.):
    if output.exists():
        raise FileExistsError(f"训练输出目录已存在：{output}")
    if min(epochs, rollout_epochs, width, bench_count) < 1:
        raise ValueError("训练轮数、回卷轮数和专家宽度都必须为正数")
    if not isfinite(world_balance) or world_balance < 0.:
        raise ValueError("路由均衡强度必须是非负有限值")
    source = ContactModel.load(initialize_from, device=mx.cpu) if initialize_from is not None else None
    if source is not None and source.width != width:
        raise ValueError("初始权重与指定专家宽度不一致")
    dataset = AuditedDataset(manifests)
    print(json.dumps(dataset.audit, ensure_ascii=False), flush=True)
    training = contact_traces(dataset, "training")
    development = contact_traces(dataset, "development")
    bench, audit = supplemental_contacts(
        training_count=bench_count, development_count=max(256, bench_count // 4), primary=dataset,
    )
    print(json.dumps({"supplemental_audit": audit, "formal_sequences": len(training.valid)}, ensure_ascii=False),
          flush=True)
    fitting = _combine(training, bench["training"])
    if source is None:
        mean, scale = fit_normalizer(_features(fitting.environment[fitting.valid], fitting.prior[fitting.valid], np))
    else:
        mean, scale = np.array(source.mean), np.array(source.scale)
    rng = np.random.default_rng(seed)
    output.mkdir(parents=True)
    with mx.stream(device):
        mx.random.seed(seed)
        model = ContactModel(mean, scale, width=width, device=device)
        if source is not None:
            model.network.update(source.network.parameters())
        baseline = assess(model, development, baseline="identity")
        replay_baseline = assess(model, development, baseline="identity", rolled=True)
        print(json.dumps({"control": "identity", "baseline": baseline["mae"],
                          "rollout_baseline": replay_baseline["mae"]}), flush=True)
        optimizer = optim.AdamW(learning_rate=3e-4)
        single_indices = np.argwhere(fitting.valid)
        rollout_rows = np.flatnonzero(fitting.valid.sum(axis=1) > 1)
        history = []
        best_single = best_rollout = float("inf")
        single_state = None
        for epoch in range(epochs + rollout_epochs):
            rolled = epoch >= epochs
            if epoch == epochs:
                model.network.update(single_state)
                save_checkpoint(model, output / "contact-c-single.safetensors")
                optimizer = optim.AdamW(learning_rate=7e-5)
            indices = rollout_rows if rolled else single_indices
            loss = _train_epoch(model, optimizer, fitting, rng.permutation(indices), rolled=rolled,
                                world_rows=len(training.valid), world_balance=world_balance)
            assessment = assess(model, development, rolled=rolled)
            bench_score = assess(model, bench["development"], rolled=rolled)["normalized_mae"]
            counts = np.sum(list(assessment["routes"].values()), axis=0)
            shares = counts / counts.sum()
            spread = float(shares.max() - shares.min())
            score = .6 * assessment["normalized_mae"] + .4 * bench_score + world_balance * spread
            entry = {"epoch": epoch + 1, "mode": "rollout" if rolled else "single",
                     "train_loss": loss, "development": score,
                     "world": assessment["normalized_mae"], "bench": bench_score,
                     "world_route_shares": shares.tolist()}
            history.append(entry)
            print(json.dumps(entry), flush=True)
            if not rolled and score < best_single:
                best_single = score
                single_state = model.network.parameters()
                mx.eval(single_state)
            if rolled and score < best_rollout:
                best_rollout = score
                rollout_state = model.network.parameters()
                mx.eval(rollout_state)
        model.network.update(rollout_state)
        checkpoint = output / "contact-c.safetensors"
        save_checkpoint(model, checkpoint)
        deployed = ContactModel.load(checkpoint, device=device)
        report = {
            "audit": dataset.audit,
            "seed": seed,
            "width": width,
            "format": MODEL_FORMAT,
            "initialize_from": str(initialize_from) if initialize_from is not None else None,
            "world_balance": world_balance,
            "baseline_type": "identity",
            "supplemental_audit": audit,
            "bench_training_sequences": len(bench["training"].valid),
            "bench_development_sequences": len(bench["development"].valid),
            "bench_one_step": assess(deployed, bench["development"]),
            "bench_rollout": assess(deployed, bench["development"], rolled=True),
            "bench_baseline": assess(deployed, bench["development"], baseline="identity"),
            "bench_rollout_baseline": assess(deployed, bench["development"], baseline="identity", rolled=True),
            "parameter_count": sum(value.size for _, value in tree_flatten(model.network.parameters())),
            "training_sequences": len(training.valid),
            "development_sequences": len(development.valid),
            "baseline": baseline,
            "rollout_baseline": replay_baseline,
            "one_step": assess(deployed, development),
            "rollout": assess(deployed, development, rolled=True),
            "epochs": history,
        }
        report["learned_channels"] = {
            name: all(
                report[trained]["mae"][name] < report[control]["mae"][name]
                for trained, control in (
                    ("one_step", "baseline"), ("rollout", "rollout_baseline"),
                    ("bench_one_step", "bench_baseline"), ("bench_rollout", "bench_rollout_baseline"),
                )
            )
            for name in (*STATE_FIELDS, "steam")
        }
        (output / "training.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description="训练阶段 C 实体湿热接触候选")
    parser.add_argument("manifests", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=16)
    parser.add_argument("--rollout-epochs", type=int, default=4)
    parser.add_argument("--width", type=int, default=64)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--bench-count", type=int, default=28_000)
    parser.add_argument("--initialize-from", type=Path, help="从已有同结构接触模型继续训练")
    parser.add_argument("--world-balance", type=float, default=0.,
                        help="真实世界训练轨迹的附加路由均衡强度")
    parser.add_argument("--device", choices=("cpu", "gpu"), default="gpu")
    args = parser.parse_args()
    train(args.manifests, args.output, epochs=args.epochs, rollout_epochs=args.rollout_epochs,
          width=args.width, device=getattr(mx, args.device), seed=args.seed, bench_count=args.bench_count,
          initialize_from=args.initialize_from, world_balance=args.world_balance)


if __name__ == "__main__":
    main()
