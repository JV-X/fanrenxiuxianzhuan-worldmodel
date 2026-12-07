"""S3 的试玩摆位与初始水潭，沿用世界模型处理碰撞和所有后续状态。"""

from dataclasses import replace

import numpy as np

from worldmodel.chunks.boundary import coordinate_value
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS
from worldmodel.schema.world_state import InitialObject


def decorate(generate):
    def generate_playtest(key, coord):
        terrain = generate(key, coord)
        return populate(key, terrain)
    return generate_playtest


def populate(key, terrain):
    cx, cz = terrain.coord
    height, water, ice = terrain.height, terrain.water_depth, None
    objects = list(terrain.objects)

    if terrain.coord == (0, 0):
        height, water, ice = _practice_pond(terrain)
    for index in range(4):
        value = coordinate_value(key, f"playtest-pine-{index}", cx, cz)
        x = 2 + (value % 7) * 4
        z = 2 + (value // 7 % 7) * 4
        if water[z, x] > .05 or (terrain.coord == (0, 0) and 10 <= x <= 25 and 8 <= z <= 22):
            continue
        _place(objects, height, cx, cz, x, z, "pine", index)

    if terrain.coord == (0, 0):
        for kind, x, z in (
            ("pine", 15, 13), ("pine", 14, 13), ("pine", 18, 13), ("pine", 20, 17), ("crate", 16, 14), ("trial_rock", 14, 15),
            ("rock_fuel", 14, 15), ("shelter_roof", 12, 17), ("shelter_wall", 11, 17),
        ):
            _place(objects, height, cx, cz, x, z, kind, "trial")
    return replace(terrain, height=height, water_depth=water, objects=tuple(objects), initial_ice=ice,
                   starter_temperature=-1.2 if ice is not None else None)


def _place(objects, height, cx, cz, x, z, kind, suffix):
    position = (
        cx * CHUNK_SIZE_M + x * SURFACE_CELL_M,
        float(height[z, x]),
        cz * CHUNK_SIZE_M + z * SURFACE_CELL_M,
    )
    objects.append(InitialObject(f"{cx}:{cz}:{kind}:{suffix}:{x}:{z}", kind, position))


def _practice_pond(terrain):
    # 编辑器和发行包共用同一训练场。所有改动都位于区块内，保留 G 的共享边界。
    x, z = np.meshgrid(np.arange(SURFACE_CELLS + 1), np.arange(SURFACE_CELLS + 1))
    dx, dz = (x - 22) / 4.5, (z - 14) / 3.7
    r2 = dx**2 + dz**2
    blend = np.clip((1.30 - r2) / .40, 0, 1)
    bowl = terrain.height[14, 22] - 3.2 * np.maximum(0, 1 - r2)
    height = terrain.height * (1 - blend) + bowl * blend

    center = (height[:-1, :-1] + height[1:, :-1] + height[:-1, 1:] + height[1:, 1:]) / 4
    wet = (r2[:-1, :-1] + r2[1:, 1:]) * .5 < .9
    depth = np.where(wet, np.maximum(0, terrain.height[14, 22] - center), 0)
    water = np.maximum(terrain.water_depth, depth)
    ice = np.where((x[:-1, :-1] < 21) & (depth > .06) & (depth < 1.9), .065, 0.)
    return height, water, ice
