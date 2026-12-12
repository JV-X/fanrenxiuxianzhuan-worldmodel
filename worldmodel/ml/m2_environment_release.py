"""把 A 簇的气象和气团预测限制在可传递、可回放的物理范围内。"""

import numpy as np

from worldmodel.ml.m2_environment_candidate import (
    EnvironmentCandidate, _DIRECTIONS, _FRACTION_SCALE, _WEATHER_END, _WEATHER_OUTPUTS,
    _WeatherProjection, _air_inputs, _unique_rows, _weather_rows,
)
from worldmodel.schema.units import AIR_CELL_M, AIR_LEVEL_HEIGHTS, DT
from worldmodel.sim import stage_a_environment as physics
from worldmodel.sim.m2_atmosphere import _MAX_CELL


class ReleaseEnvironment(EnvironmentCandidate):
    def _publish(self, world, geometry, sun, warmth, *, coords=None):
        coords = tuple(world.scheduled_chunks() if coords is None else coords)
        if not coords:
            return False
        projections = [_WeatherProjection(world, geometry, coord, sun, warmth) for coord in coords]
        observations, mapping = _unique_rows(np.concatenate([item.features for item in projections]))
        estimates = self._predict(_weather_rows(observations), world.tick)[mapping, :_WEATHER_OUTPUTS]
        coefficients = estimates.reshape(len(coords), len(AIR_LEVEL_HEIGHTS), _WEATHER_OUTPUTS).astype(np.float64)
        layer_wind = physics.LAYER_WIND.reshape(-1)
        fog = False
        for item, values in zip(projections, coefficients, strict=True):
            # 日相和底温是宏观边界条件。湿雾可学习局地变化，不能改变日温的周期和相位。
            values[:, 0] = (item.chunk.base_temp + 4. * warmth) / 20.
            np.clip(values[:, 1:5], [.22, .047, .22, .060], [.26, .063, .26, .080], out=values[:, 1:5])
            if world.sea_weather is not None:
                # 暴心能增强实际风，暴风半径外的风不受暴心所在层的平均值影响。
                values[:, 5] = layer_wind
            else:
                np.clip(values[:, 5], layer_wind - .012, layer_wind + .012, out=values[:, 5])
            fog |= item.publish(values)
        return fog

    def _outgoing(self, air, inventory):
        keys, rows = _air_inputs(air, inventory)
        if not keys:
            return {}
        proposals = self._predict(rows, air.world.tick)[:, _WEATHER_OUTPUTS:] * _FRACTION_SCALE
        layers = rows[:, _WEATHER_END + 1].astype(np.intp)
        wind_x, wind_y, wind_z = rows[:, _WEATHER_END + 2:_WEATHER_END + 5].T
        heights = np.asarray(AIR_LEVEL_HEIGHTS)
        gaps = np.diff(heights)
        below = np.r_[1., gaps][layers]
        above = np.r_[gaps, 1.][layers]
        upper = DT * np.maximum(0., np.column_stack((
            -wind_x / AIR_CELL_M, wind_x / AIR_CELL_M,
            np.where(layers > 0, -wind_y / below, 0.), np.where(layers < len(heights) - 1, wind_y / above, 0.),
            -wind_z / AIR_CELL_M, wind_z / AIR_CELL_M,
        )))
        upper /= np.maximum(1., upper.sum(axis=1, keepdims=True))
        fractions = np.clip(proposals, .99 * upper, upper)
        offers = {}
        for key, values in zip(keys, fractions, strict=True):
            x, layer, z = key[0]
            offers[key] = [((x + dx, layer + dl, z + dz), float(value))
                           for (dx, dl, dz), value in zip(_DIRECTIONS, values, strict=True)
                           if value > 0. and max(abs(x + dx), abs(z + dz)) <= _MAX_CELL]
        return offers
