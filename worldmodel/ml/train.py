"""训练 S2 阶段 C 的首个接触传热候选。"""

import argparse
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from mlx.utils import tree_flatten
from safetensors.numpy import save_file

from worldmodel.ml.contact_data import ContactTraces, contact_traces
from worldmodel.ml.datasets import AuditedDataset, fit_normalizer
from worldmodel.ml.model_stage_c import CHANNEL_SCALE, MODEL_FORMATS, STATE_FIELDS, ContactModel

WINDOW_BATCH = 48
STEP_BATCH = 256


def _fields(traces):
    return traces.environment, traces.prior, traces.target, traces.steam


def _normalized_error(values, steam, expected, target_steam):
    scale = mx.array(CHANNEL_SCALE)
    error = mx.concatenate((values - expected, (steam - target_steam)[:, None]), axis=-1) / scale
    absolute = mx.abs(error)
    return mx.where(absolute < 1., .5 * error.square(), absolute - .5).mean(axis=-1)


def _one_step(model, environment, prior, target, steam, weight):
    future, vapor, _, balance = model.forward(environment, prior, training=True)
    errors = _normalized_error(future, vapor, target, steam)
    return (errors * weight).sum() / weight.sum() + .012 * balance


def _rollout(model, environment, prior, target, steam, mask, weight):
    state = prior[:, 0]
    losses = mx.zeros((len(state),))
    for tick in range(environment.shape[1]):
        future, vapor, _, balance = model.forward(environment[:, tick], state, training=True, mask=mask[:, tick])
        errors = _normalized_error(future, vapor, target[:, tick], steam[:, tick])
        losses += (errors + .012 * balance) * mask[:, tick]
        if tick + 1 < environment.shape[1]:
            # 只反馈此子模块负责的状态误差，火线等其余阶段变化从老师轨迹取得。
            state = prior[:, tick + 1] + (future - target[:, tick])
    return (losses * weight).sum() / (mask * weight[:, None]).sum()


def _train_epoch(model, optimizer, traces: ContactTraces, indices, *, rolled):
    fields = _fields(traces)
    width = WINDOW_BATCH if rolled else STEP_BATCH
    loss = nn.value_and_grad(model.network, _rollout if rolled else _one_step)
    total = 0.
    for offset in range(0, len(indices), width):
        selection = indices[offset:offset + width]
        if rolled:
            batch = tuple(mx.array(values[selection]) for values in (*fields, traces.valid, traces.weight))
        else:
            rows, ticks = selection.T
            batch = (*[mx.array(values[rows, ticks]) for values in fields], mx.array(traces.weight[rows]))
        value, gradients = loss(model, *batch)
        optimizer.update(model.network, gradients)
        mx.eval(value, model.network.parameters(), optimizer.state)
        total += value.item() * len(selection)
    return total / len(indices)


def assess(model, traces, *, baseline=None, rolled=False):
    fields = {name: [] for name in (*STATE_FIELDS, "steam")}
    by_case = {}
    routes = {}
    for start in range(0, len(traces.valid), STEP_BATCH):
        window = slice(start, start + STEP_BATCH)
        environment, prior, expected, target_steam = (values[window] for values in _fields(traces))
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
            elif baseline == "rate_prior":
                future, steam = model.apply_prediction(
                    mx.array(environment[mask, tick]), mx.array(before),
                    mx.zeros((len(before), len(CHANNEL_SCALE))),
                )
                future, steam, indices = np.array(future), np.array(steam), None
            else:
                future, steam, indices, _ = model.forward(mx.array(environment[mask, tick]), mx.array(before))
                mx.eval(future, steam, indices)
                future, steam, indices = np.array(future), np.array(steam), np.array(indices)
            actual = np.column_stack((future, steam))
            target = np.column_stack((expected[mask, tick], target_steam[mask, tick]))
            error = np.abs(actual - target)
            for name, errors in zip(fields, error.T, strict=True):
                fields[name].extend(errors)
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
            "format": MODEL_FORMATS[model.variant],
            "width": str(model.width),
            "learned_rates": "".join(map(str, model.learned_rates)),
        })
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def train(manifests, output, *, epochs, rollout_epochs, width, device, seed, variant):
    if output.exists():
        raise FileExistsError(f"训练输出目录已存在：{output}")
    if min(epochs, rollout_epochs, width) < 1:
        raise ValueError("训练轮数、回卷轮数和专家宽度都必须为正数")
    dataset = AuditedDataset(manifests)
    print(json.dumps(dataset.audit, ensure_ascii=False), flush=True)
    training = contact_traces(dataset, "training")
    development = contact_traces(dataset, "development")
    mean, scale = fit_normalizer(np.concatenate((training.environment, training.prior), axis=-1)[training.valid])
    rng = np.random.default_rng(seed)
    output.mkdir(parents=True)
    with mx.stream(device):
        mx.random.seed(seed)
        model = ContactModel(mean, scale, width=width, device=device, variant=variant)
        baseline_type = "rate_prior" if variant == "rates" else "identity"
        baseline = assess(model, development, baseline=baseline_type)
        replay_baseline = assess(model, development, baseline=baseline_type, rolled=True)
        print(json.dumps({"control": baseline_type, "baseline": baseline["mae"],
                          "rollout_baseline": replay_baseline["mae"]}), flush=True)
        optimizer = optim.AdamW(learning_rate=3e-4)
        single_indices = np.argwhere(training.valid)
        history = []
        best_single = best_rollout = float("inf")
        single_state = None
        for epoch in range(epochs + rollout_epochs):
            rolled = epoch >= epochs
            if epoch == epochs:
                model.network.update(single_state)
                save_checkpoint(model, output / "contact-c-single.safetensors")
                optimizer = optim.AdamW(learning_rate=1e-4)
            indices = np.arange(len(training.valid)) if rolled else single_indices
            loss = _train_epoch(model, optimizer, training, rng.permutation(indices), rolled=rolled)
            assessment = assess(model, development, rolled=rolled)
            score = assessment["normalized_mae"]
            entry = {"epoch": epoch + 1, "mode": "rollout" if rolled else "single",
                     "train_loss": loss, "development": score}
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
            "variant": variant,
            "baseline_type": baseline_type,
            "parameter_count": sum(value.size for _, value in tree_flatten(model.network.parameters())),
            "training_sequences": len(training.valid),
            "development_sequences": len(development.valid),
            "baseline": baseline,
            "rollout_baseline": replay_baseline,
            "one_step": assess(deployed, development),
            "rollout": assess(deployed, development, rolled=True),
            "epochs": history,
        }
        (output / "training.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description="训练阶段 C 实体湿热接触候选")
    parser.add_argument("manifests", nargs="+", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=16)
    parser.add_argument("--rollout-epochs", type=int, default=4)
    parser.add_argument("--width", type=int, default=432)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--variant", choices=MODEL_FORMATS, default="rates")
    parser.add_argument("--device", choices=("cpu", "gpu"), default="gpu")
    args = parser.parse_args()
    train(args.manifests, args.output, epochs=args.epochs, rollout_epochs=args.rollout_epochs,
          width=args.width, device=getattr(mx, args.device), seed=args.seed, variant=args.variant)


if __name__ == "__main__":
    main()
