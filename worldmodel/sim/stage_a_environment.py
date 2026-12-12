from collections import OrderedDict
from itertools import product
from math import acos, atan2, cos, dist, hypot, sin, tau
from random import Random

import numpy as np

from worldmodel.schema.units import AIR_CELLS, AIR_CELL_M, AIR_LEVEL_HEIGHTS, CHUNK_SIZE_M, DT, SURFACE_CELLS, chunk_at
from worldmodel.schema.world_state import Weather, WorldState
from worldmodel.schema.protocol import StepContext
from worldmodel.sim.environment_geometry import CENTERS, air_weights, geometry_for
from worldmodel.sim.geometry import EPSILON, box_contact, line_blocked

WIND_LIMIT = 45.0
RAIN_RATE = 0.36 * DT
STORM_RATE = 0.32 * DT
WIND_RISE = 0.10
WIND_RETURN = 0.07
WIND_TURN = 0.17
ZERO_WIND = (0.0, 0.0, 0.0)
WEATHER_BLEND_METERS = 24.0


def _make_weather_weights():
    half = WEATHER_BLEND_METERS / 2
    negative = np.maximum(0, half - CENTERS) / WEATHER_BLEND_METERS
    positive = negative[::-1]
    bands = (negative, 1 - negative - positive, positive)
    return {(dx, dz): bands[dz + 1][:, None] * bands[dx + 1][None, :]
            for dx, dz in product((-1, 0, 1), repeat=2)}


WEATHER_WEIGHTS = _make_weather_weights()
LAYER_WIND = np.asarray((1.0, 1.0, 1.08, 1.18))[:, None, None, None]
LAYER_GAPS_UP = np.asarray((*np.diff(AIR_LEVEL_HEIGHTS), np.inf))[:, None, None]
LAYER_GAPS_DOWN = np.asarray((np.inf, *np.diff(AIR_LEVEL_HEIGHTS)))[:, None, None]


def _wind_magnitude(vector):
    return hypot(*vector)


def _approach(value, target, step_size):
    return value + max(-step_size, min(step_size, target - value))


def _wind_approach(current, target, gain):
    if current == target:
        return current
    old_speed, new_speed = _wind_magnitude(current), _wind_magnitude(target)
    speed = old_speed + gain * (new_speed - old_speed)
    if dist(current, target) < 0.001:
        return target
    if not old_speed or not new_speed:
        direction = target if new_speed else current
        return tuple(value * speed / (new_speed or old_speed) for value in direction)
    first = tuple(value / old_speed for value in current)
    second = tuple(value / new_speed for value in target)
    dot = max(-1.0, min(1.0, sum(a * b for a, b in zip(first, second))))
    normal = tuple(b - dot * a for a, b in zip(first, second))
    magnitude = _wind_magnitude(normal)
    if magnitude < 1e-9:
        if dot > 0:
            return tuple(value * speed for value in second)
        axis = min(range(3), key=lambda index: abs(first[index]))
        normal = tuple(float(index == axis) - first[axis] * first[index] for index in range(3))
        magnitude = _wind_magnitude(normal)
    angle = acos(dot) * WIND_TURN
    cosine, sine = cos(angle), sin(angle)
    return tuple(speed * (a * cosine + b * sine / magnitude) for a, b in zip(first, normal))


def _macro_wind(seed):
    # Keep a broad, deterministic weather direction for neighboring regions.
    fraction = ((seed * 2654435761) & 0xffffffff) / 2**32
    angle = tau * fraction
    speed = 1.6 + 3.2 * fraction
    return speed * cos(angle), 0.0, speed * sin(angle)


def _later_than(tick, duration):
    return tick + duration if duration > 0 else 0


def _weather_actions(world, context):
    for index, action in enumerate(context.actions):
        if action.kind not in ('weather', 'wind'):
            continue
        if action.region is None:
            weather = world.weather
        else:
            weather = world.local_weather.get(action.region)
            if weather is None:
                weather = world.local_weather[action.region] = Weather(
                    rain=world.weather.rain, storm=world.weather.storm, wind=world.weather.wind)
        until = _later_than(world.tick, action.duration)
        if action.kind == 'weather':
            weather.rain_target = max(0.0, min(1.0, action.vector[0]))
            weather.storm_target = max(0.0, min(1.0, action.vector[1]))
            weather.weather_until = until
        else:
            name = f'source:{action.source}' if action.source else f'action:{index}'
            weather.wind_sources[name] = (action.vector, until)


