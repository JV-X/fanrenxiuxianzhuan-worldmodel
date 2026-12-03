"""训练并重载首轮创世模型 G，在独立调参布局检验生成状态。"""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np

from stage2.exam import EXAM_SHA256, load_exam
from stage2.layouts import validate_layout
from .data import CONDITIONS, SHAPES, decode_world, encode_conditions, encode_world, stage2_samples, supplemental_samples
from .model import GenesisG


def _arrays(rows):
    conditions = np.stack([encode_conditions(row.conditions) for row in rows])
    worlds = [encode_world(row.world) for row in rows]
    return mx.array(conditions), {key: mx.array(np.stack([world[key] for world in worlds])) for key in SHAPES}


def _condition_mask(rng, batch_size):
    keep = rng.random((batch_size, len(CONDITIONS))) >= 0.12
    widths = [max(1, len(field.categories)) + 1 for field in CONDITIONS]
    return mx.array(np.repeat(keep, widths, axis=1))


def check_split_identities(train, dev, formal_cases=()):
    formal_families = {case["layout_family"] for case in formal_cases}
    formal_seeds = {seed for case in formal_cases for seed in (case["seed"], *case["backup_seeds"])}
    train_families, dev_families = ({row.world["layout_family"] for row in rows} for rows in (train, dev))
    train_seeds, dev_seeds = ({row.world["seed"] for row in rows} for rows in (train, dev))
    if train_families & dev_families:
        raise ValueError("训练和调参的布局族重复")
    if train_seeds & dev_seeds:
        raise ValueError("训练和调参的种子重复")
    if (train_families | dev_families) & formal_families or (train_seeds | dev_seeds) & formal_seeds:
        raise ValueError("创世布局与冻结留出的布局族或种子重叠")
    return {"train_families": len(train_families), "dev_families": len(dev_families),
            "formal_families_checked": len(formal_families), "formal_seeds_checked": len(formal_seeds)}


def fit(train, dev, *, epochs, batch_size, seed, progress=None):
    if not train or not dev or epochs < 1 or batch_size < 1:
        raise ValueError("训练、调参样本、轮数和批大小都须大于零")
    check_split_identities(train, dev)
    mx.random.seed(seed)
    rng = np.random.default_rng(seed)
    training, targets = _arrays(train)
    held, held_targets = _arrays(dev)
    model = GenesisG()
    optimizer = optim.AdamW(learning_rate=0.0014, weight_decay=0.0001)
    objective = nn.value_and_grad(model, model.objective)
    history = []

    for epoch in range(epochs):
        beta = min(0.0010, (epoch + 1) * 0.00010)
        indices = rng.permutation(len(train))
        epoch_total = 0.0
        for start in range(0, len(train), batch_size):
            selected = mx.array(indices[start:start + batch_size].astype(np.int32))
            conditions = training[selected] * _condition_mask(rng, selected.shape[0])
            expected = {key: value[selected] for key, value in targets.items()}
            loss, gradients = objective(conditions, expected, beta)
            optimizer.update(model, gradients)
            mx.eval(model.parameters(), optimizer.state, loss)
            epoch_total += loss.item() * selected.shape[0]
        validation = model.objective(held, held_targets, beta, sample=False).item()
        entry = {"epoch": epoch + 1, "train_loss": epoch_total / len(train), "dev_reconstruction_loss": validation}
        if not np.isfinite(list(entry.values())).all():
            raise ValueError(f"第 {epoch + 1} 轮目标出现非有限数值")
        history.append(entry)
        if progress is not None:
            progress(entry)
    return model, history


