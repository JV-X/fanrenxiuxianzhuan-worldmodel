"""重载剑气、御剑与松木权重，在共同状态里推演。"""

from pathlib import Path

import mlx.core as mx

from combat_dynamics import CombatAction, CombatFrame, CombatState, advance
from flight_f import FLIGHT_SHAPES, FlightF
from pine_f import WEIGHT_SHAPES


COMBAT_SHAPES = {"sword_hit": (1,), "sword_damage": (2,), "sword_interrupt": (2, 2)}


def damage_basis(effort: float, injury: float) -> tuple[float, float]:
    return effort, effort * injury


class CombatF:
    def __init__(self, weights: dict[str, mx.array]):
        for name, shape in {**WEIGHT_SHAPES, **FLIGHT_SHAPES, **COMBAT_SHAPES}.items():
            if name not in weights or weights[name].shape != shape:
                raise ValueError(f"剑气 F 权重字段或维度错误：{name}")
        self.weights = weights
        self.flight = FlightF(weights)
        self.hit_distance = weights["sword_hit"].item()
        self.damage_weights = weights["sword_damage"].tolist()
        self.thresholds = dict(zip(("charging", "casting"), weights["sword_interrupt"].tolist(), strict=True))

    @classmethod
    def load(cls, path: Path) -> "CombatF":
        if not path.is_file():
            raise FileNotFoundError(f"缺少剑气 F 权重：{path}")
        return cls(mx.load(str(path)))

    def save(self, path: Path) -> None:
        mx.save_safetensors(str(path), self.weights)

    def judge(self, distance: float, effort: float, injury: float, phase: str) -> tuple[bool, float, bool]:
        if distance > self.hit_distance:
            return False, injury, False
        damage = sum(weight * value for weight, value in zip(self.damage_weights, damage_basis(effort, injury)))
        slope, limit = self.thresholds.get(phase, (0.0, float("inf")))
        return True, min(1.0, injury + damage), damage + slope * injury >= limit

    def step(self, state: CombatState, action: CombatAction) -> CombatFrame:
        return advance(state, action, self.judge, self.flight.step, self.flight.pine.step)
