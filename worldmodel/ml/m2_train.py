"""审计正式制样清单并训练单簇 M2 专家，支持 MLX CPU 和 GPU。"""

from argparse import ArgumentParser
import json
from dataclasses import asdict, dataclass
from hashlib import file_digest
from math import isfinite
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from mlx.utils import tree_flatten, tree_unflatten
from safetensors import safe_open

from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.m2_dataset import PRODUCTION, load_m2_training_dataset
from worldmodel.ml.m2_experts import CLUSTERS, ExpertConfig, M2Predictor, _atomic_save, production_config, top_two
from worldmodel.ml.moe_layers import ExpertLinear

CHECKPOINT_FORMAT = "m2-structured-top2-training-v1"
_REPO_ROOT = Path(__file__).resolve().parents[2]


class M2Network(nn.Module):
    """阶段内先选两个家族，每个家族再选自己的两个专家。"""

    def __init__(self, config):
        super().__init__()
        self.config = config
        context, families, width = config.context, config.families, config.width
        specialists = config.experts_per_family
        experts = families * specialists
        self.shared = nn.Linear(config.inputs, context)
        self.family_router = nn.Linear(context, families)
        self.family_encode = ExpertLinear(context, context, families)
        self.specialist_router = ExpertLinear(context, specialists, families)
        self.specialist_encode = ExpertLinear(context, width, experts)
        self.specialist_hidden = ExpertLinear(width, width, experts)
        self.specialist_output = ExpertLinear(width, config.outputs, experts)

    def route(self, features, route_anchors=None):
        context = nn.silu(self.shared(features))
        family_logits = self.family_router(context)
        family_selection = family_logits if route_anchors is None else family_logits[route_anchors]
        families = mx.stop_gradient(top_two(family_selection, mx))
        family_gates = mx.softmax(mx.take_along_axis(family_logits, families, axis=-1), axis=-1)
        family_input = mx.broadcast_to(context[:, None, None, :], (len(context), 2, 1, self.config.context))
        encoded = nn.silu(self.family_encode(family_input, families))
        specialist_logits = self.specialist_router(encoded[..., None, :], families)
        specialist_selection = specialist_logits if route_anchors is None else specialist_logits[route_anchors]
        specialists = mx.stop_gradient(top_two(specialist_selection, mx))
        specialist_gates = mx.softmax(mx.take_along_axis(specialist_logits, specialists, axis=-1), axis=-1)
        expert_ids = families[..., None] * self.config.experts_per_family + specialists
        specialist_input = mx.broadcast_to(encoded[:, :, None, None, :], (len(context), 2, 2, 1, self.config.context))
        values = nn.silu(self.specialist_encode(specialist_input, expert_ids))
        values = nn.silu(self.specialist_hidden(values[..., None, :], expert_ids))
        values = self.specialist_output(values[..., None, :], expert_ids)
        gates = family_gates[..., None] * specialist_gates
        return (values * gates[..., None]).sum(axis=(1, 2)), families, specialists, family_logits, specialist_logits


def _differentiable_load(logits, indices):
    selected = (indices[..., None] == mx.arange(logits.shape[-1])).mean(axis=-2)
    probabilities = mx.softmax(logits, axis=-1)
    # 前向用实际选择统计负载，反向给未选到的候选提供学习信号。
    return probabilities + mx.stop_gradient(selected - probabilities)


def _balance(families, specialists, family_logits, specialist_logits):
    family_count, specialist_count = family_logits.shape[-1], specialist_logits.shape[-1]
    family_load = _differentiable_load(family_logits, families).mean(axis=0)
    family_error = family_count * (family_load - 1. / family_count).square().sum()
    membership = (families.reshape(-1, 1) == mx.arange(family_count)).astype(mx.float32)
    counts = membership.sum(axis=0)
    expert_shares = _differentiable_load(specialist_logits, specialists).reshape(-1, specialist_count)
    expert_shares = (membership.T @ expert_shares) / mx.maximum(counts[:, None], 1.)
    specialist_error = specialist_count * (expert_shares - 1. / specialist_count).square().sum(axis=-1)
    return family_error + (specialist_error * counts).sum() / counts.sum()


