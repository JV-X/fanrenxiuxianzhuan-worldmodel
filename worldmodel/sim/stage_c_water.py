from collections import defaultdict
from math import floor

import numpy as np

from worldmodel.schema.protocol import Event
from worldmodel.schema.units import CHUNK_SIZE_M, DT, SURFACE_CELLS, SURFACE_CELL_M

MIN_DEPTH = 1e-5
CONDUCTIVE_DEPTH = .025
RAIN_WETTING_RATE = .04
_STREAMED_RAIN_EXPOSURE_SECONDS = 10.
_DIRECTIONS = ((0, -1), (0, 1), (-1, 0), (1, 0))


def cell_position(coord, row, col, height):
    return (coord[0] * CHUNK_SIZE_M + (col + .5) * SURFACE_CELL_M, height,
            coord[1] * CHUNK_SIZE_M + (row + .5) * SURFACE_CELL_M)


def cell_key(x, z):
    return floor(z / SURFACE_CELL_M), floor(x / SURFACE_CELL_M)


def _edge(dr, dc):
    if dr:
        return (0 if dr < 0 else -1, slice(None)), (-1 if dr < 0 else 0, slice(None))
    return (slice(None), 0 if dc < 0 else -1), (slice(None), -1 if dc < 0 else 0)


def _interior(dr, dc):
    if dr:
        first, last = (slice(None, -1), slice(None)), (slice(1, None), slice(None))
        return (last, first) if dr < 0 else (first, last)
    first, last = (slice(None), slice(None, -1)), (slice(None), slice(1, None))
    return (last, first) if dc < 0 else (first, last)


_NEIGHBOR_SLICES = tuple((_edge(dr, dc), _interior(dr, dc)) for dr, dc in _DIRECTIONS)


def _heights(chunk):
    height = chunk.height
    return (height[:-1, :-1] + height[1:, :-1] + height[:-1, 1:] + height[1:, 1:]) * .25


def _surface_grid(ground_layer):
    scale = SURFACE_CELLS // ground_layer.shape[0]
    return ground_layer.repeat(scale, axis=0).repeat(scale, axis=1)


def _surface_rain(chunk):
    return _surface_grid(np.where(chunk.roof[1] >= 1., 0., chunk.rain[1]))


def initialize_streamed_soil_wetness(chunk):
    if not chunk.rain[1].any():
        return
    # Reconstruct background dampness from current exposure without replaying weather history.
    rain = _surface_rain(chunk)
    wetness = -np.expm1(-RAIN_WETTING_RATE * _STREAMED_RAIN_EXPOSURE_SECONDS * rain)
    np.maximum(chunk.soil_wetness, wetness, out=chunk.soil_wetness)


def _record_water(ctx, tick, source, target, row, col, dr, dc, amount, height):
    from worldmodel.schema.ledger import Crossing

    position = cell_position(target, row, col, height)
    rz, rx = cell_key(position[0], position[2])
    ctx.records.record_crossing(Crossing(
        tick, "water", source, target, position, amount, f"{rz - dr},{rx - dc}", f"{rz},{rx}",
    ))


def _evolve_soil(chunk, temperature, rain, water=None):
    wetness = chunk.soil_wetness
    wetting = rain * RAIN_WETTING_RATE
    wet = rain > 0.
    if water is not None:
        wetting += np.minimum(water, .5) * .8
        wet |= water > MIN_DEPTH
    drying = np.where(wet, 0., .007 + .0003 * np.maximum(temperature, 0.))
    np.clip(wetness + DT * (wetting * (1. - wetness) - drying), 0., 1., out=wetness)


def _reference_outflow(chunk, mobile_water, best_drop, direction):
    amount = np.minimum(mobile_water, best_drop) * (3. * DT)
    amount[(mobile_water <= MIN_DEPTH) | (chunk.ice > .012)] = 0.
    water = chunk.water_depth
    chunk.water_flow[chunk.base_water_depth <= MIN_DEPTH] *= .75
    speed = np.divide(amount, water, out=np.zeros_like(water), where=water > MIN_DEPTH)
    speed *= SURFACE_CELL_M / DT
    for index, (dr, dc) in enumerate(_DIRECTIONS):
        selected = direction == index
        chunk.water_flow[..., 0][selected] += .25 * dc * speed[selected]
        chunk.water_flow[..., 1][selected] += .25 * dr * speed[selected]
    return amount


