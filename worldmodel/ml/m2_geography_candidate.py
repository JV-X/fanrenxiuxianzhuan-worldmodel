"""把 G 候选接入世界坐标查询和真实区块生成。"""

from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache

import numpy as np

from worldmodel.chunks.collision import GroundCollider
from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.m2_geography import (
    LANDMARKS, M2_BIOMES, ChunkGenerator, _EYE_FIELD, _landmark_record, _legacy_sea_at,
    _sea_bed_grid, _sea_protection_grid, _sea_record, _smoothstep, _SURFACE_SPIRIT_BONUSES, _VEIN_FIELD,
    _world_biome_weights, decorate_m2_generator, permission_zone_at, sea_at,
)
from worldmodel.chunks.macro_map import climate_grid
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_geography_features import GEOGRAPHY_FEATURES, GEOGRAPHY_TARGETS, G_MAP_TARGETS, geography_features
from worldmodel.schema.cultivation_field import blend_spirit
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, ChunkCoord, Position, chunk_at
from worldmodel.schema.world_state import WorldKey, vector3

_INPUTS = len(GEOGRAPHY_FEATURES)
_BIOMES = len(M2_BIOMES)
_OUTPUTS = len(GEOGRAPHY_TARGETS)
_MAP_OUTPUTS = len(G_MAP_TARGETS)
_VERTICES = np.arange(SURFACE_CELLS + 1, dtype=np.float64) * SURFACE_CELL_M
_MIX_BORDER_M = 4 * SURFACE_CELL_M


def _biome_weights(values):
    positive = np.clip(values[..., :_BIOMES].astype(np.float64), 0., 1.)
    total = positive.sum(axis=-1, keepdims=True)
    return np.divide(positive, total, out=np.full_like(positive, 1. / _BIOMES), where=total > 0.)


def _geography_record(position, biomes, point_output, sea):
    x, _, z = position
    weights = dict(zip(M2_BIOMES, map(float, biomes), strict=True))
    background, vein, eye = map(float, np.clip(point_output[_BIOMES:_OUTPUTS], 0., 1.))
    return {
        "biome": max(weights, key=weights.__getitem__),
        "biome_weights": weights,
        "landmarks": tuple(_landmark_record(landmark) for landmark in LANDMARKS.values() if landmark.contains(x, z)),
        "permission_zone": permission_zone_at(position),
        "spirit_background": background,
        "spirit_vein": vein,
        "spirit_eye": eye,
        **sea,
    }


class GeographyCandidate:
    """用 G 权重生成 M2 群系、灵场和海床，同一坐标的接缝沿用共享蓝图。"""

    def __init__(self, trace: CandidateTrace, generate: ChunkGenerator = generate_chunk):
        checkpoint = trace.summary(sample_limit=0)["checkpoints"].get("G", {})
        config = checkpoint.get("config", {})
        if config.get("inputs") != _INPUTS or config.get("outputs") not in (_OUTPUTS, _MAP_OUTPUTS):
            raise ValueError(f"G 地理候选必须显式加载 {_INPUTS} 输入、{_OUTPUTS} 或 {_MAP_OUTPUTS} 输出的权重")
        self._trace = trace
        self._generate = generate
        self._has_seafloor = config["outputs"] == _MAP_OUTPUTS

    def __call__(self, key: WorldKey, coord: ChunkCoord):
        return self._generate(key, coord)

    def for_m2(self, *, seafloor: bool, tick: Callable[[], int], generate: ChunkGenerator | None = None):
        return _BoundGeography(self, self._generate if generate is None else generate, seafloor=seafloor, tick=tick)

    def _predict(self, rows, tick):
        values = self._trace.predict("G", np.asarray(rows, dtype=np.float32), tick=tick)
        if not np.isfinite(values).all():
            raise ValueError("G 候选输出出现非有限数值")
        return values

    def at(self, key: WorldKey, position: Position, *, tick: int) -> dict:
        """旧权重保留逐点查询口径，有海床头时从同一生成地形取样。"""
        if self._has_seafloor:
            return self.for_m2(seafloor=True, tick=lambda: tick).geography_at(key, position)
        x, y, z = vector3(position)
        ground = geography_features(key, x, z)
        point = geography_features(key, x, z, y=y)
        ground_output, point_output = self._predict((ground, point), tick)
        return _geography_record((x, y, z), _biome_weights(ground_output), point_output, sea_at(key, (x, y, z)))

    def _map_geometry(self, key, x, z, climate, tick):
        x, z = np.broadcast_arrays(x, z)
        dx, dz = np.remainder(x, CHUNK_SIZE_M), np.remainder(z, CHUNK_SIZE_M)
        border = np.minimum(np.minimum(dx, CHUNK_SIZE_M - dx), np.minimum(dz, CHUNK_SIZE_M - dz))
        # 共享边两侧的一格参与同一次临水判断，按原接缝规则生成。
        inland = _smoothstep(np.clip((border - SURFACE_CELL_M) / _MIX_BORDER_M, 0., 1.))
        protection = _sea_protection_grid(x, z)
        mix = np.minimum(inland, protection)
        weights = np.zeros((*x.shape, _BIOMES))
        cut = np.zeros(x.shape)
        predicted = mix > 0.
        if predicted.any():
            values = self._predict(geography_features(key, x[predicted], z[predicted]), tick)
            weights[predicted] = _biome_weights(values) * mix[predicted, None]
            cut[predicted] = np.clip(values[:, _OUTPUTS], 0., 480. * protection[predicted]) * mix[predicted]
        anchored = mix < 1.
        if anchored.any():
            lx, lz, raw = x[anchored], z[anchored], climate[anchored]
            reference = _world_biome_weights(key, lx, lz, raw)
            _, boundary_cut = _sea_bed_grid(lx, lz, raw[:, 0], reference)
            weights[anchored] += reference * (1. - mix[anchored, None])
            cut[anchored] += boundary_cut * (1. - mix[anchored])
        return weights, cut

    def decorate(self, generate: ChunkGenerator, *, tick: Callable[[], int]) -> ChunkGenerator:
        """保留旧权重的八群系覆盖入口。"""
        def generate_candidate(key: WorldKey, coord: ChunkCoord):
            observed_tick = tick()
            terrain = generate(key, coord)
            x, z = np.meshgrid(coord[0] * CHUNK_SIZE_M + _VERTICES, coord[1] * CHUNK_SIZE_M + _VERTICES)
            rows = geography_features(key, x, z)
            values = np.empty((*x.shape, _BIOMES), dtype=np.float64)

            def fill(index):
                features = rows[index]
                predicted = self._predict(features.reshape(-1, _INPUTS), observed_tick)
                values[index] = _biome_weights(predicted).reshape(*features.shape[:-1], _BIOMES)

            interior = slice(1, -1)
            fill((interior, interior))
            # 两侧以相同次序推理同一整条接缝，避免不同批形状计算时的舍入差。
            for side in (0, -1):
                fill((interior, side))
                fill((side, interior))
                fill((side, 0))
                fill((side, -1))
            values.flags.writeable = False
            return replace(terrain, biome_weights=values)

        return generate_candidate


