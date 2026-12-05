from dataclasses import dataclass
from hashlib import sha256

import numpy as np

from worldmodel.schema.units import CHUNK_SIZE_M
from worldmodel.schema.world_state import SurfaceGrid, WorldKey

_MACRO_SPACING_M = 8 * CHUNK_SIZE_M
RIVER_DEPTH_M = 1.2
BIOMES = ("woodland", "meadow", "rockland")


@dataclass(frozen=True, slots=True)
class MacroClimate:
    elevation_m: float
    temperature_c: float
    humidity: float
    biome_weights: tuple[float, float, float]


def coordinate_value(world: WorldKey, purpose: str, x: int, z: int) -> int:
    key = f"{world.seed}:{world.generator_version}:{purpose}:{x}:{z}"
    return int.from_bytes(sha256(key.encode("ascii")).digest()[:8], "big")


def _component(value: int, offset: int) -> float:
    return ((value >> offset) & 1023) / 1023


def _climate_corner(world: WorldKey, x: int, z: int) -> tuple[float, ...]:
    value = coordinate_value(world, "climate", x, z)
    elevation = 18 + 44 * _component(value, 0)
    temperature = 7 + 15 * _component(value, 10)
    humidity = 0.25 + 0.55 * _component(value, 20)
    weights = tuple(0.1 + _component(value, offset) for offset in (30, 40, 50))
    total = sum(weights)
    return elevation, temperature, humidity, *(weight / total for weight in weights)


def _macro_axis(position: float | SurfaceGrid) -> tuple[SurfaceGrid, SurfaceGrid, SurfaceGrid]:
    point = np.asarray(position, dtype=np.float64)
    tile = np.floor(point / _MACRO_SPACING_M).astype(np.int64)
    fraction = (point - tile * _MACRO_SPACING_M) / _MACRO_SPACING_M
    blend = fraction * fraction * (3 - 2 * fraction)
    return tile, fraction, blend


def _climate_lattice(world: WorldKey, ix: SurfaceGrid, iz: SurfaceGrid) -> SurfaceGrid:
    shape = np.broadcast_shapes(ix.shape, iz.shape)
    values = np.empty((*shape, 3 + len(BIOMES)))
    for tile_x in np.unique(ix):
        for tile_z in np.unique(iz):
            mask = np.broadcast_to((ix == tile_x) & (iz == tile_z), shape)
            values[mask] = _climate_corner(world, int(tile_x), int(tile_z))
    return values


def climate_grid(world: WorldKey, x: float | SurfaceGrid, z: float | SurfaceGrid) -> SurfaceGrid:
    """采样可广播的世界坐标，末轴依次为高程、气温、湿度和三项群系权重。"""
    ix, _, x_blend = _macro_axis(x)
    iz, _, z_blend = _macro_axis(z)
    s = x_blend[..., None]
    t = z_blend[..., None]
    south = (1 - s) * _climate_lattice(world, ix, iz) + s * _climate_lattice(world, ix + 1, iz)
    north = (1 - s) * _climate_lattice(world, ix, iz + 1) + s * _climate_lattice(world, ix + 1, iz + 1)
    return (1 - t) * south + t * north


def macro_climate(world: WorldKey, x: float, z: float) -> MacroClimate:
    elevation, temperature, humidity, woodland, meadow, rockland = map(float, climate_grid(world, x, z))
    return MacroClimate(elevation, temperature, humidity, (woodland, meadow, rockland))


def _river_anchor(world: WorldKey, ix: int, row: int) -> tuple[float, float, float]:
    value = coordinate_value(world, "river", ix, row)
    return (
        48 + 32 * _component(value, 0),
        18 + 8 * _component(value, 10),
        1.2 + _component(value, 20),
    )


def river_profile(world: WorldKey, x: float | SurfaceGrid, row: int) -> tuple[SurfaceGrid, ...]:
    """同一条河的中心偏移、宽度和沿河切向流速只受世界坐标控制。"""
    tile, fraction, blend = _macro_axis(x)
    start = np.empty((*tile.shape, 3))
    end = np.empty_like(start)
    for ix in np.unique(tile):
        start[tile == ix] = _river_anchor(world, int(ix), row)
        end[tile == ix] = _river_anchor(world, int(ix) + 1, row)
    across = blend[..., None]
    center, width, speed = np.moveaxis((1 - across) * start + across * end, -1, 0)
    slope = (end[..., 0] - start[..., 0]) * 6 * fraction * (1 - fraction) / _MACRO_SPACING_M
    direction = 1 if coordinate_value(world, "river-direction", 0, row) % 2 else -1
    flow_x = direction * speed / np.sqrt(1 + slope * slope)
    return center, width, flow_x, flow_x * slope


def river_fields(
    world: WorldKey, x: float | SurfaceGrid, z: float | SurfaceGrid, row: int
) -> tuple[SurfaceGrid, SurfaceGrid]:
    """以同一函数生成格心水域并查询块间接缝。"""
    if row % 2 == 0:
        shape = np.broadcast_shapes(np.shape(x), np.shape(z))
        return np.zeros(shape), np.zeros((*shape, 2))
    center, width, flow_x, flow_z = river_profile(world, x, row)
    distance = np.abs(z - (row * CHUNK_SIZE_M + center))
    profile = np.maximum(0, 1 - distance / (width / 2))
    flow = np.stack((profile * flow_x, profile * flow_z), axis=-1)
    return RIVER_DEPTH_M * profile, flow
