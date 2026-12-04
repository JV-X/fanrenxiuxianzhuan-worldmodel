"""读取第二阶段轨迹，训练 F 并写出可重载权重。"""

import argparse
from functools import partial
from hashlib import file_digest
import json
from pathlib import Path
from time import perf_counter

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np

from stage2.dataset import encode_trajectory
from stage2.simulator import run
from .combat import combat_cases
from .data import read_split, samples_from_track
from .fire_features import fire_setup
from .model import A, ACTIONS, DynamicsF


def _concatenate(chunks):
    return {key: np.concatenate([chunk[key] for chunk in chunks]) for key in chunks[0]}


def combat_samples(split, count, seed):
    chunks, hits, steps = [], 0, 0
    for case in combat_cases(split, count, seed):
        for actions in case["branches"].values():
            duration = case["duration_ticks"]
            record = run(case["initial"], actions, duration)
            track = encode_trajectory(record, record["applied_actions"])
            indices = set(range(0, duration, 9))
            for action in actions:
                indices.update(range(max(0, action["tick"] - 3), min(duration, action["tick"] + 5)))
            for event in record["events"]:
                if event["kind"] in {"beast_phase", "fire_started", "fire_ended", "fire_contact", "fire_contact_ended"}:
                    indices.update(range(max(0, event["tick"] - 2), min(duration, event["tick"] + 1)))
            selected = samples_from_track(track, sorted(indices), fire_setup=fire_setup(case["initial"]))
            hits += int(selected["hits"].sum())
            steps += duration
            chunks.append(selected)
    return _concatenate(chunks), {"cases": count, "trajectories": len(chunks), "steps": steps,
                                 "samples": sum(len(part["hits"]) for part in chunks), "hits": hits}


def fit(training, validation, *, epochs, batch_size, seed, progress=None):
    if min(epochs, batch_size, len(training["entity"]), len(validation["entity"])) < 1:
        raise ValueError("训练、调参样本数、轮数和批大小须为正数")
    mx.random.seed(seed)
    rng = np.random.default_rng(seed)
    model = DynamicsF()
    optimizer = optim.AdamW(learning_rate=0.0015, weight_decay=0.0001)
    optimizer.init(model.trainable_parameters())
    all_train = {key: mx.array(value) for key, value in training.items()}
    all_validation = {key: mx.array(value) for key, value in validation.items()}
    cast_rows = np.flatnonzero(np.any((training["actions"][:, -1, :, A["kind"]] == ACTIONS["cast"])
                                     & training["action_valid"][:, -1, :, A["kind"]], axis=-1))
    objective = nn.value_and_grad(model, model.objective)
    mutable = [model.state, optimizer.state]

    @partial(mx.compile, inputs=mutable, outputs=mutable)
    def update(batch):
        loss, gradients = objective(batch)
        optimizer.update(model, gradients)
        return loss

    assess = mx.compile(model.objective, inputs=model.state)
    count = len(training["entity"])
    validation_count = len(validation["entity"])
    extra = batch_size // 4 if len(cast_rows) else 0
    spread = batch_size - extra
    times = []
    statistics = []
    for epoch in range(epochs):
        start = perf_counter()
        permutation = rng.permutation(count)
        epoch_losses = []
        for offset in range(0, count, spread):
            indices = permutation[offset:offset + spread]
            shortage = spread - len(indices)
            if shortage:
                indices = np.concatenate([indices, rng.choice(count, shortage)])
            if extra:
                indices = np.concatenate([indices, rng.choice(cast_rows, extra)])
            indices = mx.array(indices.astype(np.int32))
            batch = {key: value[indices] for key, value in all_train.items()}
            loss = update(batch)
            mx.eval(loss, *mutable)
            epoch_losses.append(loss.item())
        times.append(perf_counter() - start)
        dev_losses = []
        for offset in range(0, validation_count, batch_size):
            stop = min(offset + batch_size, validation_count)
            batch = {key: value[offset:stop] for key, value in all_validation.items()}
            dev_losses.append((stop - offset, assess(batch).item()))
        row = {"epoch": epoch + 1, "train_loss": float(np.mean(epoch_losses)),
               "dev_loss": sum(n * loss for n, loss in dev_losses) / validation_count,
               "optimizer_steps": len(epoch_losses), "train_seconds": round(times[-1], 3)}
        if not np.isfinite([row["train_loss"], row["dev_loss"]]).all():
            raise ValueError(f"第 {epoch + 1} 轮训练出现非有限数值")
        statistics.append(row)
        if progress:
            progress(row)
    return model, statistics, {"training_cast_steps": len(cast_rows), "cast_samples_per_batch": extra,
                               "total_steps": sum(row["optimizer_steps"] for row in statistics),
                               "training_seconds": round(sum(times), 3)}


