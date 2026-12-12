"""编译和加载可选的环境场原生批处理。"""

import argparse
import ctypes as C
from functools import lru_cache
from math import cos, sin, tau
from pathlib import Path
from struct import pack
import subprocess
from tempfile import NamedTemporaryFile

import numpy as np

from worldmodel.schema.units import AIR_CELLS, AIR_LEVEL_HEIGHTS, DT, SURFACE_CELLS
from worldmodel.sim import stage_a_environment as reference

_P = C.c_void_p


class UnsupportedLayout(ValueError):
    """当前格网需要用 NumPy 路径更新。"""


def _pointer(value):
    return value.__array_interface__["data"][0]


def _weather_limit(value):
    # NumPy 用单精度标量上限裁剪模型输出，用双精度雨场数组上限裁剪局地天气。
    if np.isscalar(value) and np.result_type(np.float32, value) == np.dtype(np.float32):
        return float(np.float32(value))
    return value


def _native_array(value, dtype):
    contiguous = np.ascontiguousarray(value, dtype=dtype)
    return contiguous if contiguous.flags.aligned else contiguous.copy()


@lru_cache(maxsize=24)
def _terrain_stencil(direction):
    from worldmodel.sim.environment_geometry import TERRAIN_SAMPLES, _flow_samples

    angle = direction * tau / 24
    ux, uz = cos(angle), sin(angle)
    samples = _flow_samples((ux, uz))
    cx, cz, i, j, fx, fz = (
        np.concatenate([getattr(group, name) for group in samples]).ravel()
        for name in ("cx", "cz", "i", "j", "fx", "fz")
    )
    width = SURFACE_CELLS + 1
    peer = cz * 3 + cx
    cell = peer * width**2 + j * width + i
    indexes = np.column_stack((cell, cell + 1, cell + width, cell + width + 1, peer)).astype(np.int32)
    weights = np.column_stack((fx, fz))
    distances = TERRAIN_SAMPLES.ravel().astype(np.float64)
    return indexes, weights, distances, ux, uz


class _Field(C.Structure):
    _fields_ = [("data", _P), ("scalar", C.c_double), ("width", C.c_int), ("depth", C.c_int)]

    @classmethod
    def of(cls, value):
        if np.isscalar(value):
            return cls(None, value, 0, 0)
        if value.shape not in ((16, 16), (4, 1, 1), (4, 16, 16)):
            raise UnsupportedLayout("原生环境场不支持当前输入的广播形状")
        return cls(_pointer(value), 0., value.shape[-1], value.ndim == 3)


class _Chunk(C.Structure):
    _fields_ = (
        [(name, _Field) for name in ("rain", "storm", "cover", "flow", "drift")]
        + [(name, _P) for name in ("points", "regional", "water", "phase")]
        + [("regional_step", C.c_int), ("base_temp", C.c_double), ("base_humidity", C.c_double)]
        + [(name, _P) for name in ("temp", "light", "humidity", "fog", "roof", "wind", "rain_output", "storm_output")]
    )


class _StageAWeights(C.Structure):
    _fields_ = [
        (name, _P) for name in (
            "mean", "scale", "router", "router_bias", "encode", "encode_bias",
            "hidden", "hidden_bias", "decode", "decode_bias", "output_scale",
            "rain_weights", "storm_weights", "light_weights", "light_floor",
            "dry_temp", "wet_temp", "knots",
        )
    ] + [("width", C.c_int), ("experts", C.c_int), ("outputs", C.c_int)]


def build(path: Path):
    source = Path(__file__).with_suffix(".c")
    path = path.absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".dylib", delete=False) as file:
        staged = Path(file.name)
    try:
        subprocess.run(["clang", "-std=c11", "-O3", "-mcpu=native", "-ffp-contract=off", "-dynamiclib",
                        str(source), "-o", str(staged)], check=True)
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)
    return path


