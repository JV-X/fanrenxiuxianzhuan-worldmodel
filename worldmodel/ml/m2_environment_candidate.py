"""A 簇以同一权重推演气象场、烟雾和稀疏修仙气场。"""

from math import cos, floor, sin
from random import Random

import numpy as np

from worldmodel.ml.model_stage_a import FIELD_SHAPE, _geometry_inputs
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.units import AIR_CELL_M, AIR_LEVEL_HEIGHTS, CHUNK_SIZE_M, DT, SURFACE_CELLS, chunk_at
from worldmodel.schema.world_state import Entity, WorldState, air_layer
from worldmodel.sim import stage_a_environment as reference
from worldmodel.sim.environment_geometry import geometry_for
from worldmodel.sim.m2_atmosphere import Atmosphere, _CHANNELS, _MAX_CELL, _MIN_FLUX, _outgoing
from worldmodel.sim.m2_sea_weather import SeaWeather


A_RECIPE_ID = "layered-weather-and-air-transport-v5"
_WEATHER_COLUMNS = (
    "base_temp_c", "base_humidity", "warmth", "sun", "air_layer", "regional_rain", "regional_storm",
    "mean_height_m", "mean_roof_cover", "mean_water_heat_contact", "mean_prior_humidity", "mean_prior_fog",
    "regional_planar_wind_mps", "regional_vertical_wind_mps", "mean_terrain_flow",
)
_FLOW_COLUMNS = ("air_mass", "flow_air_layer", "wind_x_mps", "wind_y_mps", "wind_z_mps", "flow_roof_cover", "diffusion")
A_FEATURES = ("weather_task", "smoke_task", "spirit_air_task", *_WEATHER_COLUMNS, *_FLOW_COLUMNS,
              *(f"channel_{kind}" for kind in _CHANNELS))
A_TARGETS = (
    "air_temperature_at_datum_over_20c", "humidity_wetting_rate", "humidity_drying_base_rate",
    "fog_formation_rate", "fog_dissipation_base_rate", "layer_wind_gain",
    *(f"air_{direction}_fraction_over_point2" for direction in ("west", "east", "down", "up", "south", "north")),
)
A_SOURCES = ("sim/stage_a_environment.py", "sim/environment_geometry.py", "sim/m2_atmosphere.py",
             "sim/m2_sea_weather.py", "ml/model_stage_a.py", "ml/m2_environment_candidate.py",
             "schema/world_state.py", "schema/units.py")
_WEATHER_TASK, _SMOKE_TASK, _AIR_TASK = range(3)
_WEATHER_END = 3 + len(_WEATHER_COLUMNS)
_FLOW_END = _WEATHER_END + len(_FLOW_COLUMNS)
_WEATHER_OUTPUTS = 6
_FRACTION_SCALE = .2
_GUST_FACTOR = .018
_DIRECTIONS = ((-1, 0, 0), (1, 0, 0), (0, -1, 0), (0, 1, 0), (0, 0, -1), (0, 0, 1))
_DIRECTION_INDEX = {direction: index for index, direction in enumerate(_DIRECTIONS)}
_CHANNEL_INDEX = {kind: index for index, kind in enumerate(_CHANNELS)}


def _weather_rows(raw):
    rows = np.zeros((len(raw), len(A_FEATURES)), dtype=np.float32)
    rows[:, _WEATHER_TASK] = 1.
    rows[:, 3:_WEATHER_END] = raw
    return rows


def _unique_rows(rows):
    contiguous = np.ascontiguousarray(rows)
    keys = contiguous.view(np.dtype((np.void, contiguous.shape[1] * contiguous.dtype.itemsize)))[:, 0]
    _, selected, restore = np.unique(keys, return_index=True, return_inverse=True)
    return contiguous[selected], restore


def _layer_mean(cells):
    if isinstance(cells, np.ndarray) and cells.shape == FIELD_SHAPE:
        return cells.mean(axis=(1, 2))
    return np.broadcast_to(cells, FIELD_SHAPE).mean(axis=(1, 2))


def _speed(wind):
    return np.sqrt(np.einsum("...i,...i->...", wind, wind))


