"""用共享边界生成区块，内部高程、群系和水系由权重给出。"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from safetensors import SafetensorError, safe_open

from worldmodel.chunks.boundary import Boundary, shared_boundary
from worldmodel.chunks.macro_map import MacroClimate, RIVER_DEPTH_M, coordinate_value, macro_climate
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, ChunkCoord
from worldmodel.schema.world_state import InitialObject, TerrainChunk, WorldKey

MODEL_FORMAT = "s2-chunk-g-direct-v1"
METAL_MODEL_FORMAT = "s2-chunk-g-metal-fp32-v1"
LAND_CHANNELS = HYDRO_CHANNELS = 4
LAND_STEP = 2
HYDRO_BORDER = 2
LAND_INPUTS, HYDRO_INPUTS = 34, 12
MAX_WIDTH = 1024
_LAND_SIDE = SURFACE_CELLS // LAND_STEP + 1
_LAND_IDX = np.arange(0, SURFACE_CELLS + 1, LAND_STEP)
_CELL_MIDPOINTS = (np.arange(SURFACE_CELLS) + .5) * SURFACE_CELL_M

type Predictor = Callable[[np.ndarray], np.ndarray]
type PairedPredictor = Callable[[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]
type Boundaries = tuple[Boundary, Boundary, Boundary, Boundary]

# 插值只把模型预测的较稀地形投影到标准格点。
_full_idx = np.arange(SURFACE_CELLS + 1)
_LOW = _full_idx // LAND_STEP
_HIGH = np.minimum(_LOW + 1, _LAND_SIDE - 1)
_BLEND = (_full_idx % LAND_STEP).astype(float) / LAND_STEP


@dataclass(frozen=True, slots=True)
class ChunkInputs:
    boundaries: Boundaries
    climate: MacroClimate
    version: int


@lru_cache(maxsize=4096)
def _boundary(world, axis, coord):
    return shared_boundary(world, axis, coord)


def read_inputs(world: WorldKey, coord: ChunkCoord) -> ChunkInputs:
    x, z = coord
    return ChunkInputs(
        (_boundary(world, "x", coord), _boundary(world, "x", (x, z + 1)),
         _boundary(world, "z", coord), _boundary(world, "z", (x + 1, z))),
        macro_climate(world, (x + .5) * CHUNK_SIZE_M, (z + .5) * CHUNK_SIZE_M),
        world.generator_version,
    )


def _features_at(inputs, points):
    _, _, west, east = inputs.boundaries
    side = len(points)
    x, z = np.meshgrid(points, points)
    fx, fz = x / CHUNK_SIZE_M, z / CHUNK_SIZE_M
    if west.river and east.river:
        present = 1.
        offset_a, offset_b = west.river.offset_m, east.river.offset_m
        width_a, width_b = west.river.width_m, east.river.width_m
        flow_a, flow_b = west.river.flow_mps, east.river.flow_mps
    else:
        present = 0.
        offset_a = offset_b = CHUNK_SIZE_M / 2
        width_a = width_b = 0.
        flow_a = flow_b = (0., 0.)

    # 偏移给网络提供河口所在位置。它仍须预测整块水域，而非绘制线性河槽。
    relative = (z - ((1. - fx) * offset_a + fx * offset_b)) / 16.
    base = np.column_stack((
        fx.ravel(), fz.ravel(), relative.ravel(),
        np.broadcast_to((present, inputs.version - 1., (offset_b - offset_a) / 16.,
                         width_a / 24., width_b / 24., *flow_a, *flow_b), (side * side, 9)),
    ))
    return base.astype(np.float32)


def make_features(inputs: ChunkInputs) -> tuple[np.ndarray, np.ndarray]:
    land_points = _LAND_IDX * SURFACE_CELL_M
    hydro = _features_at(inputs, _CELL_MIDPOINTS)
    land = _features_at(inputs, land_points)
    curve_rows = []
    for index, boundary in enumerate(inputs.boundaries):
        profile = np.column_stack(((boundary.height[_LAND_IDX] - 40.) / 20.,
                                   boundary.biome_weights[_LAND_IDX]))
        profile = profile[None, :, :] if index < 2 else profile[:, None, :]
        curve_rows.append(np.broadcast_to(profile, (_LAND_SIDE, _LAND_SIDE, 4)).reshape(-1, 4))
    climate = inputs.climate
    land = np.column_stack((
        land, *curve_rows,
        np.broadcast_to(((climate.elevation_m - 40.) / 20., (climate.temperature_c - 16.) / 10.,
                         climate.humidity, *climate.biome_weights), (len(land), 6)),
    )).astype(np.float32)
    return land, hydro


def _copy_edges(grid, edges):
    south, north, west, east = edges
    grid[0, :] = south
    grid[-1, :] = north
    grid[:, 0] = west
    grid[:, -1] = east


def _expand_land(predicted):
    coarse = predicted.reshape(_LAND_SIDE, _LAND_SIDE, LAND_CHANNELS)
    cols = coarse[:, _LOW] * (1. - _BLEND[None, :, None]) + coarse[:, _HIGH] * _BLEND[None, :, None]
    return cols[_LOW] * (1. - _BLEND[:, None, None]) + cols[_HIGH] * _BLEND[:, None, None]


def _project_mouth(depth, flow, crossing, index):
    if crossing is None:
        return
    profile = np.clip(1. - np.abs(_CELL_MIDPOINTS - crossing.offset_m) / (crossing.width_m / 2.), 0., 1.)
    # 连通契约统一格心及用于接缝外推的次格心，两侧都读取同一河口。
    depth[:, index] = (RIVER_DEPTH_M * profile)[:, None]
    flow[:, index] = (profile[:, None] * crossing.flow_mps)[:, None, :]


def _centerlines(coord, inputs, depth):
    _, _, west, east = inputs.boundaries
    origin_x, origin_z = (axis * CHUNK_SIZE_M for axis in coord)
    river = road = ()
    if west.river and east.river:
        abundance = depth.sum(axis=0)
        if (abundance > 0.).all():
            center = (_CELL_MIDPOINTS @ depth) / abundance
            xs = (origin_x, *(origin_x + _CELL_MIDPOINTS), origin_x + CHUNK_SIZE_M)
            zs = (west.river.offset_m, *center, east.river.offset_m)
            river = tuple((float(x), float(origin_z + z)) for x, z in zip(xs, zs, strict=True))
    if west.road and east.road:
        road = (
            (origin_x, origin_z + west.road.offset_m),
            (origin_x + CHUNK_SIZE_M, origin_z + east.road.offset_m),
        )
    return river, road


def decode_fields(inputs, land, hydro):
    if land.shape != (_LAND_SIDE ** 2, LAND_CHANNELS) or hydro.shape != (SURFACE_CELLS ** 2, HYDRO_CHANNELS):
        raise ValueError("Chunk-G 预测格点尺寸无效")
    if not (np.isfinite(land).all() and np.isfinite(hydro).all()):
        raise ValueError("Chunk-G 预测出现非有限量")
    projected = _expand_land(land)
    height = np.clip(40. + 20. * projected[..., 0], -100., 300.)
    biome_weights = np.maximum(projected[..., 1:], 0.)
    total = biome_weights.sum(axis=-1, keepdims=True)
    biome_weights = np.divide(
        biome_weights, total, out=np.full_like(biome_weights, 1. / 3), where=total > 0.,
    )
    _copy_edges(height, [edge.height for edge in inputs.boundaries])
    _copy_edges(biome_weights, [edge.biome_weights for edge in inputs.boundaries])

    water = hydro.reshape(SURFACE_CELLS, SURFACE_CELLS, HYDRO_CHANNELS).astype(np.float64)
    depth = np.where(water[..., 0] > 0., np.clip(water[..., 1], 0., 3.), 0.)
    flow = np.where(depth[..., None] > 0., np.clip(water[..., 2:], -4., 4.), 0.)
    left, right = slice(0, HYDRO_BORDER), slice(-HYDRO_BORDER, None)
    depth[left] = depth[right] = 0.
    flow[left] = flow[right] = 0.
    depth[:, left] = depth[:, right] = 0.
    flow[:, left] = flow[:, right] = 0.
    _project_mouth(depth, flow, inputs.boundaries[2].river, left)
    _project_mouth(depth, flow, inputs.boundaries[3].river, right)
    return height, depth, flow, biome_weights


class ChunkGenerator:
    components = ("interior_terrain_height", "interior_water_depth", "interior_water_flow", "interior_biomes")

    def __init__(self, land: Predictor | None, hydro: Predictor | None, *, paired: PairedPredictor | None = None):
        self.land = land
        self.hydro = hydro
        self._paired = paired

    def __call__(self, world: WorldKey, coord: ChunkCoord) -> TerrainChunk:
        inputs = read_inputs(world, coord)
        land, hydro = make_features(inputs)
        prediction = self._paired(land, hydro) if self._paired else (self.land(land), self.hydro(hydro))
        height, depth, flow, biomes = decode_fields(inputs, *prediction)
        river, road = _centerlines(coord, inputs, depth)
        x, z = coord
        # 复用固定物件身份和格点位置约定，高度来自候选地形。
        value = coordinate_value(world, "interior", x, z)
        row, col = 3, 4 + (value // 1201) % 24
        rock = InitialObject(f"{x}:{z}:rock:0", "rock", (
            x * CHUNK_SIZE_M + col * SURFACE_CELL_M, float(height[row, col]),
            z * CHUNK_SIZE_M + row * SURFACE_CELL_M,
        ))
        for grid in (height, depth, flow, biomes):
            grid.flags.writeable = False
        return TerrainChunk(coord, height, depth, river, road, (rock,), water_flow=flow, biome_weights=biomes)

    @classmethod
    def load(cls, path: Path):
        model_format, tensors = read_weights(path)
        land = _network_weights(tensors, "land", LAND_INPUTS, LAND_CHANNELS)
        hydro = _network_weights(tensors, "hydro", HYDRO_INPUTS, HYDRO_CHANNELS)
        if model_format == METAL_MODEL_FORMAT:
            from worldmodel.ml.model_chunk_g_metal import build_predictor

            return cls(None, None, paired=build_predictor(land, hydro))
        return cls(_numpy_predictor(land), _numpy_predictor(hydro))


def read_weights(path):
    try:
        with safe_open(str(path), framework="numpy") as source:
            metadata = source.metadata() or {}
            model_format = metadata.get("format")
            if model_format not in (MODEL_FORMAT, METAL_MODEL_FORMAT):
                raise ValueError("不支持的 Chunk-G 权重格式")
            tensors = {name: source.get_tensor(name) for name in source.keys()}
    except (OSError, SafetensorError) as error:
        raise ValueError("无法读取 Chunk-G 权重") from error
    expected = {f"{name}.{layer}.{field}" for name in ("land", "hydro")
                for layer in ("encode", "hidden", "decode") for field in ("weight", "bias")}
    if tensors.keys() != expected:
        raise ValueError("Chunk-G 权重字段不完整或包含未知字段")
    return model_format, tensors


def _network_weights(tensors, name, inputs, outputs):
    bias_shape = tensors[f"{name}.encode.bias"].shape
    if len(bias_shape) != 1 or not 8 <= bias_shape[0] <= MAX_WIDTH:
        raise ValueError("Chunk-G 网络宽度无效")
    width = bias_shape[0]
    expected = {
        "encode.weight": (width, inputs), "encode.bias": (width,),
        "hidden.weight": (width, width), "hidden.bias": (width,),
        "decode.weight": (outputs, width), "decode.bias": (outputs,),
    }
    values = {field: tensors[f"{name}.{field}"] for field in expected}
    if any(value.shape != expected[field] or value.dtype != np.float16 or not np.isfinite(value).all()
           for field, value in values.items()):
        raise ValueError("Chunk-G 网络尺寸或参数无效")
    return tuple((values[f"{layer}.weight"], values[f"{layer}.bias"])
                 for layer in ("encode", "hidden", "decode"))


def _numpy_predictor(layers):
    weights = tuple((weight.astype(np.float32).T.copy(), bias.astype(np.float32)) for weight, bias in layers)

    def predict(data):
        for weight, bias in weights[:-1]:
            data = data @ weight + bias
            data /= 1. + np.exp(-np.clip(data, -80., 80.))
        weight, bias = weights[-1]
        return data @ weight + bias

    return predict
