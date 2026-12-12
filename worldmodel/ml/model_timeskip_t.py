"""从学习到的状态变化直接推进离屏间隔。"""

from dataclasses import dataclass
from math import hypot
from pathlib import Path

import numpy as np
from safetensors import SafetensorError, safe_open

from worldmodel.ml.timeskip_burn import SteadyBurn
from worldmodel.ml.timeskip_ice import IcePath, solar_slope, sun_height
from worldmodel.ml.timeskip_passive import PassiveAir, contact_delta, safe_air
from worldmodel.ml.wet_offline_head import ImmersedContact, immersion_delta, safe_immersion
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Event, PriorEntity
from worldmodel.schema.units import AIR_CELLS, AIR_CELL_M, SURFACE_CELLS, TICK_RATE, chunk_at
from worldmodel.sim.cold_pond_isolation import is_still_pond, isolated_neighbor_player
from worldmodel.sim.stage_c_electric import touching
from worldmodel.sim.stage_d_records import _edge_events, _remember_entity
from worldmodel.sim.timeskip_ref import restore

FORMAT = "s2-time-skip-direct-v2"
ENTITY_FIELDS = ("temp", "wetness", "fire_intensity", "char_level", "fuel", "surface_ice", "integrity", "burning")
SURFACE_FIELDS = ("soil_wetness", "ice", "water_temp")
ENTITY_SCALES = np.array([65., .35, .4, .38, .38, .012, .25, .65], dtype=np.float32)
SURFACE_SCALES = np.array([.4, .2, 9.], dtype=np.float32)
ENTITY_CONDITION = 13
SURFACE_CONDITION = 5
MAX_NETWORK_WIDTH = 1024
_MAX_SEGMENT_TICKS = 120 * TICK_RATE
_HEAT_SETTLING_TICKS = 24 * TICK_RATE
_NEAR_INTERACTION_M = 4 * AIR_CELL_M
_FIRE_HYSTERESIS_C = 24.
_TEMPERATURE_MAX_C = 1200.
_MIN_DEPTH = 1e-5


@dataclass(frozen=True)
class TimeInput:
    state: np.ndarray
    condition: np.ndarray
    ticks: np.ndarray


def encode(state, condition, ticks, xp):
    seconds = ticks / TICK_RATE
    return xp.concatenate((state, condition, xp.log1p(seconds)[:, None]), axis=1)


