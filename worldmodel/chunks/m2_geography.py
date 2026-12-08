"""M2 世界坐标中的参考群系、灵脉、海域与原作地标蓝图。"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from math import cos, hypot, sin
from types import MappingProxyType

import numpy as np

from worldmodel.chunks.macro_map import climate_grid, coordinate_value
from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, ChunkCoord, Position, chunk_at
from worldmodel.schema.world_state import PlanarPoint, SurfaceGrid, TerrainChunk, WorldKey, vector3

M2_BIOMES = (
    "pine-valley", "yue-town", "forbidden-swamp", "ancient-battlefield",
    "star-sea", "holy-mountain", "ice-fire-palace", "nether-wastes",
)

type BoundsXZ = tuple[float, float, float, float]
type ChunkGenerator = Callable[[WorldKey, ChunkCoord], TerrainChunk]

_BIOME_INDEX = {biome: index for index, biome in enumerate(M2_BIOMES)}
_BIOME_BASIS = np.eye(len(M2_BIOMES))
_BIOME_SPACING_M = 8 * CHUNK_SIZE_M
_VERTICES = np.arange(SURFACE_CELLS + 1) * SURFACE_CELL_M
_STAR_SEA_CENTER_XZ = (5504., 1152.)
_SEA_SURFACE_M = 0.


@dataclass(frozen=True, slots=True)
class Landmark:
    id: str
    name: str
    biome: str
    center_xz: PlanarPoint
    half_size_xz: PlanarPoint
    entrance_xz: PlanarPoint
    story_ids: tuple[str, ...]
    permission_zone: str | None = None

    @property
    def bounds_xz(self) -> BoundsXZ:
        x, z = self.center_xz
        half_x, half_z = self.half_size_xz
        return x - half_x, z - half_z, x + half_x, z + half_z

    def contains(self, x: float, z: float) -> bool:
        west, south, east, north = self.bounds_xz
        return west <= x < east and south <= z < north


# 群系与地标编号对应 S4，世界绝对坐标和拼接占地采用参考模拟器的布局。
LANDMARKS = MappingProxyType({landmark.id: landmark for landmark in (
    Landmark("shenshou-valley", "神手谷药庐", "pine-valley",
             (64., 64.), (60., 58.), (64., 6.), ("m2:shenshou-apothecary",)),
    Landmark("tainan-market", "太南谷坊市", "yue-town",
             (384., 128.), (54., 48.), (384., 80.), ("m2:tainan-market",), "tainan_market"),
    Landmark("yan-clan-fortress", "燕家堡", "yue-town",
             (640., 320.), (56., 54.), (640., 266.), ("m2:yan-fortress-market",)),
    Landmark("bloody-forbidden-ring", "血色禁地中心环形山", "forbidden-swamp",
             (896., 640.), (90., 88.), (896., 552.), ("m2:blood-trial-open:0",)),
    Landmark("yellow-maple-terrace", "黄枫谷牵机堂", "pine-valley",
             (1216., 256.), (62., 56.), (1216., 200.), ("m2:yellow-maple-terrace",)),
    Landmark("hundred-herb-garden", "百药园", "pine-valley",
             (1344., 448.), (38., 38.), (1344., 410.), ("m2:hundred-herb-garden",)),
    Landmark("ancient-battlefield-ruins", "金鼓原古战场", "ancient-battlefield",
             (1920., 896.), (125., 96.), (1920., 800.), ("m2:demonic-invasion-resolved",)),
    Landmark("luoyun-breakthrough", "落云宗药园结婴洞府", "pine-valley",
             (2304., 1792.), (76., 68.), (2304., 1724.), ("m2:luoyun-breakthrough",)),
    Landmark("huanglong-defense", "黄龙山防线", "ancient-battlefield",
             (3328., 2560.), (98., 92.), (3328., 2468.), ("m2:huanglong-battle-resolved",)),
    Landmark("coastal-mountain-port", "魁星岛港口", "star-sea",
             (4736., 1152.), (66., 54.), (4736., 1098.), ("m2:kuixing-port",)),
    Landmark("celestial-city-watergate", "天星城悬瀑水门", "holy-mountain",
             (6144., 1152.), (42., 42.), (6144., 1110.), ("m2:tianxing-watergate",), "tianxing_city"),
    Landmark("celestial-sacred-mountain", "天星城圣山", "holy-mountain",
             (6272., 1152.), (110., 106.), (6272., 1046.), ("m2:tianxing-sacred-mountain",), "tianxing_city"),
    Landmark("spirit-abyss", "虚天殿灵渊之地", "nether-wastes",
             (5824., 1984.), (60., 58.), (5824., 1926.), ("m2:xutian-spirit-abyss",)),
    Landmark("ice-fire-trial", "虚天殿冰火道", "ice-fire-palace",
             (6016., 2112.), (44., 54.), (6016., 2058.), ("m2:xutian-ice-fire-trial",)),
    Landmark("xutian-inner-hall", "虚天殿内殿", "ice-fire-palace",
             (6144., 2304.), (56., 56.), (6144., 2248.), ("m2:xutian-appearance:0",)),
    Landmark("outer-sea-transport-hall", "外海传送厅", "star-sea",
             (7424., 1536.), (44., 40.), (7424., 1496.), ("m2:outer-sea-transport",)),
)})

_PERMISSION_LANDMARKS = tuple(landmark for landmark in LANDMARKS.values() if landmark.permission_zone is not None)
_ISLAND_LANDMARKS = tuple(LANDMARKS[key] for key in (
    "coastal-mountain-port", "celestial-city-watergate", "celestial-sacred-mountain", "outer-sea-transport-hall",
))


def _spirit_field(*sources: tuple[Position, float, float]) -> CultivationField:
    return CultivationField.from_dict({
        "base_spirit": 0.,
        "sources": [
            {"kind": "spirit", "position": list(position), "radius": radius, "strength": strength}
            for position, radius, strength in sources
        ],
    })


_VEIN_FIELD = _spirit_field(
    ((1216., 45., 256.), 410., .47),
    ((2304., 48., 1792.), 360., .54),
    ((6272., 70., 1152.), 480., .61),
)
_EYE_FIELD = _spirit_field(
    ((1216., 45., 256.), 52., .88),
    ((2304., 48., 1792.), 42., .84),
    ((6272., 70., 1152.), 66., .91),
)


def spirit_sources_config() -> list[dict]:
    """返回可叠入 CultivationField 配置的灵脉与灵眼源项。"""
    return _VEIN_FIELD.to_dict()["sources"] + _EYE_FIELD.to_dict()["sources"]


def _smoothstep(value):
    return value * value * (3 - 2 * value)


def _corner_weights(key: WorldKey, ix: SurfaceGrid, iz: SurfaceGrid) -> SurfaceGrid:
    x_corners, x_indices = np.unique(ix, return_inverse=True)
    z_corners, z_indices = np.unique(iz, return_inverse=True)
    biomes = np.array([
        [coordinate_value(key, "m2-biome", int(x), int(z)) % len(M2_BIOMES) for x in x_corners]
        for z in z_corners
    ])
    return _BIOME_BASIS[biomes[z_indices.reshape(iz.shape), x_indices.reshape(ix.shape)]]


def _world_biome_weights(key: WorldKey, x, z, climate: SurfaceGrid) -> SurfaceGrid:
    x, z = np.asarray(x), np.asarray(z)
    ix = np.floor(x / _BIOME_SPACING_M).astype(np.int64)
    iz = np.floor(z / _BIOME_SPACING_M).astype(np.int64)
    u = _smoothstep(x / _BIOME_SPACING_M - ix)[..., None]
    v = _smoothstep(z / _BIOME_SPACING_M - iz)[..., None]
    south = _corner_weights(key, ix, iz) * (1 - u) + _corner_weights(key, ix + 1, iz) * u
    north = _corner_weights(key, ix, iz + 1) * (1 - u) + _corner_weights(key, ix + 1, iz + 1) * u
    weights = .03 + south * (1 - v) + north * v

    # 让无名地区的群系与已有的林、草、岩、湿度和高程相符。
    elevation, _, humidity, woodland, meadow, rockland = np.moveaxis(climate, -1, 0)
    highland = np.clip((elevation - 18.) / 44., 0., 1.)
    weights *= .65 + np.stack((
        woodland, meadow, humidity, 1 - humidity, 1 - highland, highland,
        rockland, .5 * (rockland + humidity),
    ), axis=-1)

    sx, sz = _STAR_SEA_CENTER_XZ
    coast = _smoothstep(np.clip(1 - np.hypot(x - sx, z - sz) / 2250., 0., 1.))
    weights[..., _BIOME_INDEX["star-sea"]] += 5. * coast
    for landmark in LANDMARKS.values():
        lx, lz = landmark.center_xz
        radius = 3 * max(landmark.half_size_xz)
        blend = _smoothstep(np.clip(1 - np.hypot(x - lx, z - lz) / radius, 0., 1.))
        weights[..., _BIOME_INDEX[landmark.biome]] += 8. * blend

    return weights / weights.sum(axis=-1, keepdims=True)


def decorate_m2_generator(generate: ChunkGenerator) -> ChunkGenerator:
    """为 M2 专用生成器补上八群系格点，沿用原生成器的地表碰撞与物件。"""
    def generate_m2(key: WorldKey, coord: ChunkCoord) -> TerrainChunk:
        terrain = generate(key, coord)
        cx, cz = coord
        x = cx * CHUNK_SIZE_M + _VERTICES[None, :]
        z = cz * CHUNK_SIZE_M + _VERTICES[:, None]
        weights = _world_biome_weights(key, x, z, climate_grid(key, x, z))
        weights.flags.writeable = False
        return replace(terrain, biome_weights=weights)

    return generate_m2


def _zone_at(x: float, z: float) -> str | None:
    return next((landmark.permission_zone for landmark in _PERMISSION_LANDMARKS if landmark.contains(x, z)), None)


def permission_zone_at(position: Position) -> str | None:
    """按水平占地判断坊市和城池管辖区，东缘和北缘归相邻地面。"""
    x, _, z = vector3(position)
    return _zone_at(x, z)


def _landmark_record(landmark: Landmark) -> dict:
    return {
        "id": landmark.id,
        "name": landmark.name,
        "biome": landmark.biome,
        "center_xz": landmark.center_xz,
        "bounds_xz": landmark.bounds_xz,
        "entrance_xz": landmark.entrance_xz,
        "story_ids": landmark.story_ids,
    }


def landmarks_in_chunk(coord: ChunkCoord) -> tuple[dict, ...]:
    """裁剪蓝图占地，只在包含主入口的区块提供入口和剧情 ID。"""
    west, south = (axis * CHUNK_SIZE_M for axis in coord)
    east, north = west + CHUNK_SIZE_M, south + CHUNK_SIZE_M
    parts = []
    for landmark in LANDMARKS.values():
        left, bottom, right, top = landmark.bounds_xz
        x1, z1, x2, z2 = max(west, left), max(south, bottom), min(east, right), min(north, top)
        if x1 < x2 and z1 < z2:
            owns_entrance = chunk_at(*landmark.entrance_xz) == coord
            parts.append({
                **_landmark_record(landmark),
                "bounds_xz": (x1, z1, x2, z2),
                "entrance_xz": landmark.entrance_xz if owns_entrance else None,
                "story_ids": landmark.story_ids if owns_entrance else (),
                "owns_entrance": owns_entrance,
            })
    return tuple(parts)


def _sea_at(x: float, y: float, z: float, elevation: float, sea_weight: float) -> dict:
    # 海盆从基准高程下切，岛屿附近的切深沿外缘平滑恢复。
    slope = _smoothstep(max(0., (sea_weight - .15) / .85))
    island_cut = 1.
    for landmark in _ISLAND_LANDMARKS:
        lx, lz = landmark.center_xz
        radius = max(landmark.half_size_xz)
        distance = hypot(x - lx, z - lz)
        island_cut = min(island_cut, _smoothstep(min(1., max(0., (distance - radius) / (2 * radius)))))
    seabed = elevation - 480. * slope * island_cut
    column = max(0., _SEA_SURFACE_M - seabed)
    submerged = column > 0 and seabed <= y < _SEA_SURFACE_M
    current = (0., 0.)
    if submerged:
        fraction = _smoothstep(min(1., (_SEA_SURFACE_M - y) / 60.)) * min(1., column / 60.)
        current = ((.8 + .2 * cos(z / 1536.)) * fraction, .35 * sin(x / 2048.) * fraction)
    return {
        "sea_surface_m": _SEA_SURFACE_M if column else None,
        "seabed_m": seabed if column else None,
        "sea_depth_m": column,
        "submerged": submerged,
        "deep_current_mps": current,
    }


def geography_at(key: WorldKey, position: Position) -> dict:
    """查询世界坐标对应的群系、灵气底场、地标、城池管辖与参考海深。"""
    x, y, z = vector3(position)
    climate = climate_grid(key, x, z)
    weights = {
        biome: float(weight)
        for biome, weight in zip(M2_BIOMES, _world_biome_weights(key, x, z, climate), strict=True)
    }
    vein = _VEIN_FIELD.sample((x, y, z), moon_phase=0., rain=0., roof=0.)["spirit"]
    eye = _EYE_FIELD.sample((x, y, z), moon_phase=0., rain=0., roof=0.)["spirit"]
    return {
        "biome": max(weights, key=weights.__getitem__),
        "biome_weights": weights,
        "landmarks": tuple(
            _landmark_record(landmark)
            for landmark in LANDMARKS.values() if landmark.contains(x, z)
        ),
        "permission_zone": _zone_at(x, z),
        "spirit_background": min(1., .1 + vein + eye),
        "spirit_vein": vein,
        "spirit_eye": eye,
        **_sea_at(x, y, z, float(climate[0]), weights["star-sea"]),
    }
