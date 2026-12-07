from dataclasses import dataclass, field
from functools import lru_cache
from math import cos, floor, sin, tau

import numpy as np

from worldmodel.schema.units import (
    AIR_CELLS, AIR_CELL_M, AIR_LEVEL_HEIGHTS, CHUNK_SIZE_M, SURFACE_CELLS, SURFACE_CELL_M, chunk_at,
)
from worldmodel.sim.geometry import EPSILON, line_blocked

SHAPE = (len(AIR_LEVEL_HEIGHTS), AIR_CELLS, AIR_CELLS)
CENTERS = np.arange(AIR_CELLS) * AIR_CELL_M + AIR_CELL_M / 2
LOCAL_X, LOCAL_Z = np.meshgrid(CENTERS, CENTERS)
NEIGHBORS = tuple((dx, dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1))
TERRAIN_SAMPLES = np.asarray((8, 16, 24, 32, 48, 64, 96, 128))[:, None, None]
ROOF_SAMPLES = np.arange(1, 9)[:, None, None] / 8


@dataclass(frozen=True, slots=True)
class TerrainSamples:
    cx: np.ndarray
    cz: np.ndarray
    i: np.ndarray
    j: np.ndarray
    fx: np.ndarray
    fz: np.ndarray

    @classmethod
    def at(cls, x, z):
        cx = np.floor_divide(x, CHUNK_SIZE_M).astype(int)
        cz = np.floor_divide(z, CHUNK_SIZE_M).astype(int)
        ix = np.clip((x - cx * CHUNK_SIZE_M) / SURFACE_CELL_M, 0, SURFACE_CELLS)
        iz = np.clip((z - cz * CHUNK_SIZE_M) / SURFACE_CELL_M, 0, SURFACE_CELLS)
        i = np.minimum(ix.astype(int), SURFACE_CELLS - 1)
        j = np.minimum(iz.astype(int), SURFACE_CELLS - 1)
        return cls(cx + 1, cz + 1, i, j, ix - i, iz - j)

    def sample(self, heights, present, fallback, count=None):
        cx, cz, i, j, fx, fz = (
            array[:count] for array in (self.cx, self.cz, self.i, self.j, self.fx, self.fz)
        )
        selection = (cz, cx)
        north = (1 - fx) * heights[(*selection, j, i)] + fx * heights[(*selection, j, i + 1)]
        south = (1 - fx) * heights[(*selection, j + 1, i)] + fx * heights[(*selection, j + 1, i + 1)]
        return np.where(present[selection], (1 - fz) * north + fz * south, fallback)


_MID_EAST = TerrainSamples.at(LOCAL_X + AIR_CELL_M / 2, LOCAL_Z)
_MID_NORTH = TerrainSamples.at(LOCAL_X, LOCAL_Z + AIR_CELL_M / 2)


@lru_cache(maxsize=24)
def _flow_samples(direction):
    ux, uz = direction
    upstream = TerrainSamples.at(LOCAL_X - TERRAIN_SAMPLES * ux, LOCAL_Z - TERRAIN_SAMPLES * uz)
    banks = TerrainSamples.at(
        LOCAL_X + np.asarray((8 * ux, -12 * uz, 12 * uz))[:, None, None],
        LOCAL_Z + np.asarray((8 * uz, 12 * ux, -12 * ux))[:, None, None])
    return upstream, banks


@lru_cache(maxsize=192)
def _roof_samples(offset):
    return TerrainSamples.at(LOCAL_X + offset[0] * ROOF_SAMPLES, LOCAL_Z + offset[2] * ROOF_SAMPLES)


@dataclass(frozen=True, slots=True)
class AirFaces:
    east: np.ndarray
    north: np.ndarray
    up: np.ndarray


