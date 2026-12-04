"""从已保存的权重推演松木和御剑受火。"""

from pathlib import Path

import mlx.core as mx

from flight_dynamics import FlightAction, FlightState, add, clamp, scale, swept_distance
from pine_f import PineF, WEIGHT_SHAPES


# 低于此值的模型输出属于拟合边界的浮点噪声。
MIN_EXPOSURE = 1e-5

FLIGHT_SHAPES = {"flight_motion": (1,), "flight_exposure": (2,), "flight_injury": (2,)}


def injury_features(effort: float, exposure: float) -> tuple[float, float]:
    return effort * exposure, float(exposure == 0.0)


class FlightF:
    def __init__(self, weights: dict[str, mx.array]):
        for name, shape in {**WEIGHT_SHAPES, **FLIGHT_SHAPES}.items():
            if name not in weights or weights[name].shape != shape:
                raise ValueError(f"御剑 F 权重字段或维度错误：{name}")
        self.weights = weights
        self.pine = PineF({name: weights[name] for name in WEIGHT_SHAPES})
        self.motion = weights["flight_motion"].item()
        self.exposure_offset, self.exposure_slope = weights["flight_exposure"].tolist()
        self.damage, self.recovery = weights["flight_injury"].tolist()

    @classmethod
    def load(cls, path: Path) -> "FlightF":
        if not path.is_file():
            raise FileNotFoundError(f"缺少御剑 F 权重：{path}")
        return cls(mx.load(str(path)))

    def save(self, path: Path) -> None:
        mx.save_safetensors(str(path), self.weights)

    def step(self, state: FlightState, action: FlightAction) -> tuple[FlightState, float]:
        position = add(state.position, scale(action.velocity, self.motion))
        exposure = 0.0
        if action.effort:
            distance = swept_distance(state.position, position, action)
            exposure = clamp(self.exposure_offset + self.exposure_slope * distance / action.radius, 0, 1)
        if exposure < MIN_EXPOSURE:
            exposure = 0.0
        heat_input, recovery_input = injury_features(action.effort, exposure)
        injury = state.injury + self.damage * heat_input + self.recovery * recovery_input
        return FlightState(position, clamp(injury, 0, 1)), exposure