def _objective(model, features, targets, mask, balance, route_anchors):
    predicted, families, specialists, family_logits, specialist_logits = model.route(features, route_anchors)
    loss = mx.where(mask, (predicted - targets).square(), 0.).sum() / mask.sum()
    if balance:
        loss += balance * _balance(families, specialists, family_logits, specialist_logits)
    return loss


@dataclass(frozen=True)
class TrainingResult:
    predictor: M2Predictor
    losses: tuple[float, ...]
    optimizer_state: dict[str, np.ndarray]
    seed: int
    batch_size: int
    learning_rate: float
    balance: float

    def save_checkpoint(self, path):
        """保存可续训的权重、Adam 状态、标准化和训练轮次。"""
        metadata = {"format": CHECKPOINT_FORMAT, "config": json.dumps(asdict(self.predictor.config)),
                    "settings": json.dumps({"losses": self.losses, "seed": self.seed, "batch_size": self.batch_size,
                                            "learning_rate": self.learning_rate, "balance": self.balance})}
        tensors = {**self.predictor.tensors(),
                   **{f"optimizer.{name}": value for name, value in self.optimizer_state.items()}}
        _atomic_save(path, tensors, metadata)

    @classmethod
    def load_checkpoint(cls, path):
        with safe_open(path, framework="numpy") as source:
            metadata = source.metadata() or {}
            if metadata.get("format") != CHECKPOINT_FORMAT:
                raise ValueError("M2 续训权重格式不匹配")
            config = ExpertConfig(**json.loads(metadata["config"]))
            settings = json.loads(metadata["settings"])
            settings["losses"] = tuple(settings["losses"])
            weights = {}
            state = {}
            for name in source.keys():
                if name.startswith("optimizer."):
                    state[name.removeprefix("optimizer.")] = source.get_tensor(name)
                else:
                    weights[name] = source.get_tensor(name)
        return cls(M2Predictor.from_tensors(config, weights), optimizer_state=state, **settings)


def _prepare_data(config, features, targets, output_mask):
    data = np.asarray(features, dtype=np.float32)
    target = np.asarray(targets, dtype=np.float32)
    if data.ndim != 2 or data.shape[1] != config.inputs or not np.isfinite(data).all():
        raise ValueError(f"{config.cluster} 簇特征需要有限的 [N,{config.inputs}] 数组")
    if not len(data) or target.shape != (len(data), config.outputs):
        raise ValueError(f"{config.cluster} 簇需要非空的 [N,{config.outputs}] 监督目标")
    mask = np.ones_like(target, dtype=bool) if output_mask is None else np.asarray(output_mask)
    if mask.shape != target.shape or mask.dtype != np.bool_:
        raise ValueError("监督掩码须是与目标同形状的布尔数组")
    if not mask.any(axis=0).all() or not np.isfinite(target[mask]).all():
        raise ValueError("每个输出至少需要一个有限的监督目标")
    observed = mask.any(axis=1)
    if observed.all():
        return data, target, mask
    return data[observed], target[observed], mask[observed]


def _normalizers(data, targets, mask, resume):
    if resume is not None:
        predictor = resume.predictor
        return predictor.feature_mean, predictor.feature_scale, predictor.target_mean, predictor.target_scale
    feature_mean, feature_scale = fit_normalizer(data)
    target_mean = (np.where(mask, targets, 0.).sum(axis=0, dtype=np.float64) / mask.sum(axis=0)).astype(np.float32)
    errors = np.where(mask, targets.astype(np.float64) - target_mean, 0.)
    target_scale = np.sqrt((errors ** 2).sum(axis=0) / mask.sum(axis=0)).astype(np.float32)
    target_scale = np.where(target_scale > 1e-6, target_scale, 1.)
    return feature_mean, feature_scale, target_mean, target_scale


def _restore_optimizer(optimizer, state):
    expected = {name: np.asarray(value) for name, value in tree_flatten(optimizer.state)}
    if (set(expected) != set(state)
            or any(value.shape != state[name].shape or value.dtype != state[name].dtype
                   or not np.isfinite(state[name]).all() for name, value in expected.items())):
        raise ValueError("M2 续训检查点的 Adam 状态无效")
    optimizer.state = tree_unflatten([(name, mx.array(value)) for name, value in state.items()])


