"""以每层的实际格点观测学习区域风误差。"""

import numpy as np

from worldmodel.ml.model_stage_a import INPUTS, SCALES
from worldmodel.schema.units import AIR_CELLS

CELL_COUNT = AIR_CELLS ** 2
REGIONAL_INPUTS = 2 * INPUTS
WIND_ALONG = 6
WIND_SCALE = float(SCALES[WIND_ALONG])
PREFIX = "regional."


def regional_features(rows):
    cells = rows.reshape(-1, CELL_COUNT, INPUTS)
    return np.concatenate((cells.mean(axis=1), cells.max(axis=1) - cells.min(axis=1)), axis=1)


class RegionalWind:
    def __init__(self, weights):
        first = weights.get("encode.bias")
        if first is None or first.ndim != 2 or not 1 <= first.shape[-1] <= 512:
            raise ValueError("区域风专家宽度无效")
        width, size = first.shape[-1], REGIONAL_INPUTS
        shapes = {
            "mean": (size,), "scale": (size,), "router.weight": (6, size), "router.bias": (6,),
            "encode.weight": (6, size, width), "encode.bias": (6, width),
            "hidden.weight": (6, width, width), "hidden.bias": (6, width),
            "decode.weight": (6, width, 1), "decode.bias": (6, 1),
        }
        if weights.keys() != shapes.keys() or any(
            tensor.shape != shapes[name] or not np.isfinite(tensor).all() for name, tensor in weights.items()
        ) or (weights["scale"] <= 0.).any():
            raise ValueError("区域风权重字段、形状或数值无效")
        self.weights = {name: values.astype(np.float32, copy=False) for name, values in weights.items()}

    def predict(self, observations):
        from worldmodel.ml.moe_layers import SparseMoE

        data = (observations - self.weights["mean"]) / self.weights["scale"]
        return SparseMoE.predict_cpu(data, self.weights)[:, 0] * WIND_SCALE

    def __call__(self, rows, output, *, observations=None):
        inputs = regional_features(rows) if observations is None else observations
        correction = self.predict(inputs)
        values = np.array(output, copy=True)
        values.reshape(-1, CELL_COUNT, values.shape[-1])[..., WIND_ALONG] += correction[:, None]
        return values