def project(state, condition, raw, ticks, kind, xp, *, immersion_end=None):
    future = state + raw * xp.minimum(ticks[:, None], 1.)
    if kind == "surface":
        wet = xp.clip(future[:, 0], 0., 1.)
        depth = condition[:, 2]
        ice = xp.where(depth >= _MIN_DEPTH, xp.clip(future[:, 1], 0., depth), 0.)
        water_temp = xp.where(depth >= _MIN_DEPTH, xp.clip(future[:, 2], -100., _TEMPERATURE_MAX_C),
                              state[:, 2])
        return xp.stack((wet, ice, water_temp), axis=1)

    water_contact = (condition[:, 4] > 0.) | (condition[:, 5] > 0.)
    wetness = xp.clip(future[:, 1], 0., 1.)
    wetness = xp.where(water_contact, wetness, xp.minimum(wetness, state[:, 1]))
    temperature = xp.clip(future[:, 0], -100., _TEMPERATURE_MAX_C)
    immersed = condition[:, 5] >= 1.
    was_burning = state[:, 7] >= .5
    # 阈值只负责判定能否点燃或熄灭。温度、火量、湿度和烧损由网络输出。
    ignition = condition[:, 9] + 90. * wetness
    eligible = (condition[:, 9] > 0.) & ~immersed & (state[:, 4] > 0.) & (state[:, 6] > 0.)
    may_burn = eligible & (was_burning | (state[:, 0] >= ignition) | (temperature >= ignition))
    air_start, air_end = condition[:, 0], condition[:, 0] + condition[:, 10]
    water_temp = xp.where(water_contact, condition[:, 6], air_start)
    cold_limit = xp.minimum(xp.minimum(air_start, air_end), xp.minimum(water_temp, state[:, 0]))
    hot_limit = xp.maximum(xp.maximum(air_start, air_end), xp.maximum(water_temp, state[:, 0]))
    if immersion_end is not None:
        water_end, submerged = immersion_end
        cold_limit = xp.where(submerged, xp.minimum(cold_limit, water_end), cold_limit)
        hot_limit = xp.where(submerged, xp.maximum(hot_limit, water_end), hot_limit)
    temperature = xp.where(may_burn, temperature, xp.clip(temperature, cold_limit, hot_limit))
    changes_fuel = may_burn
    fuel = xp.where(changes_fuel, xp.clip(future[:, 4], 0., state[:, 4]), state[:, 4])
    fire = xp.where(may_burn, xp.clip(future[:, 2], 0., 1.), 0.)
    fire = xp.where(fuel > 0., fire, 0.)
    burning = may_burn & (fuel > 0.) & (
        ((future[:, 7] >= .5) & ((fire > 0.) | was_burning))
        | (was_burning & ((fire > 0.) | (temperature >= ignition - _FIRE_HYSTERESIS_C)))
    )
    fire = xp.where(burning, fire, 0.)
    char = xp.where(changes_fuel, xp.clip(future[:, 3], state[:, 3], 1.), state[:, 3])
    ice = xp.clip(future[:, 5], 0., .03)
    ice = xp.where((wetness > 0.) & (xp.minimum(air_start, air_end) < 0.), ice, xp.minimum(ice, state[:, 5]))
    integrity = xp.where(changes_fuel, xp.clip(future[:, 6], 0., state[:, 6]), state[:, 6])
    return xp.stack((temperature, wetness, fire, char, fuel, ice, integrity, burning * 1.), axis=1)


def entity_state(entity):
    return tuple(float(getattr(entity, name)) for name in ENTITY_FIELDS)


def entity_conditions(ambient, rain, immersion, water_temp, material, solar_change=0., solar_level=0.):
    return (ambient.temp, ambient.humidity, ambient.light, hypot(*ambient.wind), rain, immersion,
            water_temp, material.absorbency, material.conductivity, material.ignition or 0.,
            solar_change, solar_level, float(immersion > 0.))


class DeltaNetwork:
    def __init__(self, kind, mean, scale, layers):
        self.kind = kind
        self.mean, self.scale, self.layers = mean, scale, layers
        self.output_scale = ENTITY_SCALES if kind == "entity" else SURFACE_SCALES
        self.parameters = sum(weight.size + bias.size for weight, bias in layers)

    def predict(self, raw: TimeInput):
        data = (encode(raw.state, raw.condition, raw.ticks, np).astype(np.float32) - self.mean) / self.scale
        if self.kind == "surface" and len(data) >= 64 and len(self.layers[1][1]) >= 512:
            # 重复地表状态的输入逐位相同，只预测一次后按原顺序还原。
            row_dtype = np.dtype((np.void, data.shape[1] * data.itemsize))
            rows = np.ascontiguousarray(data).view(row_dtype).ravel()
            _, pick, positions = np.unique(rows, return_index=True, return_inverse=True)
            if len(pick) < len(rows):
                return self._run_layers(data[pick])[positions]
        return self._run_layers(data)

    def _run_layers(self, data):
        for index, (weight, bias) in enumerate(self.layers):
            data = data @ weight.T + bias
            if index < len(self.layers) - 1:
                data /= 1 + np.exp(-np.clip(data, -80., 80.))
        return data * self.output_scale