class NativeWindow:
    def __init__(self, library):
        self.library = C.CDLL(str(Path(library).absolute()))
        try:
            chunk_size = self.library.stage_a_v1_chunk_size
        except AttributeError as error:
            raise ValueError("原生环境场库版本不符，请重新构建") from error
        chunk_size.argtypes = []
        chunk_size.restype = C.c_size_t
        if chunk_size() != C.sizeof(_Chunk):
            raise ValueError("原生环境场库的区块布局与运行时不符")
        self._collect = self.library.stage_a_collect
        self._collect.argtypes = [C.POINTER(_Chunk), C.c_int, C.c_double, C.c_double, C.c_double, _P]
        self._collect.restype = None
        self._publish = self.library.stage_a_publish
        self._publish.argtypes = [C.POINTER(_Chunk), C.c_int, _P, C.c_double]
        self._publish.restype = C.c_bool
        self._regional = self.library.stage_a_v1_regional_features
        self._regional.argtypes = [C.c_size_t, _P, _P]
        self._regional.restype = None
        self._terrain = getattr(self.library, "stage_a_classify_terrain", None)
        if self._terrain is not None:
            self._terrain.argtypes = [C.c_size_t, C.c_size_t, _P, _P, _P, _P, _P]
            self._terrain.restype = None
        self._terrain_features = getattr(self.library, "stage_a_terrain_features", None)
        if self._terrain_features is not None:
            self._terrain_features.argtypes = [_P] * 6 + [C.c_double, C.c_bool, _P, C.c_int,
                                                         C.c_double, C.c_double, _P]
            self._terrain_features.restype = None
        self._eval_fused = getattr(self.library, "stage_a_eval_fused", None)
        weights_size = getattr(self.library, "stage_a_v1_weights_size", None)
        if self._eval_fused is not None and weights_size is not None:
            weights_size.argtypes = []
            weights_size.restype = C.c_size_t
            if weights_size() == C.sizeof(_StageAWeights):
                self._eval_fused.argtypes = [
                    C.POINTER(_Chunk), C.c_int, C.POINTER(_StageAWeights),
                    C.c_double, C.c_double, C.c_double, C.c_double,
                ]
                self._eval_fused.restype = C.c_bool
            else:
                self._eval_fused = None
        else:
            self._eval_fused = None
        self._weight_cache = {}

    @property
    def supports_fused(self) -> bool:
        return self._eval_fused is not None

    def _fused_weights(self, fields):
        cached = self._weight_cache.get(id(fields))
        if cached is not None and cached[0] is fields:
            return cached[1], cached[2]
        from worldmodel.ml.model_stage_a import SCALES

        params = fields.parameters
        temp = fields.temperature
        arrays = [
            _native_array(params[name], np.float32) for name in (
                "mean", "scale", "router.weight", "router.bias", "encode.weight", "encode.bias",
                "hidden.weight", "hidden.bias", "decode.weight", "decode.bias",
            )
        ] + [
            _native_array(SCALES[list(fields.active_fields)], np.float32),
            *(_native_array(params[name], np.float32) for name in (
                "linear_rain", "linear_storm", "linear_light", "light_floor",
            )),
            _native_array(temp.dry, np.float32),
            _native_array(temp.wet, np.float32),
            _native_array(temp.knots, np.float32),
        ]
        width = int(params["hidden.bias"].shape[-1])
        experts = int(params["router.bias"].size)
        outputs = len(fields.active_fields)
        struct = _StageAWeights(*(_pointer(arr) for arr in arrays), width, experts, outputs)
        self._weight_cache[id(fields)] = (fields, struct, arrays)
        return struct, arrays

    def step_fused(self, world, geometry, coords, sun, warmth, terrain, fields):
        storage, references = self._prepare_chunks(world, geometry, coords, terrain)
        weights_struct, weight_arrays = self._fused_weights(fields)
        _ = (references, weight_arrays)
        return bool(self._eval_fused(
            storage, len(coords), C.byref(weights_struct),
            sun, warmth, world.tick * DT * .09, reference.WIND_LIMIT,
        ))

    def classify_terrain(self, values, flow, drift):
        from worldmodel.ml.stage_a_terrain import INPUTS

        if self._terrain is None or any(tree.rules.dtype != np.float32 for tree in (flow, drift)):
            return flow(values), drift(values)
        if values.ndim != 2 or values.shape[1] != INPUTS or values.dtype != np.float32:
            raise UnsupportedLayout("原生地形分类观测尺寸或类型无效")
        data = _native_array(values, np.float32)
        flow_rules = _native_array(flow.rules, np.float32)
        drift_rules = _native_array(drift.rules, np.float32)
        flow_class = np.empty(len(data), dtype=np.int8)
        drift_class = np.empty_like(flow_class)
        self._terrain(len(data), INPUTS, _pointer(data), _pointer(flow_rules), _pointer(drift_rules),
                      _pointer(flow_class), _pointer(drift_class))
        return flow_class, drift_class

    def terrain_features(self, grid, direction):
        from worldmodel.ml.stage_a_terrain import INPUTS, features
        from worldmodel.sim.environment_geometry import SHAPE

        if self._terrain_features is None or SHAPE != (4, 16, 16) or SURFACE_CELLS != 32 or INPUTS != 23:
            return features(grid, direction)
        fields = (grid.points, grid.neighboring_heights, grid.terrain_present)
        sizes = ((*SHAPE, 3), (3, 3, 33, 33), (3, 3))
        if any(value is None or value.shape != shape for value, shape in zip(fields, sizes, strict=True)):
            return features(grid, direction)
        points, heights, present = (_native_array(value, dtype)
                                   for value, dtype in zip(fields, (np.float64, np.float64, np.bool_), strict=True))
        indexes, weights, distances, ux, uz = _terrain_stencil(direction)
        blockers = np.array([(*pos, *half) for _, pos, half in grid.blockers], dtype=np.float64)
        output = np.empty((*SHAPE, INPUTS), dtype=np.float32)
        self._terrain_features(
            *map(_pointer, (points, heights, present, indexes, weights, distances)),
            AIR_LEVEL_HEIGHTS[1], grid.relief > 0., _pointer(blockers), len(blockers), ux, uz, _pointer(output),
        )
        return output

    def regional_features(self, rows):
        from worldmodel.ml.stage_a_regional import CELL_COUNT, INPUTS, REGIONAL_INPUTS

        if rows.ndim != 2 or rows.shape[1] != INPUTS or len(rows) % CELL_COUNT:
            raise UnsupportedLayout("区域风输入格网尺寸无效")
        data = np.require(rows, dtype=np.float32, requirements=("C", "A"))
        result = np.empty((len(data) // CELL_COUNT, REGIONAL_INPUTS), dtype=np.float32)
        self._regional(len(result), _pointer(data), _pointer(result))
        return result

    def _prepare_chunks(self, world, geometry, coords, terrain):
        from worldmodel.ml.model_stage_a import FIELD_SHAPE, INPUTS, _geometry_inputs

        if AIR_CELLS != 16 or SURFACE_CELLS != 32 or FIELD_SHAPE != (4, 16, 16) or INPUTS != 18:
            raise UnsupportedLayout("原生环境格网与运行时模式不一致")
        count = len(coords)
        storage = (_Chunk * count)()
        references = []
        air_plane = (AIR_CELLS, AIR_CELLS)
        vector_field = (*FIELD_SHAPE, 3)
        output_shapes = (FIELD_SHAPE,) * 5 + (vector_field, FIELD_SHAPE, FIELD_SHAPE)
        has_sea_storm = world.sea_weather is not None and world.sea_weather.has_active_storm(world.tick)
        macro_wind = tuple(world.weather.wind) if not (world.local_weather or has_sea_storm) else None
        # 零的符号会改变 atan2 所选风向，缓存须区分两个零。
        wind_key = pack("3d", *macro_wind) if macro_wind is not None else None
        macro_rain = _weather_limit(world.weather.rain)
        macro_storm = _weather_limit(world.weather.storm)
        for index, coord in enumerate(coords):
            chunk = world.chunks[coord]
            grid = geometry.grids[coord]
            if macro_wind is None:
                rain, storm, wind = reference._weather_fields(world, coord)
                rain, storm = _weather_limit(rain), _weather_limit(storm)
                regional = reference._regional_wind(wind, grid.regional_flow)
            else:
                rain, storm = macro_rain, macro_storm
                cached = grid.effects.get("native_regional_wind")
                if cached is None or cached[0] != wind_key:
                    regional = reference._regional_wind(np.asarray(macro_wind), grid.regional_flow)
                    grid.effects["native_regional_wind"] = wind_key, regional
                else:
                    regional = cached[1]
            cover, flow, drift, _ = _geometry_inputs(world, geometry, coord, regional, terrain)
            fields = rain, storm, cover, flow, drift
            cached_ptrs = grid.effects.get("native_static_ptrs")
            if cached_ptrs is None or cached_ptrs[0] is not chunk:
                outputs = (chunk.temp, chunk.light, chunk.humidity, chunk.fog, chunk.roof,
                           chunk.wind, chunk.rain, chunk.storm)
                if any(value.shape != shape or value.dtype != np.float64 or not (
                    value.flags.c_contiguous and value.flags.aligned and value.flags.writeable
                ) for value, shape in zip(outputs, output_shapes, strict=True)):
                    raise UnsupportedLayout("环境归档数组不符合原生更新格式")
                static_data = (grid.points, chunk.water_depth, grid.gust_phase)
                static_shapes = (vector_field, (SURFACE_CELLS, SURFACE_CELLS), air_plane)
                if any(value.shape != shape for value, shape in zip(static_data, static_shapes, strict=True)):
                    raise UnsupportedLayout("原生环境场不支持当前输入格网的形状")
                static_owners = tuple(_native_array(value, np.float64) for value in static_data)
                static_ptrs = tuple(_pointer(value) for value in static_owners)
                output_ptrs = tuple(_pointer(value) for value in outputs)
                cached_ptrs = (chunk, static_owners, static_ptrs, outputs, output_ptrs)
                grid.effects["native_static_ptrs"] = cached_ptrs
            _, static_owners, static_ptrs, outputs, output_ptrs = cached_ptrs
            regional_shape = (3,) if regional.ndim == 1 else (*air_plane, 3)
            if regional.shape != regional_shape:
                raise UnsupportedLayout("原生环境场不支持当前输入格网的形状")
            regional_owner = _native_array(regional, np.float64)
            field_owners = tuple(_native_array(value, np.float64) if not np.isscalar(value) else value
                                 for value in fields)
            references.append((*field_owners, regional_owner, *static_owners, *outputs))
            storage[index] = _Chunk(
                *(_Field.of(value) for value in field_owners),
                static_ptrs[0], _pointer(regional_owner), static_ptrs[1], static_ptrs[2],
                0 if regional.ndim == 1 else 3, chunk.base_temp, chunk.base_humidity,
                *output_ptrs,
            )
        return storage, references

    def collect(self, world, geometry, coords, sun, warmth, terrain):
        from worldmodel.ml.model_stage_a import FIELD_SHAPE, INPUTS

        storage, references = self._prepare_chunks(world, geometry, coords, terrain)
        rows = np.empty((len(coords), *FIELD_SHAPE, INPUTS), dtype=np.float32)
        self._collect(storage, len(coords), sun, warmth, world.tick * DT * .09, _pointer(rows))
        return rows, (storage, references)

    def publish(self, batch, rows):
        storage, _ = batch
        output = _native_array(rows, np.float32)
        if output.shape != (len(storage), 4, 16, 16, 9):
            raise ValueError("原生环境输出格网或尺寸无效")
        return self._publish(storage, len(storage), _pointer(output), reference.WIND_LIMIT)


def main():
    parser = argparse.ArgumentParser(description="构建可选的阶段 A 原生输入及投影")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.output))


if __name__ == "__main__":
    main()
