from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class Material:
    density: float
    conductivity: float
    ignition: float | None
    absorbency: float
    impact_limit: float
    compression_limit: float
    electrical: float
    friction: float
    restitution: float


# 不同形态共属于七类材质。强度使用焦耳和牛顿。
MATERIALS = MappingProxyType({
    "dry_wood": Material(550, .12, 260, .09, 380, 5_500, .02, .60, .15),
    "live_wood": Material(750, .19, 320, .12, 950, 11_000, .03, .62, .12),
    "rock": Material(2600, 1.8, None, .005, 25_000, 600_000, .01, .70, .35),
    "soil": Material(1600, .45, None, .16, 2_000, 23_000, .10, .55, .04),
    "metal": Material(7800, 45, None, .001, 40_000, 1_000_000, 1., .45, .50),
    "water": Material(1000, .60, None, 0, float("inf"), 0, .75, .0, .0),
    "ice": Material(917, 2.2, None, 0, 600, 4_000, .28, .08, .13),
    "cloth": Material(300, .04, 220, .30, 100, 600, .01, .52, .04),
    "flesh": Material(1050, .50, None, .02, 160, 3_000, .90, .55, .04),
})