def _validate_training_options(epochs, batch_size, learning_rate, seed, balance):
    if (type(epochs) is not int or epochs < 1 or type(batch_size) is not int or batch_size < 1
            or type(seed) is not int or not 0 <= seed < 2**64 or not isfinite(learning_rate) or learning_rate <= 0
            or not isfinite(balance) or balance < 0):
        raise ValueError("M2 训练轮次、批大小、种子、学习率或均衡权重无效")


def _group_edges(groups):
    return np.r_[0, np.flatnonzero(groups[1:] != groups[:-1]) + 1, len(groups)]


def _route_anchors(groups):
    edges = _group_edges(groups)
    return np.repeat(edges[:-1], np.diff(edges)).astype(np.int32)


def _training_batches(rng, row_count, batch_size, groups):
    if groups is None:
        rows = rng.permutation(row_count)
        for start in range(0, row_count, batch_size):
            yield rows[start:start + batch_size], None
        return

    edges = _group_edges(groups)
    if len(edges) == row_count + 1:
        yield from _training_batches(rng, row_count, batch_size, None)
        return

    parts = []
    size = 0
    for index in rng.permutation(len(edges) - 1):
        group = np.arange(edges[index], edges[index + 1])
        if size and size + len(group) > batch_size:
            batch = np.concatenate(parts)
            yield batch, _route_anchors(groups[batch])
            parts.clear()
            size = 0
        parts.append(group)
        size += len(group)
    if parts:
        batch = np.concatenate(parts)
        yield batch, _route_anchors(groups[batch])


def train_cluster(config, features, targets, *, epochs, output_mask=None, batch_size=None, learning_rate=None,
                  seed=None, balance=None, device=mx.cpu, resume=None, route_groups=None, progress=None):
    """用单独传入的训练数组训练一簇。恢复运行时 epochs 指追加轮次。"""
    if resume is not None and resume.predictor.config != config:
        raise ValueError("续训检查点与目标专家簇的配置不同")
    batch_size = (resume.batch_size if resume else 32) if batch_size is None else batch_size
    learning_rate = (resume.learning_rate if resume else .01) if learning_rate is None else learning_rate
    seed = (resume.seed if resume else 0) if seed is None else seed
    balance = (resume.balance if resume else .015) if balance is None else balance
    _validate_training_options(epochs, batch_size, learning_rate, seed, balance)
    data, target, mask = _prepare_data(config, features, targets, output_mask)
    if route_groups is not None:
        groups = np.asarray(route_groups)
        if (not config.step_shared_routes or groups.shape != (len(features),)
                or groups.dtype.kind not in "iu" or (groups[1:] < groups[:-1]).any()):
            raise ValueError("M2 同一步路由分组须为按轨迹顺序排列的整数编号")
        route_groups = groups if output_mask is None else groups[np.asarray(output_mask).any(axis=1)]
    feature_mean, feature_scale, target_mean, target_scale = _normalizers(data, target, mask, resume)
    data = (data - feature_mean) / feature_scale
    target = (np.where(mask, target, target_mean) - target_mean) / target_scale
    losses = list(resume.losses) if resume else []
    with mx.stream(device):
        mx.random.seed(seed)
        model = M2Network(config)
        optimizer = optim.Adam(learning_rate=learning_rate)
        if resume:
            model.load_weights([(name, mx.array(value)) for name, value in resume.predictor.weights.items()])
            optimizer.init(model.parameters())
            _restore_optimizer(optimizer, resume.optimizer_state)
            optimizer.learning_rate = learning_rate
        value_and_grad = nn.value_and_grad(model, _objective)
        for epoch in range(len(losses), len(losses) + epochs):
            rng = np.random.default_rng(np.random.SeedSequence([seed, epoch]))
            total = 0.
            for batch, anchors in _training_batches(rng, len(data), batch_size, route_groups):
                x, y, valid = (mx.array(array[batch]) for array in (data, target, mask))
                route_anchors = None if anchors is None else mx.array(anchors)
                loss, gradients = value_and_grad(model, x, y, valid, balance, route_anchors)
                optimizer.update(model, gradients)
                mx.eval(loss, model.parameters(), optimizer.state)
                value = loss.item()
                if not isfinite(value):
                    raise FloatingPointError(f"M2 {config.cluster} 簇第 {epoch + 1} 轮出现无效训练误差")
                total += value * len(batch)
            losses.append(total / len(data))
            if progress is not None:
                progress(epoch + 1, losses[-1])
        weights = {name: np.asarray(value) for name, value in tree_flatten(model.parameters())}
        optimizer_state = {name: np.array(value) for name, value in tree_flatten(optimizer.state)}
    predictor = M2Predictor(config, weights, feature_mean=feature_mean, feature_scale=feature_scale,
                            target_mean=target_mean, target_scale=target_scale)
    return TrainingResult(predictor, tuple(losses), optimizer_state, seed, batch_size, learning_rate, balance)