def climate_features(chunk):
    depth = chunk.water_depth
    factor = SURFACE_CELLS // AIR_CELLS
    local = depth.reshape(AIR_CELLS, factor, AIR_CELLS, factor).max(axis=(1, 3))
    padded = np.pad(local, 1)
    nearby = np.maximum.reduce((padded[:-2, 1:-1], padded[2:, 1:-1], padded[1:-1, :-2], padded[1:-1, 2:]))
    shape = chunk.roof.shape
    layer = np.broadcast_to(np.arange(shape[0], dtype=float)[:, None, None], shape)
    depth = np.broadcast_to(local, shape)
    nearby = np.broadcast_to(nearby, shape)
    roof = chunk.roof
    basis = [np.ones(shape), roof]
    basis.extend((layer == i).astype(float) for i in range(shape[0] - 1))
    for probe in (depth, nearby):
        for knot in (0., .1, .2, .4, .7):
            splines = np.maximum(np.minimum(probe, 1.) - knot, 0.)
            for i in range(shape[0]):
                mask = layer == i
                basis.extend((splines * mask, splines * mask * roof))
    return np.stack(basis, axis=-1)


class TimeSkipModel:
    components = ("offline_entity_thermal", "offline_fire_and_char", "offline_surface_phase")

    def __init__(self, entities, surfaces, climate=None, *, heat_tail=_HEAT_SETTLING_TICKS, passive=None, immersion=None,
                 warm_ice_guard=False, burn=None, ice_path=None):
        self.entities, self.surfaces = entities, surfaces
        self.climate = climate
        self.heat_tail = heat_tail
        self.passive = passive
        self.immersion = immersion
        self.warm_ice_guard = warm_ice_guard
        self.burn = burn
        self.ice_path = ice_path
        self.parameters = entities.parameters + surfaces.parameters + (0 if climate is None else climate.size)
        if passive is not None:
            self.parameters += passive.parameters
        if immersion is not None:
            self.parameters += immersion.parameters
        if burn is not None:
            self.parameters += burn.parameters
        if ice_path is not None:
            self.parameters += ice_path.rates.size
        self.statistics = dict(learned_ticks=0, scheduler_ticks=0, segments=0, learned_entities=0,
                               learned_ice_ticks=0, learned_ice_cells=0)

    @classmethod
    def load(cls, path: Path):
        def network(tensors, kind, condition_size, state_size):
            prefix = kind + "."
            inputs = state_size + condition_size + 1
            mean = tensors.pop(prefix + "mean")
            scale = tensors.pop(prefix + "scale")
            if (mean.shape != (inputs,) or scale.shape != (inputs,) or
                    (scale <= 0.).any() or not np.isfinite(mean).all() or not np.isfinite(scale).all()):
                raise ValueError(f"无效的离屏输入参数：{kind}")
            layers = []
            for index in range(3):
                weight = tensors.pop(f"{prefix}{index}.weight")
                bias = tensors.pop(f"{prefix}{index}.bias")
                if (weight.ndim != 2 or weight.shape[1] != inputs or
                        (index == 2 and weight.shape[0] != state_size) or
                        not 1 <= weight.shape[0] <= MAX_NETWORK_WIDTH or bias.shape != (weight.shape[0],) or
                        not np.isfinite(weight).all() or not np.isfinite(bias).all() or
                        weight.dtype != np.float16 or bias.dtype != np.float16):
                    raise ValueError(f"无效的离屏网络权重：{kind}")
                layers.append((weight.astype(np.float32), bias.astype(np.float32)))
                inputs = len(bias)
            return DeltaNetwork(kind, mean, scale, layers)

        try:
            with safe_open(str(path), framework="numpy") as source:
                metadata = source.metadata() or {}
                if metadata.get("format") != FORMAT:
                    raise ValueError("无效的 TimeSkip-T 权重格式")
                tensors = {name: source.get_tensor(name) for name in source.keys()}
            entities = network(tensors, "entity", ENTITY_CONDITION, len(ENTITY_FIELDS))
            surfaces = network(tensors, "surface", SURFACE_CONDITION, len(SURFACE_FIELDS))
            climate = tensors.pop("climate")
            passive = PassiveAir.load_tensors(tensors) if "passive.mean" in tensors else None
            immersion = ImmersedContact.load_tensors(tensors) if "wet.mean" in tensors else None
            burn = SteadyBurn.load_tensors(tensors) if "burn.clock" in tensors else None
            ice_path = IcePath(tensors.pop('ice_path.rates')) if 'ice_path.rates' in tensors else None
            if tensors or climate.shape != (85,) or climate.dtype != np.float16 or not np.isfinite(climate).all():
                raise ValueError("TimeSkip-T 权重包含无效的环境系数")
        except (KeyError, SafetensorError) as error:
            raise ValueError("TimeSkip-T 权重不完整") from error
        return cls(entities, surfaces, climate.astype(np.float32), passive=passive, immersion=immersion,
                   warm_ice_guard=metadata.get("surface_ice_guard") == "warm", burn=burn, ice_path=ice_path)

    def __call__(self, world, records, coord, run_tick):
        def exact(replay, context):
            self.statistics["scheduler_ticks"] += 1
            run_tick(replay, context)

        saved = records.offscreen.get(coord)
        if self.ice_path is None or saved is None or not is_still_pond(saved):
            return restore(world, records, coord, exact, advance_gap=self.advance_gap, settle_before_heat=self.heat_tail)
        if not isolated_neighbor_player(world, records, coord):
            return restore(world, records, coord, exact)

        def advance(replay, replay_records, end):
            return self._advance_gap(replay, replay_records, end, pond_coord=coord)

        return restore(world, records, coord, exact, advance_gap=advance,
                       settle_before_heat=self.heat_tail, omit_neighbor_player=True)

    def advance_gap(self, world, records, requested_end):
        return self._advance_gap(world, records, requested_end)

    def _advance_gap(self, world, records, requested_end, *, pond_coord=None):
        elapsed = self._eligible_duration(world, records, requested_end)
        if elapsed < 2:
            return False
        end = world.tick + elapsed
        slopes = {coord: solar_slope(chunk) for coord, chunk in world.chunks.items()} if pond_coord is not None else None

        def temperature_change(until):
            return self._climate_change(world, until) if slopes is None else {
                coord: slope * (sun_height(until, world.day_ticks) - sun_height(world.tick, world.day_ticks))
                for coord, slope in slopes.items()
            }

        thermal = temperature_change(end)
        prior, entities, conditions = self._entity_inputs(world, end, thermal)
        if entities:
            raw = TimeInput(prior, conditions, np.full(len(entities), elapsed))
            next_state = self._predict_entity(raw, self._water_end(world, raw, entities, thermal))
            transitions = self._transition_ticks(raw, next_state)
            if transitions:
                # 先停在预测到的第一个燃烧边沿，再用相同的状态推进后续。
                boundary = min(offset for offset, _ in transitions.values())
                if boundary <= 2:
                    return False
                elapsed = boundary - 1
                end = world.tick + elapsed
                thermal = temperature_change(end)
                _, _, conditions = self._entity_inputs(world, end, thermal)
                raw = TimeInput(prior, conditions, np.full(len(entities), elapsed))
                next_state = self._predict_entity(raw, self._water_end(world, raw, entities, thermal))
                transitions = self._transition_ticks(raw, next_state)
        surface = []
        ice_cells = 0
        minimum_air = self._minimum_surface_air(world, end, thermal, temperature_change) if self.warm_ice_guard else {}
        for coord, chunk in world.chunks.items():
            inputs = self._surface_inputs(chunk, elapsed, thermal[coord])
            if inputs is not None:
                raw, indices = inputs
                predicted = self._predict(self.surfaces, raw, "surface")
                if coord == pond_coord:
                    wet = (raw.condition[:, 2] >= _MIN_DEPTH) & (raw.condition[:, 3] == 0.)
                    if wet.any():
                        ice = self.ice_path.forecast(raw.state[wet, 1], raw.condition[wet, 2], raw.condition[wet, 0],
                                                     slopes[coord], tuple(axis[wet] for axis in indices),
                                                     world.tick, end, world.day_ticks)
                        if ice is None:
                            return False
                        predicted[wet, 1] = ice
                        ice_cells = len(ice)
                if coord in minimum_air:
                    resolution = SURFACE_CELLS // AIR_CELLS
                    air = minimum_air[coord][indices[0] // resolution, indices[1] // resolution]
                    warm = (air >= 0.) & (raw.state[:, 2] >= 0.)
                    predicted[warm, 1] = np.minimum(predicted[warm, 1], raw.state[warm, 1])
                surface.append((chunk, indices, predicted))
        for chunk, indices, values in surface:
            self._publish_surface(chunk, indices, values)
        for coord, chunk in world.chunks.items():
            chunk.temp += thermal[coord]
        if entities:
            self._publish_entities(world, records, entities, next_state, transitions, end)
        world.tick = end
        records.expire(end)
        self.statistics["segments"] += 1
        self.statistics["learned_ticks"] += elapsed
        self.statistics["learned_entities"] += len(entities)
        if ice_cells:
            self.statistics['learned_ice_ticks'] += elapsed
            self.statistics['learned_ice_cells'] += ice_cells
        return True

    @staticmethod
    def _predict(network, raw, kind):
        delta = network.predict(raw)
        TimeSkipModel._validate_delta(raw, delta, kind)
        return project(raw.state, raw.condition, delta, raw.ticks, kind, np)

    @staticmethod
    def _validate_delta(raw, delta, kind):
        if delta.shape != raw.state.shape or not np.isfinite(delta).all():
            raise ValueError(f"无效的离屏 {kind} 输出")

    def _predict_entity(self, raw, water_end=None):
        delta = self.entities.predict(raw)
        self._validate_delta(raw, delta, "entity")
        if self.passive is not None:
            eligible = safe_air(raw.state, raw.condition)
            if eligible.any():
                contact = TimeInput(raw.state[eligible], raw.condition[eligible], raw.ticks[eligible])
                prediction = self.passive.predict(contact)
                if prediction.shape != (len(contact.state), 3) or not np.isfinite(prediction).all():
                    raise ValueError("无效的离屏被动接触输出")
                delta[eligible, :2] = contact_delta(contact.state, contact.condition, prediction, np)
        immersion_end = None
        if water_end is not None:
            submerged = safe_immersion(raw, water_end)
            if submerged.any():
                contact = TimeInput(raw.state[submerged], raw.condition[submerged], raw.ticks[submerged])
                liquid = water_end[submerged]
                prediction = self.immersion.predict(contact, liquid)
                if prediction.shape != (len(contact.state), ImmersedContact.outputs) or not np.isfinite(prediction).all():
                    raise ValueError("无效的离屏浸水接触输出")
                rows = np.flatnonzero(submerged)
                delta[np.ix_(rows, (0, 1, 5))] = immersion_delta(contact.state, contact.condition, liquid, prediction, np)
                immersion_end = (water_end, submerged)
        predicted = project(raw.state, raw.condition, delta, raw.ticks, "entity", np, immersion_end=immersion_end)
        if self.burn is not None:
            self.burn.apply(predicted, raw)
        return predicted

    def _water_end(self, world, raw, entities, thermal):
        if self.immersion is None:
            return None
        indexes = np.flatnonzero(safe_immersion(raw))
        if not indexes.size:
            return None
        states, conditions = [], []
        resolution = SURFACE_CELLS // AIR_CELLS
        for index in indexes:
            x, _, z = entities[index].pos
            chunk, row, col = world.surface_cell(x, z)
            air_row, air_col = row // resolution, col // resolution
            depth = chunk.water_depth[row, col]
            speed = hypot(*chunk.water_flow[row, col])
            states.append((chunk.soil_wetness[row, col], chunk.ice[row, col], chunk.water_temp[row, col]))
            rain = chunk.rain[1, air_row, air_col] if chunk.roof[1, air_row, air_col] < 1. else 0.
            conditions.append((chunk.temp[1, air_row, air_col], rain, depth, speed,
                               thermal[chunk.coord][1, air_row, air_col]))
        sample = TimeInput(np.asarray(states), np.asarray(conditions), raw.ticks[indexes])
        water_end = raw.condition[:, 6].copy()
        water_end[indexes] = self._predict(self.surfaces, sample, "surface")[:, 2]
        return water_end

    @staticmethod
    def _eligible_duration(world, records, requested_end):
        if world.tick < 1:
            return 0
        end = min(requested_end, world.tick + _MAX_SEGMENT_TICKS)
        for weather in (world.weather, *world.local_weather.values()):
            if (weather.storm > 0. or weather.storm_target > 0. or
                    abs(weather.rain - weather.rain_target) > .025 or
                    any(abs(value - target) > .5 for value, target in zip(weather.wind, weather.wind_target))):
                return 0
            expirations = [value for _, value in weather.wind_sources.values() if value]
            if weather.weather_until:
                expirations.append(weather.weather_until)
            if expirations:
                end = min(end, min(expirations) - 1)
        living = [entity for entity in world.entities.values() if entity.integrity > 0.]
        if any(entity.burning for entity in living):
            nearby_targets = [entity for entry in records.offscreen.values() for entity in entry.entities.values()
                              if entity.integrity > 0.]
        else:
            nearby_targets = []
        for entity in living:
            if not entity.static:
                if hypot(*entity.vel) > 1e-7 or entity.stance != "ground":
                    return 0
                x, y, z = entity.pos
                chunk, row, col = world.surface_cell(x, z)
                height, _ = chunk.ground(x, z)
                if (abs(y - entity.half[1] - height) > .03 or
                        chunk.water_depth[row, col] > _MIN_DEPTH):
                    return 0
            if entity.attached_to or entity.container_id or entity.support_parent:
                return 0
            material = MATERIALS[entity.material]
            if not entity.burning and entity.fuel > 0. and material.ignition is not None:
                if entity.temp >= material.ignition + 90. * entity.wetness:
                    return 0
            if entity.burning and any(target is not entity and
                                      hypot(*(a - b for a, b in zip(entity.pos, target.pos))) < _NEAR_INTERACTION_M
                                      for target in (*living, *nearby_targets)):
                return 0
            if entity.material == "metal" and any(
                target is not entity and entity.temp > target.temp and touching(entity, target) for target in living
            ):
                return 0
        for chunk in world.chunks.values():
            mobile = chunk.water_depth - chunk.base_water_depth > _MIN_DEPTH
            if mobile.any():
                return 0
            if chunk.ice.any() and any(
                chunk_at(entity.pos[0], entity.pos[2]) == chunk.coord and not entity.static for entity in living
            ):
                return 0
        return max(0, end - world.tick)

    def _climate_change(self, world, end):
        before = (world.tick % world.day_ticks) / world.day_ticks
        after = (end % world.day_ticks) / world.day_ticks
        phase_change = float(np.cos(2 * np.pi * before) - np.cos(2 * np.pi * after))
        return {coord: climate_features(chunk) @ self.climate * phase_change if self.climate is not None
                else np.zeros_like(chunk.temp) for coord, chunk in world.chunks.items()}

    def _minimum_surface_air(self, world, end, thermal, temperature_change=None):
        minimum = {coord: np.minimum(chunk.temp[1], chunk.temp[1] + thermal[coord][1])
                   for coord, chunk in world.chunks.items()}
        # 昼夜温度的极点是正午和午夜。跨过极点的片段需要同时检查中间温度。
        for phase in (0, world.day_ticks // 2):
            peak = phase + ((world.tick - phase) // world.day_ticks + 1) * world.day_ticks
            if peak < end:
                change = self._climate_change(world, peak) if temperature_change is None else temperature_change(peak)
                for coord, air in minimum.items():
                    np.minimum(air, world.chunks[coord].temp[1] + change[coord][1], out=air)
        return minimum

    @staticmethod
    def _entity_inputs(world, end, thermal):
        entities = [entity for entity in world.entities.values() if entity.integrity > 0.]
        before = (world.tick % world.day_ticks) / world.day_ticks
        start_sun = float(-np.cos(2 * np.pi * before))
        conditions = []
        for entity in entities:
            x, y, z = entity.pos
            ambient = world.ambient(entity.pos)
            surface = world.surface(x, z)
            immersion = 0.
            if surface.water_depth >= _MIN_DEPTH:
                immersion = np.clip((surface.height + surface.water_depth - y + entity.half[1]) /
                                     (2. * entity.half[1]), 0., 1.)
            chunk, row, col = world.surface_cell(x, z)
            air_chunk, layer, air_row, air_col = world.ambient_cell(entity.pos)
            delta = sum(factor * thermal[peer.coord][layer, row, col] for peer, row, col, factor
                        in world._field_samples(air_chunk, air_row, air_col, x, z, AIR_CELL_M, allow_passive=False))
            conditions.append(entity_conditions(ambient, ambient.rain if ambient.roof < 1. else 0.,
                                                 immersion, chunk.water_temp[row, col],
                                                 MATERIALS[entity.material], delta, start_sun))
        prior = np.asarray([entity_state(entity) for entity in entities], dtype=np.float64)
        return prior, entities, np.asarray(conditions, dtype=np.float64)

    @staticmethod
    def _surface_inputs(chunk, duration, thermal):
        depth, wetness, ice = chunk.water_depth, chunk.soil_wetness, chunk.ice
        resolution = SURFACE_CELLS // AIR_CELLS
        rain = np.where(chunk.roof[1] >= 1., 0., chunk.rain[1]).repeat(resolution, 0).repeat(resolution, 1)
        active = (depth > 0.) | (wetness > 0.) | (ice > 0.) | (rain > 0.)
        if not active.any():
            return None
        air = chunk.temp[1].repeat(resolution, 0).repeat(resolution, 1)
        speed = np.linalg.norm(chunk.water_flow[active], axis=1)
        state = np.column_stack((wetness[active], ice[active], chunk.water_temp[active]))
        air_change = thermal[1].repeat(resolution, 0).repeat(resolution, 1)
        conditions = np.column_stack((air[active], rain[active], depth[active], speed, air_change[active]))
        return TimeInput(state, conditions, np.full(len(state), duration)), np.nonzero(active)

    def _transition_ticks(self, raw, target):
        burned_out = (raw.state[:, 4] > 0.) & (target[:, 4] <= 0.)
        changed = np.flatnonzero((raw.state[:, 7] != target[:, 7]) | burned_out)
        transitions = {}
        for index in changed:
            original = raw.state[index:index + 1]
            condition = raw.condition[index:index + 1]
            horizon = int(raw.ticks[index])
            start, end = 1, horizon

            def inputs_at(tick):
                partial = condition.copy()
                partial[0, 10] *= tick / horizon
                return TimeInput(original, partial, np.asarray([tick]))

            while start < end:
                middle = (start + end) // 2
                sample = inputs_at(middle)
                estimate = self._predict_entity(sample)[0]
                changed_here = estimate[4] <= 0. if burned_out[index] else estimate[7] != original[0, 7]
                if changed_here:
                    end = middle
                else:
                    start = middle + 1
            sample = inputs_at(start)
            transitions[index] = (start, self._predict_entity(sample)[0, 2])
        return transitions

    @staticmethod
    def _publish_entities(world, records, entities, values, transitions, end):
        for index, (entity, state) in enumerate(zip(entities, values, strict=True)):
            original = PriorEntity.capture(entity)
            for field, value in zip(ENTITY_FIELDS, state, strict=True):
                setattr(entity, field, bool(value) if field == "burning" else float(value))
            if entity.fuel <= 0. and original.burning:
                entity.integrity = 0.
                entity.char_level = 1.
                entity.solid = False
                entity.burning = False
                offset = transitions.get(index, (end - world.tick, 0.))[0]
                records.emit(Event(world.tick + offset, "burnout", entity.id, entity.id, entity.pos))
            if index in transitions:
                offset, first_strength = transitions[index]
                for event in _edge_events(world.tick + offset, entity, original, burned_out=entity.fuel <= 0.):
                    if event.kind == "ignition":
                        event = Event(event.tick, event.kind, event.source, event.target, event.position,
                                      first_strength)
                    records.emit(event)
            if entity.kind != "player":
                _remember_entity(records, entity, original)

    @staticmethod
    def _publish_surface(chunk, indices, values):
        for field, value in zip(SURFACE_FIELDS, values.T, strict=True):
            getattr(chunk, field)[indices] = value
