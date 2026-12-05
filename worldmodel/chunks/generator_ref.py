import numpy as np

from worldmodel.chunks.boundary import Boundary, coordinate_value, shared_boundary
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, ChunkCoord
from worldmodel.schema.world_state import InitialObject, PlanarPoint, SurfaceGrid, TerrainChunk, WorldKey

_RIVER_DEPTH_M = 1.2


def _height_grid(
    south: Boundary, north: Boundary, west: Boundary, east: Boundary, relief_m: float
) -> SurfaceGrid:
    fraction = np.linspace(0, 1, SURFACE_CELLS + 1)
    x, z = fraction[None, :], fraction[:, None]
    across = (1 - x) * west.height[:, None] + x * east.height[:, None]
    along = (1 - z) * south.height + z * north.height
    corner_south = (1 - x) * south.height[0] + x * south.height[-1]
    corner_north = (1 - x) * north.height[0] + x * north.height[-1]
    overlapping_corners = (1 - z) * corner_south + z * corner_north
    height = across + along - overlapping_corners
    height += (16 * relief_m) * x * (1 - x) * z * (1 - z)
    height[0, :] = south.height
    height[-1, :] = north.height
    height[:, 0] = west.height
    height[:, -1] = east.height
    height.flags.writeable = False
    return height


def generate_chunk(world: WorldKey, coord: ChunkCoord) -> TerrainChunk:
    cx, cz = coord
    south = shared_boundary(world, "x", coord)
    north = shared_boundary(world, "x", (cx, cz + 1))
    west = shared_boundary(world, "z", coord)
    east = shared_boundary(world, "z", (cx + 1, cz))
    value = coordinate_value(world, "interior", cx, cz)
    height = _height_grid(south, north, west, east, relief_m=(value % 1201 - 600) / 100)

    origin_x = cx * CHUNK_SIZE_M
    origin_z = cz * CHUNK_SIZE_M
    water_depth = np.zeros((SURFACE_CELLS, SURFACE_CELLS))
    river_centerline: tuple[PlanarPoint, ...] = ()
    road_centerline: tuple[PlanarPoint, ...] = ()
    if west.river is not None and east.river is not None:
        river_centerline = (
            (origin_x, origin_z + west.river.offset_m),
            (origin_x + CHUNK_SIZE_M, origin_z + east.river.offset_m),
        )
        cells = (np.arange(SURFACE_CELLS) + 0.5) * SURFACE_CELL_M
        fraction = cells / CHUNK_SIZE_M
        center = (1 - fraction) * west.river.offset_m + fraction * east.river.offset_m
        half_width = ((1 - fraction) * west.river.width_m + fraction * east.river.width_m) / 2
        distance = abs(cells[:, None] - center)
        water_depth[:] = _RIVER_DEPTH_M * np.maximum(0, 1 - distance / half_width)
    elif west.road is not None and east.road is not None:
        road_centerline = (
            (origin_x, origin_z + west.road.offset_m),
            (origin_x + CHUNK_SIZE_M, origin_z + east.road.offset_m),
        )
    water_depth.flags.writeable = False

    # 初始物体固定放在岸外格点，使用区块坐标签发稳定的身份。
    x_index = 4 + (value // 1201) % 24
    z_index = 3
    rock = InitialObject(
        id=f"{cx}:{cz}:rock:0",
        kind="rock",
        position=(
            origin_x + x_index * SURFACE_CELL_M,
            float(height[z_index, x_index]),
            origin_z + z_index * SURFACE_CELL_M,
        ),
    )
    return TerrainChunk(coord, height, water_depth, river_centerline, road_centerline, (rock,))