def _audit_training_inputs(path, cluster):
    training, development, audit = load_m2_training_dataset(path, cluster, require_production=True)
    if audit.get("scope") != PRODUCTION or audit.get("production_ready") is not True:
        raise ValueError("M2 数据未通过正式训练审计")
    columns = (training.feature_names, training.target_names)
    if (columns != (development.feature_names, development.target_names)
            or any(not names or len(set(names)) != len(names) or not all(names) for names in columns)):
        raise ValueError("M2 训练与开发的特征与目标列定义不一致或无效")
    config = production_config(cluster, inputs=len(columns[0]), outputs=len(columns[1]))
    for sample in (training, development):
        _prepare_data(config, sample.features, sample.targets, None)
    return config, training, development, audit


def _column_metrics(values, names):
    return dict(zip(names, values.tolist(), strict=True))


def _task_mask(cluster, sample):
    names = sample.feature_names
    if cluster == 'D' and names[0] == 'task_intent':
        from worldmodel.ml.m2_ecology_candidate import ecology_output_mask

        return ecology_output_mask(sample.features)
    layouts = {
        'A': ('weather_task', (6, 6)),
        'B': ('medium_response', (5, 1)),
        'C': ('task_contact', (5, 1, 3)),
        'T': ('quiet_entity', (3, 2, 1)),
    }
    if cluster not in layouts:
        return None
    flag, widths = layouts[cluster]
    if flag not in names:
        return None
    start = names.index(flag)
    flags = sample.features[:, start:start + (3 if cluster in ('A', 'B') else len(widths))] == 1.
    if not np.all(flags.sum(axis=1) == 1):
        raise ValueError(f'{cluster} 簇每行只能归属一个制样任务')
    if cluster in ('A', 'B'):
        flags = np.column_stack((flags[:, 0], flags[:, 1:].any(axis=1)))
    return np.repeat(flags, widths, axis=1)


def _error_metrics(predicted, expected, names, mask=None):
    difference = predicted.astype(np.float64) - expected
    if not np.isfinite(difference).all():
        raise FloatingPointError("M2 持出预测出现非有限数值")
    mask = np.ones_like(difference, dtype=bool) if mask is None else mask
    count = mask.sum(axis=0)
    if not count.all():
        raise ValueError('持出样本缺少至少一种输出的观测')
    errors = np.where(mask, difference, 0.)
    return {"mae": _column_metrics(np.abs(errors).sum(axis=0) / count, names),
            "rmse": _column_metrics(np.sqrt((errors ** 2).sum(axis=0) / count), names)}


def _development_score(predicted, routes, development, config):
    stats = routes.statistics(config)
    return {
        **_error_metrics(predicted, development.targets, development.target_names, _task_mask(config.cluster, development)),
        "routing": {
            "rows": stats.rows,
            "family_counts": stats.family_counts.tolist(),
            "expert_counts": stats.expert_counts.tolist(),
            "active_parameters_per_row": stats.active_parameters_per_row,
            "development_unique_parameters": int(stats.batch_unique_parameters),
        },
    }


