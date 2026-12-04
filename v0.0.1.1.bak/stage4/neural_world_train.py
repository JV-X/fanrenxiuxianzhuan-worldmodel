"""从完整参考轨迹训练一个可重载的神经网络 F。"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from hashlib import file_digest
from itertools import chain
import json
from pathlib import Path
from time import perf_counter

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from mlx.utils import tree_flatten

from stage2.dataset import FormalCombinationError, reject_formal_combinations
from stage2.exam import EXAM_PATH, EXAM_SHA256, load_exam
from stage2.simulator import run
from .combat import combat_cases
from .neural_world_data import EVENT, GraphCodec
from .neural_world_model import NeuralWorldF
from .world_atmosphere import atmosphere_calibration_cases
from .world_cases import world_cases
from .world_motion import motion_calibration_cases
from .world_train import _spell_calibration


def cases(split, count, combat, seed, *, long_count=0):
    yield from world_cases(split, count, seed, expanded=True)
    yield from ({**case, "group": "combat"} for case in combat_cases(
        split, combat, seed + 317, include_miss=True))
    if split == "train":
        yield from chain(motion_calibration_cases(count=16), atmosphere_calibration_cases())
        for case in _spell_calibration(seed):
            actions = case["branches"]["cast"]
            limited = [{**action, "reach": 1.} for action in actions]
            yield {**case, "branches": {**case["branches"], "limited_reach": limited}}
    if long_count:
        for case in world_cases(split, long_count, seed + 413, include_long=True):
            if case["group"] == "long":
                yield case


def _collect_case(case, stride, consistent=False):
    chunks = defaultdict(list)
    label_counts = Counter()
    held_out = Counter()
    branches = 0
    for actions in case["branches"].values():
        duration = case["duration_ticks"]
        reference = run(case["initial"], actions, duration)
        try:
            reject_formal_combinations(reference["snapshots"], reference["events"], case["initial"])
        except FormalCombinationError as error:
            held_out[error.group] += 1
            continue
        branches += 1
        applied, events = defaultdict(list), defaultdict(list)
        for action in reference["applied_actions"]:
            applied[action["tick"]].append(action)
        for event in reference["events"]:
            events[event["tick"]].append(event)
            if event["tick"] <= duration:
                label_counts[event["kind"]] += 1
        sample_stride = max(stride, 24) if case["group"] == "long" else stride
        selected = {1, duration, *range(1, duration + 1, sample_stride), *range(24, duration + 1, 24)}
        for tick in {*applied, *events}:
            selected.update(range(max(1, tick - 4), min(duration, tick + 6) + 1))
        codec = GraphCodec(case["initial"], consistent=consistent)
        for tick, (before, after) in enumerate(zip(reference["snapshots"], reference["snapshots"][1:]), 1):
            if tick not in selected:
                continue
            inputs = codec.inputs(before, applied.get(tick, ()), tick)
            outputs = codec.targets(inputs, before, after, events.get(tick, ()))
            for key, value in (inputs | outputs).items():
                chunks[key].append(value)
    return ({key: np.stack(values) for key, values in chunks.items()}, dict(label_counts), branches, dict(held_out))


def holdout_cases(path, digest):
    selected = load_exam(path, expected_sha256=digest)["cases"]
    return selected if digest == EXAM_SHA256 else [*load_exam()["cases"], *selected]


def collect(source, workers, stride, *, held_cases=None, consistent=False):
    held_cases = load_exam()["cases"] if held_cases is None else held_cases
    forbidden_families = {case["layout_family"] for case in held_cases}
    forbidden_seeds = {seed for case in held_cases for seed in (case["seed"], *case["backup_seeds"])}
    identities = [(case["initial"]["layout_family"], case["initial"]["seed"]) for case in source]
    if len(set(identities)) != len(identities) or any(
        family in forbidden_families or seed in forbidden_seeds for family, seed in identities
    ):
        raise ValueError("训练或调参案例与冻结考题身份重叠，或案例重复")
    chunks = defaultdict(list)
    counts, branches, events, excluded = Counter(), Counter(), Counter(), Counter()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        batches = pool.map(partial(_collect_case, stride=stride, consistent=consistent), source)
        for number, (case, (arrays, labels, amount, held_out)) in enumerate(zip(source, batches, strict=True), 1):
            group = case["group"]
            counts[group] += len(arrays.get("state", ()))
            branches[group] += amount
            events.update(labels)
            excluded.update(held_out)
            for key, value in arrays.items():
                chunks[key].append(value)
            if number % 24 == 0:
                print(f"已制样 {number}/{len(source)} 个初态，共 {sum(counts.values())} 个状态转移", flush=True)
    data = {key: np.concatenate(values) for key, values in chunks.items()}
    if any(amount == 0 for amount in counts.values()):
        raise ValueError(f"留出扫描后缺少训练组：{[key for key, count in counts.items() if not count]}")
    return data, {"initials": len(identities), "branches": dict(branches), "samples": dict(counts),
                  "identities": [list(identity) for identity in identities],
                  "excluded_formal_combinations": dict(excluded),
                  "reference_events": dict(events), "families": sorted({family for family, _ in identities}),
                  "trained_event_positives": dict(zip(EVENT, data["events"].sum(axis=(0, 1)).astype(int).tolist()))}


def fit(train, dev, output, *, epochs, batch_size, seed, model=None, learning_rate=.0012, select=None):
    mx.random.seed(seed)
    rng = np.random.default_rng(seed)
    model = NeuralWorldF() if model is None else model
    optimizer = optim.AdamW(learning_rate=learning_rate)
    optimizer.init(model.trainable_parameters())
    model_state = [model.state, optimizer.state, mx.random.state]
    objective = nn.value_and_grad(model, model.loss)

    @partial(mx.compile, inputs=model_state, outputs=model_state)
    def update(batch):
        from .neural_world_data import ENTITY_IDS, STEPS

        spread = np.zeros_like(STEPS)
        spread[:len(ENTITY_IDS), 3:6] = .18
        spread[:len(ENTITY_IDS), 9:] = .22
        if model.uses_consistent_state:
            from .neural_world_data import PINE_NODES

            spread[PINE_NODES, 10] = 0.
        offset = mx.random.normal(batch["state"].shape) * mx.array(spread) * batch["delta_mask"]
        batch = {**batch, "state": batch["state"] + offset * mx.array(STEPS),
                 "delta": batch["delta"] - offset}
        loss, gradients = objective(batch)
        optimizer.update(model, gradients)
        return loss

    validate = mx.compile(model.loss, inputs=model.state)
    training = {key: mx.array(value) for key, value in train.items()}
    validation = {key: mx.array(value) for key, value in dev.items()}
    size = len(train["state"])
    rare = np.flatnonzero((train["events"].any(axis=(1, 2))) |
                          (train["next_bits"] != train["bits"]).any(axis=(1, 2)) |
                          (train["next_phase"] != train["phase"]).any(axis=1))
    if not len(rare):
        raise ValueError("训练数据缺少稀有事件与状态转换")
    common = batch_size * 3 // 4
    best = None
    history = []
    for epoch in range(epochs):
        elapsed = perf_counter()
        order = rng.permutation(size)
        losses = []
        for start in range(0, size, common):
            indices = order[start:start + common]
            indices = mx.array(np.concatenate((indices, rng.choice(rare, batch_size - len(indices)))).astype(np.int32))
            value = update({key: array[indices] for key, array in training.items()})
            mx.eval(value, *model_state)
            losses.append(value.item())
        dev_total = len(dev["state"])
        sizes, errors = [], []
        for start in range(0, dev_total, batch_size):
            end = min(start + batch_size, dev_total)
            sizes.append(end - start)
            errors.append(validate({key: array[start:end] for key, array in validation.items()}).item())
        loss, dev_loss = float(np.mean(losses)), float(np.average(errors, weights=sizes))
        if not np.isfinite([loss, dev_loss]).all():
            raise RuntimeError(f"第 {epoch + 1} 轮出现非有限损失")
        seconds = round(perf_counter() - elapsed, 2)
        row = {"epoch": epoch + 1, "train_loss": loss, "dev_loss": dev_loss, "seconds": seconds}
        rank = dev_loss
        if select is not None:
            rank, metrics = select(model)
            row["closed_loop"] = metrics
        history.append(row)
        print(f"第 {epoch + 1}/{epochs} 轮，训练 {loss:.4f}，调参 {dev_loss:.4f}，{seconds:.2f} 秒", flush=True)
        if best is None or rank < best:
            best = rank
            temporary = output.with_name("candidate.safetensors")
            model.save_weights(str(temporary))
            temporary.replace(output)
    return history, sum(array.size for _, array in tree_flatten(model.parameters()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=20)
    parser.add_argument("--combat", type=int, default=64)
    parser.add_argument("--dev", type=int, default=4)
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch-size", type=int, default=192)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--stride", type=int, default=4)
    parser.add_argument("--long-count", type=int, default=3)
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--exam", type=Path, default=EXAM_PATH)
    parser.add_argument("--exam-sha256", default=EXAM_SHA256)
    parser.add_argument("--consistent", action="store_true")
    parser.add_argument("--initialize", type=Path)
    args = parser.parse_args()
    if (min(args.count, args.combat, args.dev, args.epochs, args.workers, args.stride, args.long_count) < 1
            or args.batch_size < 4):
        parser.error("初态数、轮数、并发和采样间隔须为正数，批大小至少为 4")
    args.output.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    train_cases = list(cases("train", args.count, args.combat, args.seed, long_count=args.long_count))
    dev_cases = list(cases("dev", args.dev, args.dev * 2, args.seed, long_count=1))
    train_families = {case["initial"]["layout_family"] for case in train_cases}
    dev_families = {case["initial"]["layout_family"] for case in dev_cases}
    if train_families & dev_families:
        raise ValueError("训练和调参布局族重叠")
    held = holdout_cases(args.exam, args.exam_sha256)
    train, train_report = collect(train_cases, args.workers, args.stride, held_cases=held, consistent=args.consistent)
    dev, dev_report = collect(dev_cases, args.workers, args.stride, held_cases=held, consistent=args.consistent)
    prepared = perf_counter() - started
    print(f"训练 {len(train['state'])} 步，调参 {len(dev['state'])} 步", flush=True)
    weight = args.output / "world_f.safetensors"
    model = None
    if args.consistent:
        mx.random.seed(args.seed)
        model = NeuralWorldF(consistent=True)
        if args.initialize:
            model.load_weights(str(args.initialize), strict=False)
    elif args.initialize:
        parser.error("--initialize 需要搭配 --consistent")
    history, parameters = fit(train, dev, weight, epochs=args.epochs, batch_size=args.batch_size, seed=args.seed,
                              model=model)
    from .neural_world_data import NODES

    model = NeuralWorldF.load(weight)
    probe = model({key: mx.array(value[:1]) for key, value in dev.items()})
    if any(not np.isfinite(np.array(value)).all() for value in probe.values()):
        raise RuntimeError("重载后预测包含非有限数值")
    with weight.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    best_epoch = min(history, key=lambda row: row["dev_loss"])["epoch"]
    report = {"seed": args.seed, "mlx": mx.__version__, "device": str(mx.default_device()),
              "nodes": list(NODES), "parameters": parameters, "weights_sha256": digest, "exam_sha256": args.exam_sha256,
              "data_seconds": round(prepared, 2), "elapsed_seconds": round(perf_counter() - started, 2),
              "batch_size": args.batch_size, "stride": args.stride, "best_epoch": best_epoch,
              "train_data": train_report, "dev_data": dev_report, "history": history}
    (args.output / "training.json").write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                                              encoding="utf-8")
    print(f"已保存并重载完整 F，参数 {parameters}，权重 {weight}", flush=True)


if __name__ == "__main__":
    main()
