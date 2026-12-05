from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

import numpy as np

from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELLS, ChunkCoord
from worldmodel.schema.world_state import SurfaceGrid, WorldKey

type EdgeAxis = Literal["x", "z"]


@dataclass(frozen=True, slots=True)
class Crossing:
    offset_m: int
    width_m: int


@dataclass(frozen=True, slots=True, eq=False)
class Boundary:
    height: SurfaceGrid
    river: Crossing | None = None
    road: Crossing | None = None


def coordinate_value(world: WorldKey, purpose: str, x: int, z: int) -> int:
    key = f"{world.seed}:{world.generator_version}:{purpose}:{x}:{z}"
    return int.from_bytes(sha256(key.encode("ascii")).digest()[:8], "big")


def _corner_height(world: WorldKey, x: int, z: int) -> float:
    return 24.0 + (coordinate_value(world, "corner", x, z) % 1601) / 100


def shared_boundary(world: WorldKey, axis: EdgeAxis, start: ChunkCoord) -> Boundary:
    """Return the edge starting at the lowest grid corner, with samples along axis."""
    x, z = start
    end_x = x + (axis == "x")
    end_z = z + (axis == "z")
    low = _corner_height(world, x, z)
    high = _corner_height(world, end_x, end_z)
    value = coordinate_value(world, f"edge-{axis}", x, z)
    midpoint = (low + high) / 2 + (value % 601 - 300) / 100
    distance = np.linspace(0, CHUNK_SIZE_M, SURFACE_CELLS + 1)
    heights = np.interp(distance, (0, CHUNK_SIZE_M / 2, CHUNK_SIZE_M), (low, midpoint, high))
    heights.flags.writeable = False

    if axis == "z":
        # 首轮试验地形在相邻两行分别验证河道和道路。
        offset = 32 + (value // 601) % 65
        if z % 2:
            return Boundary(heights, river=Crossing(offset, width_m=20))
        return Boundary(heights, road=Crossing(offset, width_m=6))
    return Boundary(heights)
