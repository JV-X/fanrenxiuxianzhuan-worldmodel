"""独立离屏制样，连续状态答案均调用参考世界的实际算子。"""

from dataclasses import dataclass
from math import pi, cos

import numpy as np

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.model_timeskip_t import climate_features, entity_conditions, entity_state
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.units import AIR_CELLS, DAY_TICKS, SURFACE_CELLS, TICK_RATE
from worldmodel.schema.world_state import Ambient, Entity, WorldKey, WorldState
from worldmodel.sim.stage_c_matter import Contact, _apply_water, _burn
from worldmodel.sim.stage_c_water import move_water


@dataclass(frozen=True)
class Trajectories:
    initial: np.ndarray
    middle: np.ndarray
    terminal: np.ndarray
    full_condition: np.ndarray
    first_condition: np.ndarray
    second_condition: np.ndarray
    ticks: np.ndarray
    split_ticks: np.ndarray


def _arrange(rows):
    return Trajectories(*(np.ascontiguousarray(values, dtype=np.float32)
                          for values in zip(*rows, strict=True)))


def _sun(tick):
    return -cos(2 * pi * tick / DAY_TICKS)


def _entity_case(rng, index, horizon, split, *, focus_fire=False):
    material = tuple(MATERIALS)[index % len(MATERIALS)] if index % 3 else (
        "dry_wood", "live_wood", "cloth", "metal"
    )[(index // 3) % 4]
    properties = MATERIALS[material]
    base = rng.uniform(-17., 34.)
    start_tick = int(rng.integers(DAY_TICKS))
    variation = float(rng.uniform(.2, 4.4))
    humid = float(rng.uniform(.08, .95))
    light = float(rng.uniform(0., 1.))
    speed = float(rng.uniform(0., 30.))
    rain = float(rng.uniform(.04, 1.)) if index % 3 == 0 else 0.
    immersed = 0. if index % 7 else float(rng.choice((.1, .5, 1.)))
    water_temp = float(rng.uniform(1., 30.))
    temperature = float(rng.uniform(base - 18., base + 45.)) if index % 2 else float(rng.uniform(170., 730.))
    if properties.ignition is not None and index % 5 == 2:
        temperature = properties.ignition + float(rng.uniform(-25., 25.))
    burning = bool(properties.ignition is not None and index % 3 != 1 and temperature > 175.)
    entity = Entity("thermal", material, (12., .5, 5.), static=True,
                    temp=temperature, burning=burning, fire_intensity=float(rng.uniform(.1, 1.)) if burning else 0.,
                    wetness=0. if index % 4 == 0 else float(rng.uniform(0., 1.)),
                    fuel=float(rng.uniform(.05, 1.)) if burning else 1.,
                    surface_ice=float(rng.uniform(.0, .03)) if index % 3 == 2 else 0.)
    if focus_fire:
        material = ("dry_wood", "live_wood", "cloth")[index % 3]
        properties = MATERIALS[material]
        rain = float(rng.uniform(0., .24)) if index % 6 == 0 else 0.
        immersed = 0.
        entity.material = material
        entity.temp = float(properties.ignition + rng.uniform(-32., 510.))
        entity.wetness = float(rng.uniform(0., .12)) if index % 4 == 0 else 0.
        entity.burning = True
        entity.fire_intensity = float(rng.uniform(.15, 1.)) if index % 3 else 1.
        entity.fuel = float(np.exp(rng.uniform(np.log(.002), np.log(.96))))
    entity.char_level = 1. - entity.fuel
    initial = entity_state(entity)
    def context(offset):
        elevation = _sun(start_tick + offset)
        return Ambient(wind=(speed, 0., 0.), light=light, humidity=humid,
                       rain=rain, temp=base + variation * elevation)

    def feature(start, end):
        sun = _sun(start_tick + start)
        return entity_conditions(context(start), rain, immersed, water_temp, properties,
                                 variation * (_sun(start_tick + end) - sun), sun)

    contact = Contact(context(0), properties, rain, immersed, 0., water_temp)
    for tick in range(1, horizon + 1):
        if entity.integrity > 0.:
            contact.air = context(tick)
            _apply_water(entity, contact)
            if _burn(entity, contact):
                entity.integrity = 0.
                entity.burning = False
                entity.fire_intensity = 0.
        if tick == split:
            middle = entity_state(entity)
    return initial, middle, entity_state(entity), feature(0, horizon), feature(0, split), feature(split, horizon), horizon, split


def _surface_case(rng, seed, coord, horizon, split, sample_count, *, focus_ice=False):
    world = WorldState(WorldKey(seed), flat_ground=0.)
    chunk = world.chunk(coord)
    air = rng.uniform(-15., 32., (AIR_CELLS, AIR_CELLS))
    air_delta = rng.uniform(-1., 1., (AIR_CELLS, AIR_CELLS)) * min(8., horizon / 380.)
    rain = rng.uniform(0., 1., (AIR_CELLS, AIR_CELLS))
    rain[rng.uniform(0., 1., rain.shape) < .65] = 0.
    depth = rng.uniform(0., 2., (SURFACE_CELLS, SURFACE_CELLS))
    depth[rng.uniform(0., 1., depth.shape) < .45] = 0.
    speed = rng.uniform(0., 1.2, depth.shape)
    if focus_ice:
        air = rng.uniform(-8., 8., air.shape)
        air_delta = rng.uniform(-1., 1., air.shape) * min(8., horizon / 410.)
        depth = rng.uniform(.02, .95, depth.shape)
        speed = rng.uniform(0., .65, depth.shape)
        speed[rng.uniform(size=speed.shape) < .7] = 0.
        rain.fill(0.)
    chunk.base_water_depth[:] = chunk.water_depth[:] = depth
    chunk.water_flow[..., 0] = speed
    chunk.water_flow[depth < 1e-5] = 0.
    chunk.temp[1] = air
    chunk.rain[1] = rain
    scale = SURFACE_CELLS // AIR_CELLS
    if focus_ice:
        chunk.ice[:] = rng.uniform(0., 1., speed.shape) * depth
        chunk.water_temp[:] = air.repeat(scale, 0).repeat(scale, 1) + rng.uniform(-8., 10., depth.shape)
    else:
        chunk.ice[:] = rng.uniform(0., .9, speed.shape) * np.minimum(depth, .35)
        chunk.water_temp[:] = rng.uniform(-2., 34., depth.shape)
    chunk.soil_wetness[:] = rng.uniform(0., 1., depth.shape)
    indices = rng.choice(SURFACE_CELLS**2, size=sample_count, replace=False)
    cells = np.unravel_index(indices, depth.shape)
    blocks = tuple(values // scale for values in cells)
    def conditions(start, end):
        return np.column_stack((air[blocks] + air_delta[blocks] * start / horizon, rain[blocks],
                                depth[cells], chunk.water_flow[..., 0][cells],
                                air_delta[blocks] * (end - start) / horizon))

    def values():
        return np.column_stack((chunk.soil_wetness[cells], chunk.ice[cells], chunk.water_temp[cells]))

    initial = values()
    context = StepContext()
    for tick in range(1, horizon + 1):
        world.tick = tick
        chunk.temp[1] = air + air_delta * (tick / horizon)
        move_water(world, context)
        if tick == split:
            middle = values()
    final = values()
    return [(first, half, last, forcing, step_one, step_two, horizon, split)
            for first, half, last, forcing, step_one, step_two in zip(
                initial, middle, final, conditions(0, horizon), conditions(0, split), conditions(split, horizon),
                strict=True)]


def build_datasets(train_cases=2400, dev_cases=720, *, long_cases=True, focused=False, surface_only=False):
    splits, provenance = [], []
    horizons = (2, 6, 20, 48, 120, 360, 720, 1440, 2880)
    extended = (3600, 7200, 14400)
    for pool, split_name, count in ((SeedPool.TRAINING, "training", train_cases),
                                    (SeedPool.DEVELOPMENT, "development", dev_cases)):
        rows, surface_rows = [], []
        for index in range(0 if surface_only else count):
            seed = seed_for(pool, 4_370_000 + index)
            rng = np.random.default_rng(seed)
            horizon = int(rng.choice(horizons)) if long_cases else 12
            if long_cases and index % 16 == 15:
                horizon = extended[(index // 16) % len(extended)]
            split = int(rng.integers(1, horizon))
            rows.append(_entity_case(rng, index, horizon, split))
            layout = f"timeskip-thermal-canopy-{split_name}-{index % 3}"
            provenance.append({"split": split_name, "seed": seed, "layout_family": layout})
        for index in range(max(2, count // 40)):
            seed = seed_for(pool, 4_390_000 + index)
            rng = np.random.default_rng(seed)
            horizon = (horizons + extended)[index % (len(horizons) + len(extended))] if long_cases else 12
            split = int(rng.integers(1, horizon))
            surface_rows.extend(_surface_case(rng, seed, (index, index * (1 if pool is SeedPool.TRAINING else -1)),
                                              horizon, split, 256 if long_cases else 8))
            layout = f"timeskip-surface-terraces-{split_name}-{index % 3}"
            provenance.append({"split": split_name, "seed": seed, "layout_family": layout})
        if focused:
            for index in range(0 if surface_only else count):
                seed = seed_for(pool, 4_415_000 + index)
                rng = np.random.default_rng(seed)
                horizon = int(rng.choice((12, 32, 60, 120, 240, 480, 900, 1800, 2880))) if long_cases else 12
                split = int(rng.integers(1, horizon))
                rows.append(_entity_case(rng, index, horizon, split, focus_fire=True))
                provenance.append({"split": split_name, "seed": seed,
                                   "layout_family": f"timeskip-hardwood-fire-{split_name}-{index % 3}"})
            for index in range(max(2, count // 24)):
                seed = seed_for(pool, 4_420_000 + index)
                rng = np.random.default_rng(seed)
                horizon = int(rng.choice((90, 240, 600, 1200, 1800, 2880))) if long_cases else 12
                split = int(rng.integers(1, horizon))
                coord = (index, -index) if pool == SeedPool.TRAINING else (-index, index)
                surface_rows.extend(_surface_case(rng, seed, coord, horizon, split, 96 if long_cases else 8,
                                                  focus_ice=True))
                provenance.append({"split": split_name, "seed": seed,
                                   "layout_family": f"timeskip-freeze-thaw-{split_name}-{index % 3}"})
        split = {"surface": _arrange(surface_rows)}
        if not surface_only:
            split = {"entity": _arrange(rows), **split}
        splits.append(split)
    return *splits, audit_against_frozen(provenance)


def climate_samples():
    from worldmodel.sim.environment_geometry import geometry_for
    from worldmodel.sim.stage_a_environment import _publish_weather, _sun_and_moon

    subsets, provenance = {}, []
    for pool, split_name, count in ((SeedPool.TRAINING, "training", 24), (SeedPool.DEVELOPMENT, "development", 9)):
        inputs, outputs = [], []
        for index in range(count):
            seed = seed_for(pool, 4_395_000 + index)
            rng = np.random.default_rng(seed)
            coord = (2 * index, index) if pool is SeedPool.TRAINING else (-index, index * 2)
            world = WorldState(WorldKey(seed), flat_ground=float(rng.uniform(-5., 25.)))
            x, z = (value * 128. for value in coord)
            world.add(Entity("roof", "rock", (x + 50., world.flat_ground + 6., z + 60.),
                             half=(float(rng.uniform(4., 18.)), 1., 14.), static=True))
            chunk = world.chunk(coord)
            chunk.base_temp = float(rng.uniform(-15., 35.))
            pool_center = int(rng.integers(4, 26))
            chunk.water_depth[4:12, pool_center:pool_center + 4] = float(rng.uniform(.02, 1.5))
            geometry = geometry_for(world)
            geometry.sync(world)
            first_tick = int(rng.integers(DAY_TICKS))
            while True:
                next_tick = int(rng.integers(DAY_TICKS))
                difference = _sun(next_tick) - _sun(first_tick)
                if abs(difference) > .04:
                    break
            for tick in (first_tick, next_tick):
                world.tick = tick
                _publish_weather(world, geometry, chunk, coord, *_sun_and_moon(tick, DAY_TICKS))
                if tick == first_tick:
                    baseline = chunk.temp.copy()
            features = climate_features(chunk)
            # 保留各气层不同的覆盖与水边观测，答案来自两次真实环境发布。
            inputs.append(features.reshape(-1, features.shape[-1]) * difference)
            outputs.append((chunk.temp - baseline).reshape(-1))
            provenance.append({"seed": seed, "split": split_name, "layout_family": f"timeskip-solar-{split_name}"})
        subsets[split_name] = (np.concatenate(inputs, axis=0), np.concatenate(outputs))
    return subsets, audit_against_frozen(provenance)