def evaluate(model, rows):
    reasons, raw_reasons = Counter(), Counter()
    rain_absolute_error, rain_values = 0.0, 0
    results = []
    for sample in rows:
        seed = sample.world["seed"]
        prediction, = model.prior([sample.conditions], [seed])
        candidate = decode_world(prediction, sample.conditions, seed=seed)
        errors = validate_layout(candidate, sample.conditions)
        raw = decode_world(prediction, {}, seed=seed)
        raw_errors = validate_layout(raw, sample.conditions)
        raw_reasons.update(error.split(" ", 1)[0] for error in raw_errors)
        for region, state in raw["weather"].items():
            rain = sample.conditions.get("rain")
            expected = rain.get(region) if isinstance(rain, dict) else rain
            if expected is not None:
                rain_absolute_error += abs(expected - state["rain"])
                rain_values += 1
        accepted = candidate if not errors else None
        tries = [errors]
        if errors:
            reasons.update(error.split(" ", 1)[0] for error in errors)
            recovered = model.attempt(sample.conditions, [seed ^ (1 << 55), seed ^ (1 << 56)])
            accepted = recovered["accepted"]
            tries.extend(attempt["errors"] for attempt in recovered["attempts"])
        results.append({"family": sample.world["layout_family"], "seed": seed, "raw_first_valid": not raw_errors,
                        "first_valid": not errors, "accepted": accepted is not None, "errors_by_attempt": tries})
    return {"count": len(rows), "first_valid": sum(row["first_valid"] for row in results),
            "accepted": sum(row["accepted"] for row in results), "first_failure_fields": reasons,
            "raw_first_valid": sum(row["raw_first_valid"] for row in results),
            "raw_first_failure_fields": raw_reasons,
            "raw_rain_mae": rain_absolute_error / rain_values if rain_values else None, "cases": results}


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path, help="第二阶段训练数据目录")
    parser.add_argument("output", type=Path, help="保存本轮权重与训练报告的新目录")
    parser.add_argument("--epochs", type=int, default=45)
    parser.add_argument("--batch-size", type=int, default=48)
    parser.add_argument("--extra-train", type=int, default=1000, help="独立补采的训练初态数")
    parser.add_argument("--extra-dev", type=int, default=160, help="独立补采的调参初态数")
    parser.add_argument("--base-limit", type=int, help="每组最多读取多少份现有初态用于小样试跑")
    parser.add_argument("--seed", type=int, default=20261203)
    args = parser.parse_args()
    if min(args.extra_train, args.extra_dev) < 0 or args.base_limit is not None and args.base_limit < 1:
        parser.error("补采数须为非负整数，小样读取上限须为正数")
    args.output.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    base = stage2_samples(args.dataset, limit=args.base_limit)
    extra_train = list(supplemental_samples(args.extra_train, args.seed, split="train"))
    extra_dev = list(supplemental_samples(args.extra_dev, args.seed + 1, split="dev"))
    train, dev = base["train"] + extra_train, base["dev"] + extra_dev
    print(f"已准备 {len(train)} 份训练初态和 {len(dev)} 份调参初态", flush=True)
    ready = perf_counter()

    def progress(entry):
        if entry["epoch"] in (1, args.epochs) or entry["epoch"] % 5 == 0:
            print(f"第 {entry['epoch']}/{args.epochs} 轮，训练损失 {entry['train_loss']:.5f}，"
                  f"调参损失 {entry['dev_reconstruction_loss']:.5f}", flush=True)

    split_audit = check_split_identities(train, dev, load_exam()["cases"])
    model, history = fit(train, dev, epochs=args.epochs, batch_size=args.batch_size, seed=args.seed, progress=progress)
    finished = perf_counter()
    weights = args.output / "genesis_g.safetensors"
    model.save(weights)
    reloaded = GenesisG.load(weights)
    report = {
        "run_type": "创世模型 G 首轮调参",
        "seed": args.seed, "epochs": args.epochs, "batch_size": args.batch_size,
        "device": str(mx.default_device()), "mlx_version": mx.__version__,
        "stage2_manifest_sha256": sha256((args.dataset / "manifest.json").read_bytes()).hexdigest(),
        "formal_manifest_sha256": EXAM_SHA256, "split_audit": split_audit,
        "weights_sha256": sha256(weights.read_bytes()).hexdigest(), "weights_bytes": weights.stat().st_size,
        "base": {key: len(value) for key, value in base.items()},
        "supplemental": {"train": len(extra_train), "dev": len(extra_dev)},
        "data_seconds": round(ready - started, 3), "fit_seconds": round(finished - ready, 3),
        "history": history, "base_dev": evaluate(reloaded, base["dev"]),
        "supplemental_dev": evaluate(reloaded, extra_dev) if extra_dev else None,
    }
    write_json(args.output / "evaluation.json", report)
    print(f"权重与调参报告已写入 {args.output}", flush=True)


if __name__ == "__main__":
    main()
