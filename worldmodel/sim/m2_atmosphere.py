from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass
from itertools import takewhile
from math import floor, fsum, prod
from weakref import ref

from worldmodel.schema.units import (
    AIR_CELLS, AIR_CELL_M, AIR_LEVEL_HEIGHTS, CHUNK_SIZE_M, DT, SURFACE_CELL_M, ChunkCoord, Position, chunk_at,
)
from worldmodel.schema.world_state import ChunkState, WorldState, air_layer, finite_number, vector3
from worldmodel.sim.geometry import box_contact, subtract


_CHANNELS = ("spirit", "demonic", "malice", "miasma", "ghost", "yin_soul", "yao")
_DEFAULT_SETTLING = {"miasma": (.045, .46), "ghost": (.025, .18)}
_MIN_FLUX = 1e-9
_MAX_CELL = 2**53 // AIR_CELL_M
_BACKGROUND_CACHE_SIZE = 8

type _Cell = tuple[int, int, int]
type _Inventory = dict[tuple[_Cell, str], float]


def _fields(value, label, required=(), optional=()):
    required = set(required)
    if not isinstance(value, dict) or not required <= value.keys() <= required | set(optional):
        raise ValueError(f"invalid atmosphere {label} fields")
    return value


def _array(value, label):
    if not isinstance(value, list):
        raise ValueError(f"atmosphere {label} must be an array")
    return value


def _kind(value):
    if not isinstance(value, str) or value not in _CHANNELS:
        raise ValueError("unknown atmosphere channel")
    return value


def _number(value, label, lower, upper):
    if not finite_number(value) or not lower <= value <= upper:
        raise ValueError(f"atmosphere {label} must be in [{lower}, {upper}]")
    return float(value)


def _tick(value):
    if type(value) is not int or value < 0:
        raise ValueError("atmosphere tick must be a non-negative integer")
    return value


def _cell(value):
    if not isinstance(value, list) or len(value) != 3 or any(type(index) is not int for index in value):
        raise ValueError("invalid atmosphere cell")
    x, layer, z = value
    if max(abs(x), abs(z)) > _MAX_CELL or not 0 <= layer < len(AIR_LEVEL_HEIGHTS):
        raise ValueError("atmosphere cell is out of range")
    return x, layer, z


@dataclass(frozen=True, slots=True)
class _Release:
    start_tick: int
    end_tick: int | None
    kind: str
    position: Position
    amount: float

    @classmethod
    def from_dict(cls, value, *, pulse):
        if pulse:
            data = _fields(value, "pulse", ("kind", "position", "amount", "tick"))
            start, end, amount = _tick(data["tick"]), None, data["amount"]
        else:
            data = _fields(value, "source", ("kind", "position", "strength"), ("start_tick", "end_tick"))
            start = _tick(data.get("start_tick", 1))
            end = _tick(data["end_tick"]) if "end_tick" in data else None
            if end is not None and end <= start:
                raise ValueError("atmosphere source must end after it starts")
            amount = data["strength"]
        return cls(start, end, _kind(data["kind"]), vector3(data["position"]), _number(amount, "release", 0, 1))

    def to_dict(self, *, pulse):
        value = {"kind": self.kind, "position": list(self.position)}
        if pulse:
            return {**value, "tick": self.start_tick, "amount": self.amount}
        value.update(start_tick=self.start_tick, strength=self.amount)
        if self.end_tick is not None:
            value["end_tick"] = self.end_tick
        return value