def _update_weather(
    weather, tick, climate, parent=None, *,
    rain_update=None, storm_update=None, wind_update=None,
):
    until = weather.weather_until
    if until and tick >= until:
        weather.weather_until = None
    if weather.weather_until is None:
        weather.rain_target = parent.rain if parent else 0.0
        weather.storm_target = parent.storm if parent else 0.0
    weather.rain = rain_update(weather.rain, weather.rain_target) if rain_update is not None else _approach(
        weather.rain, weather.rain_target, RAIN_RATE,
    )
    weather.storm = storm_update(weather.storm, weather.storm_target) if storm_update is not None else _approach(
        weather.storm, weather.storm_target, STORM_RATE,
    )

    sources = weather.wind_sources
    for name, (_, until) in tuple(sources.items()):
        if until and tick >= until:
            del sources[name]
    if sources:
        active = list(sources.values())
        if parent:
            active.extend(parent.wind_sources.values())
        target = tuple(sum(vector[axis] for vector, _ in active) for axis in range(3))
        magnitude = _wind_magnitude(target)
        if magnitude > WIND_LIMIT:
            target = tuple(value * WIND_LIMIT / magnitude for value in target)
        weather.wind_until = max((until for _, until in sources.values()), default=0)
    else:
        target = parent.wind if parent else tuple(component * (1 + 4 * weather.storm) for component in climate)
        weather.wind_until = 0
    weather.wind_target = target
    weather.wind = (wind_update(weather.wind, target, bool(sources)) if wind_update is not None
                    else _wind_approach(weather.wind, target, WIND_RISE if sources else WIND_RETURN))


def _weather_fields(world, coord):
    base = world.weather
    rain, storm = base.rain, base.storm
    wind = np.asarray(base.wind)
    if world.local_weather:
        for (dx, dz), weight in WEATHER_WEIGHTS.items():
            local = world.local_weather.get((coord[0] + dx, coord[1] + dz))
            if local is not None:
                rain = rain + weight * (local.rain - base.rain)
                storm = storm + weight * (local.storm - base.storm)
                wind = wind + weight[..., None] * (np.asarray(local.wind) - base.wind)
    if world.sea_weather is not None:
        return world.sea_weather.weather_fields(coord, world.tick, rain, storm, wind)
    return rain, storm, wind


def _regional_wind(wind, regional_flow):
    if regional_flow is None:
        return wind
    cosine, sine, strength = regional_flow
    x, y, z = np.moveaxis(wind, -1, 0)
    return np.stack(((x * cosine - z * sine) * strength,
                     np.broadcast_to(y, sine.shape),
                     (x * sine + z * cosine) * strength), axis=-1)


def _sun_and_moon(tick, day_ticks):
    angle = tau * (tick % day_ticks) / day_ticks
    warmth = -cos(angle)
    sun = max(0.0, warmth)
    moon = max(0.0, sin(angle))
    return 0.05 + 0.95 * sun + 0.03 * moon**2 * (1 - sun), warmth


def _near_water(chunk):
    depth = chunk.water_depth
    if not depth.any():
        return 0.0
    per_cell = SURFACE_CELLS // AIR_CELLS
    cells = depth.reshape(AIR_CELLS, per_cell, AIR_CELLS, per_cell).max(axis=(1, 3))
    bank = np.pad(cells, 1)
    nearby = np.maximum.reduce((cells, 0.55 * bank[:-2, 1:-1], 0.55 * bank[2:, 1:-1],
                                0.55 * bank[1:-1, :-2], 0.55 * bank[1:-1, 2:]))
    return np.asarray((0.3, 1.0, 0.08, 0.0))[:, None, None] * np.minimum(1.0, nearby * 5)


