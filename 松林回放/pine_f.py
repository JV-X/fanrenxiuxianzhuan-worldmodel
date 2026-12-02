"""仅用已加载权重、当前状态及外部动作运行松林 F。"""

from dataclasses import replace
from pathlib import Path

import mlx.core as mx

from pine_dynamics import PineAction, PineState


WEIGHT_SHAPES = {"moisture": (2,), "heat": (2,), "events": (3,)}


def moisture_features(action: PineAction) -> tuple[float, float]:
    return (action.rain, float(action.rain == 0.0))


def heat_features(moisture: float, action: PineAction) -> tuple[float, float]:
    return (action.fire * (1.0 - moisture), float(action.fire == 0.0))


def _dot(weights: list[float], features: tuple[float, float]) -> float:
    return weights[0] * features[0] + weights[1] * features[1]


def next_moisture(state: PineState, action: PineAction, weights: list[float]) -> float:
    return min(1.0, max(0.0, state.moisture + _dot(weights, moisture_features(action))))


class PineF:
    def __init__(self, weights: dict[str, mx.array]):
        if any(name not in weights or weights[name].shape != shape for name, shape in WEIGHT_SHAPES.items()):
            raise ValueError("F 权重字段或维度不匹配")
        self.weights = weights
        self.moisture_weights = weights["moisture"].tolist()
        self.heat_weights = weights["heat"].tolist()
        self.event_thresholds = weights["events"].tolist()

    @classmethod
    def load(cls, path: Path) -> "PineF":
        if not path.is_file():
            raise FileNotFoundError(f"缺少 F 权重：{path}")
        return cls(mx.load(str(path)))

    def save(self, path: Path) -> None:
        mx.save_safetensors(str(path), self.weights)

    def step(self, state: PineState, action: PineAction) -> tuple[PineState, str | None]:
        moisture = next_moisture(state, action, self.moisture_weights)
        heat = max(0.0, state.heat + _dot(self.heat_weights, heat_features(moisture, action)))
        updated = replace(state, moisture=moisture, heat=heat)
        ignite_at, mark_at, finish_at = self.event_thresholds
        # 事件分类读取连续量或当前燃烧时长。已提交的离散状态保留至后续步骤。
        if state.burning:
            updated = replace(updated, burn_age=state.burn_age + 1)
            if updated.burn_age >= finish_at:
                return replace(updated, finished=True), "fire_ended"
            if not state.scorched and updated.burn_age >= mark_at:
                return replace(updated, scorched=True), "scorched"
        elif not state.finished and heat >= ignite_at:
            return replace(updated, burn_age=0), "ignited"
        return updated, None
