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

from worldmodel.ml.contact_data import (
    DRY_HORIZON, DRY_TARGET, ContactTraces, contact_traces, drying_cases, supplemental_contacts,
)
from worldmodel.ml.datasets import AuditedDataset, fit_normalizer
from worldmodel.ml.model_stage_c import (
    CHANNEL_SCALE, DRYING_FORMAT, DRYING_SCALE, MODEL_FORMAT, STATE_FIELDS, ContactModel, DryingHead, _features,
)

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
    if model.drying is not None:
        weights.update(model.drying.snapshot())
    with NamedTemporaryFile(dir=path.parent, suffix=".safetensors", delete=False) as temporary:
        staging = Path(temporary.name)
    try:
        save_file(weights, staging, metadata={
            "format": DRYING_FORMAT if model.drying is not None else MODEL_FORMAT,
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



def initialize_contact(source, width, rng, device):
    """扩宽已训练专家，复用原输出，并给新增神经元独立的输入特征。"""
    previous = source.width
    if width < previous:
        raise ValueError("继续训练不能缩小专家宽度")
    model = ContactModel(np.array(source.mean), np.array(source.scale), width=width, device=device)
    model.drying = source.drying
    if width == previous:
        model.network.update(source.network.parameters())
        return model

    old = {name: np.array(value, dtype=np.float32)
           for name, value in tree_flatten(source.network.parameters())}
    expanded = {name: np.array(value) for name, value in tree_flatten(model.network.parameters())}
    expanded["encode.weight"][:, :, :previous] = old["encode.weight"]
    expanded["encode.bias"][:, :previous] = old["encode.bias"]
    expanded["hidden.weight"][:, :previous, :previous] = old["hidden.weight"]
    # 原神经元在起点只接收原输入。新神经元接收两组输入，续训会建立回到原输出的连接。
    expanded["hidden.weight"][:, previous:, :previous] = 0.
    expanded["hidden.bias"][:, :previous] = old["hidden.bias"]
    expanded["hidden.bias"][:, previous:] = rng.normal(
        0., .05, size=expanded["hidden.bias"][:, previous:].shape,
    )
    expanded["decode.weight"][:, :previous, :] = old["decode.weight"]
    expanded["decode.weight"][:, previous:, :] = 0.
    for name in ("router.weight", "router.bias", "decode.bias"):
        expanded[name] = old[name]
    model.network.load_weights([(name, mx.array(value)) for name, value in expanded.items()])
    return model


def parameter_count(model):
    return sum(value.size for _, value in tree_flatten(model.network.parameters())) + (
        sum(value.size for _, value in tree_flatten(model.drying.network.parameters()))
        if model.drying is not None else 0
    )


def train(manifests, output, *, epochs, rollout_epochs, width, device, seed, bench_count,
          initialize_from=None, world_balance=0., learning_rate=3e-4, rollout_learning_rate=7e-5):
    if output.exists():
        raise FileExistsError(f"训练输出目录已存在：{output}")
    if min(epochs, rollout_epochs, width, bench_count) < 1:
        raise ValueError("训练轮数、回卷轮数和专家宽度都必须为正数")
    if not isfinite(world_balance) or world_balance < 0.:
        raise ValueError("路由均衡强度必须是非负有限值")
    source = ContactModel.load(initialize_from, device=mx.cpu) if initialize_from is not None else None
    if source is not None and source.width > width:
        raise ValueError("继续训练不能缩小专家宽度")
    if any(not isfinite(rate) or rate <= 0. for rate in (learning_rate, rollout_learning_rate)):
        raise ValueError("训练学习率必须为正有限值")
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
    rng = np.random.default_rng(seed)
    output.mkdir(parents=True)
    with mx.stream(device):
        mx.random.seed(seed)
        if source is None:
            mean, scale = fit_normalizer(_features(fitting.environment[fitting.valid], fitting.prior[fitting.valid], np))
            model = ContactModel(mean, scale, width=width, device=device)
        else:
            model = initialize_contact(source, width, rng, device)
        initial_parameters = None
        if source is not None and width > source.width:
            initial_parameters = dict(tree_flatten(model.network.parameters()))
            mx.eval(initial_parameters)
            save_checkpoint(model, output / "contact-c-expanded-start.safetensors")
        baseline = assess(model, development, baseline="identity")
        replay_baseline = assess(model, development, baseline="identity", rolled=True)
        print(json.dumps({"control": "identity", "baseline": baseline["mae"],
                          "rollout_baseline": replay_baseline["mae"]}), flush=True)
        optimizer = optim.AdamW(learning_rate=learning_rate)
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
                optimizer = optim.AdamW(learning_rate=rollout_learning_rate)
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
            "format": DRYING_FORMAT if deployed.drying is not None else MODEL_FORMAT,
            "source_width": source.width if source is not None else None,
            "learning_rate": learning_rate,
            "rollout_learning_rate": rollout_learning_rate,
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
            "parameter_count": parameter_count(model),
            "training_sequences": len(training.valid),
            "development_sequences": len(development.valid),
            "baseline": baseline,
            "rollout_baseline": replay_baseline,
            "one_step": assess(deployed, development),
            "rollout": assess(deployed, development, rolled=True),
            "epochs": history,
        }
        if initial_parameters is not None:
            report["expansion_training"] = {
                name: {"changed_elements": int(np.count_nonzero(
                    np.array(value, dtype=np.float16) != np.array(initial_parameters[name], dtype=np.float16)
                )), "elements": value.size}
                for name, value in tree_flatten(deployed.network.parameters())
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



def _drying_examples(cases):
    features, targets = [], []
    for case in cases:
        # 同时观察刚入场、持续晾干及临近干透的状态，无需把所有长轨迹放入反向传播。
        end = case.first_dry if case.first_dry is not None else len(case.states) - 1
        steps = np.unique(np.linspace(0, end - 1, 48, dtype=int))
        prior = case.states[steps]
        environment = np.broadcast_to(case.environment, (len(steps), len(case.environment)))
        features.append(_features(environment, prior, np))
        targets.append(prior[:, 0] - case.states[steps + 1, 0])
    return np.concatenate(features), np.concatenate(targets)


def evaluate_drying(model, cases):
    """逐步使用部署模型推进接触，读取首次接近干透的世界步。"""
    environment = np.stack([case.environment for case in cases])
    state = np.stack([case.initial for case in cases])
    initial = state[:, 0].copy()
    first_dry = np.full(len(state), -1)
    watch = np.ones(len(state), dtype=bool)
    if model is not None:
        for tick in range(1, DRY_HORIZON + 1):
            if not watch.any():
                break
            state[watch], _ = model.predict(environment[watch], state[watch])
            crossed = watch & (state[:, 0] <= DRY_TARGET)
            first_dry[crossed] = tick
            watch[crossed] = False
    refs = [case.first_dry for case in cases]
    paired = [(reference, observed) for reference, observed in zip(refs, first_dry, strict=True)
              if reference is not None and observed >= 0]
    return {
        "cases": len(cases), "reference_dried": sum(step is not None for step in refs),
        "candidate_dried": int((first_dry >= 0).sum()), "threshold": DRY_TARGET, "horizon": DRY_HORIZON,
        "paired_cases": len(paired),
        "median_absolute_steps": float(np.median([abs(a - b) for a, b in paired])) if paired else None,
        "median_relative_time_error": float(np.median([abs(a-b) / a for a, b in paired])) if paired else None,
        "trajectories": [
            {"seed": case.seed, "material": case.material, "reference_first_dry": case.first_dry,
             "candidate_first_dry": int(tick) if tick >= 0 else None,
             "initial_wetness": float(initial[i]), "last_wetness": float(state[i, 0])}
            for i, (case, tick) in enumerate(zip(cases, first_dry, strict=True))
        ],
    }


def _fit_drying(training, development, *, epochs, seed):
    fit, expected = _drying_examples(training)
    held, target = _drying_examples(development)
    head = DryingHead(*fit_normalizer(fit))
    optimizer = optim.Adam(learning_rate=.002)
    rng = np.random.default_rng(seed)

    def loss(inputs, truth):
        estimate = head.forward(inputs)
        difference = (estimate - truth) / mx.maximum(truth, .15 * DRYING_SCALE)
        return difference.square().mean()

    grad = nn.value_and_grad(head.network, loss)
    dev_array, target_array = mx.array(held), mx.array(target)
    best = float("inf")
    history = []
    for epoch in range(epochs):
        order = rng.permutation(len(fit))
        for start in range(0, len(order), STEP_BATCH):
            selection = order[start:start + STEP_BATCH]
            _, gradient = grad(mx.array(fit[selection]), mx.array(expected[selection]))
            optimizer.update(head.network, gradient)
            mx.eval(head.network.parameters(), optimizer.state)
        score = loss(dev_array, target_array).item()
        history.append(score)
        if score < best:
            best = score
            best_parameters = head.network.parameters()
            mx.eval(best_parameters)
        print(json.dumps({"drying_epoch": epoch + 1, "development_relative_mse": score}), flush=True)
    head.network.update(best_parameters)
    return head, history


def train_drying(manifests, output, *, initialize_from, case_count, bench_count, epochs, device, seed):
    if output.exists():
        raise FileExistsError(f"训练输出目录已存在：{output}")
    if initialize_from is None or epochs < 1 or bench_count < 1:
        raise ValueError("晾干补训需要原接触权重、正数训练轮数和补充样本数")
    dataset = AuditedDataset(manifests)
    cases, audit = drying_cases(training_count=case_count, development_count=max(48, case_count // 4),
                                primary=dataset)
    output.mkdir(parents=True)
    print(json.dumps({"audit": audit, "training_trajectories": len(cases["training"]),
                      "development_trajectories": len(cases["development"])}), flush=True)
    with mx.stream(device):
        mx.random.seed(seed)
        model = ContactModel.load(initialize_from, device=device)
        model.drying, history = _fit_drying(cases["training"], cases["development"], epochs=epochs, seed=seed)
        checkpoint = output / "contact-c.safetensors"
        save_checkpoint(model, checkpoint)

    # 独立计时开发采用与实时服务默认配置相同的 CPU 预测。
    previous = ContactModel.load(initialize_from, device=mx.cpu)
    deployed = ContactModel.load(checkpoint, device=mx.cpu)
    development = contact_traces(dataset, "development")
    bench, bench_audit = supplemental_contacts(training_count=16, development_count=bench_count, primary=dataset)
    report = {
        "format": DRYING_FORMAT, "initialize_from": str(initialize_from), "seed": seed,
        "drying_audit": audit, "formal_audit": dataset.audit, "bench_audit": bench_audit, "history": history,
        "drying": {
            "candidate": evaluate_drying(deployed, cases["development"]),
            "previous": evaluate_drying(previous, cases["development"]),
            "zero": evaluate_drying(None, cases["development"]),
        },
        "channels": {},
    }
    with mx.stream(mx.cpu):
        for scope, traces in (("formal", development), ("bench", bench["development"])):
            report["channels"][scope] = {
                mode: {
                    "candidate": assess(deployed, traces, rolled=rolled),
                    "previous": assess(previous, traces, rolled=rolled),
                    "zero": assess(deployed, traces, baseline="identity", rolled=rolled),
                }
                for mode, rolled in (("one_step", False), ("rollout", True))
            }
    report["learned_channels"] = {
        name: all(
            evidence["candidate"]["active_mae"][name] < evidence["zero"]["active_mae"][name]
            for scope in report["channels"].values() for evidence in scope.values()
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
    parser.add_argument("--initialize-from", type=Path, help="从已有接触模型继续训练，支持扩宽并保留晾干头")
    parser.add_argument("--learning-rate", type=float, default=3e-4)
    parser.add_argument("--rollout-learning-rate", type=float, default=7e-5)
    parser.add_argument("--world-balance", type=float, default=0.,
                        help="真实世界训练轨迹的附加路由均衡强度")
    parser.add_argument("--drying-trajectories", type=int, metavar="COUNT",
                        help="保留既有接触模型并单独学习无来水长轨迹")
    parser.add_argument("--device", choices=("cpu", "gpu"), default="gpu")
    args = parser.parse_args()
    if args.drying_trajectories is not None:
        train_drying(args.manifests, args.output, initialize_from=args.initialize_from,
                     case_count=args.drying_trajectories, bench_count=args.bench_count, epochs=args.epochs,
                     device=getattr(mx, args.device), seed=args.seed)
        return
    train(args.manifests, args.output, epochs=args.epochs, rollout_epochs=args.rollout_epochs,
          width=args.width, device=getattr(mx, args.device), seed=args.seed, bench_count=args.bench_count,
          initialize_from=args.initialize_from, world_balance=args.world_balance,
          learning_rate=args.learning_rate, rollout_learning_rate=args.rollout_learning_rate)


if __name__ == "__main__":
    main()