def _publish_weather(world, geometry, chunk, coord, sun, warmth):
    rain, storm, regional_wind = _weather_fields(world, coord)
    grid = geometry.grids[coord]
    regional_wind = _regional_wind(regional_wind, grid.regional_flow)
    middle = AIR_CELLS // 2
    reference = regional_wind if regional_wind.ndim == 1 else regional_wind[middle, middle]
    bearing = atan2(reference[2], reference[0])
    direction = round(24 * bearing / tau) % 24
    tilt = round(min(24.0, hypot(reference[0], reference[2]) * 0.60) / 2) * 2
    cover, flow, drift = geometry.at(world, coord, direction, tilt)
    chunk.roof[:] = cover
    chunk.rain[:] = rain * (1.0 - cover)
    chunk.storm[:] = storm
    chunk.light[:] = np.maximum(0.05, sun * (1.0 - cover) * (1.0 - 0.42 * rain - 0.20 * storm))

    y = grid.points[..., 1]
    gust = 1.0 + 0.018 * np.sin(grid.gust_phase + world.tick * DT * 0.09)
    magnitude = (1.0 - 0.90 * cover) * flow * gust
    chunk.wind[:] = regional_wind * LAYER_WIND * np.asarray(magnitude)[..., None]
    has_drift = isinstance(drift, np.ndarray) and drift.any()
    if has_drift:
        scaled_drift = drift * np.hypot(chunk.wind[..., 0], chunk.wind[..., 2])
        chunk.wind[..., 0] -= 0.33 * scaled_drift * sin(bearing)
        chunk.wind[..., 1] += 0.13 * abs(scaled_drift)
        chunk.wind[..., 2] += 0.33 * scaled_drift * cos(bearing)
    water = _near_water(chunk)
    temp = chunk.base_temp + 4.0 * warmth - 0.006 * y
    temp += (16.0 - temp) * 0.28 * water
    chunk.temp[:] = temp + (16.0 - temp) * 0.8 * cover
    dry_steady = (np.isscalar(water) and water == 0. and not np.any(rain) and 0. <= chunk.base_humidity <= .75
                  and not chunk.fog.any() and np.all(chunk.humidity == chunk.base_humidity))
    # 无水、无雾且湿度已到目标浓度时，只需守住原风速上限。
    if (dry_steady and not has_drift and regional_wind.ndim == 1
            and hypot(*regional_wind) * (1.18 * 1.018) * float(np.max(flow)) < WIND_LIMIT - 1e-9):
        return False
    speed = np.sqrt(np.sum(np.square(chunk.wind), axis=-1))
    if speed.max() > WIND_LIMIT:
        chunk.wind *= (WIND_LIMIT / np.maximum(WIND_LIMIT, speed))[..., None]
        np.minimum(speed, WIND_LIMIT, out=speed)
    if dry_steady:
        return False

    humid_target = np.clip(chunk.base_humidity + 0.61 * chunk.rain + 0.32 * water + 0.075 * chunk.fog, 0.0, 1.0)
    dry_rate = 0.055 + 0.106 * chunk.light + 0.004 * np.maximum(0, chunk.temp - 12.0) + 0.014 * speed
    humid_gain = humid_target - chunk.humidity
    chunk.humidity += humid_gain * DT * np.where(humid_gain < 0, dry_rate, 0.24)

    if chunk.humidity.max() > 0.75 or chunk.fog.any():
        cool_air = (chunk.temp < 14) | ((water > 0) & (chunk.temp < 18))
        target = np.where(cool_air & (speed <= 6), (chunk.humidity - 0.75) * 4, 0.0)
        np.maximum(target, 0, out=target)
        loss = 0.07 + 0.019 * np.maximum(0, chunk.temp - 14) + 0.065 * np.maximum(0, speed - 6)
        rate = np.where(target > chunk.fog, 0.24, loss)
        chunk.fog += (target - chunk.fog) * rate * DT
        chunk.fog[chunk.fog < 1e-8] = 0.0
        return bool(chunk.fog.any() and speed.max() > 0.5)
    return False


def _lightning(world, chunk, coord, ctx):
    # The thresholds precede creation of a random stream. Ordinary rain has no odds of a strike.
    if chunk.storm.max() <= 0.05 or chunk.rain.max() <= 0.10:
        return
    cx, cz = coord
    seed = (world.key.seed ^ (cx * 0x9E3779B185EBCA87) ^ (cz * 0xC2B2AE3D27D4EB4F)
            ^ (world.tick * 0x165667B19E3779F9))
    random = Random(seed)
    row, col = random.randrange(AIR_CELLS), random.randrange(AIR_CELLS)
    rain, storm = chunk.rain[2, row, col], chunk.storm[2, row, col]
    if rain > 0.10 and storm > 0.05 and random.random() < 0.48 * DT * rain * storm:
        x, z = cx * CHUNK_SIZE_M + CENTERS[col], cz * CHUNK_SIZE_M + CENTERS[row]
        per_cell = SURFACE_CELLS // AIR_CELLS
        iy, ix = row * per_cell + per_cell // 2, col * per_cell + per_cell // 2
        ctx.lightning.append((float(x), float(chunk.height[iy, ix]), float(z)))


