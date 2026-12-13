"""M2 两层专家的容量、权重格式和离线 NumPy 推理。"""

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from math import prod
from pathlib import Path
from tempfile import NamedTemporaryFile
from types import MappingProxyType

import numpy as np
from safetensors import safe_open
from safetensors.numpy import save_file

CLUSTERS = ("G", "A", "B", "C", "D", "T")
ONLINE_CLUSTERS = ("A", "B", "C", "D")
ONLINE_PARAMETER_LIMIT = 4_100_000
WEIGHT_FORMAT = "m2-structured-top2-v1"


@dataclass(frozen=True)
class ExpertConfig:
    cluster: str
    inputs: int
    outputs: int
    context: int
    families: int
    experts_per_family: int
    width: int
    step_shared_routes: bool = False

    def __post_init__(self):
        if self.cluster not in CLUSTERS:
            raise ValueError(f"未知 M2 专家簇：{self.cluster}")
        sizes = (self.inputs, self.outputs, self.context, self.families, self.experts_per_family, self.width)
        if any(type(value) is not int or value < 1 for value in sizes):
            raise ValueError("专家簇的各项维度须为正整数")
        if min(self.families, self.experts_per_family) < 2:
            raise ValueError("两层 Top-2 各需要至少两个候选")
        if type(self.step_shared_routes) is not bool or self.step_shared_routes and self.cluster not in ONLINE_CLUSTERS:
            raise ValueError("只有在线专家簇可以共享同一步的路由")

    @property
    def parameter_shapes(self):
        context, families, per_family, width = self.context, self.families, self.experts_per_family, self.width
        experts = families * per_family
        return {
            "shared.weight": (context, self.inputs),
            "shared.bias": (context,),
            "family_router.weight": (families, context),
            "family_router.bias": (families,),
            "family_encode.weight": (families, context, context),
            "family_encode.bias": (families, context),
            "specialist_router.weight": (families, context, per_family),
            "specialist_router.bias": (families, per_family),
            "specialist_encode.weight": (experts, context, width),
            "specialist_encode.bias": (experts, width),
            "specialist_hidden.weight": (experts, width, width),
            "specialist_hidden.bias": (experts, width),
            "specialist_output.weight": (experts, width, self.outputs),
            "specialist_output.bias": (experts, self.outputs),
        }

    @property
    def parameters(self):
        return sum(prod(shape) for shape in self.parameter_shapes.values())

    def parameters_for_routes(self, families, specialists):
        """按实际使用的家族和专家切片计数，共享层与首层路由只计一次。"""
        shapes = self.parameter_shapes
        shared = sum(prod(shape) for name, shape in shapes.items() if name.startswith(("shared.", "family_router.")))
        family = sum(prod(shape[1:]) for name, shape in shapes.items()
                     if name.startswith(("family_encode.", "specialist_router.")))
        expert = sum(prod(shape[1:]) for name, shape in shapes.items()
                     if name.startswith(("specialist_encode.", "specialist_hidden.", "specialist_output.")))
        return shared + families * family + specialists * expert

    @property
    def active_parameters_per_row(self):
        return self.parameters_for_routes(2, 4)

    @property
    def maximum_step_parameters(self):
        return self.active_parameters_per_row if self.step_shared_routes else self.parameters


# 输入与输出宽度可由接线方覆盖，表内默认值用于估算容量。
_PRODUCTION = {
    "G": (64, 24, 40, 4, 4, 654),
    "A": (48, 16, 32, 3, 4, 432),
    "B": (48, 16, 32, 3, 4, 330),
    "C": (64, 24, 32, 4, 4, 558),
    "D": (64, 20, 32, 4, 4, 475),
    "T": (48, 16, 32, 4, 4, 410),
}


def production_config(cluster, inputs=None, outputs=None):
    if cluster not in _PRODUCTION:
        raise ValueError(f"未知 M2 专家簇：{cluster}")
    default_inputs, default_outputs, context, families, specialists, width = _PRODUCTION[cluster]
    return ExpertConfig(cluster, default_inputs if inputs is None else inputs,
                        default_outputs if outputs is None else outputs, context, families, specialists, width,
                        step_shared_routes=cluster in ONLINE_CLUSTERS)


@dataclass(frozen=True)
class ProductionCapacity:
    by_cluster: Mapping[str, ExpertConfig]

    @property
    def parameters(self):
        return sum(config.parameters for config in self.by_cluster.values())

    @property
    def online_active_per_row(self):
        """A/B/C/D 各执行一行的预算，世界主循环按实际工作批次取并集。"""
        return sum(self.by_cluster[cluster].active_parameters_per_row for cluster in ONLINE_CLUSTERS)


def production_capacity(configs=None):
    configs = {cluster: production_config(cluster) for cluster in CLUSTERS} if configs is None else configs
    if set(configs) != set(CLUSTERS) or any(cluster != config.cluster for cluster, config in configs.items()):
        raise ValueError("容量统计要求提供 G/A/B/C/D/T 六簇对应的配置")
    return ProductionCapacity(MappingProxyType({cluster: configs[cluster] for cluster in CLUSTERS}))


