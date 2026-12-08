"""显式启用 G 候选的世界坐标查询与区块群系生成。"""

from collections.abc import Callable
from dataclasses import replace

import numpy as np

from worldmodel.chunks.m2_geography import LANDMARKS, M2_BIOMES, ChunkGenerator, _landmark_record, _sea_at, permission_zone_at
from worldmodel.chunks.macro_map import climate_grid
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, ChunkCoord, Position
from worldmodel.schema.world_state import WorldKey, vector3

_INPUTS = 9
_BIOMES = len(M2_BIOMES)
_OUTPUTS = _BIOMES + 3
_VERTICES = np.arange(SURFACE_CELLS + 1, dtype=np.float64) * SURFACE_CELL_M


def _biome_weights(values):
    positive = np.clip(values[..., :_BIOMES].astype(np.float64), 0., 1.)
    total = positive.sum(axis=-1, keepdims=True)
    return np.divide(positive, total, out=np.full_like(positive, 1. / _BIOMES), where=total > 0.)


class GeographyCandidate:
    """使用真实 G 权重预测八群系和三个灵场量，地形和地标蓝图拥有各自的入口。"""

    def __init__(self, trace: CandidateTrace):
        checkpoint = trace.summary(sample_limit=0)["checkpoints"].get("G", {})
        config = checkpoint.get("config", {})
        if (config.get("inputs"), config.get("outputs")) != (_INPUTS, _OUTPUTS):
            raise ValueError(f"G 地理候选必须显式加载 {_INPUTS} 输入、{_OUTPUTS} 输出的权重")
        self._trace = trace

    def _predict(self, rows, tick):
        values = self._trace.predict("G", np.asarray(rows, dtype=np.float32), tick=tick)
        if not np.isfinite(values).all():
            raise ValueError("G 候选输出出现非有限数值")
        return values

    def at(self, key: WorldKey, position: Position, *, tick: int) -> dict:
        """群系统一查宏观地表高度，灵场按请求点实际高度查询。"""
        x, y, z = vector3(position)
        climate = climate_grid(key, x, z)
        ground = np.array([x, climate[0], z, *climate])
        point = ground.copy()
        point[1] = y
        ground_output, point_output = self._predict((ground, point), tick)
        weights = dict(zip(M2_BIOMES, map(float, _biome_weights(ground_output)), strict=True))
        background, vein, eye = map(float, np.clip(point_output[_BIOMES:], 0., 1.))
        return {
            "biome": max(weights, key=weights.__getitem__),
            "biome_weights": weights,
            "landmarks": tuple(_landmark_record(landmark) for landmark in LANDMARKS.values() if landmark.contains(x, z)),
            "permission_zone": permission_zone_at((x, y, z)),
            "spirit_background": background,
            "spirit_vein": vein,
            "spirit_eye": eye,
            **_sea_at(x, y, z, float(climate[0]), weights["star-sea"]),
        }

    def decorate(self, generate: ChunkGenerator, *, tick: Callable[[], int]) -> ChunkGenerator:
        """生成器可放进区块准备队列，开工时读取当前观测步号。"""
        def generate_candidate(key: WorldKey, coord: ChunkCoord):
            observed_tick = tick()
            terrain = generate(key, coord)
            x, z = np.meshgrid(coord[0] * CHUNK_SIZE_M + _VERTICES, coord[1] * CHUNK_SIZE_M + _VERTICES)
            climate = climate_grid(key, x, z)
            rows = np.concatenate((np.stack((x, climate[..., 0], z), axis=-1), climate), axis=-1)
            values = np.empty((*x.shape, _BIOMES), dtype=np.float64)

            def fill(index):
                features = rows[index]
                predicted = self._predict(features.reshape(-1, _INPUTS), observed_tick)
                values[index] = _biome_weights(predicted).reshape(*features.shape[:-1], _BIOMES)

            interior = slice(1, -1)
            fill((interior, interior))
            # 两侧以相同次序推理同一整条接缝，避免矩阵按不同批形状计算时的舍入差。
            for side in (0, -1):
                fill((interior, side))
                fill((side, interior))
                fill((side, 0))
                fill((side, -1))
            values.flags.writeable = False
            return replace(terrain, biome_weights=values)

        return generate_candidate
