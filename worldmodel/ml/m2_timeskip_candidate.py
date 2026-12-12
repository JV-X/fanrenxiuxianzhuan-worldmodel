"""T 簇的事件间静水、表层和静止物件推进合同。"""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np

from worldmodel.ml.model_timeskip_t import TimeInput, TimeSkipModel, entity_conditions, entity_state, project
from worldmodel.ml.timeskip_ice import TEMPERATURES_C, sample_path, solar_slope, sun_height
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import AIR_CELLS, DAY_TICKS, DT, SURFACE_CELLS, TICK_RATE, chunk_at
from worldmodel.schema.world_state import Ambient, Entity
from worldmodel.sim.cold_pond_isolation import is_still_pond, isolated_neighbor_player
from worldmodel.sim.m2_magic import _sync_heat_reserve
from worldmodel.sim.stage_c_matter import Contact, _apply_water
from worldmodel.sim.stage_c_water import MIN_DEPTH, _reference_evolve
from worldmodel.sim.timeskip_ref import restore


T_RECIPE_ID = "event-gated-still-water-and-contact-v3"
_MODES = ("quiet_entity", "still_surface", "still_ice_rate")
_ENTITY_FEATURES = (
    "object_temperature_c", "object_moisture", "object_ice_m", "object_air_c", "object_humidity", "object_light",
    "object_wind_mps", "object_rain", "object_immersion", "object_water_c", "object_absorbency",
    "object_conductivity", "object_ignition_c", "object_air_change_c", "object_start_sun", "object_in_water",
)
_SURFACE_FEATURES = (
    "soil_moisture", "surface_ice_m", "surface_water_c", "surface_air_c", "surface_rain",
    "surface_depth_m", "surface_flow_mps", "surface_air_change_c",
)
T_FEATURES = (*_MODES, *_ENTITY_FEATURES, *_SURFACE_FEATURES, "ice_air_c", "ice_freezing", "log_elapsed_seconds")
T_TARGETS = (
    "object_temperature_change_c", "object_moisture_change", "object_ice_change_m",
    "soil_moisture_change", "surface_water_change_c", "still_ice_m_per_s_per_c",
)
T_SOURCES = (
    "ml/m2_timeskip_candidate.py", "ml/model_timeskip_t.py", "ml/timeskip_ice.py", "schema/materials.py",
    "schema/units.py", "schema/world_state.py", "sim/cold_pond_isolation.py", "sim/stage_a_environment.py",
    "sim/m2_magic.py", "sim/stage_c_matter.py", "sim/stage_c_water.py", "sim/timeskip_ref.py",
)
_ENTITY_COLUMNS = (0, 1, 5)
_HORIZONS_S = (2, 12, 45, 120, 300, 600)
_ICE_AIR_COLUMN = len(T_FEATURES) - 3


def _features(mode, values, ticks):
    rows = np.zeros((len(values), len(T_FEATURES)), dtype=np.float32)
    rows[:, mode] = 1.
    start = (len(_MODES), len(_MODES) + len(_ENTITY_FEATURES), _ICE_AIR_COLUMN)[mode]
    rows[:, start:start + values.shape[1]] = values
    rows[:, -1] = np.log1p(np.asarray(ticks) / TICK_RATE)
    return rows


def _entity_features(raw):
    return _features(0, np.column_stack((raw.state[:, _ENTITY_COLUMNS], raw.condition)), raw.ticks)


def _surface_features(raw):
    return _features(1, np.column_stack((raw.state, raw.condition)), raw.ticks)


def _ice_features(temperature):
    air = temperature.reshape(-1)
    return _features(2, np.column_stack((air, air < 0.)), 1)