@dataclass(frozen=True)
class RouteStatistics:
    rows: int
    family_counts: np.ndarray
    expert_counts: np.ndarray
    active_parameters_per_row: int
    batch_unique_parameters: int


@dataclass(frozen=True)
class RouteTrace:
    """families 形状为 [N,2]，experts 形状为 [N,2,2]，后二者是家族内编号。"""

    families: np.ndarray
    experts: np.ndarray

    def statistics(self, config):
        families, experts = np.asarray(self.families), np.asarray(self.experts)
        if families.ndim != 2 or families.shape[1] != 2 or experts.shape != (*families.shape, 2):
            raise ValueError("两层专家路由的形状无效")
        if (families.dtype.kind not in "iu" or experts.dtype.kind not in "iu"
                or (families < 0).any() or (families >= config.families).any()
                or (experts < 0).any() or (experts >= config.experts_per_family).any()
                or (families[:, 0] == families[:, 1]).any() or (experts[..., 0] == experts[..., 1]).any()):
            raise ValueError("两层专家路由的编号无效")
        family_counts = np.bincount(families.astype(np.intp).ravel(), minlength=config.families)
        expert_ids = families.astype(np.intp)[..., None] * config.experts_per_family + experts.astype(np.intp)
        expert_counts = np.bincount(expert_ids.ravel(), minlength=config.families * config.experts_per_family)
        used = config.parameters_for_routes(np.count_nonzero(family_counts), np.count_nonzero(expert_counts))
        return RouteStatistics(len(families), family_counts, expert_counts.reshape(config.families, -1),
                               config.active_parameters_per_row if len(families) else 0, used if len(families) else 0)


def top_two(logits, xp):
    """两端使用同一个平局规则，分数相同选编号较小者。"""
    first = xp.argmax(logits, axis=-1, keepdims=True)
    remaining = xp.where(xp.arange(logits.shape[-1]) == first, -float("inf"), logits)
    second = xp.argmax(remaining, axis=-1, keepdims=True)
    return xp.concatenate((first, second), axis=-1)


def _softmax(logits):
    scores = np.exp(logits - logits.max(axis=-1, keepdims=True))
    return scores / scores.sum(axis=-1, keepdims=True)


def _silu(values):
    # 推理的各次仿射均返回独立数组，可以直接重用输出缓冲区。
    denominator = values.clip(-80., 80.)
    np.negative(denominator, out=denominator)
    np.exp(denominator, out=denominator)
    denominator += 1.
    np.divide(values, denominator, out=values)
    return values


def _atomic_save(path, tensors, metadata):
    path = Path(path)
    with NamedTemporaryFile(dir=path.parent, suffix=".safetensors", delete=False) as temporary:
        staging = Path(temporary.name)
    try:
        save_file(tensors, staging, metadata=metadata)
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


