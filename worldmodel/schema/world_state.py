from collections import OrderedDict
from collections.abc import Callable, Collection
from copy import deepcopy
from dataclasses import dataclass, field
from functools import lru_cache
from math import floor, hypot, isfinite
from typing import TYPE_CHECKING

import numpy as np
from numpy.typing import NDArray

from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import (
    AIR_CELLS, AIR_CELL_M, AIR_LAYERS, AIR_LEVEL_HEIGHTS, CHUNK_SIZE_M, DAY_TICKS,
    SURFACE_CELLS, SURFACE_CELL_M, ChunkCoord, Position, chunk_at,
)

if TYPE_CHECKING:
    from worldmodel.sim.m2_magic import MagicState
    from worldmodel.sim.m2_runtime import CultivationRuntime
    from worldmodel.sim.m2_sea_weather import SeaWeather


GENERATOR_VERSION = 2

type PlanarPoint = tuple[float, float]
type SurfaceGrid = NDArray[np.float64]


@lru_cache(maxsize=2048, typed=True)
def _interpolation_cells(x: float, z: float, spacing: int):
    cells = CHUNK_SIZE_M // spacing
    grid_x, grid_z = x / spacing - .5, z / spacing - .5
    ix, iz = floor(grid_x), floor(grid_z)
    u, v = grid_x - ix, grid_z - iz
    entries = []
    for dx, dz, weight in ((0, 0, (1-u)*(1-v)), (1, 0, u*(1-v)), (0, 1, (1-u)*v), (1, 1, u*v)):
        if weight:
            cx, local_x = divmod(ix + dx, cells)
            cz, local_z = divmod(iz + dz, cells)
            entries.append(((cx, cz), local_z, local_x, weight))
    return tuple(entries)


@dataclass(frozen=True, slots=True)
class WorldKey:
    seed: int
    generator_version: int = GENERATOR_VERSION

    def __post_init__(self) -> None:
        if type(self.seed) is not int or not 0 <= self.seed < 2**63:
            raise ValueError("seed must be a non-negative 63-bit integer")
        if type(self.generator_version) is not int or self.generator_version not in (1, GENERATOR_VERSION):
            raise ValueError(f"unsupported generator version: {self.generator_version!r}")


@dataclass(frozen=True, slots=True)
class InitialObject:
    id: str
    kind: str
    position: Position


@dataclass(frozen=True, slots=True, eq=False)
class TerrainChunk:
    coord: ChunkCoord
    height: SurfaceGrid
    water_depth: SurfaceGrid
    river_centerline: tuple[PlanarPoint, ...]
    road_centerline: tuple[PlanarPoint, ...]
    objects: tuple[InitialObject, ...]
    water_flow: SurfaceGrid = field(default_factory=lambda: np.zeros((SURFACE_CELLS, SURFACE_CELLS, 2)))
    biome_weights: SurfaceGrid = field(
        default_factory=lambda: np.full((SURFACE_CELLS + 1, SURFACE_CELLS + 1, 3), 1 / 3)
    )

    initial_ice: SurfaceGrid | None = None
    starter_temperature: float | None = None


ZERO_VECTOR: Position = (0., 0., 0.)
AIR_SHAPE = (AIR_LAYERS, AIR_CELLS, AIR_CELLS)
SURFACE_SHAPE = (SURFACE_CELLS, SURFACE_CELLS)
_PASSIVE_CACHE_SIZE = 32


def finite_number(value: object) -> bool:
    return type(value) in (int, float) and abs(value) <= 2**53 and isfinite(value)


def vector3(value: object) -> Position:
    if not isinstance(value, (tuple, list)) or len(value) != 3 or not all(map(finite_number, value)):
        raise ValueError("expected three finite coordinates within ±2**53")
    return tuple(map(float, value))


def air_layer(relative_height: float) -> int:
    if relative_height < 0:
        return 0
    if relative_height <= 4:
        return 1
    return 2 if relative_height < 300 else 3


