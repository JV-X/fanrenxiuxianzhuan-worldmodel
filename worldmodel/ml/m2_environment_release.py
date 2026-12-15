"""把 A 簇的气象和气团预测限制在可传递、可回放的物理范围内。"""

from copy import copy, deepcopy
from dataclasses import replace

import numpy as np

from worldmodel.ml.m2_environment_candidate import (
    EnvironmentCandidate, _DIRECTIONS, _FRACTION_SCALE, _WEATHER_END, _WEATHER_OUTPUTS,
    _WeatherProjection, _air_inputs, _flow_rows, _unique_rows, _weather_rows,
)
from worldmodel.ml.m2_weather_native import release_smoke_flux, release_weather
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.units import AIR_CELL_M, AIR_LEVEL_HEIGHTS, DT
from worldmodel.sim import stage_a_environment as physics
from worldmodel.sim.environment_geometry import geometry_for
from worldmodel.sim.m2_atmosphere import _MAX_CELL


_SMOKE_MODEL_CELLS_PER_CHUNK = 8
_SMOKE_MODEL_MIN_DENSITY = 1e-5


_AIR_FIELDS = ("wind", "rain", "storm", "temp", "humidity", "fog", "smoke", "light", "roof")


def _forecast_inputs(world):
    # 保留字节快照以识别原地改写，包括接缝水位、地形和跨区烟雾。
    chunks = tuple((coord, chunk.base_temp, chunk.base_humidity, chunk.height.tobytes(),
                    chunk.water_depth.tobytes(), chunk.humidity.tobytes(), chunk.fog.tobytes(),
                    chunk.smoke.tobytes()) for coord, chunk in world.chunks.items())
    solids = tuple((entity.id, entity.pos, entity.half, entity.static) for entity in world.entities.values()
                   if entity.solid and entity.integrity > 0)
    scene = world.cultivation_runtime
    return (world.key, world.day_ticks, world.flat_ground, world.weather, chunks, solids,
            scene is not None and 'atmosphere' in scene.components)