def _humidity_context(chunk, water, speed, prior, fog):
    target = np.clip(chunk.base_humidity + .61 * chunk.rain + .32 * water + .075 * fog, 0., 1.)
    drying = .106 * chunk.light + .004 * np.maximum(0., chunk.temp - 12.) + .014 * speed
    return target - prior, drying


def _fog_context(chunk, water, speed, prior):
    cool = (chunk.temp < 14.) | ((water > 0.) & (chunk.temp < 18.))
    target = np.where(cool & (speed <= 6.), np.maximum(0., (chunk.humidity - .75) * 4.), 0.)
    dissipation = .019 * np.maximum(0., chunk.temp - 14.) + .065 * np.maximum(0., speed - 6.)
    return target - prior, dissipation


def _observed_rate(change, gap, correction, increasing, *, unobserved, measured=True):
    selected = (gap > 1e-5 if increasing else gap < -1e-5) & measured
    if not selected.any():
        # 当前层没有这种传递时，该基准值只作为监督缺项的物理先验。
        return unobserved
    rate = np.divide(change[selected], DT * gap[selected])
    if correction is not None:
        rate -= correction[selected]
    return float(np.median(rate))


class _WeatherProjection:
    """每层学习六个量，再在每格解析水岸、屋檐和风道边界。"""

    def __init__(self, world, geometry, coord, sun, warmth, *, near_water=reference._near_water):
        self.chunk = world.chunks[coord]
        grid = geometry.grids[coord]
        self.height = grid.points[..., 1]
        rain, self.storm, regional = reference._weather_fields(world, coord)
        regional = reference._regional_wind(regional, grid.regional_flow)
        cover, flow, drift, bearing = _geometry_inputs(world, geometry, coord, regional, None)
        self.cover = np.broadcast_to(cover, FIELD_SHAPE)
        self.water = near_water(self.chunk)
        self.rain = rain * (1. - self.cover)
        self.light = np.maximum(.05, sun * (1. - self.cover) * (1. - .42 * rain - .20 * self.storm))
        gust = 1. + _GUST_FACTOR * np.sin(grid.gust_phase + world.tick * DT * .09)
        support = (1. - .90 * self.cover) * flow * gust
        self.wind = regional * support[..., None]
        if isinstance(drift, np.ndarray) and drift.any():
            turn = drift * np.hypot(self.wind[..., 0], self.wind[..., 2])
            self.wind[..., 0] -= .33 * turn * sin(bearing)
            self.wind[..., 1] += .13 * abs(turn)
            self.wind[..., 2] += .33 * turn * cos(bearing)
        east, up, north = np.moveaxis(regional, -1, 0)
        layers = FIELD_SHAPE[0]
        self.features = np.empty((layers, len(_WEATHER_COLUMNS)), dtype=np.float32)
        self.features[:, :4] = self.chunk.base_temp, self.chunk.base_humidity, warmth, sun
        self.features[:, 4] = np.arange(layers)
        for column, cells in enumerate((rain, self.storm, self.height, self.cover, self.water,
                                        self.chunk.humidity, self.chunk.fog, np.hypot(east, north), up, flow), 5):
            self.features[:, column] = _layer_mean(cells)

    def publish(self, coefficients):
        chunk = self.chunk
        chunk.roof[:] = self.cover
        chunk.rain[:] = self.rain
        chunk.storm[:] = self.storm
        chunk.light[:] = self.light
        temperature, wetting, drying, condense, disperse, wind_gain = np.moveaxis(coefficients, -1, 0)
        dry_air = 20. * temperature[:, None, None] - .006 * self.height
        tempered_air = dry_air + (16. - dry_air) * .28 * self.water
        np.clip(tempered_air + (16. - tempered_air) * .8 * self.cover, -100., 100., out=chunk.temp)
        np.multiply(self.wind, np.clip(wind_gain, 0., 2.)[:, None, None, None], out=chunk.wind)
        speed = _speed(chunk.wind)
        if speed.max() > reference.WIND_LIMIT:
            ratio = reference.WIND_LIMIT / np.maximum(reference.WIND_LIMIT, speed)
            chunk.wind *= ratio[..., None]
            np.minimum(speed, reference.WIND_LIMIT, out=speed)
        humidity_gap, drying_effect = _humidity_context(chunk, self.water, speed, chunk.humidity, chunk.fog)
        humid_rate = np.where(humidity_gap >= 0., np.clip(wetting, 0., 2.)[:, None, None],
                              np.clip(drying, 0., 2.)[:, None, None] + drying_effect)
        np.clip(chunk.humidity + DT * humidity_gap * humid_rate, 0., 1., out=chunk.humidity)
        if chunk.humidity.max() <= .75 and not chunk.fog.any():
            return False
        fog_gap, dissipation = _fog_context(chunk, self.water, speed, chunk.fog)
        fog_rate = np.where(fog_gap > 0., np.clip(condense, 0., 2.)[:, None, None],
                            np.clip(disperse, 0., 2.)[:, None, None] + dissipation)
        np.clip(chunk.fog + DT * fog_gap * fog_rate, 0., 1., out=chunk.fog)
        np.copyto(chunk.fog, 0., where=chunk.fog < 1e-8)
        return bool(chunk.fog.any() and speed.max() > .5)

    def teacher_coefficients(self, humidity_before, fog_before):
        chunk = self.chunk
        wind_speed = _speed(chunk.wind)
        known_speed = _speed(self.wind)
        dry = (chunk.temp - 16. * .8 * self.cover) / (1. - .8 * self.cover)
        dry = (dry - 16. * .28 * self.water) / (1. - .28 * self.water)
        sea_level_temp = dry + .006 * self.height
        humidity_gap, drying = _humidity_context(chunk, self.water, wind_speed, humidity_before, fog_before)
        fog_gap, dissipation = _fog_context(chunk, self.water, wind_speed, fog_before)
        humidity_change, fog_change = chunk.humidity - humidity_before, chunk.fog - fog_before
        output = np.empty((FIELD_SHAPE[0], _WEATHER_OUTPUTS))
        for layer, row in enumerate(output):
            active = known_speed[layer] > 1e-5
            uncapped = active & (wind_speed[layer] < reference.WIND_LIMIT - 1e-5)
            if uncapped.any():
                wind_gain = np.median(wind_speed[layer][uncapped] / known_speed[layer][uncapped])
            elif active.any():
                wind_gain = np.max(wind_speed[layer][active] / known_speed[layer][active])
            else:
                wind_gain = 1.
            row[:] = (
                sea_level_temp[layer].mean() / 20.,
                _observed_rate(humidity_change[layer], humidity_gap[layer], None, True, unobserved=.24),
                _observed_rate(humidity_change[layer], humidity_gap[layer], drying[layer], False, unobserved=.055),
                _observed_rate(fog_change[layer], fog_gap[layer], None, True, unobserved=.24),
                _observed_rate(fog_change[layer], fog_gap[layer], dissipation[layer], False, unobserved=.07,
                               measured=chunk.fog[layer] >= 1e-8),
                wind_gain,
            )
        return output