@dataclass(slots=True)
class Weather:
    rain: float = 0.
    storm: float = 0.
    wind: Position = ZERO_VECTOR
    rain_target: float = 0.
    storm_target: float = 0.
    wind_target: Position = ZERO_VECTOR
    wind_until: int = 0
    weather_until: int | None = None
    wind_sources: dict[str, tuple[Position, int]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Surface:
    height: float
    normal: Position
    water_depth: float
    water_flow: PlanarPoint
    ice: float
    wetness: float
    material: str


@dataclass(frozen=True, slots=True)
class Ambient:
    wind: Position = ZERO_VECTOR
    rain: float = 0.
    storm: float = 0.
    temp: float = 20.
    humidity: float = .4
    fog: float = 0.
    smoke: float = 0.
    light: float = 1.
    roof: float = 0.


@dataclass(slots=True)
class Entity:
    id: str
    material: str
    pos: Position
    mass: float = 1.
    half: Position = (.5, .5, .5)
    vel: Position = ZERO_VECTOR
    acc: Position = ZERO_VECTOR
    static: bool = False
    solid: bool = True
    kind: str = "object"
    wetness: float = 0.
    temp: float = 20.
    heat_energy: float = 0.
    fire_intensity: float = 0.
    burning: bool = False
    char_level: float = 0.
    integrity: float = 1.
    support_parent: str | None = None
    container_id: str | None = None
    attached_to: str | None = None
    sealed: bool = False
    stance: str = "ground"
    health: float = 100.
    fuel: float = 1.
    surface_ice: float = 0.
    sword_gliding: bool = False  # 收剑或耗尽灵力后，滑降状态随存档保留。

    def validate(self) -> None:
        if type(self.sword_gliding) is not bool:
            raise ValueError("sword_gliding must be a boolean")
        if not isinstance(self.id, str) or not self.id or self.material not in MATERIALS:
            raise ValueError("entity must have an id and a known material")
        for name in ("pos", "half", "vel", "acc"):
            setattr(self, name, vector3(getattr(self, name)))
        if min(self.half) <= 0 or not finite_number(self.mass) or self.mass <= 0:
            raise ValueError("entity dimensions and mass must be positive")
        for name in ("wetness", "fire_intensity", "char_level", "integrity", "fuel"):
            value = getattr(self, name)
            if not finite_number(value) or not 0 <= value <= 1:
                raise ValueError(f"{name} must be in [0, 1]")
        if MATERIALS[self.material].ignition is None and (self.burning or self.fire_intensity):
            raise ValueError(f"{self.material} cannot burn")
        for name in ("heat_energy", "temp", "health", "surface_ice"):
            if not finite_number(getattr(self, name)):
                raise ValueError(f"{name} must be finite")


@dataclass(slots=True, eq=False)
class ChunkState:
    coord: ChunkCoord
    base_height: SurfaceGrid
    base_water_depth: SurfaceGrid
    height: SurfaceGrid
    water_depth: SurfaceGrid
    water_flow: SurfaceGrid
    base_temp: float = 20.
    base_humidity: float = .4
    surface_material: str = "soil"
    ice: SurfaceGrid = field(default_factory=lambda: np.zeros(SURFACE_SHAPE))
    soil_wetness: SurfaceGrid = field(default_factory=lambda: np.zeros(SURFACE_SHAPE))
    water_temp: SurfaceGrid = field(default_factory=lambda: np.full(SURFACE_SHAPE, 20.))
    wind: SurfaceGrid = field(default_factory=lambda: np.zeros((*AIR_SHAPE, 3)))
    rain: SurfaceGrid = field(default_factory=lambda: np.zeros(AIR_SHAPE))
    storm: SurfaceGrid = field(default_factory=lambda: np.zeros(AIR_SHAPE))
    temp: SurfaceGrid = field(default_factory=lambda: np.full(AIR_SHAPE, 20.))
    humidity: SurfaceGrid = field(default_factory=lambda: np.full(AIR_SHAPE, .4))
    fog: SurfaceGrid = field(default_factory=lambda: np.zeros(AIR_SHAPE))
    smoke: SurfaceGrid = field(default_factory=lambda: np.zeros(AIR_SHAPE))
    light: SurfaceGrid = field(default_factory=lambda: np.ones(AIR_SHAPE))
    roof: SurfaceGrid = field(default_factory=lambda: np.zeros(AIR_SHAPE))
    initial_objects: tuple[InitialObject, ...] = ()

    def ground(self, x: float, z: float) -> tuple[float, Position]:
        gx = min(SURFACE_CELLS, max(0., (x - self.coord[0] * CHUNK_SIZE_M) / SURFACE_CELL_M))
        gz = min(SURFACE_CELLS, max(0., (z - self.coord[1] * CHUNK_SIZE_M) / SURFACE_CELL_M))
        ix, iz = min(int(gx), SURFACE_CELLS - 1), min(int(gz), SURFACE_CELLS - 1)
        u, v = float(gx - ix), float(gz - iz)
        heights = self.height
        a = float(heights[iz, ix])
        b = float(heights[iz, ix + 1])
        c = float(heights[iz + 1, ix])
        d = float(heights[iz + 1, ix + 1])
        rise_x = ((1 - v) * (b - a) + v * (d - c)) / SURFACE_CELL_M
        rise_z = ((1 - u) * (c - a) + u * (d - b)) / SURFACE_CELL_M
        norm = hypot(rise_x, 1., rise_z)
        height = (1 - v) * ((1 - u) * a + u * b) + v * ((1 - u) * c + u * d)
        return height, (-rise_x / norm, 1. / norm, -rise_z / norm)


class WorldState:
    def __init__(self, key: WorldKey, flat_ground: float | None = None, *, generator=None) -> None:
        from worldmodel.chunks.generator_ref import generate_chunk

        if flat_ground is not None and not finite_number(flat_ground):
            raise ValueError("flat_ground must be finite")
        self.key = key
        self.flat_ground = flat_ground
        self.generator = generate_chunk if generator is None else generator
        self.tick = 0
        self.day_ticks = DAY_TICKS
        self.chunks: dict[ChunkCoord, ChunkState] = {}
        self.passive_chunks: OrderedDict[ChunkCoord, ChunkState] = OrderedDict()
        self.passive_snapshot: Callable[[ChunkCoord], ChunkState | None] | None = None
        self.offscreen_coords: Collection[ChunkCoord] = set()
        self.entities: dict[str, Entity] = {}
        self.weather = Weather()
        self.local_weather: dict[ChunkCoord, Weather] = {}
        self.environment_cache: dict = {}
        self.tiered_active: bool = False
        self.cultivation_field: CultivationField | None = None
        self.cultivation_practice: CultivationPractice | None = None
        self.cultivation_runtime: CultivationRuntime | None = None
        self.sea_weather: SeaWeather | None = None
        self.magic_state: MagicState | None = None

    def scheduled_chunks(self, *, near_radius: int = 1, outer_stride: int = 6) -> list[ChunkCoord]:
        """近景 3×3 与存在活动事件/实体的区块按 24Hz 全算，其余外圈中景区按 4Hz 错峰轮询。"""
        if not self.tiered_active or len(self.chunks) <= (2 * near_radius + 1) ** 2:
            return sorted(self.chunks)
        player = self.entities.get("player")
        if player is None:
            return sorted(self.chunks)
        pcx, pcz = chunk_at(player.pos[0], player.pos[2])
        urgent = set(self.local_weather)
        if self.sea_weather is not None:
            urgent.update(self.sea_weather.required_coords(self.tick, self.chunks))
        for entity in self.entities.values():
            if not entity.static or entity.burning:
                urgent.add(chunk_at(entity.pos[0], entity.pos[2]))
        tick = self.tick
        selected = []
        for coord in sorted(self.chunks):
            cx, cz = coord
            if (max(abs(cx - pcx), abs(cz - pcz)) <= near_radius
                    or coord in urgent
                    or ((cx * 7 + cz * 13 + tick) % outer_stride) == 0):
                selected.append(coord)
        return selected

    def make_chunk(self, coord: ChunkCoord) -> ChunkState:
        return self._build_chunk(coord)[0]

    def _build_chunk(self, coord: ChunkCoord, terrain: TerrainChunk | None = None) -> tuple[ChunkState, tuple[InitialObject, ...]]:
        if self.flat_ground is None:
            if terrain is None:
                terrain = self.generator(self.key, coord)
            if terrain.coord != coord:
                raise ValueError("terrain coordinate does not match requested chunk")
            height, water, flow = terrain.height, terrain.water_depth, terrain.water_flow
            objects = terrain.objects
        else:
            height = np.full((SURFACE_CELLS + 1, SURFACE_CELLS + 1), self.flat_ground, dtype=float)
            water = np.zeros(SURFACE_SHAPE)
            flow = np.zeros((*SURFACE_SHAPE, 2))
            objects = ()
        chunk = ChunkState(
            coord, height.copy(), water.copy(), height.copy(), water.copy(), flow.copy(),
            initial_objects=objects,
        )
        if terrain is not None and self.flat_ground is None and terrain.initial_ice is not None:
            chunk.ice[:] = terrain.initial_ice
        if self.flat_ground is None and self.key.generator_version >= 2:
            from worldmodel.chunks.macro_map import macro_climate

            x, z = coord
            climate = macro_climate(self.key, (x + .5) * CHUNK_SIZE_M, (z + .5) * CHUNK_SIZE_M)
            chunk.base_temp = climate.temperature_c
            chunk.base_humidity = climate.humidity
            chunk.temp.fill(chunk.base_temp)
            chunk.water_temp.fill(chunk.base_temp)
            chunk.humidity.fill(chunk.base_humidity)
        if terrain is not None and self.flat_ground is None and terrain.starter_temperature is not None:
            chunk.base_temp = terrain.starter_temperature
            chunk.temp.fill(chunk.base_temp)
            chunk.water_temp.fill(chunk.base_temp)
        return chunk, objects

    def chunk(self, coord: ChunkCoord, *, terrain: TerrainChunk | None = None) -> ChunkState:
        if coord in self.chunks:
            return self.chunks[coord]
        if coord in self.offscreen_coords:
            chunk = self.passive_chunks.get(coord)
            if chunk is not None:
                self.passive_chunks.move_to_end(coord)
                return chunk
            saved = self.passive_snapshot(coord) if self.passive_snapshot is not None else None
            chunk = deepcopy(saved) if saved is not None else self.make_chunk(coord)
            self.remember_passive(chunk)
            return chunk
        chunk, objects = self._build_chunk(coord, terrain)
        self.chunks[coord] = chunk
        for entity in map(self._initial_entity, objects):
            self.entities.setdefault(entity.id, entity)
        return chunk

    def remember_passive(self, chunk: ChunkState) -> None:
        self.passive_chunks[chunk.coord] = chunk
        self.passive_chunks.move_to_end(chunk.coord)
        if len(self.passive_chunks) > _PASSIVE_CACHE_SIZE:
            self.passive_chunks.popitem(last=False)

    @staticmethod
    def _initial_entity(obj: InitialObject) -> Entity:
        x, y, z = obj.position
        if obj.kind == "pine":
            return Entity(obj.id, "live_wood", (x, y + 2.35, z), mass=145., half=(.31, 2.35, .31),
                          static=True, kind=obj.kind)
        if obj.kind == "crate":
            return Entity(obj.id, "dry_wood", (x, y + .42, z), mass=25., half=(.42, .42, .42),
                          kind=obj.kind)
        if obj.kind == "rock_fuel":
            parent = obj.id.replace(":rock_fuel:", ":trial_rock:")
            return Entity(obj.id, "dry_wood", (x, y + 1.07, z), mass=2., half=(.43, .07, .43),
                          static=True, attached_to=parent, kind=obj.kind)
        if obj.kind == "shelter_roof":
            return Entity(obj.id, "rock", (x, y + 3.35, z), mass=1700., half=(5.4, .44, 5.4),
                          static=True, kind=obj.kind)
        if obj.kind == "shelter_wall":
            return Entity(obj.id, "rock", (x - 1.15, y + 1.6, z), mass=2100., half=(.65, 2.1, 5.4),
                          static=True, kind=obj.kind)
        return Entity(obj.id, "rock", (x, y + .5, z), mass=800., static=True, kind=obj.kind)

    def initial_entities(self, coord: ChunkCoord) -> dict[str, Entity]:
        if self.flat_ground is not None:
            return {}
        chunk = self.chunks.get(coord)
        objects = chunk.initial_objects if chunk is not None else self.generator(self.key, coord).objects
        return {obj.id: self._initial_entity(obj) for obj in objects}

    def surface_cell(self, x: float, z: float) -> tuple[ChunkState, int, int]:
        cx, cz = chunk_at(x, z)
        ix = min(SURFACE_CELLS - 1, floor((x - cx * CHUNK_SIZE_M) / SURFACE_CELL_M))
        iz = min(SURFACE_CELLS - 1, floor((z - cz * CHUNK_SIZE_M) / SURFACE_CELL_M))
        return self.chunk((cx, cz)), iz, ix

    def surface(self, x: float, z: float) -> Surface:
        chunk, row, col = self.surface_cell(x, z)
        height, normal = chunk.ground(x, z)
        fx = fz = depth = ice = wetness = 0.0
        for c, r, i, f in self._field_samples(chunk, row, col, x, z, SURFACE_CELL_M):
            wf = c.water_flow[r, i]
            fx += f * float(wf[0])
            fz += f * float(wf[1])
            depth += f * float(c.water_depth[r, i])
            ice += f * float(c.ice[r, i])
            wetness += f * float(c.soil_wetness[r, i])
        return Surface(height, normal, depth, (fx, fz), ice, wetness, chunk.surface_material)

    def _field_samples(
        self, chunk: ChunkState, row: int, col: int, x: float, z: float, spacing: int,
        *, allow_passive: bool = True,
    ):
        # 只复用格点权重。每次都取此刻驻留或离屏的区块，跨区后可立即读到新值。
        for coord, local_z, local_x, factor in _interpolation_cells(x, z, spacing):
            peer = self.chunks.get(coord)
            if peer is None and allow_passive:
                peer = self.passive_chunks.get(coord)
            if peer is None:
                peer, local_z, local_x = chunk, row, col
            yield peer, local_z, local_x, factor

    def _ambient_location(self, position: Position, *, ground_height=None) -> tuple[ChunkState, int, int, int, float]:
        x, y, z = position
        cx, cz = chunk_at(x, z)
        chunk = self.chunk((cx, cz))
        ground = chunk.ground(x, z)[0] if ground_height is None else ground_height
        ix = min(AIR_CELLS - 1, floor((x - cx * CHUNK_SIZE_M) / AIR_CELL_M))
        iz = min(AIR_CELLS - 1, floor((z - cz * CHUNK_SIZE_M) / AIR_CELL_M))
        relative_height = y - ground
        return chunk, air_layer(relative_height), iz, ix, relative_height

    def ambient_cell(self, position: Position) -> tuple[ChunkState, int, int, int]:
        chunk, layer, row, col, _ = self._ambient_location(position)
        return chunk, layer, row, col

    def _air_samples(self, position):
        chunk, layer, row, col, relative_height = self._ambient_location(position)
        x, _, z = position
        samples = tuple(
            (peer, (layer, row, col), factor)
            for peer, row, col, factor in self._field_samples(chunk, row, col, x, z, AIR_CELL_M, allow_passive=False)
        )
        return samples, layer, relative_height, float(chunk.roof[layer, row, col])

    @staticmethod
    def _wind_samples(samples):
        return tuple(float(sum(factor * chunk.wind[index][axis] for chunk, index, factor in samples))
                     for axis in range(3))

    def wind_at(self, position: Position, *, ground_height=None) -> Position:
        chunk, layer, row, col, _ = self._ambient_location(position, ground_height=ground_height)
        x, _, z = position
        wx = wy = wz = 0.0
        for peer, r, c, factor in self._field_samples(chunk, row, col, x, z, AIR_CELL_M, allow_passive=False):
            w = peer.wind[layer, r, c]
            wx += factor * float(w[0])
            wy += factor * float(w[1])
            wz += factor * float(w[2])
        return (wx, wy, wz)

    def ambient_with_roof(self, position: Position) -> tuple[Ambient, float]:
        chunk, layer, row, col, relative_height = self._ambient_location(position)
        x, _, z = position
        wx = wy = wz = 0.0
        rain = storm = temp = humidity = fog = smoke = light = roof = 0.0
        for peer, r, c, factor in self._field_samples(chunk, row, col, x, z, AIR_CELL_M, allow_passive=False):
            w = peer.wind[layer, r, c]
            wx += factor * float(w[0])
            wy += factor * float(w[1])
            wz += factor * float(w[2])
            rain += factor * float(peer.rain[layer, r, c])
            storm += factor * float(peer.storm[layer, r, c])
            temp += factor * float(peer.temp[layer, r, c])
            humidity += factor * float(peer.humidity[layer, r, c])
            fog += factor * float(peer.fog[layer, r, c])
            smoke += factor * float(peer.smoke[layer, r, c])
            light += factor * float(peer.light[layer, r, c])
            roof += factor * float(peer.roof[layer, r, c])
        difference = relative_height - AIR_LEVEL_HEIGHTS[layer]
        temp -= .006 * difference * (1 - .8 * roof)
        return Ambient((wx, wy, wz), rain, storm, temp, humidity, fog, smoke, light, roof), float(chunk.roof[layer, row, col])

    def ambient(self, position: Position) -> Ambient:
        return self.ambient_with_roof(position)[0]

    def add(self, entity: Entity) -> None:
        entity.validate()
        if entity.id in self.entities:
            raise ValueError(f"duplicate entity: {entity.id}")
        x, _, z = entity.pos
        self.chunk(chunk_at(x, z))
        self.entities[entity.id] = entity