class ReleaseEnvironment(EnvironmentCandidate):
    def __init__(self, trace):
        super().__init__(trace)
        self._publish_projection = release_weather()
        self._smoke_flux = release_smoke_flux()
        self._near_water = getattr(self._publish_projection, 'near_water', physics._near_water)
        self._forecast = None

    def forecast(self, world):
        """只预报下一拍的近景气象。大窗口、局地天气和海风暴仍逐步现算。"""
        if len(world.chunks) > 9 or world.local_weather or world.sea_weather is not None:
            return
        scene = world.cultivation_runtime
        if scene is not None and {"ecology", "society"} & scene.components.keys():
            # D 簇也可能激活时，为临时变天保留完整的在线专家预算。
            return
        tick = world.tick + 1
        with self._trace.forecast_weather(tick) as available:
            if not available:
                return
            preview = copy(world)
            # 遮挡与风道缓存也要隔离，作废预报不能把旧门窗、地形带到真实步。
            geometry = geometry_for(world)
            grids = {coord: replace(grid, effects=grid.effects.copy()) for coord, grid in geometry.grids.items()}
            preview.environment_cache = {"air_geometry": replace(geometry, grids=grids)}
            preview.weather = deepcopy(world.weather)
            preview.tick = tick
            preview.chunks = {
                coord: replace(chunk, **{name: getattr(chunk, name).copy() for name in _AIR_FIELDS})
                for coord, chunk in world.chunks.items()
            }
            context = StepContext()
            physics.step(preview, context, publish=self._publish, transport=self._transport)
            inputs = _forecast_inputs(world)
            self._forecast = world, tick, deepcopy(inputs), preview, context.lightning

    def __call__(self, world, context):
        pending = self._forecast
        if pending is None or pending[0] is not world:
            return super().__call__(world, context)
        self._forecast = None
        _, tick, inputs, preview, lightning = pending
        if (world.tick != tick or world.local_weather or world.sea_weather is not None
                or any(action.kind in ("weather", "wind") for action in context.actions)
                or inputs != _forecast_inputs(world) or not self._trace.accept_weather(tick)):
            return super().__call__(world, context)
        world.environment_cache["air_geometry"] = geometry_for(preview)
        physics._update_weather(world.weather, tick, physics._macro_wind(world.key.seed))
        for coord, chunk in world.chunks.items():
            ready = preview.chunks[coord]
            for name in _AIR_FIELDS:
                getattr(chunk, name)[:] = getattr(ready, name)
        context.lightning.extend(lightning)

    def _publish(self, world, geometry, sun, warmth, *, coords=None):
        coords = tuple(world.scheduled_chunks() if coords is None else coords)
        if not coords:
            return False
        scene = world.cultivation_runtime
        quiet_air = (not world.weather.rain and not world.local_weather
                     and (world.sea_weather is None or not world.sea_weather.has_active_storm(world.tick))
                     and (scene is None or 'atmosphere' not in scene.components)
                     and not any(chunk.smoke.any() for chunk in world.chunks.values()))
        chunks = [world.chunks[coord] for coord in coords]
        # 湿度稳定时没有待预测的状态变化。有降雨、水岸、雾或气团时保持原来的整批选路。
        if quiet_air and all(0. <= chunk.base_humidity <= .75 and not chunk.water_depth.any()
                             and not chunk.fog.any() and np.all(chunk.humidity == chunk.base_humidity)
                             for chunk in chunks):
            for coord, chunk in zip(coords, chunks, strict=True):
                physics._publish_weather(world, geometry, chunk, coord, sun, warmth)
                np.clip(chunk.temp, -100., 100., out=chunk.temp)
            return False
        projections = [_WeatherProjection(world, geometry, coord, sun, warmth, near_water=self._near_water)
                       for coord in coords]
        observations, mapping = _unique_rows(np.concatenate([item.features for item in projections]))
        estimates = self._predict(_weather_rows(observations), world.tick)[mapping, :_WEATHER_OUTPUTS]
        coefficients = estimates.reshape(len(coords), len(AIR_LEVEL_HEIGHTS), _WEATHER_OUTPUTS).astype(np.float64)
        layer_wind = physics.LAYER_WIND.reshape(-1)
        fog = False
        for item, values in zip(projections, coefficients, strict=True):
            # 日相和底温是宏观边界条件。湿雾可学习局地变化，不能改变日温的周期和相位。
            values[:, 0] = (item.chunk.base_temp + 4. * warmth) / 20.
            np.clip(values[:, 1:5], [.22, .047, .22, .060], [.26, .063, .26, .080], out=values[:, 1:5])
            # 碰撞和碎片速度使用可复演的分层风，避免把相邻格的预测偏差累加到碰撞时点。
            values[:, 5] = layer_wind
            fog |= self._publish_projection(item, values)
        return fog

    def _transport(self, world, field, diffuse=0., buoyancy=False):
        if not buoyancy:
            physics._transport(world, field, diffuse=diffuse)
            return

        plumes = []
        observations = []
        for chunk in world.chunks.values():
            density = getattr(chunk, field)
            indices = np.flatnonzero(density >= _SMOKE_MODEL_MIN_DENSITY)
            if not indices.size:
                continue
            if indices.size > _SMOKE_MODEL_CELLS_PER_CHUNK:
                ranks = np.argpartition(density.ravel()[indices], -_SMOKE_MODEL_CELLS_PER_CHUNK)
                indices = np.sort(indices[ranks[-_SMOKE_MODEL_CELLS_PER_CHUNK:]])
            cells = np.unravel_index(indices, density.shape)
            plumes.append((chunk, density, cells))
            observations.append(_flow_rows(density[cells], cells[0], chunk.wind[cells], chunk.roof[cells],
                                           np.full(len(indices), diffuse)))
        if not plumes:
            physics._transport(world, field, diffuse=diffuse, buoyancy=True)
            return

        # 浓烟用同一步的一个预测批次，扩散到周边的大量低浓度格沿用定量输运。
        learned = self._fractions(np.concatenate(observations), world.tick)
        changed = {}
        offset = 0
        for chunk, density, cells in plumes:
            end = offset + len(cells[0])
            amounts = self._smoke_flux(density, chunk.wind, chunk.roof, diffuse)
            west, east, down, up, south, north = amounts
            physical = np.column_stack([amount[cells] for amount in amounts])
            mass = density[cells][:, None]
            # 风吹与扩散决定输运的底线，模型给浓烟提供有限修正。
            proposal = np.clip(learned[offset:end] * mass, .75 * physical, 1.25 * physical)
            proposal *= mass / np.maximum(mass, proposal.sum(axis=1, keepdims=True))
            for amount, values in zip(amounts, proposal.T, strict=True):
                amount[cells] = values
            changed[id(density)] = (west, east, south, north), (up, down)
            offset = end

        def horizontal(density, wind, diffuse):
            adjustment = changed.get(id(density))
            return (adjustment[0] if adjustment is not None
                    else physics._horizontal_flux(density, wind, diffuse))

        def vertical(density, wind, roof):
            adjustment = changed.get(id(density))
            return (adjustment[1] if adjustment is not None
                    else physics._vertical_flux(density, wind, roof))

        physics._transport(world, field, diffuse=diffuse, buoyancy=True, horizontal=horizontal, vertical=vertical)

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