@dataclass(frozen=True, slots=True)
class _Volume:
    center: Position
    half: Position
    effect: float | dict[str, float]

    @classmethod
    def from_dict(cls, value, *, temperature):
        key = "delta_c" if temperature else "attenuation"
        data = _fields(value, "volume", ("center", "half", key))
        center, half = vector3(data["center"]), vector3(data["half"])
        if min(half) <= 0:
            raise ValueError("atmosphere volume half lengths must be positive")
        if temperature:
            effect = _number(data[key], key, -2**53, 2**53)
        else:
            attenuation = _fields(data[key], key, optional=_CHANNELS)
            effect = {kind: _number(attenuation[kind], key, 0, 1) for kind in sorted(attenuation)}
        return cls(center, half, effect)

    def contains(self, position):
        return all(-half <= value - center < half for value, center, half in zip(position, self.center, self.half))

    def crosses(self, start, end, delta):
        inside_start, inside_end = self.contains(start), self.contains(end)
        if inside_start or inside_end:
            return inside_start != inside_end
        hit = box_contact(start, delta, self.center, self.half, sweep=True)
        return hit is not None and hit.fraction < 1.

    def to_dict(self, key):
        effect = self.effect.copy() if isinstance(self.effect, dict) else self.effect
        return {"center": list(self.center), "half": list(self.half), key: effect}


def _settling(value):
    rates = _DEFAULT_SETTLING.copy()
    for kind, items in _fields(value, "settling", optional=_CHANNELS).items():
        if not isinstance(items, list) or len(items) != 2:
            raise ValueError("atmosphere settling requires dry and rain rates")
        rates[kind] = tuple(_number(item, "settling rate", 0, 1 / DT) for item in items)
    return rates