def _write_candidate(output, result, development, report):
    predictor = result.predictor
    groups = development.route_groups
    anchors = _route_anchors(groups) if predictor.config.step_shared_routes and groups is not None else None
    source, source_routes = predictor.predict_with_routes(development.features, route_anchors=anchors)
    source_score = _development_score(source, source_routes, development, predictor.config)
    tensors = predictor.tensors()
    for name in predictor.weights:
        tensors[name] = tensors[name].astype(np.float16)
    exported = M2Predictor.from_tensors(predictor.config, tensors)

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".m2-training-") as directory:
        staging = Path(directory) / "candidate"
        staging.mkdir()
        checkpoint_path = staging / "checkpoint.safetensors"
        weight_path = staging / "weights-fp16.safetensors"
        result.save_checkpoint(checkpoint_path)
        exported.save(weight_path)
        reopened = M2Predictor.load(weight_path)
        quantized, quantized_routes = reopened.predict_with_routes(development.features, route_anchors=anchors)
        report["development"] = {
            "training_mean_baseline": _error_metrics(predictor.target_mean, development.targets,
                                                     development.target_names,
                                                     _task_mask(predictor.config.cluster, development)),
            "float32": source_score,
            "float16": _development_score(quantized, quantized_routes, development, reopened.config),
            "quantization": {
                "max_absolute_difference": _column_metrics(np.abs(source - quantized).max(axis=0), development.target_names),
                "rows_with_family_order_changes": int(np.any(source_routes.families != quantized_routes.families, axis=1).sum()),
                "rows_with_expert_order_changes": int(np.any(source_routes.experts != quantized_routes.experts, axis=(1, 2)).sum()),
            },
        }
        report["artifacts"] = {}
        for path in (checkpoint_path, weight_path):
            with path.open("rb") as source_file:
                digest = file_digest(source_file, "sha256").hexdigest()
            report["artifacts"][path.name] = {"sha256": digest, "bytes": path.stat().st_size}
        (staging / "report.json").write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                                             encoding="utf-8")
        if output.exists():
            raise FileExistsError(f"M2 输出目录已存在：{output}")
        staging.rename(output)
    return report


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True, help="正式制样 manifest.json 或其所在目录")
    parser.add_argument("--cluster", choices=CLUSTERS, required=True, help="本次训练的专家簇")
    parser.add_argument("--output", type=Path, required=True, help="尚未创建的本机候选目录")
    parser.add_argument("--epochs", type=int, default=18)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--learning-rate", type=float, default=.01)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--balance", type=float, default=.015)
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    args = parser.parse_args(argv)
    try:
        _validate_training_options(args.epochs, args.batch_size, args.learning_rate, args.seed, args.balance)
        output = args.output.resolve()
        if output.exists():
            raise ValueError(f"M2 输出目录已存在：{output}")
        if output.is_relative_to(_REPO_ROOT) and not output.is_relative_to(_REPO_ROOT / "assets"):
            raise ValueError("仓库内的 M2 训练输出必须存放在 Git 忽略的 assets/ 目录中")
        config, training, development, audit = _audit_training_inputs(args.dataset, args.cluster)
        if args.device == "gpu" and not mx.metal.is_available():
            raise ValueError("M2 GPU 训练需要可用的 MLX Metal 设备")
    except (OSError, ValueError) as error:
        parser.error(str(error))

    try:
        result = train_cluster(config, training.features, training.targets, epochs=args.epochs, batch_size=args.batch_size,
                               learning_rate=args.learning_rate, seed=args.seed, balance=args.balance,
                               device=getattr(mx, args.device), output_mask=_task_mask(config.cluster, training),
                               route_groups=training.route_groups if config.step_shared_routes else None,
                               progress=lambda epoch, loss: print(
                                   f'{config.cluster} 第 {epoch}/{args.epochs} 轮训练误差 {loss:.6f}',
                                   file=sys.stderr, flush=True))
        report = {
            "status": "candidate_trained",
            "cluster": config.cluster,
            "config": asdict(config),
            "parameters": config.parameters,
            "dataset_audit": audit,
            "feature_names": list(training.feature_names),
            "target_names": list(training.target_names),
            "training": {
                "rows": len(training.features), "losses": result.losses, "device": args.device, "seed": result.seed,
                "batch_size": result.batch_size, "learning_rate": result.learning_rate, "balance": result.balance,
            },
        }
        report = _write_candidate(output, result, development, report)
    except (OSError, ValueError, RuntimeError, FloatingPointError) as error:
        parser.exit(1, f"M2 候选训练未发布：{error}\n")
    print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