class M2Predictor:
    """只读一簇已加载权重，输入 [N,I]，输出原单位的 [N,O]。"""

    def __init__(self, config, weights, *, feature_mean=None, feature_scale=None, target_mean=None, target_scale=None):
        self.config = config
        shapes = config.parameter_shapes
        if set(weights) != set(shapes):
            raise ValueError("M2 权重文件的网络字段不匹配")
        self.weights = MappingProxyType({name: self._array(weights[name], shape) for name, shape in shapes.items()})
        self._compute_weights = {}
        for name, weight in self.weights.items():
            expanded = weight.astype(np.float32, copy=False)
            expanded.flags.writeable = False
            self._compute_weights[name] = expanded
        self.feature_mean = self._normalizer(feature_mean, config.inputs, 0.)
        self.feature_scale = self._normalizer(feature_scale, config.inputs, 1.)
        self.target_mean = self._normalizer(target_mean, config.outputs, 0.)
        self.target_scale = self._normalizer(target_scale, config.outputs, 1.)

    @staticmethod
    def _array(values, shape):
        data = np.array(values, copy=True)
        if data.shape != shape or data.dtype not in (np.float32, np.float16) or not np.isfinite(data).all():
            raise ValueError("M2 权重张量的形状、类型或数值无效")
        data.flags.writeable = False
        return data

    @classmethod
    def _normalizer(cls, values, width, default):
        data = np.full(width, default, dtype=np.float32) if values is None else np.asarray(values, dtype=np.float32)
        if default == 1. and (data <= 0).any():
            raise ValueError("M2 标准化尺度须大于零")
        return cls._array(data, (width,))

    def _affine(self, name, data, index=None):
        weight, bias = self._compute_weights[f"{name}.weight"], self._compute_weights[f"{name}.bias"]
        if index is None:
            return data @ weight.T + bias
        return data @ weight[index] + bias[index]

    def predict(self, features):
        return self.predict_with_routes(features)[0]

    def predict_with_routes(self, features, *, route_anchors=None, fixed_route=None):
        """同组从锚行选专家。固定路由用于同一步后续批次，门控权重仍逐行求值。"""
        config = self.config
        data = np.asarray(features, dtype=np.float32)
        if data.ndim != 2 or data.shape[1] != config.inputs or not np.isfinite(data).all():
            raise ValueError(f"{config.cluster} 簇特征需要有限的 [N,{config.inputs}] 数组")
        context = _silu(self._affine("shared", (data - self.feature_mean) / self.feature_scale))
        logits = self._affine("family_router", context)
        if len(data) and (type(route_anchors) is int and route_anchors == 0
                          or fixed_route is not None and fixed_route.families.shape == (1, 2)):
            return self._predict_shared_route(context, logits, fixed_route)
        anchors = None if route_anchors is None else np.broadcast_to(route_anchors, len(data))
        if fixed_route is None:
            families = top_two(logits if anchors is None else logits[anchors], np)
        else:
            families = np.broadcast_to(fixed_route.families, (len(data), 2))
        family_gates = _softmax(np.take_along_axis(logits, families, axis=-1))
        experts = np.empty((len(data), 2, 2), dtype=np.intp)
        result = np.zeros((len(data), config.outputs), dtype=np.float32)
        for family in np.unique(families):
            rows, family_positions = np.nonzero(families == family)
            encoded = _silu(self._affine("family_encode", context[rows], family))
            logits = self._affine("specialist_router", encoded, family)
            if fixed_route is None:
                routed = logits if anchors is None else logits[np.searchsorted(rows, anchors[rows])]
                specialists = top_two(routed, np)
            else:
                specialists = fixed_route.experts[0, family_positions]
            experts[rows, family_positions] = specialists
            specialist_gates = _softmax(np.take_along_axis(logits, specialists, axis=-1))
            for specialist in np.unique(specialists):
                selected, positions = np.nonzero(specialists == specialist)
                expert = family * config.experts_per_family + specialist
                values = _silu(self._affine("specialist_encode", encoded[selected], expert))
                values = _silu(self._affine("specialist_hidden", values, expert))
                values = self._affine("specialist_output", values, expert)
                gate = family_gates[rows[selected], family_positions[selected]] * specialist_gates[selected, positions]
                result[rows[selected]] += values * gate[:, None]
        return result * self.target_scale + self.target_mean, RouteTrace(families, experts)

    def _predict_shared_route(self, context, logits, fixed_route):
        """整批走同四名专家。每行仍有自己的门控权重。"""
        config = self.config
        families = top_two(logits[:1], np)[0] if fixed_route is None else fixed_route.families[0]
        family_gates = _softmax(logits[:, families])
        experts = np.empty((2, 2), dtype=np.intp)
        result = np.zeros((len(context), config.outputs), dtype=np.float32)
        # 沿用一般批次中按专家编号累加的顺序。
        for position in np.argsort(families):
            family = families[position]
            encoded = _silu(self._affine("family_encode", context, family))
            branch = self._affine("specialist_router", encoded, family)
            members = top_two(branch[:1], np)[0] if fixed_route is None else fixed_route.experts[0, position]
            experts[position] = members
            specialist_gates = _softmax(branch[:, members])
            for member in np.argsort(members):
                expert = family * config.experts_per_family + members[member]
                values = _silu(self._affine("specialist_encode", encoded, expert))
                values = _silu(self._affine("specialist_hidden", values, expert))
                values = self._affine("specialist_output", values, expert)
                gate = family_gates[:, position] * specialist_gates[:, member]
                result += values * gate[:, None]
        routes = RouteTrace(np.broadcast_to(families, (len(context), 2)),
                            np.broadcast_to(experts, (len(context), 2, 2)))
        return result * self.target_scale + self.target_mean, routes

    def tensors(self):
        return {**self.weights, "feature_mean": self.feature_mean, "feature_scale": self.feature_scale,
                "target_mean": self.target_mean, "target_scale": self.target_scale}

    def save(self, path):
        _atomic_save(path, self.tensors(), {"format": WEIGHT_FORMAT, "config": json.dumps(asdict(self.config))})

    @classmethod
    def from_tensors(cls, config, tensors):
        tensors = dict(tensors)
        normalizers = {name: tensors.pop(name, None) for name in ("feature_mean", "feature_scale", "target_mean", "target_scale")}
        if any(value is None for value in normalizers.values()):
            raise ValueError("M2 权重文件缺少标准化参数")
        return cls(config, tensors, **normalizers)

    @classmethod
    def load(cls, path):
        with safe_open(path, framework="numpy") as source:
            metadata = source.metadata() or {}
            if metadata.get("format") != WEIGHT_FORMAT:
                raise ValueError("M2 推理权重格式不匹配")
            config = ExpertConfig(**json.loads(metadata["config"]))
            return cls.from_tensors(config, {name: source.get_tensor(name) for name in source.keys()})