def _flow_rows(mass, layer, wind, roof, diffuse, *, channels=None):
    rows = np.zeros((len(mass), len(A_FEATURES)), dtype=np.float32)
    rows[:, _SMOKE_TASK if channels is None else _AIR_TASK] = 1.
    rows[:, _WEATHER_END:_FLOW_END] = np.column_stack((mass, layer, wind, roof, diffuse))
    if channels is not None:
        rows[np.arange(len(mass)), _FLOW_END + channels] = 1.
    return rows


def _air_inputs(air, inventory):
    keys = sorted(key for key, amount in inventory.items() if amount >= _MIN_FLUX)
    if not keys:
        return keys, np.empty((0, len(A_FEATURES)), dtype=np.float32)
    winds = np.asarray([air.weather(cell)[0] for cell, _ in keys])
    channels = np.asarray([_CHANNEL_INDEX[kind] for _, kind in keys])
    return keys, _flow_rows([inventory[key] for key in keys], [cell[1] for cell, _ in keys], winds,
                           np.zeros(len(keys)), np.zeros(len(keys)), channels=channels)


def _smoke_inputs(chunk, density, diffuse):
    cells = density.nonzero()
    values = density[cells]
    rows = _flow_rows(values, cells[0], chunk.wind[cells], chunk.roof[cells], np.full(len(values), diffuse))
    return cells, rows


