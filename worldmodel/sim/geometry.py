"""Shared segment queries for rigid bodies, line of sight, and terrain."""

from dataclasses import dataclass
from math import ceil, floor
from typing import Iterable

from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS, Position, chunk_at
from worldmodel.schema.world_state import Entity, WorldState

EPSILON = 1e-8


def add(left: Position, right: Position) -> Position:
    return (left[0] + right[0], left[1] + right[1], left[2] + right[2])


def subtract(left: Position, right: Position) -> Position:
    return (left[0] - right[0], left[1] - right[1], left[2] - right[2])


def scale(vector: Position, factor: float) -> Position:
    return (vector[0] * factor, vector[1] * factor, vector[2] * factor)


def dot(left: Position, right: Position) -> float:
    return left[0] * right[0] + left[1] * right[1] + left[2] * right[2]


@dataclass(frozen=True, slots=True)
class BoxContact:
    fraction: float
    normal: Position
    overlap: float = 0.0


def box_contact(
    start: Position,
    delta: Position,
    center: Position,
    half: Position,
    *,
    sweep: bool = False,
) -> BoxContact | None:
    """Intersect a segment with an AABB, or a point sweep with sliding contact."""

    offset = (start[0] - center[0], start[1] - center[1], start[2] - center[2])
    if (abs(offset[0]) < half[0] - EPSILON and abs(offset[1]) < half[1] - EPSILON
            and abs(offset[2]) < half[2] - EPSILON):
        axis = min(range(3), key=lambda index: half[index] - abs(offset[index]))
        normal = tuple((1.0 if offset[axis] >= 0 else -1.0) if i == axis else 0.0 for i in range(3))
        return BoxContact(0.0, normal, half[axis] - abs(offset[axis]))

    entry, exit = -float("inf"), float("inf")
    normal_axis = None
    normal_sign = 0.0
    for axis, (value, motion, radius) in enumerate(zip(offset, delta, half)):
        if abs(motion) <= EPSILON:
            limit = radius - EPSILON if sweep else radius + EPSILON
            if abs(value) > limit:
                return None
            continue
        first = (-radius - value) / motion
        second = (radius - value) / motion
        near, far = (first, second) if first <= second else (second, first)
        if near > entry:
            entry = near
            normal_axis = axis
            normal_sign = -1.0 if motion > 0 else 1.0
        if far < exit:
            exit = far
        if entry > exit + EPSILON:
            return None

    if exit < -EPSILON or entry > 1.0 + EPSILON:
        return None
    if sweep and (entry < -EPSILON or (exit <= EPSILON and entry < exit)):
        return None
    normal = tuple(normal_sign if axis == normal_axis else 0.0 for axis in range(3))
    return BoxContact(max(0.0, min(1.0, entry)), normal)


def _grid_crossings(start: float, delta: float, start_t: float, end_t: float) -> Iterable[float]:
    if abs(delta) <= EPSILON:
        return
    low, high = sorted((start + delta * start_t, start + delta * end_t))
    first = floor(low / SURFACE_CELL_M) + 1
    last = ceil(high / SURFACE_CELL_M)
    for line in range(first, last):
        fraction = (line * SURFACE_CELL_M - start) / delta
        if start_t < fraction < end_t:
            yield fraction


def loaded_segment_intervals(world: WorldState, start: Position, delta: Position) -> list[tuple[float, float]]:
    """Clip a segment to known chunks, skipping arbitrarily large unloaded gaps."""

    start_coord = chunk_at(start[0], start[2])
    if start_coord in world.chunks or start_coord in world.passive_chunks:
        for origin, motion, component in ((start[0], delta[0], start_coord[0]),
                                           (start[2], delta[2], start_coord[1])):
            if abs(motion) <= EPSILON:
                continue
            edge = component * CHUNK_SIZE_M + (CHUNK_SIZE_M if motion > 0. else 0)
            if (edge - origin) / motion <= 1.:
                break
        else:
            return [(0., 1.)]

    intervals = []
    for coord in world.chunks.keys() | world.passive_chunks.keys():
        start_t, end_t = 0.0, 1.0
        for world_axis, chunk_axis in ((0, 0), (2, 1)):
            low = coord[chunk_axis] * CHUNK_SIZE_M
            high = low + CHUNK_SIZE_M
            origin, motion = start[world_axis], delta[world_axis]
            if abs(motion) <= EPSILON:
                if not low <= origin < high:
                    end_t = -1.0
                    break
                continue
            first, second = (low - origin) / motion, (high - origin) / motion
            start_t, end_t = max(start_t, min(first, second)), min(end_t, max(first, second))
        if start_t < end_t:
            intervals.append((start_t, end_t))
    return sorted(intervals)


def _cell_intervals(world: WorldState, start: Position, delta: Position, load: bool):
    sections = [(0.0, 1.0)] if load else loaded_segment_intervals(world, start, delta)
    for start_t, end_t in sections:
        bounds = sorted({
            start_t, end_t, *_grid_crossings(start[0], delta[0], start_t, end_t),
            *_grid_crossings(start[2], delta[2], start_t, end_t),
        })
        yield from zip(bounds, bounds[1:])


