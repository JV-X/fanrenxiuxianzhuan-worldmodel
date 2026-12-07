"""编译和加载可选的环境场原生批处理。"""

import argparse
import ctypes as C
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile

import numpy as np

from worldmodel.schema.units import AIR_CELLS, DT, SURFACE_CELLS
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


def build(path: Path):
    source = Path(__file__).with_suffix(".c")
    path = path.absolute()
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".dylib", delete=False) as file:
        staged = Path(file.name)
    try:
        subprocess.run(["clang", "-std=c11", "-O3", "-ffp-contract=off", "-dynamiclib",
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

    def regional_features(self, rows):
        from worldmodel.ml.stage_a_regional import CELL_COUNT, INPUTS, REGIONAL_INPUTS

        if rows.ndim != 2 or rows.shape[1] != INPUTS or len(rows) % CELL_COUNT:
            raise UnsupportedLayout("区域风输入格网尺寸无效")
        data = np.require(rows, dtype=np.float32, requirements=("C", "A"))
        result = np.empty((len(data) // CELL_COUNT, REGIONAL_INPUTS), dtype=np.float32)
        self._regional(len(result), _pointer(data), _pointer(result))
        return result

    def collect(self, world, geometry, coords, sun, warmth, terrain):
        from worldmodel.ml.model_stage_a import FIELD_SHAPE, INPUTS, _geometry_inputs

        if AIR_CELLS != 16 or SURFACE_CELLS != 32 or FIELD_SHAPE != (4, 16, 16) or INPUTS != 18:
            raise UnsupportedLayout("原生环境格网与运行时模式不一致")
        count = len(coords)
        storage = (_Chunk * count)()
        references = []
        rows = np.empty((count, *FIELD_SHAPE, INPUTS), dtype=np.float32)
        air_plane = (AIR_CELLS, AIR_CELLS)
        vector_field = (*FIELD_SHAPE, 3)
        output_shapes = (FIELD_SHAPE,) * 5 + (vector_field, FIELD_SHAPE, FIELD_SHAPE)
        for index, coord in enumerate(coords):
            chunk = world.chunks[coord]
            grid = geometry.grids[coord]
            rain, storm, macro = reference._weather_fields(world, coord)
            regional = reference._regional_wind(macro, grid.regional_flow)
            cover, flow, drift, _ = _geometry_inputs(world, geometry, coord, regional, terrain)
            fields = _weather_limit(rain), _weather_limit(storm), cover, flow, drift
            data = (grid.points, regional, chunk.water_depth, grid.gust_phase)
            regional_shape = (3,) if regional.ndim == 1 else (*air_plane, 3)
            input_shapes = (vector_field, regional_shape, (SURFACE_CELLS, SURFACE_CELLS), air_plane)
            if any(value.shape != shape for value, shape in zip(data, input_shapes, strict=True)):
                raise UnsupportedLayout("原生环境场不支持当前输入格网的形状")
            outputs = (chunk.temp, chunk.light, chunk.humidity, chunk.fog, chunk.roof, chunk.wind, chunk.rain, chunk.storm)
            if any(value.shape != shape or value.dtype != np.float64 or not (
                value.flags.c_contiguous and value.flags.aligned and value.flags.writeable
            ) for value, shape in zip(outputs, output_shapes, strict=True)):
                raise UnsupportedLayout("环境归档数组不符合原生更新格式")
            owners = tuple(_native_array(value, np.float64)
                           if not np.isscalar(value) else value for value in (*fields, *data))
            references.append((*owners, *outputs))
            storage[index] = _Chunk(
                *(_Field.of(value) for value in owners[:5]),
                *(_pointer(value) for value in owners[5:]),
                0 if regional.ndim == 1 else 3, chunk.base_temp, chunk.base_humidity,
                *(_pointer(value) for value in outputs),
            )
        self._collect(storage, count, sun, warmth, world.tick * DT * .09, _pointer(rows))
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