def _transport_bounds(rows):
    mass, layer, wind_x, wind_y, wind_z, roof, diffuse = rows[:, _WEATHER_END:_FLOW_END].T
    dry_horizontal_limit = reference.WIND_LIMIT * DT / AIR_CELL_M
    vertical = wind_y + (rows[:, _SMOKE_TASK] > 0.) * (2.2 + 1.4 * mass) * (1. - roof)
    return np.column_stack((
        diffuse + np.where(wind_x < 0., dry_horizontal_limit, 0.),
        diffuse + np.where(wind_x > 0., dry_horizontal_limit, 0.),
        (vertical < 0.) & (layer > 0),
        (vertical > 0.) & (layer < len(AIR_LEVEL_HEIGHTS) - 1),
        diffuse + np.where(wind_z < 0., dry_horizontal_limit, 0.),
        diffuse + np.where(wind_z > 0., dry_horizontal_limit, 0.),
    ))


class EnvironmentCandidate:
    """阶段 A 中发布候选状态，沿用降水遮挡、雷击和跨格转移的权威结算。"""

    components = ("environment_field", "smoke_transport", "cultivation_air_transport")

    def __init__(self, trace):
        info = trace.summary(sample_limit=0)["checkpoints"].get("A", {})
        config = info.get("config", {})
        if (config.get("inputs"), config.get("outputs")) != (len(A_FEATURES), len(A_TARGETS)):
            raise ValueError(f"A 环境候选需要 {len(A_FEATURES)} 个输入和 {len(A_TARGETS)} 个输出")
        self._trace = trace

    def _predict(self, rows, tick):
        values = self._trace.predict("A", rows, tick=tick)
        if values.shape != (len(rows), len(A_TARGETS)) or not np.isfinite(values).all():
            raise ValueError("A 环境候选输出尺寸或数值无效")
        return values

    def _fractions(self, rows, tick):
        estimates = self._predict(rows, tick)[:, _WEATHER_OUTPUTS:] * _FRACTION_SCALE
        limited = np.clip(estimates, 0., _transport_bounds(rows))
        return limited / np.maximum(1., limited.sum(axis=1, keepdims=True))

    def _publish(self, world, geometry, sun, warmth, *, coords=None):
        coords = tuple(world.scheduled_chunks() if coords is None else coords)
        if not coords:
            return False
        projections = [_WeatherProjection(world, geometry, coord, sun, warmth) for coord in coords]
        observations, mapping = _unique_rows(np.concatenate([item.features for item in projections]))
        learned = self._predict(_weather_rows(observations), world.tick)[mapping, :_WEATHER_OUTPUTS]
        coefficients = learned.reshape(len(coords), FIELD_SHAPE[0], _WEATHER_OUTPUTS)
        fog = False
        for item, values in zip(projections, coefficients, strict=True):
            fog |= item.publish(values)
        return fog

    def _transport(self, world, field, diffuse=0., buoyancy=False):
        if not buoyancy:
            reference._transport(world, field, diffuse=diffuse)
            return
        chunks = {id(chunk.smoke): chunk for chunk in world.chunks.values() if chunk.smoke.any()}
        fractions = {}

        def horizontal(density, wind, diffuse):
            cells, rows = _smoke_inputs(chunks[id(density)], density, diffuse)
            detailed = self._fractions(rows, world.tick) * density[cells][..., None]
            values = np.zeros((6, *density.shape), dtype=density.dtype)
            values[(slice(None), *cells)] = detailed.T
            fractions[id(density)] = values[2:4]
            west, east, _, _, south, north = values
            return west, east, south, north

        def vertical(density, wind, roof):
            down, up = fractions.pop(id(density))
            return up, down

        reference._transport(world, field, diffuse=diffuse, buoyancy=True, horizontal=horizontal, vertical=vertical)

    def __call__(self, world, context):
        self._trace.begin_implicit_world(world)
        reference.step(world, context, publish=self._publish, transport=self._transport)

    def refresh(self, world, coords):
        geometry = geometry_for(world)
        geometry.sync(world)
        self._publish(world, geometry, *reference._sun_and_moon(world.tick, world.day_ticks), coords=coords)

    def bind(self, atmosphere):
        atmosphere.set_outgoing_candidate(self._outgoing)

    def _outgoing(self, air, inventory):
        keys, rows = _air_inputs(air, inventory)
        if not len(rows):
            return {}
        fractions = self._fractions(rows, air.world.tick)
        offers = {}
        for key, values in zip(keys, fractions, strict=True):
            x, layer, z = key[0]
            edges = []
            for (dx, dl, dz), value in zip(_DIRECTIONS, values, strict=True):
                if value > 0. and max(abs(x + dx), abs(z + dz)) <= _MAX_CELL:
                    edges.append(((x + dx, layer + dl, z + dz), float(value)))
            offers[key] = edges
        return offers


