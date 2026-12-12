"""按太阳升温曲线使用学习到的静水冻融速度。"""

from dataclasses import dataclass

import numpy as np
from safetensors import safe_open

from worldmodel.schema.units import AIR_CELLS, SURFACE_CELLS, TICK_RATE
from worldmodel.sim.stage_a_environment import _near_water

TEMPERATURES_C = np.array([-24., -12., -6., -3., -1., -.3, 0., .3, 1., 3., 6., 12., 24.])
WEIGHT_FORMAT = 'm2-development-ice-path-v1'
_PATH_STEP_TICKS = 6 * TICK_RATE


def temperature_basis(temperatures):
    temperatures = np.clip(temperatures, TEMPERATURES_C[0], TEMPERATURES_C[-1])
    knots = np.searchsorted(TEMPERATURES_C, temperatures, side='right')
    knots = np.clip(knots, 1, len(TEMPERATURES_C) - 1)
    left, right = TEMPERATURES_C[knots - 1], TEMPERATURES_C[knots]
    fraction = (temperatures - left) / (right - left)
    selectors = np.eye(len(TEMPERATURES_C))
    return selectors[knots - 1] * (1. - fraction[..., None]) + selectors[knots] * fraction[..., None]


def sample_path(start_tick, end_tick):
    boundaries = np.append(np.arange(start_tick, end_tick, _PATH_STEP_TICKS), end_tick)
    # 环境在世界步结束时发布气温，取每段实际采样首尾的中点。
    midpoints = (boundaries[:-1] + boundaries[1:] + 1.) / 2.
    return midpoints, np.diff(boundaries) / TICK_RATE


def sun_height(tick, day_ticks):
    return -np.cos(2. * np.pi * (tick % day_ticks) / day_ticks)


def solar_slope(chunk):
    """晴稳空气下，按水岸降温和实际遮盖提供日照变化量。"""
    return 4. * (1. - .28 * _near_water(chunk)) * (1. - .8 * chunk.roof)


@dataclass(frozen=True)
class IcePath:
    rates: np.ndarray

    def __post_init__(self):
        if (self.rates.shape != TEMPERATURES_C.shape or self.rates.dtype.kind != 'f'
                or not np.isfinite(self.rates).all()):
            raise ValueError('静水冰厚权重无效')

    @classmethod
    def fit(cls, features, observed):
        rates, _, _, _ = np.linalg.lstsq(features, observed, rcond=None)
        return cls(rates)

    @classmethod
    def load(cls, filename):
        with safe_open(str(filename), framework='numpy') as source:
            if (source.metadata() or {}).get('format') != WEIGHT_FORMAT or source.keys() != ['rates']:
                raise ValueError('静水冰厚权重格式无效')
            return cls(source.get_tensor('rates'))

    def rate(self, temperature):
        return np.interp(temperature, TEMPERATURES_C, self.rates)

    def advance(self, initial, depth, air_path, seconds):
        ice = initial.copy()
        for change in (self.rate(air_path) * seconds).T:
            ice = np.clip(ice + change, 0., depth)
        return ice

    def forecast(self, initial, depth, temperature, slope, indices, start_tick, end_tick, day_ticks):
        times, seconds = sample_path(start_tick, end_tick)
        phase = sun_height(times, day_ticks) - sun_height(start_tick, day_ticks)
        resolution = SURFACE_CELLS // AIR_CELLS
        factor = slope[1][tuple(axis // resolution for axis in indices)]
        path = temperature[:, None] + factor[:, None] * phase
        if path.min() < TEMPERATURES_C[0] or path.max() > TEMPERATURES_C[-1]:
            return None
        return self.advance(initial, depth, path, seconds)
