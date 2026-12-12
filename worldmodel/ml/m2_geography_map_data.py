"""为 139 列 G 地理蓝图生成群系、灵场和海床的参考标签。"""

from math import cos, pi, sin, sqrt
from random import Random

import numpy as np

from worldmodel.chunks.m2_geography import (
    BIOME_SPACING_M, LANDMARKS, SPIRIT_SOURCE_GROUPS, STAR_SEA_CENTER_XZ, _EYE_FIELD,
    _SURFACE_SPIRIT_BONUSES, _VEIN_FIELD, _sea_bed_grid, _world_biome_weights,
)
from worldmodel.chunks.macro_map import climate_grid
from worldmodel.ml.m2_geography_features import G_MAP_FEATURES, G_MAP_TARGETS, geography_features
from worldmodel.schema.cultivation_field import blend_spirit
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M
from worldmodel.schema.world_state import WorldKey


G_MAP_RECIPE_ID = "macro-geography-raw-blueprint-with-seafloor-v4"
G_MAP_SOURCES = (
    "chunks/generator_ref.py", "chunks/m2_geography.py", "chunks/macro_map.py", "ml/m2_geography_features.py",
    "ml/m2_geography_map_data.py", "schema/cultivation_field.py", "schema/world_state.py", "schema/units.py",
)


def geography_map_configuration(split, seed):
    random = Random(seed)
    if split == "training":
        layout = "m2-g-training-four-quadrants-and-sea-radials"
        west, east = (-46, -11), (11, 46)
        south, north = (-46, -11), (11, 46)
        anchors = ((west, north), (west, south), (east, north), (east, south)) * 2
        anchors += (((-10, 1), (-10, 1)), ((1, 11), (1, 11)))
        coast_phase = 0.
        landmark_offsets = ((.05, .85), (.97, 1.1), (1.65, 2.8))
        spirit_turn = (0., 2. * pi)
    elif split == "development":
        layout = "m2-g-development-east-anchor-and-diagonal-islands"
        anchors = (((13, 38), (-42, -15)),) * 7
        coast_phase = pi / 12.
        landmark_offsets = ((.15, .78), (.91, 1.19), (1.4, 2.5))
        spirit_turn = (pi / 8., 17. * pi / 8.)
    else:
        raise ValueError("G 地理地图须从训练或开发种子生成")
    surface_points = []

    for wild_x, wild_z in anchors:
        left = random.randrange(*wild_x) * BIOME_SPACING_M
        south = random.randrange(*wild_z) * BIOME_SPACING_M
        x = left + random.uniform(.08, .92) * BIOME_SPACING_M
        z = south + random.uniform(.08, .92) * BIOME_SPACING_M
        surface_points.append((x, z))
        # 另选较粗群系格的接缝和一个流式区块边，接缝左右的有效输入都入样。
        wet_edge = south + CHUNK_SIZE_M * random.randrange(1, 7)
        for offset in (-SURFACE_CELL_M, 0., SURFACE_CELL_M):
            surface_points.extend(((left + offset, z), (x, south + offset), (x, wet_edge + offset)))

    sea_x, sea_z = STAR_SEA_CENTER_XZ
    for ring, (near, far) in enumerate(((35., 380.), (390., 780.), (800., 1280.),
                                       (1300., 1900.), (1920., 2350.), (2400., 3100.))):
        for ray in range(12):
            angle = coast_phase + (ray + random.uniform(.08, .9)) * (pi / 6.)
            distance = random.uniform(near, far)
            if ring % 2 == 0:
                distance = sqrt(random.uniform(near * near, far * far))
            x, z = sea_x + cos(angle) * distance, sea_z + sin(angle) * distance
            surface_points.append((x, z))

    for feature in LANDMARKS.values():
        lx, lz = feature.center_xz
        dx, dz = feature.half_size_xz
        for low, high in landmark_offsets:
            angle = random.uniform(0., 2. * pi)
            distance = random.uniform(low, high)
            surface_points.append((lx + dx * distance * cos(angle), lz + dz * distance * sin(angle)))

    x, z = np.asarray(surface_points).T
    positions = np.column_stack((x, climate_grid(WorldKey(seed), x, z)[:, 0], z)).tolist()
    for sources in SPIRIT_SOURCE_GROUPS.values():
        for (sx, sy, sz), radius, _ in sources:
            for fraction in (.05, .16, .32, .56, .75, .88, .96, 1.04, 1.19, 1.45):
                theta = random.uniform(*spirit_turn)
                vertical = random.uniform(-.95, .95)
                distance = radius * (fraction + random.uniform(-.02, .02))
                horizontal = distance * sqrt(1. - vertical * vertical)
                positions.append([sx + horizontal * cos(theta), sy + vertical * distance, sz + horizontal * sin(theta)])
    return layout, {"positions": positions}


def geography_map_frames(key, configuration):
    points = np.asarray(configuration["positions"], dtype=np.float64)
    x, y, z = points.T
    features = geography_features(key, x, z, y=y)
    climate = climate_grid(key, x, z)
    biomes = _world_biome_weights(key, x, z, climate)
    _, cut = _sea_bed_grid(x, z, climate[:, 0], biomes)
    moon_weather = {"moon_phase": 0., "rain": 0., "roof": 0.}
    positions = points.tolist()
    spirit = []
    bonuses = biomes @ _SURFACE_SPIRIT_BONUSES
    for position, bonus in zip(positions, bonuses, strict=True):
        vein = _VEIN_FIELD.sample(position, **moon_weather)["spirit"]
        eye = _EYE_FIELD.sample(position, **moon_weather)["spirit"]
        spirit.append((blend_spirit(.1, (vein, eye), float(bonus)), vein, eye))
    targets = np.column_stack((biomes, spirit, cut))
    return [{"features": inputs, "targets": outputs}
            for inputs, outputs in zip(features.tolist(), targets.tolist(), strict=True)]