def _digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="第二阶段训练数据目录")
    parser.add_argument("output", type=Path, help="尚未创建的训练输出目录")
    parser.add_argument("--epochs", type=int, default=14)
    parser.add_argument("--batch-size", type=int, default=192)
    parser.add_argument("--per-track", type=int, default=16)
    parser.add_argument("--combat-train", type=int, default=192)
    parser.add_argument("--combat-dev", type=int, default=24)
    parser.add_argument("--seed", type=int, default=20261203)
    args = parser.parse_args()
    if min(args.epochs, args.batch_size, args.per_track) <= 0 or min(args.combat_train, args.combat_dev) < 0:
        parser.error("训练轮数、批量和每轨抽样须为正数，补采数须为非负")
    args.output.mkdir(parents=True, exist_ok=False)
    arrays, sources = {}, {}
    start = perf_counter()
    for split, cases in (("train", args.combat_train), ("dev", args.combat_dev)):
        base, stats = read_split(args.dataset, split, per_track=args.per_track, seed=args.seed,
                                 context_factory=fire_setup)
        sources[split] = {"dataset": stats}
        print(f"{split} 已读 {stats['trajectories']} 条轨迹，抽取 {stats['samples']} 步", flush=True)
        if cases:
            supplement, stats = combat_samples(split, cases, args.seed)
            sources[split]["combat"] = stats
            base = _concatenate([base, supplement])
            print(f"{split} 已补采 {cases} 个独立剑气场景，抽取 {stats['samples']} 步", flush=True)
        arrays[split] = base
    prepared = perf_counter()
    print(f"开始训练，共 {len(arrays['train']['entity'])} 个训练样本、{len(arrays['dev']['entity'])} 个调参样本", flush=True)

    def progress(row):
        print(f"第 {row['epoch']}/{args.epochs} 轮，训练损失 {row['train_loss']:.5f}，"
              f"调参损失 {row['dev_loss']:.5f}，优化用时 {row['train_seconds']:.2f} 秒", flush=True)

    model, history, timing = fit(arrays["train"], arrays["dev"], epochs=args.epochs, batch_size=args.batch_size,
                                 seed=args.seed, progress=progress)
    weights = args.output / "dynamics_f.safetensors"
    model.save(weights)
    reloaded = DynamicsF.load(weights)
    probe = {key: values[:1] for key, values in arrays["dev"].items()
             if not key.startswith("next_") and key not in ("hits", "damage", "interrupted")}
    prediction = reloaded.predict(probe)
    if not all(np.isfinite(prediction[key]).all() for key in ("entity", "weather")):
        raise ValueError("重载权重后的首步预测无效")
    report = {
        "scope": "F 首轮训练，开发集短分支", "seed": args.seed, "weights_sha256": _digest(weights),
        "dataset_manifest_sha256": _digest(args.dataset / "manifest.json"), "epochs": args.epochs,
        "batch_size": args.batch_size, "per_track": args.per_track, "mlx_version": mx.__version__,
        "device": str(mx.default_device()), "data_seconds": round(prepared - start, 3),
        "fit_seconds": round(perf_counter() - prepared, 3), "sources": sources, **timing,
        "peak_mlx_memory_bytes": mx.get_peak_memory(), "history": history,
    }
    (args.output / "training.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                               encoding="utf-8")
    print(f"F 权重和训练报告已保存到 {args.output}", flush=True)


if __name__ == "__main__":
    main()
