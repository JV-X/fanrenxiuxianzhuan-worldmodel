import numpy as np

from worldmodel.chunks.boundary import Boundary, Crossing, coordinate_value, shared_boundary
from worldmodel.chunks.macro_map import RIVER_DEPTH_M, climate_grid, river_fields, river_profile
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, ChunkCoord, chunk_at
from worldmodel.schema.world_state import InitialObject, PlanarPoint, SurfaceGrid, TerrainChunk, WorldKey

_VERTICES = np.arange(SURFACE_CELLS + 1) * SURFACE_CELL_M
_CELL_CENTERS = (np.arange(SURFACE_CELLS) + 0.5) * SURFACE_CELL_M
_FRACTION = _VERTICES / CHUNK_SIZE_M


def _legacy_height_grid(
    south: Boundary, north: Boundary, west: Boundary, east: Boundary, relief_m: float
) -> SurfaceGrid:
    x, z = _FRACTION[None, :], _FRACTION[:, None]
    across = (1 - x) * west.height[:, None] + x * east.height[:, None]
    along = (1 - z) * south.height + z * north.height
    corner_south = (1 - x) * south.height[0] + x * south.height[-1]
    corner_north = (1 - x) * north.height[0] + x * north.height[-1]
    overlapping_corners = (1 - z) * corner_south + z * corner_north
    height = across + along - overlapping_corners
    height += (16 * relief_m) * x * (1 - x) * z * (1 - z)
    return height


def _copy_edges(
    grid: SurfaceGrid, south: SurfaceGrid, north: SurfaceGrid, west: SurfaceGrid, east: SurfaceGrid
) -> None:
    grid[0, :] = south
    grid[-1, :] = north
    grid[:, 0] = west
    grid[:, -1] = east


def _legacy_river(
    x: float | SurfaceGrid, z: float | SurfaceGrid, west: Crossing, east: Crossing
) -> tuple[SurfaceGrid, SurfaceGrid]:
    fraction = x / CHUNK_SIZE_M
    center = (1 - fraction) * west.offset_m + fraction * east.offset_m
    half_width = ((1 - fraction) * west.width_m + fraction * east.width_m) / 2
    distance = abs(z - center)
    profile = np.maximum(0, 1 - distance / half_width)
    return RIVER_DEPTH_M * profile, np.stack((profile, np.zeros_like(profile)), axis=-1)


def initial_water_at(world: WorldKey, x: float, z: float) -> tuple[float, PlanarPoint]:
    """查询初生水域的连续水深和水平流速。"""
    cx, cz = chunk_at(x, z)
    if world.generator_version != 1:
        depth, flow = river_fields(world, x, z, cz)
    elif cz % 2:
        west = shared_boundary(world, "z", (cx, cz)).river
        east = shared_boundary(world, "z", (cx + 1, cz)).river
        depth, flow = _legacy_river(x - cx * CHUNK_SIZE_M, z - cz * CHUNK_SIZE_M, west, east)
    else:
        return 0.0, (0.0, 0.0)
    return float(depth), (float(flow[0]), float(flow[1]))


def generate_chunk(world: WorldKey, coord: ChunkCoord) -> TerrainChunk:
    cx, cz = coord
    south = shared_boundary(world, "x", coord)
    north = shared_boundary(world, "x", (cx, cz + 1))
    west = shared_boundary(world, "z", coord)
    east = shared_boundary(world, "z", (cx + 1, cz))
    value = coordinate_value(world, "interior", cx, cz)
    relief = (value % 1201 - 600) / 100

    origin_x = cx * CHUNK_SIZE_M
    origin_z = cz * CHUNK_SIZE_M
    x = origin_x + _VERTICES[None, :]
    z = origin_z + _VERTICES[:, None]
    climate = climate_grid(world, x, z)
    biome_weights = climate[..., 3:].copy()
    _copy_edges(biome_weights, south.biome_weights, north.biome_weights, west.biome_weights, east.biome_weights)

    water_x = origin_x + _CELL_CENTERS[None, :]
    water_z = origin_z + _CELL_CENTERS[:, None]
    water_depth = np.zeros((SURFACE_CELLS, SURFACE_CELLS))
    water_flow = np.zeros((*water_depth.shape, 2))
    river_centerline: tuple[PlanarPoint, ...] = ()
    road_centerline: tuple[PlanarPoint, ...] = ()
    if world.generator_version == 1:
        height = _legacy_height_grid(south, north, west, east, relief)
        if west.river is not None and east.river is not None:
            river_centerline = (
                (origin_x, origin_z + west.river.offset_m),
                (origin_x + CHUNK_SIZE_M, origin_z + east.river.offset_m),
            )
            water_depth, water_flow = _legacy_river(
                _CELL_CENTERS[None, :], _CELL_CENTERS[:, None], west.river, east.river
            )
    else:
        depth, _ = river_fields(world, x, z, cz)
        envelope = (4 * _FRACTION * (1 - _FRACTION)) ** 2
        height = climate[..., 0] - depth + relief * envelope[:, None] * envelope[None, :]
        if west.river is not None:
            river_z = origin_z + river_profile(world, x[0], cz)[0]
            river_centerline = tuple((float(px), float(pz)) for px, pz in zip(x[0], river_z, strict=True))
            water_depth, water_flow = river_fields(world, water_x, water_z, cz)
    if west.road is not None and east.road is not None:
        road_centerline = (
            (origin_x, origin_z + west.road.offset_m),
            (origin_x + CHUNK_SIZE_M, origin_z + east.road.offset_m),
        )
    _copy_edges(height, south.height, north.height, west.height, east.height)
    for grid in (height, water_depth, water_flow, biome_weights):
        grid.flags.writeable = False

    # 初始物体放于岸外格点，身份固定于区块坐标。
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
    return TerrainChunk(
        coord, height, water_depth, river_centerline, road_centerline, (rock,),
        water_flow=water_flow, biome_weights=biome_weights,
    )