class TimeskipCandidate:
    """只在已证明没有交互的间隔消耗 T 权重，保留世界时钟与身份账本。"""

    def __init__(self, trace):
        checkpoint = trace.summary(sample_limit=0)["checkpoints"].get("T", {})
        config = checkpoint.get("config", {})
        if (config.get("inputs"), config.get("outputs")) != (len(T_FEATURES), len(T_TARGETS)):
            raise ValueError("T 簇权重需匹配静水与非反应物件合同")
        self._trace = trace
        self.parameters = checkpoint["parameters"]
        self.statistics = dict(learned_ticks=0, scheduler_ticks=0, segments=0, learned_entities=0,
                               learned_ice_ticks=0, learned_ice_cells=0)

    def _predict(self, rows, tick):
        unique, restore_order = np.unique(rows, axis=0, return_inverse=True)
        values = self._trace.predict("T", unique, tick=tick)
        if values.shape != (len(unique), len(T_TARGETS)) or not np.isfinite(values).all():
            raise ValueError("T 簇候选输出无效")
        return values[restore_order]

    def __call__(self, world, records, coord, run_tick):
        def exact(replay, context):
            self.statistics["scheduler_ticks"] += 1
            run_tick(replay, context)

        saved = records.offscreen.get(coord)
        scene = world.cultivation_runtime
        # 领域生死、移动水、燃烧及活动对象均交给参考与实时境界流水。
        eligible = (saved is not None and records.cultivation is not None
                    and world.sea_weather is None and world.magic_state is None and not (scene and scene.components))
        if not eligible:
            return restore(world, records, coord, exact)
        isolated = isolated_neighbor_player(world, records, coord)
        if not isolated and (saved.neighbors or is_still_pond(saved)):
            return restore(world, records, coord, exact)
        return restore(world, records, coord, exact, advance_gap=self.advance_gap,
                       omit_neighbor_player=isolated)

    def advance_gap(self, world, records, requested_end):
        living = [entity for entity in world.entities.values() if entity.integrity > 0.]
        if (world.local_weather or world.weather.wind_sources
                or any(entity.burning or not entity.static or entity.temp > 100.
                       or chunk_at(entity.pos[0], entity.pos[2]) not in world.chunks for entity in living)
                or any(chunk.smoke.any() or chunk.fog.any() or chunk.rain.any()
                       or chunk.water_flow[chunk.water_depth <= MIN_DEPTH].any()
                       for chunk in world.chunks.values())):
            return False
        elapsed = TimeSkipModel._eligible_duration(world, records, requested_end)
        if elapsed < 2:
            return False
        for entity in living:
            chunk, row, col = world.surface_cell(entity.pos[0], entity.pos[2])
            if chunk.water_depth[row, col] >= MIN_DEPTH or chunk.ice[row, col] > 0.:
                # 即使载荷是静止实体，冻融经过承重边界也要实算破冰、掉落和发声。
                return False
        end = world.tick + elapsed
        times, durations = sample_path(world.tick, end)
        start_sun = sun_height(world.tick, world.day_ticks)
        phases = sun_height(times, world.day_ticks) - start_sun
        delta = sun_height(end, world.day_ticks) - start_sun
        slopes = {coord: solar_slope(chunk) for coord, chunk in world.chunks.items()}
        thermal = {coord: slope * delta for coord, slope in slopes.items()}

        surface = []
        ice_cells = 0
        for coord, chunk in world.chunks.items():
            inputs = TimeSkipModel._surface_inputs(chunk, elapsed, thermal[coord])
            if inputs is None:
                continue
            raw, indices = inputs
            depth = raw.condition[:, 2]
            wet = depth >= MIN_DEPTH
            wetness = raw.state[:, 0]
            ice = raw.state[wet, 1].copy()
            if wet.any():
                resolution = SURFACE_CELLS // AIR_CELLS
                factors = slopes[coord][1][tuple(axis[wet] // resolution for axis in indices)]
                path = raw.condition[wet, 0, None] + factors[:, None] * phases
                if path.min() < TEMPERATURES_C[0] or path.max() > TEMPERATURES_C[-1]:
                    return False
                response = self._predict(_ice_features(path), world.tick)[:, -1].reshape(path.shape)
                rates = response * abs(path)
                # 天然水道无漫流水时流速保持不变，高速水只融冰，不积新冰。
                water_velocity = chunk.water_flow[tuple(axis[wet] for axis in indices)]
                can_freeze = np.hypot(water_velocity[:, 0], water_velocity[:, 1])[:, None] < .6
                freeze = np.where(can_freeze, np.maximum(rates, 0.), 0.)
                rates = np.where(path < 0., freeze, np.where(path > 0., np.minimum(rates, 0.), 0.))
                for change in (rates * durations).T:
                    ice = np.clip(ice + change, 0., depth[wet])
                ice_cells += len(ice)

            delta_surface = self._predict(_surface_features(raw), world.tick)[:, 3:5]
            delta_state = np.zeros_like(raw.state)
            delta_state[:, (0, 2)] = delta_surface
            next_state = project(raw.state, raw.condition, delta_state, raw.ticks, "surface", np)
            next_state[wet, 1] = ice
            next_state[wet, 0] = np.maximum(next_state[wet, 0], wetness[wet])
            next_state[~wet, 0] = np.minimum(next_state[~wet, 0], wetness[~wet])
            if wet.any():
                water, air = raw.state[wet, 2], raw.condition[wet, 0]
                lower = np.minimum(np.minimum(air, path.min(axis=1)), water)
                upper = np.maximum(np.maximum(air, path.max(axis=1)), water)
                next_state[wet, 2] = np.clip(next_state[wet, 2], lower, upper)
            surface.append((chunk, indices, next_state))

        prior, entities, conditions = TimeSkipModel._entity_inputs(world, end, thermal)
        next_entities = None
        if entities:
            raw = TimeInput(prior, conditions, np.full(len(entities), elapsed))
            delta_state = np.zeros_like(prior)
            delta_state[:, _ENTITY_COLUMNS] = self._predict(_entity_features(raw), world.tick)[:, :3]
            next_entities = project(prior, conditions, delta_state, raw.ticks, "entity", np)
        for chunk, indices, next_state in surface:
            TimeSkipModel._publish_surface(chunk, indices, next_state)
        for coord, chunk in world.chunks.items():
            chunk.temp += thermal[coord]
        if next_entities is not None:
            TimeSkipModel._publish_entities(world, records, entities, next_entities, {}, end)
            for entity in entities:
                _sync_heat_reserve(world, entity)
        world.tick = end
        records.expire(end)
        self.statistics["learned_ticks"] += elapsed
        self.statistics["segments"] += 1
        self.statistics["learned_entities"] += len(entities)
        if ice_cells:
            self.statistics["learned_ice_ticks"] += elapsed
            self.statistics["learned_ice_cells"] += ice_cells
        return True


def timeskip_configuration(split, seed):
    rng = np.random.default_rng(seed)
    if split == "training":
        layout, x, z = "m2-timeskip-west-pond-and-canopy", rng.uniform(-2100., -1400.), rng.uniform(2100., 3200.)
    elif split == "development":
        layout, x, z = "m2-timeskip-east-terraces-and-dry-banks", rng.uniform(1800., 2600.), rng.uniform(-3200., -2100.)
    else:
        raise ValueError("T 簇配方仅接受训练与开发种子")
    y = rng.uniform(13., 104.)
    return layout, {"positions": [[x, y, z], [x + 12., y + .5, z - 7.]],
                    "day_ticks": int(rng.choice((DAY_TICKS, 2 * DAY_TICKS, DAY_TICKS // 2))),
                    "restricted_roof": split == "development"}


def _frames(features, values, output_start):
    targets = np.zeros((len(features), len(T_TARGETS)), dtype=np.float64)
    targets[:, output_start:output_start + values.shape[1]] = values
    return [{"features": inputs, "targets": output}
            for inputs, output in zip(features.tolist(), targets.tolist(), strict=True)]


def _surface_reference(depth):
    return SimpleNamespace(
        base_water_depth=depth.copy(), water_depth=depth.copy(), water_flow=np.zeros((*depth.shape, 2)),
        ice=np.zeros(depth.shape), soil_wetness=np.zeros(depth.shape), water_temp=np.zeros(depth.shape),
    )


def _reference_ice_rows(rng):
    # 每个温度只做一步真实结算，冰层远离 0 和池底以读到完整的增减速度。
    air = np.sort(np.concatenate((TEMPERATURES_C[TEMPERATURES_C != 0.], rng.uniform(-23.9, 23.9, 16),
                                  rng.uniform(-1.8, 1.8, 16))))
    sample = _surface_reference(rng.uniform(.7, 1.9, size=air.shape))
    sample.ice[:] = sample.water_depth * .4
    initial = sample.ice.copy()
    _reference_evolve(sample, air, np.zeros_like(air))
    # 按每摄氏度变化标注热响应，零度时回访侧自动归零，避免把微小预测偏差积成假冰层。
    return _frames(_ice_features(air), ((sample.ice - initial) / (DT * abs(air)))[:, None], 5)


def timeskip_frames(key, configuration):
    rng = np.random.default_rng(key.seed)
    position, object_position = map(tuple, configuration["positions"])
    day_ticks = configuration["day_ticks"]
    clock = int(rng.integers(day_ticks))
    amount = 12
    depth = rng.uniform(.025, 1.6, size=amount)
    depth[::3] = 0.
    surface = _surface_reference(depth)
    surface.ice[:] = depth * rng.uniform(0., .9, size=amount)
    surface.soil_wetness[:] = rng.uniform(0., 1., size=amount)
    surface.water_temp[:] = rng.uniform(-9., 28., size=amount)
    flowing = (depth > 0.) & (np.arange(amount) % 4 == 1)
    surface.water_flow[flowing, 0] = rng.uniform(.25, 1.6, size=np.count_nonzero(flowing))
    speed = np.abs(surface.water_flow[:, 0])
    bank = rng.uniform(-19., 22., size=amount) - .006 * position[1]
    slope = rng.uniform(.8, 4., size=amount)
    if configuration["restricted_roof"]:
        slope[::3] *= .55
    material = str(rng.choice(("rock", "metal", "live_wood", "cloth")))
    subject = Entity("thermal-probe", material, object_position, static=True,
                     temp=float(rng.uniform(-16., 65.)), wetness=float(rng.random()))
    rain = np.zeros_like(depth)
    ambient = Ambient(wind=(float(rng.uniform(.3, 7.)), 0., 0.), humidity=float(rng.uniform(.15, .9)),
                      light=float(rng.uniform(.05, .9)))
    properties = MATERIALS[material]
    initial_entity = np.asarray(entity_state(subject))[None, :]
    initial_surface = np.column_stack((surface.soil_wetness, surface.ice, surface.water_temp))
    samples = np.arange(1 + TICK_RATE * _HORIZONS_S[-1])
    sun = sun_height(clock + samples, day_ticks)
    air = sun[:, None] * slope + bank
    contact = Contact(replace(ambient, temp=float(air[0, 0])), properties, 0., 0., 0., float(surface.water_temp[0]))
    result = _reference_ice_rows(rng)
    checkpoints = {seconds * TICK_RATE for seconds in _HORIZONS_S}
    for tick in range(1, len(sun)):
        _reference_evolve(surface, air[tick], rain)
        contact.air = replace(contact.air, temp=float(air[tick, 0]))
        _apply_water(subject, contact)
        if tick not in checkpoints:
            continue
        values = np.column_stack((air[0], rain, depth, speed, air[tick] - air[0]))
        raw = TimeInput(initial_surface, values, np.full(amount, tick))
        delta = np.column_stack((surface.soil_wetness, surface.water_temp)) - initial_surface[:, (0, 2)]
        result.extend(_frames(_surface_features(raw), delta, 3))
        initial_air = replace(ambient, temp=float(air[0, 0]))
        conditions = entity_conditions(initial_air, 0., 0., contact.water_temp, properties,
                                       float(air[tick, 0] - air[0, 0]), float(sun[0]))
        raw = TimeInput(initial_entity, np.asarray([conditions]), np.asarray([tick]))
        delta = np.asarray(entity_state(subject))[None, _ENTITY_COLUMNS] - initial_entity[:, _ENTITY_COLUMNS]
        result.extend(_frames(_entity_features(raw), delta, 0))
    return result