def environment_probe_key(position):
    x, y, z = position
    return floor(x / AIR_CELL_M), air_layer(y), floor(z / AIR_CELL_M)


def environment_configuration(split, seed):
    rng = Random(seed)
    if split == "training":
        layout = "m2-weather-north-shelf-with-low-basin"
        coord = rng.randrange(85, 260), rng.randrange(-290, -125)
        long_axis = 0
        starting_phase = rng.choice((.05, .30, .56, .86))
    else:
        layout = "m2-weather-west-seam-with-shaded-bank"
        coord = rng.randrange(-420, -280), rng.randrange(95, 250)
        long_axis = 1
        starting_phase = rng.choice((.16, .38, .68, .95))
    side = CHUNK_SIZE_M - AIR_CELL_M / 2
    base_x, base_z = (value * CHUNK_SIZE_M for value in coord)
    if long_axis == 0:
        vent = [base_x + side, 2., base_z + 44.]
        roof = [base_x + 52., 6., base_z + 60.]
    else:
        vent = [base_x + 44., 2., base_z + side]
        roof = [base_x + 60., 6., base_z + 52.]
    return layout, {
        "positions": [vent, roof],
        "long_axis": long_axis,
        "starting_phase": starting_phase,
        "base_temp": rng.uniform(-20., 36.),
        "base_humidity": rng.uniform(.10, .94),
        "ridge_height": rng.choice((0., 2.5, 6.)),
        "roof_half": [rng.uniform(9., 17.), rng.uniform(.2, .7), rng.uniform(7., 15.)],
        "water_depth": rng.choice((0., .10, .23, 1.3)),
        "rain": rng.choice((0., .09, .38, .73, .94)),
        "storm": rng.choice((0., 0., .3, .85)),
        "sea_storm_peak": rng.choice((0., 0., .4, .92)),
        "initial_fog": rng.choice((0., .1, .55)),
        "winds": [rng.uniform(-29., 29.), rng.uniform(-3., 3.), rng.uniform(-29., 29.)],
        "pulses": {kind: rng.uniform(.10, .85) for kind in _CHANNELS},
    }


def _format_frames(rows, selected, outputs, task, tick):
    values = np.zeros((len(selected), len(A_TARGETS)), dtype=np.float32)
    if task == _WEATHER_TASK:
        values[:, :_WEATHER_OUTPUTS] = outputs[selected]
    else:
        values[:, _WEATHER_OUTPUTS:] = outputs[selected] / _FRACTION_SCALE
    return [{"tick": int(tick), "features": row.tolist(), "targets": value.tolist()}
            for row, value in zip(rows[selected], values, strict=True)]


