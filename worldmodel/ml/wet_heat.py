"""学习受热后的失水、物体温升、蒸汽和水温。"""

from math import isfinite
from pathlib import Path

import numpy as np
from safetensors import SafetensorError, safe_open

from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.schema.materials import MATERIALS

FORMAT = "s2-wet-heat-direct-v1"
MATERIAL_NAMES = tuple(MATERIALS)
INPUT_DIM = 9
_OUTPUT_SCALES = np.array([5., .08, .01], dtype=np.float32)


def _capacity_basis(dose, knots):
    logged = np.log1p(np.asarray(dose, dtype=np.float64))
    return np.maximum(logged[..., None] - knots, 0.)


def _features(values, capacity):
    heat, wet, temp, conductivity, immersed, depth, water_temp = np.moveaxis(np.asarray(values), -1, 0)
    submerged = immersed >= 1.
    available = np.where(submerged, 0., capacity)
    return np.stack((
        np.log1p(heat), wet, temp, np.log1p(conductivity), submerged, np.log1p(depth), water_temp,
        available - wet, np.minimum(available, wet),
    ), axis=-1).astype(np.float32)


def _bounded_updates(values, capacity, prediction):
    _, wet, temperature, _, immersion, _, _ = np.moveaxis(np.asarray(values), -1, 0)
    submerged = immersion >= 1.
    evaporated = np.where(submerged, 0., np.minimum(wet, np.maximum(capacity, 0.)))
    remaining = wet - evaporated
    temperature_delta, vapor, water_delta = np.moveaxis(np.asarray(prediction), -1, 0)
    # 输入约束只决定能量流向，变化幅度来自模型。
    temperature_delta = np.where(submerged, temperature_delta,
                                 np.where(remaining > 0., 0., np.maximum(temperature_delta, 0.)))
    temperature_delta = np.clip(temperature + temperature_delta, -100., 1200.) - temperature
    vapor = np.where(submerged | (evaporated > 0.), np.maximum(vapor, 0.), 0.)
    water_delta = np.where(submerged, np.maximum(water_delta, 0.), 0.)
    return np.stack((evaporated, temperature_delta, vapor, water_delta), axis=-1)


class WetHeatModel:
    def __init__(self, knots, evaporation_weights, center, scale, experts, gain=None):
        self.knots = knots
        self.evaporation_weights = evaporation_weights
        self.center = center
        self.scale = scale
        self.experts = experts
        self.gain = gain

    def _capacity(self, raw_heat):
        # 第一层 ReLU 的位置由训练输入范围确定，输出由参考标签拟合。
        basis = _capacity_basis(raw_heat, self.knots)
        return np.clip(basis @ self.evaporation_weights, 0., 1.)

    def _outputs(self, features):
        data = (features - self.center) / self.scale
        flat = data.reshape(-1, INPUT_DIM)
        result = SparseMoE.predict_cpu(flat, self.experts)
        return np.sinh(np.clip(result, -10., 10.)).reshape(*data.shape[:-1], -1) * _OUTPUT_SCALES

    def updates(self, values):
        capacity = self._capacity(np.asarray(values)[..., 0])
        return _bounded_updates(values, capacity, self._outputs(_features(values, capacity)))

    def spend_heat(self, world, entity, contact, sources):
        gain = 1. if self.gain is None else float(self.gain[MATERIAL_NAMES.index(entity.material)])
        raw = sum(value for value in sources if value > 0. and isfinite(value))
        if raw == 0.:
            entity.temp = min(1200., max(-100., entity.temp))
            return gain
        submerged = contact.immersion >= 1.
        water_temp = depth = 0.
        if submerged:
            chunk, row, col = world.surface_cell(*entity.pos[::2])
            depth = float(chunk.water_depth[row, col])
            water_temp = float(chunk.water_temp[row, col])
        values = np.array(
            (raw, entity.wetness, entity.temp, contact.material.conductivity, contact.immersion,
             depth, water_temp), dtype=np.float64,
        )
        evaporated, temperature, steam, water = self.updates(values)
        entity.wetness -= float(evaporated)
        entity.temp += float(temperature)
        contact.steam += float(steam)
        if submerged:
            chunk.water_temp[row, col] = min(1200., water_temp + float(water))
        return gain

    @classmethod
    def load(cls, path: Path):
        try:
            with safe_open(str(path), framework="numpy") as source:
                metadata = source.metadata() or {}
                if metadata.get("format") != FORMAT or "learned_rates" in metadata:
                    raise ValueError("不支持的湿热权重格式或含停用学习通道")
                width = int(metadata["width"])
                experts = int(metadata["experts"])
                if not (1 <= width <= 128 and 2 <= experts <= 8):
                    raise ValueError("湿热网络尺寸无效")
                data = {key: source.get_tensor(key) for key in source.keys()}
        except (KeyError, SafetensorError) as error:
            raise ValueError("湿热权重文件不完整") from error
        shapes = {
            "router.weight": (experts, INPUT_DIM), "router.bias": (experts,),
            "encode.weight": (experts, INPUT_DIM, width), "encode.bias": (experts, width),
            "hidden.weight": (experts, width, width), "hidden.bias": (experts, width),
            "decode.weight": (experts, width, len(_OUTPUT_SCALES)),
            "decode.bias": (experts, len(_OUTPUT_SCALES)),
            "input_mean": (INPUT_DIM,), "input_scale": (INPUT_DIM,),
            "gain": (len(MATERIAL_NAMES),),
        }
        knots = data.get("knots")
        if knots is None or knots.ndim != 1 or len(knots) < 2:
            raise ValueError("湿热蒸发节点无效")
        shapes.update({"knots": knots.shape, "evaporation_weights": knots.shape})
        if data.keys() != shapes.keys() or any(
            data[key].shape != shape or not np.isfinite(data[key]).all()
            for key, shape in shapes.items()
        ):
            raise ValueError("湿热权重字段或形状无效")
        if (np.diff(knots) <= 0.).any() or knots[0] != 0. or (
            data["input_scale"] <= 0.
        ).any() or (data["gain"] <= 0.).any():
            raise ValueError("湿热权重范围无效")
        if any(data[key].dtype != np.float16 for key in shapes if "." in key):
            raise ValueError("湿热专家权重需使用 FP16")
        expert_weights = {key: data[key].astype(np.float32) for key in shapes if "." in key}
        return cls(knots, data["evaporation_weights"], data["input_mean"], data["input_scale"],
                   expert_weights, data["gain"])
