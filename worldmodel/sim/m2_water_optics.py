"""M2 的单水面光路参考结算。"""

from math import hypot, sqrt

from worldmodel.chunks.m2_geography import geography_at, sea_at
from worldmodel.schema.units import Position, chunk_at
from worldmodel.schema.world_state import WorldState
from worldmodel.sim.geometry import EPSILON, line_blocked
from worldmodel.sim.stage_c_water import MIN_DEPTH


_REFRACTION = {"air": 1., "water": 1.333}


def _column(world: WorldState, point: Position) -> tuple[float, float | None]:
    x, _, z = point
    surface = world.surface(x, z)
    runtime = world.cultivation_runtime
    if runtime is not None and runtime.geography and surface.height < 0.:
        sample_sea = getattr(world.generator, 'sea_at', sea_at)
        sea = (sample_sea(world.key, point) if runtime.geography_seafloor
               else geography_at(world.key, point, seafloor=False))
        level = sea["sea_surface_m"]
        if level is not None and level > surface.height:
            return surface.height, level
    level = surface.height + surface.water_depth if surface.water_depth > MIN_DEPTH else None
    return surface.height, level


def _medium(height: float, bed: float, level: float | None) -> str:
    return "water" if level is not None and bed <= height < level else "air"


def _interface(
    observer: Position, target: Position, level: float, n1: float, n2: float,
) -> tuple[Position, float, float, Position]:
    """用斯涅尔定律求折射点，沿观察端的直线反推所见高度。"""
    h1, h2 = abs(observer[1] - level), abs(target[1] - level)
    dx, dz = target[0] - observer[0], target[2] - observer[2]
    width = hypot(dx, dz)
    if width <= EPSILON:
        fraction, c1, c2 = 0., 1., 1.
    else:
        low, high = 0., 1.
        for _ in range(48):
            mid = (low + high) * .5
            d1, d2 = width * mid, width * (1. - mid)
            if n1 * d1 / hypot(d1, h1) > n2 * d2 / hypot(d2, h2):
                high = mid
            else:
                low = mid
        fraction = (low + high) * .5
        d1, d2 = width * fraction, width * (1. - fraction)
        c1, c2 = h1 / hypot(d1, h1), h2 / hypot(d2, h2)
        if h1 == 0.:
            # 观察点贴在水面时，按水中一侧的方向取空气一侧的极限入射角。
            s1 = min(1., n2 * d2 / (n1 * hypot(d2, h2)))
            c1 = sqrt(1. - s1 * s1)
        if h2 == 0.:
            s2 = min(1., n1 * d1 / (n2 * hypot(d1, h1)))
            c2 = sqrt(1. - s2 * s2)
    hit = (observer[0] + dx * fraction, level, observer[2] + dz * fraction)
    apparent_y = level + (target[1] - level) * n1 * c1 / (n2 * c2) if c2 else level
    return hit, c1, c2, (target[0], apparent_y, target[2])


def _fresnel(n1: float, n2: float, c1: float, c2: float) -> float:
    if c1 == c2 == 0.:
        return 1.
    perpendicular = (n1 * c1 - n2 * c2) / (n1 * c1 + n2 * c2)
    parallel = (n2 * c1 - n1 * c2) / (n2 * c1 + n1 * c2)
    return min(1., (perpendicular**2 + parallel**2) * .5)


def _surface_crossing(world, observer, target, level, first, second):
    air, water = (observer, target) if first == "air" else (target, observer)
    n1, n2 = _REFRACTION[first], _REFRACTION[second]
    # 海面水位固定。局部水体沿途的水位可能变化，用交点处的现场水位校正。
    for _ in range(16):
        if not water[1] < level <= air[1]:
            break
        hit, c1, c2, projected = _interface(observer, target, level, n1, n2)
        bed_at_hit, level_at_hit = _column(world, hit)
        if level_at_hit is None or bed_at_hit >= level_at_hit:
            break
        if abs(level_at_hit - level) <= EPSILON:
            return hit, c1, projected, _fresnel(n1, n2, c1, c2)
        level = level_at_hit
    return None


def water_optics(world: WorldState, observer: Position, target: Position) -> dict:
    for point, name in ((observer, "observer"), (target, "target")):
        if chunk_at(point[0], point[2]) not in world.chunks:
            raise ValueError(f"{name} 不在活动范围")

    observer_bed, observer_level = _column(world, observer)
    target_bed, target_level = _column(world, target)
    first = _medium(observer[1], observer_bed, observer_level)
    second = _medium(target[1], target_bed, target_level)
    result = {
        "channel": f"{first}_direct",
        "observer_medium": first,
        "target_medium": second,
        "surface_hit": None,
        "cos_incidence": None,
        "reflectance": 0.,
        "transmittance": 0.,
        "projected": None,
    }
    if observer[1] < observer_bed or target[1] < target_bed:
        return dict(result, channel="blocked")

    reflection, projected, path = 0., target, (observer, target)
    if first != second:
        level = observer_level if first == "water" else target_level
        crossing = _surface_crossing(world, observer, target, level, first, second)
        if crossing is None:
            return dict(result, channel="blocked")
        hit, cosine, projected, reflection = crossing
        path = (observer, hit, target)
        result.update(channel="water_surface", surface_hit=hit, cos_incidence=cosine)

    if any(line_blocked(world, start, end, ignore=("player",)) for start, end in zip(path, path[1:])):
        return dict(result, channel="blocked")
    runtime = world.cultivation_runtime
    relics = runtime.components.get("relics") if runtime is not None else None
    occlusion = (relics.formation_occlusion(observer, target, via=result["surface_hit"], tick=world.tick)["visible"]
                 if relics else 0.)
    visibility = 1. - occlusion
    if visibility <= 0.:
        return dict(result, channel="blocked")
    reflected = visibility * reflection
    transmitted = visibility - reflected
    return dict(result, reflectance=reflected, transmittance=transmitted, projected=projected if transmitted else None)