def _horizontal_flux(density, wind, diffuse):
    return tuple(density * (diffuse + DT / AIR_CELL_M * np.maximum(0, wind[..., axis] * sign))
                 for axis, sign in ((0, -1), (0, 1), (2, -1), (2, 1)))


def _vertical_flux(density, wind, roof):
    rise = wind[..., 1] + (2.2 + 1.4 * density) * (1.0 - roof)
    return (density * DT * np.maximum(0, rise) / LAYER_GAPS_UP,
            density * DT * np.maximum(0, -rise) / LAYER_GAPS_DOWN)


def _smoke_remaining(rain):
    return 1.0 - DT * (0.045 + 0.46 * rain)


def _transport(
    world, field, diffuse=0.0, buoyancy=False, *,
    horizontal=_horizontal_flux, vertical=_vertical_flux, remaining=_smoke_remaining,
):
    incoming = {coord: np.zeros_like(getattr(chunk, field)) for coord, chunk in world.chunks.items()}
    geometry = geometry_for(world)
    for (cx, cz), chunk in world.chunks.items():
        density = getattr(chunk, field)
        if not density.any():
            continue
        dest = incoming[cx, cz]
        wind = chunk.wind
        west, east, south, north = horizontal(density, wind, diffuse)
        faces = geometry.faces_at(world, (cx, cz)) if buoyancy else None
        if faces is not None:
            east *= faces.east
            north *= faces.north
            west[..., 1:] *= faces.east[..., :-1]
            south[:, 1:, :] *= faces.north[:, :-1, :]
        if buoyancy:
            west_peer = geometry.faces_at(world, (cx - 1, cz))
            south_peer = geometry.faces_at(world, (cx, cz - 1))
            if west_peer is not None:
                west[..., 0] *= west_peer.east[..., -1]
            if south_peer is not None:
                south[:, 0, :] *= south_peer.north[:, -1, :]
        dest += density - west - east - south - north
        dest[..., :-1] += west[..., 1:]
        dest[..., 1:] += east[..., :-1]
        dest[:, :-1, :] += south[:, 1:, :]
        dest[:, 1:, :] += north[:, :-1, :]
        if (cx - 1, cz) in incoming:
            incoming[cx - 1, cz][..., -1] += west[..., 0]
        if (cx + 1, cz) in incoming:
            incoming[cx + 1, cz][..., 0] += east[..., -1]
        if (cx, cz - 1) in incoming:
            incoming[cx, cz - 1][:, -1, :] += south[:, 0, :]
        if (cx, cz + 1) in incoming:
            incoming[cx, cz + 1][:, 0, :] += north[:, -1, :]
        if buoyancy:
            up, down = vertical(density, wind, chunk.roof)
            if faces is not None:
                up *= faces.up
                down[1:] *= faces.up[:-1]
            dest -= up + down
            dest[1:] += up[:-1]
            dest[:-1] += down[1:]
    for coord, chunk in world.chunks.items():
        density = getattr(chunk, field)
        density[:] = incoming[coord]
        if buoyancy:
            density *= remaining(chunk.rain)
        np.clip(density, 0.0, 1.0, out=density)
        density[density < 1e-8] = 0.0


def add_smoke(world: WorldState, position, amount: float) -> None:
    if amount <= 0:
        return
    for chunk, layer, row, col, weight in air_weights(world, position):
        chunk.smoke[layer, row, col] = min(1.0, chunk.smoke[layer, row, col] + amount * weight)


