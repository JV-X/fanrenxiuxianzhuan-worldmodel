"""保存静水区离场期间的玩家隔离证明。"""

from math import floor, hypot

import numpy as np

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, chunk_at
from worldmodel.sim.stage_c_water import MIN_DEPTH

_GUARD_DISTANCE = 48.
_CONTACT_MARGIN = 2.


def _apart_from_region(bounds, coord):
    x1, z1, x2, z2 = bounds
    x, z = coord[0] * CHUNK_SIZE_M, coord[1] * CHUNK_SIZE_M
    return hypot(max(x - x2, x1 - x - CHUNK_SIZE_M, 0.),
                 max(z - z2, z1 - z - CHUNK_SIZE_M, 0.)) >= _GUARD_DISTANCE


def _quiet_weather(weather):
    return (weather.rain == weather.rain_target == weather.storm == weather.storm_target == 0.
            and not weather.wind_sources and not weather.weather_until)


def _eligible_world(world):
    scene = world.cultivation_runtime
    return (world.sea_weather is None and world.magic_state is None
            and (scene is None or not scene.components) and not world.local_weather
            and _quiet_weather(world.weather))


def _quiet_entity(chunk, entity):
    if (not entity.static or entity.temp >= 100. or entity.burning or entity.attached_to or entity.container_id
            or entity.support_parent or MATERIALS[entity.material].ignition is not None):
        return False
    x, y, z = entity.pos
    if chunk_at(x, z) != chunk.coord:
        return False
    col = floor((x - chunk.coord[0] * CHUNK_SIZE_M) / SURFACE_CELL_M)
    row = floor((z - chunk.coord[1] * CHUNK_SIZE_M) / SURFACE_CELL_M)
    depth = chunk.water_depth[row, col]
    return (depth < MIN_DEPTH or not entity.solid
            or y - entity.half[1] > chunk.ground(x, z)[0] + depth + .18)


def is_still_pond(saved):
    chunk = saved.chunk
    return (chunk is not None and chunk.ice.any() and np.array_equal(chunk.water_depth, chunk.base_water_depth)
            and not chunk.water_flow.any())


def _safe_player_bounds(world, player, previous):
    if (player is None or player.static or player.burning or player.health <= 0. or player.surface_ice > 0.
            or player.attached_to or player.container_id or player.support_parent or max(player.half) >= 1.):
        return None
    px, _, pz = player.pos
    ox, _, oz = previous
    hx, _, hz = player.half
    bounds = min(px, ox) - hx, min(pz, oz) - hz, max(px, ox) + hx, max(pz, oz) + hz
    x1, z1, x2, z2 = bounds
    coord = chunk_at(x1, z1)
    chunk = world.chunks.get(coord)
    if chunk is None or chunk_at(x2, z2) != coord or hypot(px - ox, pz - oz) >= SURFACE_CELL_M:
        return None
    x, z = coord[0] * CHUNK_SIZE_M, coord[1] * CHUNK_SIZE_M
    left, right = floor((x1 - x) / SURFACE_CELL_M), 1 + floor((x2 - x) / SURFACE_CELL_M)
    bottom, top = floor((z1 - z) / SURFACE_CELL_M), 1 + floor((z2 - z) / SURFACE_CELL_M)
    if (np.any(chunk.water_depth[bottom:top, left:right] >= MIN_DEPTH)
            or chunk.ice[bottom:top, left:right].any()):
        return None
    for entity in world.entities.values():
        if entity is player:
            continue
        if entity.attached_to == 'player' or entity.container_id == 'player' or entity.support_parent == 'player':
            return None
        ex, _, ez = entity.pos
        sx, _, sz = entity.half
        distance = hypot(max(ex - sx - x2, x1 - ex - sx, 0.), max(ez - sz - z2, z1 - ez - sz, 0.))
        if distance < _CONTACT_MARGIN:
            return None
    return bounds


def _snapshot_player_isolated(world, records, coord, saved):
    if (not is_still_pond(saved) or saved.chunk.smoke.any() or saved.chunk.rain.any()
            or saved.local_weather is not None or 'player' in saved.entities
            or not all(_quiet_entity(saved.chunk, entity) for entity in saved.entities.values())):
        return False
    return all(
        snapshot.local_weather is None and np.array_equal(snapshot.chunk.water_depth, snapshot.chunk.base_water_depth)
        and not snapshot.chunk.smoke.any() and not snapshot.chunk.rain.any()
        and all(_quiet_entity(snapshot.chunk, entity) for key, entity in snapshot.entities.items() if key != 'player')
        for snapshot in (records.replay_neighbors[saved.tick, peer] for peer in saved.neighbors)
    )


def _current_player_isolated(world, coord):
    player = world.entities.get('player')
    observed = _safe_player_bounds(world, player, player.pos) if player is not None else None
    return observed is not None and _apart_from_region(observed, coord)


def begin_player_isolation(world, records, coord):
    saved = records.offscreen.get(coord)
    if (records.cultivation is None or saved is None or saved.tick != world.tick
            or not _eligible_world(world) or not _snapshot_player_isolated(world, records, coord, saved)
            or not _current_player_isolated(world, coord)):
        return
    if any(state.holder == 'm2:player' and not state.consumed
           for history in records.cultivation._history.values() for _, state in history[-1:]):
        return
    saved.isolated_player_through = world.tick
    records.isolated_player_regions.add(coord)


def _invalidate(records, coord):
    saved = records.offscreen.get(coord)
    if saved is not None:
        saved.isolated_player_through = None
    records.isolated_player_regions.discard(coord)


def record_player_isolation(world, records, context, *, m2_actions=(), m2_events=None):
    if not records.isolated_player_regions:
        return
    previous = context.previous.get('player')
    observed = None
    if (previous is not None and _eligible_world(world) and not (context.actions or m2_actions or m2_events)
            and not (context.lightning or context.terrain_changes or context.heat or context.heat_sources)
            and not context.immersed.get('player')):
        observed = _safe_player_bounds(world, world.entities.get('player'), previous.pos)
    moving_regions = set()
    if observed is not None:
        for key, entity in world.entities.items():
            if key == 'player' or (entity.static and not entity.burning and entity.temp < 100.):
                continue
            moving_regions.add(chunk_at(entity.pos[0], entity.pos[2]))
            if key in context.previous:
                x, _, z = context.previous[key].pos
                moving_regions.add(chunk_at(x, z))
    for coord in tuple(records.isolated_player_regions):
        saved = records.offscreen.get(coord)
        if (saved is not None and saved.isolated_player_through == world.tick - 1 and observed is not None
                and _apart_from_region(observed, coord) and moving_regions.isdisjoint(saved.neighbors)):
            saved.isolated_player_through = world.tick
        else:
            _invalidate(records, coord)


def invalidate_player_isolation_on_teleport(world, records):
    # 瞬移到目标区前会先回访它。其他区的历史一旦中途瞬移就交还逐步回放。
    for coord in tuple(records.isolated_player_regions):
        _invalidate(records, coord)


def isolated_neighbor_player(world, records, coord):
    saved = records.offscreen.get(coord)
    if (saved is None or saved.isolated_player_through != world.tick or not _eligible_world(world)
            or not _snapshot_player_isolated(world, records, coord, saved) or not _current_player_isolated(world, coord)):
        return False
    regions = {coord, *saved.neighbors}
    return (not any(saved.tick < tick <= world.tick for tick in records.actions_by_tick)
            and not any((event.to_region in regions or event.from_region in regions)
                        and saved.tick < event.tick <= world.tick for event in records.crossings)
            and not any(key[2] in regions or key[3] in regions for key in records.pending_arrivals))