def _reference_evolve(chunk, temperature, rain):
    water = chunk.water_depth
    if not water.any() and not chunk.base_water_depth.any():
        chunk.ice.fill(0.)
        chunk.water_flow.fill(0.)
        _evolve_soil(chunk, temperature, rain)
        return
    # 天然河道由生成器提供上游补给，漫水薄层才会因蒸发、渗透消退。
    loss = DT * (.0004 + .000035 * np.maximum(temperature, 0.))
    np.maximum(water - np.where(water > chunk.base_water_depth, loss, 0.),
               chunk.base_water_depth, out=water)
    water[water < MIN_DEPTH] = 0.
    speed = np.hypot(chunk.water_flow[..., 0], chunk.water_flow[..., 1])
    freezing = np.where((water > MIN_DEPTH) & (speed < .6), -.0015 * np.minimum(temperature, 0.), 0.)
    thawing = .003 * np.maximum(temperature, 0.)
    np.clip(chunk.ice + DT * (freezing - thawing), 0., water, out=chunk.ice)
    chunk.water_flow[water <= MIN_DEPTH] = 0.
    chunk.water_temp += DT * .03 * (temperature - chunk.water_temp) * (water > MIN_DEPTH)
    _evolve_soil(chunk, temperature, rain, water)


def _water_edges(world, ctx, coord, chunk, mobile_water, ground, heights, neighbors, offline):
    for (dr, dc), (edges, _) in zip(_DIRECTIONS, _NEIGHBOR_SLICES, strict=True):
        source_edge, target_edge = edges
        peer = coord[0] + dc, coord[1] + dr
        neighbor = world.chunks.get(peer)
        if neighbor is None and np.any((mobile_water[source_edge] > MIN_DEPTH) & (chunk.ice[source_edge] <= .012)):
            if ctx.replay_boundary_reads is not None:
                ctx.replay_boundary_reads.add(("water", peer))
            if peer in offline:
                neighbor = offline[peer].chunk or world.chunk(peer)
            elif peer in world.offscreen_coords:
                neighbor = world.chunk(peer)
            else:
                neighbor = neighbors.get(peer)
                if neighbor is None:
                    neighbor = neighbors[peer] = world.make_chunk(peer)
        if neighbor is None:
            yield ground[source_edge], chunk.water_depth[source_edge]
        else:
            if peer not in heights:
                heights[peer] = _heights(neighbor)
            yield heights[peer][target_edge], neighbor.water_depth[target_edge]


def _water_offers(chunk, mobile_water, ground, edges, outflow):
    water = chunk.water_depth
    level = ground + water
    ground_limit = ground + 1e-6
    best_drop = np.zeros_like(water)
    direction = np.full(water.shape, -1, dtype=np.int8)
    neighbor_ground = np.empty_like(ground)
    neighbor_level = np.empty_like(level)
    drop = np.empty_like(level)
    for index, (edge_height, edge_water) in enumerate(edges):
        (source_edge, _), (source_inner, target_inner) = _NEIGHBOR_SLICES[index]
        neighbor_ground[source_inner] = ground[target_inner]
        neighbor_level[source_inner] = level[target_inner]
        neighbor_ground[source_edge] = edge_height
        neighbor_level[source_edge] = edge_height + edge_water
        np.subtract(level, neighbor_level, out=drop)
        downstream = (drop > best_drop) & (neighbor_ground <= ground_limit)
        np.copyto(best_drop, drop, where=downstream)
        np.copyto(direction, index, where=downstream)
    return outflow(chunk, mobile_water, best_drop, direction), direction