@dataclass(slots=True)
class AirGrid:
    height: np.ndarray
    points: np.ndarray
    gust_phase: np.ndarray
    regional_flow: tuple[np.ndarray, np.ndarray, np.ndarray] | None
    height_range: tuple[float, float]
    slope: tuple[float, float]
    neighboring_heights: np.ndarray | None = None
    terrain_present: np.ndarray | None = None
    neighboring_slope: tuple[float, float] = (0.0, 0.0)
    relief: float = 0.0
    blockers: tuple = ()
    effects: dict = field(default_factory=dict)
    faces: AirFaces | None = None

    @classmethod
    def from_chunk(cls, world, chunk, coord):
        ground = chunk.height[1::2, 1::2]
        x = LOCAL_X + coord[0] * CHUNK_SIZE_M
        z = LOCAL_Z + coord[1] * CHUNK_SIZE_M
        y = ground + np.asarray(AIR_LEVEL_HEIGHTS)[:, None, None]
        points = np.stack(np.broadcast_arrays(x, y, z), axis=-1)
        gust_phase = 0.002 * x + 0.0017 * z
        regional_flow = None
        if world.flat_ground is None:
            phase = world.key.seed % 137 / 137 * tau
            bearing = 0.55 * np.sin(0.00083 * x - 0.00035 * z + phase)
            strength = 0.92 + 0.20 * np.sin(0.00061 * x + 0.00052 * z + phase)
            regional_flow = np.cos(bearing), np.sin(bearing), strength
        height = chunk.height
        height_range = float(height.min()), float(height.max())
        slope = (float(np.max(abs(np.diff(height, axis=1)))) / SURFACE_CELL_M,
                 float(np.max(abs(np.diff(height, axis=0)))) / SURFACE_CELL_M)
        return cls(height.copy(), points, gust_phase, regional_flow, height_range, slope)

    def update_neighbors(self, coord, grids):
        neighborhood = np.zeros((3, 3, SURFACE_CELLS + 1, SURFACE_CELLS + 1))
        present = np.zeros((3, 3), dtype=bool)
        peak = self.height_range[1]
        sx, sz = self.slope
        for dx, dz in NEIGHBORS:
            grid = grids.get((coord[0] + dx, coord[1] + dz))
            if grid is None:
                continue
            neighborhood[dz + 1, dx + 1] = grid.height
            present[dz + 1, dx + 1] = True
            peak = max(peak, grid.height_range[1])
            sx, sz = max(sx, grid.slope[0]), max(sz, grid.slope[1])
        if np.any(neighborhood[:, 1:, :, 0][present[:, 1:] & present[:, :-1]] !=
                  neighborhood[:, :-1, :, -1][present[:, 1:] & present[:, :-1]]):
            sx = float('inf')
        if np.any(neighborhood[1:, :, 0, :][present[1:, :] & present[:-1, :]] !=
                  neighborhood[:-1, :, -1, :][present[1:, :] & present[:-1, :]]):
            sz = float('inf')
        self.neighboring_heights, self.terrain_present = neighborhood, present
        self.neighboring_slope = sx, sz
        self.relief = peak - self.height_range[0]
        direct = self.effects.get('direct')
        self.effects = {'direct': direct} if direct is not None else {}
        self.faces = None

    def terrain(self, samples, fallback, count=None):
        return samples.sample(self.neighboring_heights, self.terrain_present, fallback, count)