def terrain_fraction(
    world: WorldState,
    start: Position,
    end: Position,
    *,
    load: bool = False,
) -> float | None:
    """Return the first penetration of the terrain heightfield along a segment."""

    delta = subtract(end, start)
    dx, dy, dz = delta
    for start_t, end_t in _cell_intervals(world, start, delta, load):
        mid_t = (start_t + end_t) * 0.5
        mid_x, mid_z = start[0] + dx * mid_t, start[2] + dz * mid_t
        coord = chunk_at(mid_x, mid_z)
        chunk = world.chunk(coord) if load else world.chunks.get(coord) or world.passive_chunks.get(coord)
        if chunk is None:
            continue
        xs = coord[0] * CHUNK_SIZE_M
        zs = coord[1] * CHUNK_SIZE_M
        ix = min(SURFACE_CELLS - 1, floor((mid_x - xs) / SURFACE_CELL_M))
        iz = min(SURFACE_CELLS - 1, floor((mid_z - zs) / SURFACE_CELL_M))
        lower_x, lower_z = xs + ix * SURFACE_CELL_M, zs + iz * SURFACE_CELL_M
        heights = chunk.height
        h00, h10 = heights[iz, ix], heights[iz, ix + 1]
        h01, h11 = heights[iz + 1, ix], heights[iz + 1, ix + 1]
        if h00 == h10 == h01 == h11:
            level = float(h00)
            lo = start[1] + dy * start_t - level
            if lo < -EPSILON:
                return start_t
            hi = start[1] + dy * end_t - level
            if hi < -EPSILON:
                above = max(0.0, lo)
                return start_t + (end_t - start_t) * above / (above - hi)
            continue

        def difference(fraction: float) -> float:
            local_x = (start[0] + dx * fraction - lower_x) / SURFACE_CELL_M
            local_z = (start[2] + dz * fraction - lower_z) / SURFACE_CELL_M
            near = h00 + (h10 - h00) * local_x
            far = h01 + (h11 - h01) * local_x
            ground = near + (far - near) * local_z
            return float(start[1] + dy * fraction - ground)

        lo, middle, hi = difference(start_t), difference(mid_t), difference(end_t)
        if lo < -EPSILON:
            return start_t
        # Bilinear terrain along a straight segment is quadratic, so a
        # positive midpoint and endpoints can still conceal a depression of y - h.
        curve = 2 * (hi + lo - 2 * middle)
        if curve > EPSILON:
            extremum = (curve + lo - hi) / (2 * curve)
            if 0 < extremum < 1:
                vertex_t = start_t + (end_t - start_t) * extremum
                vertex = difference(vertex_t)
                if vertex < -EPSILON:
                    end_t, hi = vertex_t, vertex
        if hi < -EPSILON:
            if abs(curve) <= EPSILON:
                return start_t + (end_t - start_t) * max(0.0, lo) / (max(0.0, lo) - hi)
            for _ in range(28):
                midpoint = (start_t + end_t) * 0.5
                if difference(midpoint) < 0:
                    end_t = midpoint
                else:
                    start_t = midpoint
            return end_t
    return None


def terrain_hit(world: WorldState, start: Position, end: Position) -> bool:
    return terrain_fraction(world, start, end) is not None


def _entity_hit(
    world: WorldState,
    start: Position,
    end: Position,
    *,
    ignore: Iterable[str] = (),
) -> tuple[float, Entity] | None:
    ignored = set(ignore)
    delta = subtract(end, start)
    dx, dy, dz = delta
    x, y, z = start
    # 与精确相交使用同一偏移坐标，并包住静止轴和线段端点的容差。
    reach_x = abs(dx) * (1. + 2. * EPSILON) + 2. * EPSILON
    reach_y = abs(dy) * (1. + 2. * EPSILON) + 2. * EPSILON
    reach_z = abs(dz) * (1. + 2. * EPSILON) + 2. * EPSILON
    best = None
    for entity in world.entities.values():
        if entity.id in ignored or not entity.solid or entity.integrity <= 0:
            continue
        cx, cy, cz = entity.pos
        hx, hy, hz = entity.half
        if abs(x - cx) > hx + reach_x or abs(z - cz) > hz + reach_z or abs(y - cy) > hy + reach_y:
            continue
        contact = box_contact(start, delta, entity.pos, entity.half)
        if contact is not None and (best is None or (contact.fraction, entity.id) < (best[0], best[1].id)):
            best = contact.fraction, entity
    return best


def segment_hit(
    world: WorldState,
    start: Position,
    end: Position,
    *,
    ignore: Iterable[str] = (),
) -> tuple[float, Entity] | None:
    """Return the nearest entity intersection and its segment fraction."""

    best = _entity_hit(world, start, end, ignore=ignore)
    if best is not None:
        delta = subtract(end, start)
        terrain = terrain_fraction(world, start, add(start, scale(delta, best[0])))
        if terrain is not None:
            return None
    return best


def ray_hit(
    world: WorldState,
    start: Position,
    end: Position,
    *,
    ignore: Iterable[str] = (),
) -> Entity | None:
    """Find a directly visible solid entity along the segment."""

    hit = segment_hit(world, start, end, ignore=ignore)
    return hit[1] if hit is not None else None


def line_blocked(
    world: WorldState,
    start: Position,
    end: Position,
    *,
    ignore: Iterable[str] = (),
) -> bool:
    return terrain_hit(world, start, end) or _entity_hit(world, start, end, ignore=ignore) is not None