def environment_frames(key, configuration):
    """采集真实参考场在输入与发布之间的观测。"""
    rng = Random(key.seed)
    world = WorldState(key, flat_ground=0.)
    world.tick = int(world.day_ticks * configuration["starting_phase"])
    vent, roof = configuration["positions"]
    coord = chunk_at(vent[0], vent[2])
    axis = configuration["long_axis"]
    peer = tuple(value + (dimension == axis) for dimension, value in enumerate(coord))
    for chunk in (world.chunk(coord), world.chunk(peer)):
        chunk.base_temp = configuration["base_temp"]
        chunk.base_humidity = configuration["base_humidity"]
        chunk.humidity.fill(chunk.base_humidity)
        chunk.fog[:, 3:7, 4:7] = configuration["initial_fog"]
        chunk.water_depth[4:16, 3:15] = configuration["water_depth"]
    chunk = world.chunks[coord]
    ridge = (slice(5, SURFACE_CELLS - 5), slice(19, 22))
    if axis == 1:
        ridge = ridge[::-1]
    chunk.height[ridge] = configuration["ridge_height"]
    world.add(Entity("m2:dev-weather-roof", "rock", tuple(roof), half=tuple(configuration["roof_half"]), static=True))
    if configuration["sea_storm_peak"] > 0.:
        world.sea_weather = SeaWeather.from_dict({"storms": [
            {"center": vent, "start_tick": world.tick + 2, "end_tick": world.tick + 5,
             "radius": 68. + 18. * axis, "peak": configuration["sea_storm_peak"]},
        ]})
    world.weather.wind = tuple(configuration["winds"])
    world.weather.rain = configuration["rain"]
    world.weather.storm = configuration["storm"]
    actions = (Action("weather", vector=(configuration["rain"], configuration["storm"], 0.), duration=60),
               Action("wind", vector=tuple(configuration["winds"]), duration=60))
    atmosphere = Atmosphere.from_dict({"pulses": [
        {"kind": kind, "position": vent, "amount": amount, "tick": world.tick + 1}
        for kind, amount in configuration["pulses"].items()
    ]})
    frames = []
    reference.add_smoke(world, vent, configuration["pulses"]["miasma"])

    def publish(world, geometry, sun, warmth):
        fog = False
        conditions, targets = [], []
        for coord, chunk in sorted(world.chunks.items()):
            projection = _WeatherProjection(world, geometry, coord, sun, warmth)
            humidity, fog_before = chunk.humidity.copy(), chunk.fog.copy()
            fog |= reference._publish_weather(world, geometry, chunk, coord, sun, warmth)
            conditions.append(projection.features)
            targets.append(projection.teacher_coefficients(humidity, fog_before))
        observations = np.concatenate(conditions)
        _, mapping = _unique_rows(observations)
        # 保留参考观测的重复行及标签，首行与运行端去重后的首行一致。
        order = np.argsort(mapping, kind="stable")
        frames.extend(_format_frames(_weather_rows(observations), order, np.concatenate(targets),
                                     _WEATHER_TASK, world.tick))
        return fog

    def transport(world, field, diffuse=0., buoyancy=False):
        if buoyancy:
            for chunk in world.chunks.values():
                density = chunk.smoke
                if not density.any():
                    continue
                cells, rows = _smoke_inputs(chunk, density, diffuse)
                west, east, south, north = reference._horizontal_flux(density, chunk.wind, diffuse)
                up, down = reference._vertical_flux(density, chunk.wind, chunk.roof)
                truth = np.stack([field[cells] / density[cells] for field in (west, east, down, up, south, north)], -1)
                # 顶部和最低层没有垂直相邻格。
                truth[:, 2] *= cells[0] > 0
                truth[:, 3] *= cells[0] < len(AIR_LEVEL_HEIGHTS) - 1
                selected = np.asarray(rng.sample(range(len(rows)), min(18, len(rows))), dtype=int)
                frames.extend(_format_frames(rows, selected, truth, _SMOKE_TASK, world.tick))
        reference._transport(world, field, diffuse=diffuse, buoyancy=buoyancy)

    def record_air(air, inventory):
        keys, rows = _air_inputs(air, inventory)
        truth = np.zeros((len(rows), len(_DIRECTIONS)), dtype=np.float64)
        offers = {}
        for index, key in enumerate(keys):
            origin, _ = key
            offers[key] = tuple(_outgoing(origin, air.weather(origin)[0]))
            for destination, fraction in offers[key]:
                step = tuple(to - start for to, start in zip(destination, origin, strict=True))
                truth[index, _DIRECTION_INDEX[step]] = fraction
        selected = np.asarray(rng.sample(range(len(rows)), min(24, len(rows))), dtype=int)
        frames.extend(_format_frames(rows, selected, truth, _AIR_TASK, world.tick))
        return offers

    atmosphere.set_outgoing_candidate(record_air)
    for elapsed in range(6):
        world.tick += 1
        reference.step(world, StepContext(actions if elapsed == 0 else ()), publish=publish, transport=transport)
        atmosphere.step(world)
    return frames
