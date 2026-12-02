"""加载松木、御剑、剑气和双灵兽的联合权重。"""

from pathlib import Path

import mlx.core as mx

from beast_dynamics import Action, Beast, Frame, SPECIES, World, advance, update_beast
from combat_f import CombatF


BEAST_SHAPES = {"beast_motion": (2, 2), "beast_healing": (2,), "beast_trigger": (2,), "beast_duration": (2, 3)}


class BeastF:
    def __init__(self, weights: dict[str, mx.array]):
        for name, shape in BEAST_SHAPES.items():
            if name not in weights or weights[name].shape != shape:
                raise ValueError(f"双灵兽 F 权重字段或维度错误：{name}")
        self.weights = weights
        self.combat = CombatF(weights)
        self.parameters = {}
        columns = [weights[key].tolist() for key in BEAST_SHAPES]
        for species, (motion, healing, trigger, durations) in zip(SPECIES, zip(*columns, strict=True), strict=True):
            self.parameters[species] = (*motion, healing, trigger, tuple(durations))

    @classmethod
    def load(cls, path: Path) -> "BeastF":
        if not path.is_file():
            raise FileNotFoundError(f"缺少双灵兽 F 权重：{path}")
        return cls(mx.load(str(path)))

    def save(self, path: Path) -> None:
        mx.save_safetensors(str(path), self.weights)

    def predict_beast(self, species: str, animal: Beast) -> Beast:
        return update_beast(species, animal, *self.parameters[species])

    def step(self, state: World, action: Action) -> Frame:
        return advance(state, action, self.predict_beast, self.combat.judge, self.combat.flight.step, self.combat.flight.pine.step)