def move_water(world, ctx, *, outflow=_reference_outflow, evolve=_reference_evolve, evolve_raw=None, route=None):
    # 先确定所有出水，最后合并入水，避免同一步穿过多格或受区块遍历顺序影响。
    incoming = {}
    heights = {}
    neighbors = {}
    updated = {}
    offline = ctx.records.offscreen if ctx.records is not None else {}
    scheduled = set(world.scheduled_chunks()) if world.tiered_active else None
    for coord, chunk in tuple(world.chunks.items()):
        has_water = chunk.water_depth.any()
        has_ice = chunk.ice.any()
        if not (has_water or has_ice or chunk.soil_wetness.any() or chunk.rain[1].any()):
            continue
        if scheduled is not None and coord not in scheduled and not has_ice:
            if not has_water or not (chunk.water_depth > chunk.base_water_depth).any():
                continue
        updated[coord] = chunk
        if not has_water:
            continue
        water = chunk.water_depth
        mobile_water = np.maximum(water - chunk.base_water_depth, 0.)
        if mobile_water.any():
            if coord not in heights:
                heights[coord] = _heights(chunk)
            ground = heights[coord]
            edges = _water_edges(world, ctx, coord, chunk, mobile_water, ground, heights, neighbors, offline)
            amount, direction = (_water_offers(chunk, mobile_water, ground, edges, outflow) if route is None
                                 else route(chunk, mobile_water, ground, edges))
            if coord not in incoming:
                incoming[coord] = np.zeros_like(water)
            target = incoming[coord]
            target -= amount
            for index, (dr, dc) in enumerate(_DIRECTIONS):
                transfer = np.where(direction == index, amount, 0.)
                if not transfer.any():
                    continue
                (source_edge, target_edge), (source_inner, target_inner) = _NEIGHBOR_SLICES[index]
                edge = transfer[source_edge]
                target[target_inner] += transfer[source_inner]
                if not edge.any():
                    continue
                to = coord[0] + dc, coord[1] + dr
                if to not in offline and to not in world.offscreen_coords:
                    world.chunk(to)
                    if to not in incoming:
                        incoming[to] = np.zeros_like(water)
                    incoming[to][target_edge] += edge
                if ctx.records is not None:
                    for offset in np.flatnonzero(edge):
                        row = (SURFACE_CELLS - 1 if dr < 0 else 0) if dr else int(offset)
                        col = (SURFACE_CELLS - 1 if dc < 0 else 0) if dc else int(offset)
                        _record_water(ctx, world.tick, coord, to, row, col, dr, dc,
                                      float(edge[offset]), float(heights[to][row, col]))
    for coord, delta in incoming.items():
        chunk = world.chunks[coord]
        updated[coord] = chunk
        water = chunk.water_depth
        water += delta
        np.maximum(water, 0., out=water)

    for (x, _, z), amount in ctx.incoming_water:
        chunk, row, col = world.surface_cell(x, z)
        chunk.water_depth[row, col] += amount
        updated[chunk.coord] = chunk
    ctx.incoming_water.clear()

    if evolve_raw is not None:
        for chunk in updated.values():
            evolve_raw(chunk)
        return

    for chunk in updated.values():
        temperature = _surface_grid(chunk.temp[1])
        rain = _surface_rain(chunk)
        evolve(chunk, temperature, rain)


def break_ice(world, entities, ctx):
    if not any(chunk.ice.any() for chunk in world.chunks.values()):
        return ()
    loads = defaultdict(list)
    for entity in entities:
        if not entity.solid or entity.attached_to or entity.container_id or entity.support_parent:
            continue
        x, y, z = entity.pos
        chunk, row, col = world.surface_cell(x, z)
        thickness = chunk.ice[row, col]
        if thickness <= .012:
            continue
        ground, _ = chunk.ground(x, z)
        surface_y = ground + chunk.water_depth[row, col]
        if abs(y - entity.half[1] - surface_y) > .18:
            continue
        effective_mass = entity.mass + ctx.impacts.get(entity.id, 0.) / 9.8
        loads[chunk.coord, row, col].append((effective_mass, entity, surface_y))
    broken = []
    for (coord, row, col), group in loads.items():
        chunk = world.chunks[coord]
        if sum(mass for mass, _, _ in group) <= 3800. * chunk.ice[row, col]:
            continue
        chunk.ice[row, col] = 0.
        broken.append((chunk, row, col))
        for _, entity, _ in group:
            entity.static = False
            entity.stance = "airborne"
            entity.vel = (entity.vel[0], min(entity.vel[1], -.3), entity.vel[2])
        mass, source, surface_y = max(group, key=lambda entry: (entry[0], entry[1].id))
        x, _, z = source.pos
        ctx.drafts.append(Event(world.tick, "ice_break", source.id, source.id, (x, surface_y, z),
                                min(1., mass / 800.), 20))
    return broken