def _grid_index(cell):
    x, layer, z = cell
    return (x // AIR_CELLS, z // AIR_CELLS), (layer, z % AIR_CELLS, x % AIR_CELLS)


class _WorldAir:
    def __init__(self, world, generated):
        self.world = world
        self.generated = generated
        self.chunks: dict[ChunkCoord, ChunkState] = {}
        self.centers: dict[_Cell, Position] = {}
        self.conditions = {}

    def chunk(self, coord):
        chunk = self.chunks.get(coord)
        if chunk is not None:
            return chunk
        world = self.world
        chunk = world.chunks.get(coord) or world.passive_chunks.get(coord)
        if chunk is None and coord in world.offscreen_coords and world.passive_snapshot is not None:
            chunk = world.passive_snapshot(coord)
        if chunk is None:
            chunk = self.generated.get(coord)
            if chunk is None:
                chunk = self.generated[coord] = world.make_chunk(coord)
            self.generated.move_to_end(coord)
            if len(self.generated) > _BACKGROUND_CACHE_SIZE:
                self.generated.popitem(last=False)
        self.chunks[coord] = chunk
        return chunk

    def locate(self, position):
        x, y, z = position
        ground, _ = self.chunk(chunk_at(x, z)).ground(x, z)
        height = y - ground
        return (floor(x / AIR_CELL_M), air_layer(height), floor(z / AIR_CELL_M)), height

    def grid_height(self, coord, x, z):
        col = (x - coord[0] * CHUNK_SIZE_M) // SURFACE_CELL_M
        row = (z - coord[1] * CHUNK_SIZE_M) // SURFACE_CELL_M
        return float(self.chunk(coord).height[row, col])

    def center(self, cell):
        center = self.centers.get(cell)
        if center is None:
            x, layer, z = cell
            x, z = x * AIR_CELL_M + AIR_CELL_M // 2, z * AIR_CELL_M + AIR_CELL_M // 2
            coord, _ = _grid_index(cell)
            center = self.centers[cell] = (x, self.grid_height(coord, x, z) + AIR_LEVEL_HEIGHTS[layer], z)
        return center

    def weather(self, cell):
        cached = self.conditions.get(cell)
        if cached is not None:
            return cached
        coord, index = _grid_index(cell)
        chunk = self.world.chunks.get(coord)
        if chunk is not None:
            weather = chunk.wind[index], float(chunk.rain[index]), float(chunk.humidity[index])
        else:
            background = self.world.local_weather.get(coord, self.world.weather)
            humidity = self.chunk(coord).base_humidity + .61 * background.rain
            weather = background.wind, background.rain, min(1., humidity)
        self.conditions[cell] = weather
        return weather

    def terrain_blocks(self, origin, destination):
        if origin[1] != destination[1]:
            return min(origin[1], destination[1]) == 0
        if origin[1] == 0:
            return False
        start, end = self.center(origin), self.center(destination)
        x, z = (start[0] + end[0]) // 2, (start[2] + end[2]) // 2
        y = (start[1] + end[1]) / 2
        first, _ = _grid_index(origin)
        second, _ = _grid_index(destination)
        # An axial 8 m step crosses just one 4 m heightfield vertex between the air centers.
        return self.grid_height(first, x, z) > y or (first != second and self.grid_height(second, x, z) > y)


class Atmosphere:
    """Sparse, per-channel M2 air inventory at M1's global grid coordinates."""

    def __init__(self, sources, pulses, barriers, temperatures, settling, cells, last_tick):
        self._sources = sources
        self._pulses = deque(pulses)
        self._barriers = barriers
        self._temperatures = temperatures
        self._settling = settling
        self._cells: _Inventory = cells
        self._last_tick = last_tick
        self._background_owner = None
        self._background = OrderedDict()
        self._outgoing_candidate = None

    @classmethod
    def from_dict(cls, data: object) -> "Atmosphere":
        value = _fields(data, "state", optional=(
            "sources", "pulses", "barriers", "temperature_zones", "settling", "cells", "last_tick",
        ))
        sources = tuple(_Release.from_dict(item, pulse=False) for item in _array(value.get("sources", []), "sources"))
        pulses = sorted((_Release.from_dict(item, pulse=True) for item in _array(value.get("pulses", []), "pulses")),
                        key=lambda pulse: pulse.start_tick)
        barriers = tuple(_Volume.from_dict(item, temperature=False) for item in _array(value.get("barriers", []), "barriers"))
        temperatures = tuple(_Volume.from_dict(item, temperature=True)
                             for item in _array(value.get("temperature_zones", []), "temperature zones"))
        last_tick = _tick(value["last_tick"]) if "last_tick" in value else -1
        if pulses and pulses[0].start_tick <= last_tick:
            raise ValueError("pending atmosphere pulse belongs to a processed tick")
        cells = {}
        for item in _array(value.get("cells", []), "cells"):
            row = _fields(item, "inventory", ("cell", "kind", "amount"))
            key = _cell(row["cell"]), _kind(row["kind"])
            if key in cells:
                raise ValueError("duplicate atmosphere cell channel")
            cells[key] = _number(row["amount"], "inventory", 0, 1)
        return cls(sources, pulses, barriers, temperatures, _settling(value.get("settling", {})),
                   {key: amount for key, amount in cells.items() if amount}, last_tick)

    def to_dict(self) -> dict:
        data = {
            "sources": [source.to_dict(pulse=False) for source in self._sources],
            "pulses": [pulse.to_dict(pulse=True) for pulse in self._pulses],
            "barriers": [volume.to_dict("attenuation") for volume in self._barriers],
            "temperature_zones": [volume.to_dict("delta_c") for volume in self._temperatures],
            "settling": {kind: list(rates) for kind, rates in sorted(self._settling.items())},
            "cells": [{"cell": list(cell), "kind": kind, "amount": amount}
                      for (cell, kind), amount in sorted(self._cells.items())],
        }
        if self._last_tick >= 0:
            data["last_tick"] = self._last_tick
        return data

    def _air(self, world):
        if self._background_owner is None or self._background_owner() is not world:
            self._background.clear()
            self._background_owner = ref(world)
        return _WorldAir(world, self._background)

    def sample(self, world: WorldState, position: Position) -> dict[str, float]:
        position = vector3(position)
        air = self._air(world)
        x, _, z = position
        coord = chunk_at(x, z)
        cell = None
        if coord in world.chunks:
            ambient = world.ambient(position)
            smoke, temperature = ambient.smoke, ambient.temp
            if self._cells:
                cell, _ = air.locate(position)
        else:
            cell, height = air.locate(position)
            _, index = _grid_index(cell)
            chunk = air.chunk(coord)
            smoke = float(chunk.smoke[index])
            temperature = chunk.base_temp - .006 * height
        bias = fsum(zone.effect for zone in self._temperatures if zone.contains(position))
        sample = {kind: self._cells.get((cell, kind), 0.) for kind in _CHANNELS}
        return {**sample, "smoke": smoke, "temperature_c": min(1200., max(-100., temperature + bias))}

    def set_outgoing_candidate(self, predict=None):
        self._outgoing_candidate = predict

    def _transmission(self, air, origin, destination, kind):
        if air.terrain_blocks(origin, destination):
            return 0.
        if not self._barriers:
            return 1.
        start, end = air.center(origin), air.center(destination)
        delta = subtract(end, start)
        factors = (1 - volume.effect[kind] for volume in self._barriers
                   if kind in volume.effect and volume.crosses(start, end, delta))
        return prod(sorted(factors))

    def step(self, world: WorldState) -> None:
        tick = world.tick
        if tick <= self._last_tick or not (self._cells or self._pulses or self._sources):
            return
        sources = [source for source in self._sources if source.amount and source.start_tick <= tick
                   and (source.end_tick is None or tick < source.end_tick)]
        pulses = list(takewhile(lambda pulse: pulse.start_tick <= tick, self._pulses))
        if not (self._cells or pulses or sources):
            return
        air = self._air(world)
        additions = defaultdict(list)
        for releases, is_pulse in ((pulses, True), (sources, False)):
            for release in releases:
                if not release.amount:
                    continue
                cell, _ = air.locate(release.position)
                amount = release.amount if is_pulse else release.amount * DT
                if not is_pulse and release.kind == "miasma":
                    amount *= air.weather(cell)[2]
                additions[(cell, release.kind)].append(amount)
        inventory = self._cells.copy() if additions else self._cells
        for key, values in additions.items():
            inventory[key] = min(1., fsum((inventory.get(key, 0.), *values)))

        self._cells = self._move_and_settle(air, inventory)
        for _ in pulses:
            self._pulses.popleft()
        self._last_tick = tick

    def _move_and_settle(self, air, inventory):
        offers = defaultdict(list)
        candidate = (self._outgoing_candidate(air, inventory) if self._outgoing_candidate is not None else None)
        for (origin, kind), amount in sorted(inventory.items()):
            if amount < _MIN_FLUX:
                continue
            edges = (_outgoing(origin, air.weather(origin)[0]) if candidate is None
                     else candidate.get((origin, kind), ()))
            for destination, fraction in edges:
                proposed = amount * fraction * self._transmission(air, origin, destination, kind)
                # Below the flux threshold, the inventory stays in its original cell.
                if proposed >= _MIN_FLUX:
                    offers[(destination, kind)].append(((origin, kind), proposed))

        after = inventory.copy()
        for target, incoming in offers.items():
            limit = max(0., 1 - inventory.get(target, 0.))
            accepted = min(1., limit / fsum(value for _, value in incoming))
            for origin, proposed in incoming:
                transferred = proposed * accepted
                after[origin] -= transferred
                after[target] = after.get(target, 0.) + transferred

        for key, amount in after.items():
            cell, kind = key
            dry, rain_rate = self._settling.get(kind, (0., 0.))
            rain = air.weather(cell)[1] if rain_rate else 0.
            settling = min(1., DT * (dry + rain_rate * rain))
            left = max(0., min(1., amount)) * (1 - settling)
            after[key] = 0. if settling and left < _MIN_FLUX else left
        return {key: amount for key, amount in after.items() if amount}


def _outgoing(origin, wind):
    x, layer, z = origin
    wx, wy, wz = map(float, wind)
    edges = []
    if wx:
        edges.append(((x + (1 if wx > 0 else -1), layer, z), abs(wx) * DT / AIR_CELL_M))
    if wz:
        edges.append(((x, layer, z + (1 if wz > 0 else -1)), abs(wz) * DT / AIR_CELL_M))
    if wy:
        neighbor = layer + (1 if wy > 0 else -1)
        if 0 <= neighbor < len(AIR_LEVEL_HEIGHTS):
            gap = abs(AIR_LEVEL_HEIGHTS[neighbor] - AIR_LEVEL_HEIGHTS[layer])
            edges.append(((x, neighbor, z), abs(wy) * DT / gap))
    factor = max(1., fsum(fraction for _, fraction in edges))
    return ((target, fraction / factor) for target, fraction in edges
            if max(abs(target[0]), abs(target[2])) <= _MAX_CELL)
