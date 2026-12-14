"""合并气象格网的逐格发布，保留 NumPy 路径供其他平台使用。"""

import ctypes
from functools import cache
from pathlib import Path

import numpy as np

from worldmodel.ml.m2_environment_candidate import FIELD_SHAPE, _WeatherProjection, _speed
from worldmodel.ml.m2_water_native import _double_grid, _pointers, build as build_native, load_native
from worldmodel.schema.units import AIR_CELL_M, DT
from worldmodel.schema.world_state import SURFACE_SHAPE
from worldmodel.sim.stage_a_environment import (
    LAYER_GAPS_DOWN, LAYER_GAPS_UP, WIND_LIMIT, _horizontal_flux, _near_water, _vertical_flux,
)


_LIBRARY = 'm2-weather.dylib'


def build(path):
    return build_native(path, source=Path(__file__).with_suffix('.cpp'))


def _smoke_flux(density, wind, roof, diffuse):
    west, east, south, north = _horizontal_flux(density, wind, diffuse)
    up, down = _vertical_flux(density, wind, roof)
    return west, east, down, up, south, north


class NativeWeather:
    def __init__(self, path):
        self._library = ctypes.CDLL(str(path))
        self._publish = self._library.m2_weather_v1_publish
        pointer = ctypes.c_void_p
        self._publish.argtypes = [ctypes.c_size_t, ctypes.c_size_t, ctypes.c_double,
                                  *([pointer] * 3), ctypes.c_int, *([pointer] * 4), ctypes.c_double,
                                  *([pointer] * 3)]
        self._publish.restype = ctypes.c_bool
        self._smoke = self._library.m2_weather_v1_smoke_flux
        self._smoke.argtypes = [ctypes.c_size_t, ctypes.c_size_t, *([ctypes.c_double] * 3), *([pointer] * 6)]
        self._smoke.restype = None
        self._bank = self._library.m2_weather_v1_near_water
        self._bank.argtypes = [pointer, pointer]
        self._bank.restype = ctypes.c_int

    def near_water(self, chunk):
        depth = chunk.water_depth
        if FIELD_SHAPE != (4, 16, 16) or SURFACE_SHAPE != (32, 32) or not _double_grid(depth, SURFACE_SHAPE):
            return _near_water(chunk)
        water = np.empty(FIELD_SHAPE, dtype=np.float64)
        state = self._bank(*_pointers((depth, water)))
        if state < 0:
            return _near_water(chunk)
        return water if state else 0.

    def smoke_flux(self, density, wind, roof, diffuse):
        if not (_double_grid(density, FIELD_SHAPE) and _double_grid(roof, FIELD_SHAPE)
                and _double_grid(wind, (*FIELD_SHAPE, 3))):
            return _smoke_flux(density, wind, roof, diffuse)
        layers, rows, columns = FIELD_SHAPE
        flux = np.empty((6, *FIELD_SHAPE), dtype=np.float64)
        self._smoke(layers, rows * columns, DT, DT / AIR_CELL_M, diffuse,
                    *_pointers((density, wind, roof, LAYER_GAPS_UP, LAYER_GAPS_DOWN, flux)))
        return flux

    def __call__(self, projection, coefficients):
        chunk = projection.chunk
        outputs = chunk.temp, chunk.wind, chunk.humidity, chunk.fog
        shapes = FIELD_SHAPE, (*FIELD_SHAPE, 3), FIELD_SHAPE, FIELD_SHAPE
        if not all(_double_grid(field, shape, output=True) for field, shape in zip(outputs, shapes, strict=True)):
            return _WeatherProjection.publish(projection, coefficients)
        chunk.roof[:] = projection.cover
        chunk.rain[:] = projection.rain
        chunk.storm[:] = projection.storm
        chunk.light[:] = projection.light
        height = np.broadcast_to(projection.height, FIELD_SHAPE)
        covers = np.broadcast_to(projection.cover, FIELD_SHAPE)
        water = projection.water if np.isscalar(projection.water) else np.broadcast_to(projection.water, FIELD_SHAPE)
        inputs = tuple(np.ascontiguousarray(field, dtype=np.float64)
                       for field in (coefficients, height, water, covers, chunk.rain, chunk.light))
        # 风速沿用 NumPy 的求和顺序，保留限速和雾扩散的临界判定。
        gain = np.clip(coefficients[:, 5], 0., 2.)[:, None, None, None]
        np.multiply(projection.wind, gain, out=chunk.wind)
        speed = _speed(chunk.wind)
        if speed.max() > WIND_LIMIT:
            ratio = WIND_LIMIT / np.maximum(WIND_LIMIT, speed)
            chunk.wind *= ratio[..., None]
            np.minimum(speed, WIND_LIMIT, out=speed)
        layers, rows, columns = FIELD_SHAPE
        return self._publish(layers, rows * columns, DT, *_pointers(inputs[:3]), inputs[2].size,
                             *_pointers((*inputs[3:], speed)), chunk.base_humidity,
                             *_pointers((chunk.temp, chunk.humidity, chunk.fog)))


@cache
def release_weather():
    return load_native(Path(__file__), _LIBRARY, NativeWeather) or _WeatherProjection.publish


def release_smoke_flux():
    return getattr(release_weather(), 'smoke_flux', _smoke_flux)
