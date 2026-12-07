"""从独立观测拟合导电路径衰减及受击热量、伤害。"""

from pathlib import Path

import numpy as np
from safetensors import SafetensorError, safe_open

from worldmodel.sim.stage_c_electric import ElectricEdge, resolve_lightning, route_conduction

MODEL_FORMAT = "s2-electric-matter-v1"


class ElectricMatterModel:
    def __init__(self, edge_weights, effect_weights, event_floor):
        self.edge_weights = np.asarray(edge_weights, dtype=np.float64)
        self.effect_weights = np.asarray(effect_weights, dtype=np.float64)
        self.event_floor = float(event_floor)
        if (
            self.edge_weights.shape != (len(ElectricEdge), 2) or self.effect_weights.shape != (2, 2)
            or not np.isfinite(self.edge_weights).all() or not np.isfinite(self.effect_weights).all()
            or not 0. <= self.event_floor < 1.
        ):
            raise ValueError("导电权重或有效强度边界不合法")
        self.parameter_count = self.edge_weights.size + self.effect_weights.size + 1
        self._attenuation = tuple(map(tuple, self.edge_weights.tolist()))
        self._outcomes = tuple(map(tuple, self.effect_weights.tolist()))

    def _attenuate(self, edge, conductivity, charge):
        baseline, material = self._attenuation[edge]
        retained = min(1., max(0., baseline + conductivity * material))
        return retained * charge

    def _effects(self, charge, direct):
        heat, injury = self._outcomes[direct]
        return max(0., heat * charge), max(0., injury * charge)

    def _conduct(self, world, entities, position, struck, strength, contacts):
        return route_conduction(
            world, entities, position, struck, strength, contacts,
            attenuate=self._attenuate, event_floor=self.event_floor,
        )

    def apply_lightning(self, world, entities, contacts, heat, ctx):
        resolve_lightning(world, entities, contacts, heat, ctx, conduct=self._conduct, effects=self._effects)

    @classmethod
    def load(cls, path: Path):
        try:
            with safe_open(str(path), framework="numpy") as source:
                metadata = source.metadata() or {}
                if metadata.get("format") != MODEL_FORMAT or set(source.keys()) != {
                    "edge_weights", "effect_weights", "event_floor",
                }:
                    raise ValueError("不支持的导电权重或包含多余字段")
                edge, effect, cutoff = (
                    source.get_tensor(key) for key in ("edge_weights", "effect_weights", "event_floor")
                )
                if cutoff.shape != (1,) or edge.dtype != np.float16 or effect.dtype != np.float16:
                    raise ValueError("导电权重形状或精度无效")
                return cls(edge, effect, cutoff[0])
        except SafetensorError as error:
            raise ValueError("无法读取导电模型权重") from error