def add_light(world: WorldState, position, strength: float, *, radius: float = 24.0, source: str = '') -> None:
    if radius <= 0 or strength <= 0:
        return
    geometry = geometry_for(world)
    if geometry.grids.keys() != world.chunks.keys():
        geometry.sync(world)
    x, _, z = position
    west, south = chunk_at(x - radius - EPSILON, z - radius - EPSILON)
    east, north = chunk_at(x + radius + EPSILON, z + radius + EPSILON)
    coords = tuple(sorted(coord for coord in world.chunks.keys() | world.passive_chunks.keys()
                          if west <= coord[0] <= east and south <= coord[1] <= north))
    ground = {coord: chunk.height for coord in coords
              if (chunk := world.chunks.get(coord) or world.passive_chunks.get(coord)) is not None}
    blockers = tuple((entity.id, entity.pos, entity.half) for entity in world.entities.values()
                     if entity.id != source and entity.solid and entity.integrity > 0.
                     and all(abs(center - origin) <= radius + half + EPSILON
                             for center, origin, half in zip(entity.pos, position, entity.half)))
    cache = world.environment_cache.setdefault('point_lights', OrderedDict())
    key = source, tuple(position), radius
    cached = cache.get(key)
    active = tuple(coord for coord in coords if coord in geometry.grids)
    grids = tuple(geometry.grids[coord] for coord in active)
    if (cached is None or cached[0] != blockers or len(grids) != len(cached[1])
            or any(left is not right for left, right in zip(grids, cached[1])) or ground.keys() != cached[2].keys()
            or any(not np.array_equal(height, cached[2][coord]) for coord, height in ground.items())):
        factors = _light_factors(world, geometry, position, radius, source, active, ground, blockers)
        cache[key] = blockers, grids, {coord: height.copy() for coord, height in ground.items()}, factors
        if len(cache) > 32:
            cache.popitem(last=False)
    else:
        factors = cached[3]
        cache.move_to_end(key)
    for coord, indices, distances in factors:
        light = world.chunks[coord].light
        light[indices] = np.minimum(1., light[indices] + strength * distances ** 2)


def _light_factors(world, geometry, position, radius, source, coords, ground, blockers):
    ignore = (source,) if source else ()
    high = max((float(height.max()) for height in ground.values()), default=-float('inf'))
    factors = []
    for coord in coords:
        grid = geometry.grids[coord]
        points = grid.points
        delta = points - position
        distance = np.sqrt(np.sum(delta**2, axis=-1))
        # 格心在自身地表以下时，射线到达前必定已经穿过该处地表。
        above_ground = points[..., 1] >= ground[coord][1::2, 1::2] - 4 * EPSILON
        visible = [index for index in zip(*np.nonzero((distance < radius) & above_ground))
                   if not (any(box_contact(position, delta[index], center, half) is not None
                               for _, center, half in blockers)
                           if min(position[1], points[index][1]) > high
                           else line_blocked(world, position, tuple(points[index]), ignore=ignore))]
        if visible:
            indices = tuple(np.asarray(axis, dtype=np.intp) for axis in zip(*visible))
            factors.append((coord, indices, 1. - distance[indices] / radius))
    return factors


def sound_shielded(world: WorldState, start, listener, *, source: str = '', target: str = '') -> bool:
    ignore = tuple(name for name in (source, target) if name)
    return line_blocked(world, start, listener, ignore=ignore)


def sound_level(world: WorldState, start, listener, strength: float, *, source: str = '', target: str = '') -> float:
    distance = dist(start, listener)
    shielding = 0.12 if sound_shielded(world, start, listener, source=source, target=target) else 1.0
    return max(0.0, strength) * shielding / (1.0 + (distance / 8.0)**2)


def _publish_fields(world, geometry, sun, warmth):
    fog = False
    for coord, chunk in sorted(world.chunks.items()):
        fog |= _publish_weather(world, geometry, chunk, coord, sun, warmth)
    return fog


def step(
    world: WorldState, ctx: StepContext, *, publish=_publish_fields, transport=_transport, update=_update_weather,
) -> None:
    _weather_actions(world, ctx)
    climate = _macro_wind(world.key.seed)
    update(world.weather, world.tick, climate)
    for weather in world.local_weather.values():
        update(weather, world.tick, climate, world.weather)
    sun, warmth = _sun_and_moon(world.tick, world.day_ticks)
    geometry = geometry_for(world)
    geometry.sync(world)
    drift_fog = publish(world, geometry, sun, warmth)
    smoke = False
    has_storm = world.weather.storm > 0.0 or any(w.storm > 0.0 for w in world.local_weather.values())
    if world.sea_weather is not None:
        has_storm |= world.sea_weather.has_active_storm(world.tick)
    for coord, chunk in sorted(world.chunks.items()):
        if not smoke and chunk.smoke.any():
            smoke = True
        if has_storm:
            _lightning(world, chunk, coord, ctx)
    if drift_fog:
        transport(world, 'fog')
    if smoke:
        transport(world, 'smoke', diffuse=0.018 * DT, buoyancy=True)
