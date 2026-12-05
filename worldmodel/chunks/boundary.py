from dataclasses import dataclass
from typing import Literal

import numpy as np

from worldmodel.chunks.macro_map import climate_grid, coordinate_value, river_fields, river_profile
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELLS, ChunkCoord
from worldmodel.schema.world_state import PlanarPoint, SurfaceGrid, WorldKey

type EdgeAxis = Literal["x", "z"]


@dataclass(frozen=True, slots=True)
class Crossing:
    offset_m: float
    width_m: float
    flow_mps: PlanarPoint = (0.0, 0.0)


@dataclass(frozen=True, slots=True, eq=False)
class Boundary:
    height: SurfaceGrid
    river: Crossing | None = None
    road: Crossing | None = None
    biome_weights: SurfaceGrid | None = None


def _legacy_corner_height(world: WorldKey, x: int, z: int) -> float:
    return 24.0 + (coordinate_value(world, "corner", x, z) % 1601) / 100


def _legacy_edge(world: WorldKey, axis: EdgeAxis, x: int, z: int, distance: SurfaceGrid) -> SurfaceGrid:
    low = _legacy_corner_height(world, x, z)
    high = _legacy_corner_height(world, x + (axis == "x"), z + (axis == "z"))
    value = coordinate_value(world, f"edge-{axis}", x, z)
    midpoint = (low + high) / 2 + (value % 601 - 300) / 100
    return np.interp(distance, (0, CHUNK_SIZE_M / 2, CHUNK_SIZE_M), (low, midpoint, high))


def shared_boundary(world: WorldKey, axis: EdgeAxis, start: ChunkCoord) -> Boundary:
    """按较低的世界坐标指定边起点，两侧区块共享同一坐标和流向。"""
    cx, cz = start
    distance = np.linspace(0, CHUNK_SIZE_M, SURFACE_CELLS + 1)
    x = cx * CHUNK_SIZE_M + (distance if axis == "x" else 0)
    z = cz * CHUNK_SIZE_M + (distance if axis == "z" else 0)
    climate = climate_grid(world, x, z)
    if world.generator_version == 1:
        height = _legacy_edge(world, axis, cx, cz, distance)
    else:
        depth, _ = river_fields(world, x, z, cz)
        height = climate[..., 0] - depth
    height.flags.writeable = False
    biomes = climate[..., 3:].copy()
    biomes.flags.writeable = False

    river = road = None
    if axis == "z":
        value = coordinate_value(world, f"edge-{axis}", cx, cz)
        offset = 32 + (value // 601) % 65
        if cz % 2 == 0:
            road = Crossing(offset, width_m=6)
        elif world.generator_version == 1:
            river = Crossing(offset, width_m=20, flow_mps=(1.0, 0.0))
        else:
            center, width, flow_x, flow_z = map(float, river_profile(world, x, cz))
            river = Crossing(center, width, (flow_x, flow_z))
    return Boundary(height, river, road, biomes)