class _BoundGeography:
    def __init__(self, candidate, generate, *, seafloor, tick):
        self._candidate = candidate
        self._seafloor = seafloor
        self._tick = tick
        if candidate._has_seafloor:
            def geometry(key, x, z, climate):
                return candidate._map_geometry(key, x, z, climate, tick())

            source = decorate_m2_generator(generate, seafloor=seafloor, geometry=geometry)
        else:
            source = candidate.decorate(decorate_m2_generator(generate, seafloor=seafloor), tick=tick)
        self._generator = lru_cache(maxsize=64)(source)

    def __call__(self, key, coord):
        return self._generator(key, coord)

    @staticmethod
    def _biomes_at(chunk, x, z):
        local_x = (x - chunk.coord[0] * CHUNK_SIZE_M) / SURFACE_CELL_M
        local_z = (z - chunk.coord[1] * CHUNK_SIZE_M) / SURFACE_CELL_M
        col, row = min(int(local_x), SURFACE_CELLS - 1), min(int(local_z), SURFACE_CELLS - 1)
        u, v = local_x - col, local_z - row
        weights = chunk.biome_weights[row:row + 2, col:col + 2]
        return (1. - v) * ((1. - u) * weights[0, 0] + u * weights[0, 1]) + v * (
            (1. - u) * weights[1, 0] + u * weights[1, 1]
        )

    def sea_at(self, key, position):
        x, y, z = vector3(position)
        if not self._seafloor:
            climate = climate_grid(key, x, z)
            biome = _world_biome_weights(key, x, z, climate)
            return _legacy_sea_at(x, y, z, float(climate[0]), float(biome[M2_BIOMES.index("star-sea")]))
        if not self._candidate._has_seafloor:
            return sea_at(key, (x, y, z))
        terrain = self(key, chunk_at(x, z))
        return _sea_record(x, y, z, GroundCollider.from_chunk(terrain).height_at(x, z))

    def spirit_surface_bonus_at(self, key, x, z):
        terrain = self(key, chunk_at(x, z))
        return float(self._biomes_at(terrain, x, z) @ _SURFACE_SPIRIT_BONUSES)

    def geography_at(self, key, position):
        x, y, z = vector3(position)
        terrain = self(key, chunk_at(x, z))
        weights = self._biomes_at(terrain, x, z)
        if self._candidate._has_seafloor:
            # 地图和吐纳共用固定灵源契约。候选群系决定同一块地的灵气增益。
            conditions = {'moon_phase': 0., 'rain': 0., 'roof': 0.}
            vein = _VEIN_FIELD.sample((x, y, z), **conditions)['spirit']
            eye = _EYE_FIELD.sample((x, y, z), **conditions)['spirit']
            background = blend_spirit(.1, (vein, eye), float(weights @ _SURFACE_SPIRIT_BONUSES))
            values = np.r_[weights, background, vein, eye]
        else:
            point = geography_features(key, x, z, y=y)
            values = self._candidate._predict(point[None, :], self._tick())[0]
        return _geography_record((x, y, z), weights, values, self.sea_at(key, (x, y, z)))