@dataclass(slots=True)
class AirGeometry:
    grids: dict = field(default_factory=dict)
    blockers: tuple = ()

    def sync(self, world):
        blockers = tuple(sorted((entity.id, entity.pos, entity.half) for entity in world.entities.values()
                                if entity.solid and entity.integrity > 0 and
                                (entity.static or max(entity.half) >= 1.0)))
        blocker_change = blockers != self.blockers
        self.blockers = blockers
        refreshed = self.grids.keys() - world.chunks.keys()
        for coord in refreshed:
            del self.grids[coord]
        for coord, chunk in world.chunks.items():
            grid = self.grids.get(coord)
            if grid is None or not np.array_equal(grid.height, chunk.height):
                self.grids[coord] = AirGrid.from_chunk(world, chunk, coord)
                refreshed.add(coord)
        if refreshed:
            nearby = {(cx + dx, cz + dz) for cx, cz in refreshed for dx, dz in NEIGHBORS}
            for coord in nearby & self.grids.keys():
                self.grids[coord].update_neighbors(coord, self.grids)
        if blocker_change or refreshed:
            for coord, grid in self.grids.items():
                new_blockers = tuple(box for box in blockers if _near_chunk(coord, box))
                if new_blockers != grid.blockers:
                    grid.blockers = new_blockers
                    grid.effects.clear()
                    grid.faces = None

    def _roof_ray(self, world, grid, offset):
        from worldmodel.sim.geometry import box_contact, terrain_hit

        points = grid.points
        endpoint = points + offset
        candidates = _box_candidates(grid.blockers, points, endpoint)
        x_slope, z_slope = grid.neighboring_slope
        rise = sum(abs(distance) * slope for distance, slope in zip((offset[0], offset[2]), (x_slope, z_slope))
                   if distance)
        check_terrain = rise > offset[1]
        if check_terrain:
            ground = points[1, ..., 1] - AIR_LEVEL_HEIGHTS[1]
            terrain = grid.terrain(_roof_samples(offset), ground)
            candidates |= np.any(points[None, ..., 1] + offset[1] * ROOF_SAMPLES[:, None] <=
                                 terrain[:, None] + 1.0, axis=0)
        candidates[0] = False
        hits = np.zeros(SHAPE, dtype=bool)
        hits[0] = True
        if not candidates.any():
            return hits
        blockers = grid.blockers
        dx, dy, dz = offset
        eps_y = 4 * dy * EPSILON
        for index in zip(*np.nonzero(candidates)):
            x, y, z = points[index]
            start = (float(x), float(y + eps_y), float(z))
            if check_terrain and terrain_hit(world, start, (float(x + dx), float(y + dy), float(z + dz))):
                hits[index] = True
                continue
            delta = (float(dx), float(dy - eps_y), float(dz))
            for _, center, half in blockers:
                if box_contact(start, delta, center, half) is not None:
                    hits[index] = True
                    break
        return hits

    def faces_at(self, world, coord):
        grid = self.grids.get(coord)
        if grid is None or (not grid.blockers and grid.relief <= 0):
            return None
        if grid.faces is not None:
            return grid.faces
        cx, cz = coord
        points = grid.points
        east = np.roll(points, -1, axis=2)
        north = np.roll(points, -1, axis=1)
        up = np.roll(points, -1, axis=0)
        east_peer = self.grids.get((cx + 1, cz))
        north_peer = self.grids.get((cx, cz + 1))
        east[:, :, -1] = east_peer.points[:, :, 0] if east_peer else points[:, :, -1] + (AIR_CELL_M, 0, 0)
        north[:, -1, :] = north_peer.points[:, 0, :] if north_peer else points[:, -1, :] + (0, 0, AIR_CELL_M)
        up[-1] = points[-1]
        east_paths = _box_candidates(grid.blockers, points, east)
        north_paths = _box_candidates(grid.blockers, points, north)
        up_paths = _box_candidates(grid.blockers, points, up)
        if grid.relief > 0:
            ground = grid.height[1::2, 1::2]
            mid_east = grid.terrain(_MID_EAST, ground)
            mid_north = grid.terrain(_MID_NORTH, ground)
            east_paths[1:] |= (points[1:, ..., 1] + east[1:, ..., 1]) * 0.5 < mid_east
            north_paths[1:] |= (points[1:, ..., 1] + north[1:, ..., 1]) * 0.5 < mid_north
        grid.faces = AirFaces(_clear_faces(world, points, east, east_paths, (0, 0, AIR_CELL_M / 4)),
                              _clear_faces(world, points, north, north_paths, (AIR_CELL_M / 4, 0, 0)),
                              _clear_faces(world, points, up, up_paths, (AIR_CELL_M / 4, 0, 0)))
        return grid.faces

    def _flow(self, grid, direction):
        x, y, z = np.moveaxis(grid.points, -1, 0)
        ux, uz = direction
        left = np.zeros(SHAPE, dtype=bool)
        right = np.zeros(SHAPE, dtype=bool)
        lee = np.zeros(SHAPE, dtype=bool)
        front = np.zeros(SHAPE)
        for _, (cx, cy, cz), (hx, hy, hz) in grid.blockers:
            if hy < 1.0:
                continue
            parallel = (x - cx) * ux + (z - cz) * uz
            lateral = -(x - cx) * uz + (z - cz) * ux
            length, width = hx * abs(ux) + hz * abs(uz), hx * abs(uz) + hz * abs(ux)
            reaches = (y >= cy - hy) & (y <= cy + hy)
            shadow = reaches & (abs(lateral) <= width) & (parallel >= length)
            lee |= shadow & (parallel <= length + 8 * hy)
            approach = reaches & (abs(lateral) <= width) & (parallel <= -length)
            front = np.where(approach & (parallel >= -length - 1.6 * hy),
                             np.where(lateral < 0, -1.0, 1.0), front)
            corridor = reaches & (abs(parallel) <= length) & (length >= 1.5 * width)
            left |= corridor & (lateral > width) & (lateral <= width + 16)
            right |= corridor & (lateral < -width) & (lateral >= -width - 16)
        if grid.relief > 2.0:
            ground = y[1] - AIR_LEVEL_HEIGHTS[1]
            count = np.searchsorted(TERRAIN_SAMPLES[:, 0, 0], 4 * grid.relief, side='right')
            distances = TERRAIN_SAMPLES[:count]
            upstream, banks = _flow_samples(direction)
            elevation = grid.terrain(upstream, ground, count)
            lee |= np.any((elevation[:, None] - y >= 2) &
                          (distances <= 4 * (elevation - ground))[:, None], axis=0)
            ahead, bank_left, bank_right = grid.terrain(banks, ground)
            left |= bank_left - y >= 5
            right |= bank_right - y >= 5
            front = np.where(ahead - y >= 2, np.where(bank_left > bank_right, -1.0, 1.0), front)
        multiplier = np.where(lee, 0.20, np.where(left & right, 1.35, 1.0))
        multiplier[0] = 1.0
        front[0] = 0.0
        return multiplier, front

    def at(self, world, coord, direction, tilt):
        grid = self.grids[coord]
        if not grid.blockers and grid.relief <= 2.0:
            return OPEN_AIR
        key = direction, tilt
        if key not in grid.effects:
            angle = direction * tau / 24
            ux, uz = cos(angle), sin(angle)
            direct = grid.effects.get('direct')
            if direct is None:
                direct = grid.effects['direct'] = self._roof_ray(world, grid, (0.0, 24.0, 0.0))
            toward_wind = (self._roof_ray(world, grid, (-tilt * ux, 24.0, -tilt * uz))
                           if tilt else direct)
            cover = 0.5 * (direct.astype(float) + toward_wind)
            flow = grid.effects.get(direction)
            if flow is None:
                flow = grid.effects[direction] = self._flow(grid, (ux, uz))
            if len(grid.effects) > 100:
                grid.effects = {'direct': direct, direction: flow}
            grid.effects[key] = (cover, *flow)
        return grid.effects[key]


