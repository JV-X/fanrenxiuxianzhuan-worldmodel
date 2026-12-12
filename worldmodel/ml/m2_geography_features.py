"""训练与运行期共用的 Chunk-G 地理输入。"""

import numpy as np

from worldmodel.chunks.m2_geography import (
    LANDMARKS, M2_BIOMES, SPIRIT_SOURCE_GROUPS, STAR_SEA_CENTER_XZ, biome_cell_anchors,
)
from worldmodel.chunks.macro_map import climate_grid
from worldmodel.schema.world_state import SurfaceGrid, WorldKey


GEOGRAPHY_FEATURES = (
    "x_m", "y_m", "z_m", "elevation_m", "temperature_c", "humidity", "woodland", "meadow", "rockland",
    "biome_cell_x", "biome_cell_z",
    *(f"anchor_{corner}_{biome}" for corner in ("sw", "se", "nw", "ne") for biome in M2_BIOMES),
    *(f"landmark_{name}_{column}" for name in LANDMARKS
      for column in ("dx_m", "dz_m", "half_x_m", "half_z_m")),
    "star_sea_dx_m", "star_sea_dz_m",
    *(f"spirit_{group}_{index}_{column}" for group, sources in SPIRIT_SOURCE_GROUPS.items()
      for index in range(len(sources)) for column in ("dx_m", "dy_m", "dz_m", "radius_m", "strength")),
)
GEOGRAPHY_TARGETS = (*M2_BIOMES, "spirit_background", "spirit_vein", "spirit_eye")
G_MAP_FEATURES = GEOGRAPHY_FEATURES
G_MAP_TARGETS = (*GEOGRAPHY_TARGETS, "seafloor_cut_m")


def geography_features(key: WorldKey, x, z, *, y=None) -> SurfaceGrid:
    """编码世界位置和原始蓝图。省略 y 时取同一坐标的宏观地面高度。"""
    if y is None:
        x, z = np.broadcast_arrays(x, z)
    else:
        x, z, y = np.broadcast_arrays(x, z, y)
    climate = climate_grid(key, x, z)
    if y is None:
        y = climate[..., 0]
    cell, anchors = biome_cell_anchors(key, x, z)
    anchor_columns = np.moveaxis(anchors.reshape(*x.shape, 4 * len(M2_BIOMES)), -1, 0)
    columns = [x, y, z, *np.moveaxis(climate, -1, 0), *np.moveaxis(cell, -1, 0), *anchor_columns]
    for landmark in LANDMARKS.values():
        lx, lz = landmark.center_xz
        columns.extend((x - lx, z - lz, *landmark.half_size_xz))
    sx, sz = STAR_SEA_CENTER_XZ
    columns.extend((x - sx, z - sz))
    for sources in SPIRIT_SOURCE_GROUPS.values():
        for (sx, sy, sz), radius, strength in sources:
            columns.extend((x - sx, y - sy, z - sz, radius, strength))
    return np.stack(np.broadcast_arrays(*columns), axis=-1)