def _near_chunk(coord, box):
    _, (x, _, z), (hx, hy, hz) = box
    margin = max(24.0, hx + hz + 8 * hy + 16)
    west, south = coord[0] * CHUNK_SIZE_M, coord[1] * CHUNK_SIZE_M
    return (west - margin <= x <= west + CHUNK_SIZE_M + margin and
            south - margin <= z <= south + CHUNK_SIZE_M + margin)


def _box_candidates(blockers, starts, ends):
    candidates = np.zeros(SHAPE, dtype=bool)
    if blockers:
        low, high = np.minimum(starts, ends), np.maximum(starts, ends)
        for _, center, half in blockers:
            center, half = np.asarray(center), np.asarray(half)
            candidates |= np.all((high >= center - half) & (low <= center + half), axis=-1)
    return candidates


def _clear_faces(world, starts, ends, candidates, crosswise):
    usable = np.ones(SHAPE, dtype=bool)
    crosswise = np.asarray(crosswise)
    for index in zip(*np.nonzero(candidates)):
        start, end = starts[index], ends[index]
        if not line_blocked(world, tuple(start), tuple(end)):
            continue
        # A point obstacle can hit the central ray while leaving the cell face open.
        usable[index] = any(not line_blocked(world, tuple(start + offset), tuple(end + offset))
                            for offset in (crosswise, -crosswise))
    return usable


EXPOSED = np.zeros((4, 1, 1))
EXPOSED[0] = 1.0
OPEN_AIR = (EXPOSED, 1.0, 0.0)


def geometry_for(world):
    cache = world.environment_cache
    if 'air_geometry' not in cache:
        cache['air_geometry'] = AirGeometry()
    return cache['air_geometry']


def air_weights(world, position):
    x, _, z = position
    fx, fz = (x - AIR_CELL_M / 2) / AIR_CELL_M, (z - AIR_CELL_M / 2) / AIR_CELL_M
    ix, iz = floor(fx), floor(fz)
    fx, fz = fx - ix, fz - iz
    local, layer, row, col = world.ambient_cell(position)
    weights = []
    for dx, wx in enumerate((1 - fx, fx)):
        for dz, wz in enumerate((1 - fz, fz)):
            weight = wx * wz
            if weight <= 0:
                continue
            gx, gz = ix + dx, iz + dz
            coord = chunk_at(gx * AIR_CELL_M, gz * AIR_CELL_M)
            chunk = world.chunks.get(coord)
            if chunk is None:
                weights.append((local, layer, row, col, weight))
            else:
                weights.append((chunk, layer, gz % AIR_CELLS, gx % AIR_CELLS, weight))
    return weights
