from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING

import numpy as np

from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.units import ChunkCoord, Position
from worldmodel.schema.world_state import (
    ZERO_VECTOR, ChunkState, Entity, Weather, WorldKey, WorldState, finite_number, vector3,
)

if TYPE_CHECKING:
    from worldmodel.schema.cultivation_ledger import CultivationStep
    from worldmodel.schema.ledger import WorldRecords


def coordinate(value: object) -> ChunkCoord:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError("expected two integer chunk coordinates")
    if any(type(component) is not int for component in value):
        raise ValueError("chunk coordinates must be integers")
    return value[0], value[1]


@dataclass(frozen=True, slots=True)
class Action:
    kind: str
    target: str = ""
    vector: Position = ZERO_VECTOR
    position: Position | None = None
    amount: float = 0.
    region: ChunkCoord | None = None
    source: str = ""
    duration: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not self.kind:
            raise ValueError("action kind is required")
        if not isinstance(self.target, str) or not isinstance(self.source, str):
            raise ValueError("action target and source must be strings")
        if not finite_number(self.amount) or type(self.duration) is not int or not 0 <= self.duration <= 2**31:
            raise ValueError("invalid action amount or duration")
        object.__setattr__(self, "vector", vector3(self.vector))
        if self.position is not None:
            object.__setattr__(self, "position", vector3(self.position))
        if self.region is not None:
            object.__setattr__(self, "region", coordinate(self.region))


@dataclass(frozen=True, slots=True)
class Event:
    tick: int
    kind: str
    source: str = ""
    target: str = ""
    position: Position = ZERO_VECTOR
    strength: float = 1.
    ttl: int = 0

    @property
    def key(self) -> tuple[int, str, str, str]:
        return self.tick, self.kind, self.source, self.target


@dataclass(frozen=True, slots=True)
class PriorEntity:
    pos: Position
    burning: bool
    integrity: float
    char_level: float
    wetness: float
    temp: float
    stance: str

    @classmethod
    def capture(cls, entity: Entity) -> PriorEntity:
        return cls(entity.pos, entity.burning, entity.integrity, entity.char_level,
                   entity.wetness, entity.temp, entity.stance)


@dataclass(slots=True)
class StepContext:
    actions: tuple[Action, ...] = ()
    heat: dict[str, float] = field(default_factory=dict)
    heat_sources: dict[str, list[float]] = field(default_factory=dict)
    impacts: dict[str, float] = field(default_factory=dict)
    collision_impulses: dict[str, float] = field(default_factory=dict)
    immersed: dict[str, float] = field(default_factory=dict)
    lightning: list[Position] = field(default_factory=list)
    drafts: list[Event] = field(default_factory=list)
    previous: dict[str, PriorEntity] = field(default_factory=dict)
    terrain_changes: set[ChunkCoord] = field(default_factory=set)
    incoming_water: list[tuple[Position, float]] = field(default_factory=list)
    records: WorldRecords | None = None
    events: list[Event] = field(default_factory=list)
    replaying: bool = False
    cultivation_step: CultivationStep | None = None
    released_from: dict[str, ChunkCoord] = field(default_factory=dict)
    replay_boundary_reads: set[tuple[str, ChunkCoord]] | None = None
    render_window: set[ChunkCoord] | None = None


def action_from_dict(data: dict) -> Action:
    if not isinstance(data, dict):
        raise ValueError("action must be an object")
    return Action(**data)


def event_from_dict(data: dict) -> Event:
    return Event(**{**data, "position": vector3(data["position"])})


def entity_from_dict(data: dict) -> Entity:
    entity = Entity(**data)
    entity.validate()
    return entity


def weather_from_dict(data: dict) -> Weather:
    values = dict(data)
    values["wind"] = vector3(values["wind"])
    values["wind_target"] = vector3(values["wind_target"])
    values["wind_sources"] = {
        source: (vector3(value[0]), value[1]) for source, value in values["wind_sources"].items()
    }
    return Weather(**values)


_CHUNK_GRIDS = (
    "height", "water_depth", "water_flow", "ice", "soil_wetness", "water_temp", "wind",
    "rain", "storm", "temp", "humidity", "fog", "smoke", "light", "roof",
)


def chunk_to_dict(chunk: ChunkState) -> dict:
    data = {
        "coord": chunk.coord,
        "surface_material": chunk.surface_material,
        "base_temp": chunk.base_temp,
        "base_humidity": chunk.base_humidity,
    }
    for name in _CHUNK_GRIDS:
        array = getattr(chunk, name)
        first = float(array.flat[0])
        data[name] = first if np.all(array == first) else array.tolist()
    return data


def chunk_from_dict(data: dict, world: WorldState) -> ChunkState:
    chunk = world.make_chunk(coordinate(data["coord"]))
    for name in ("base_temp", "base_humidity", "surface_material"):
        setattr(chunk, name, data[name])
    for name in _CHUNK_GRIDS:
        target = getattr(chunk, name)
        value = data[name]
        if finite_number(value):
            target.fill(value)
            continue
        array = np.asarray(value, dtype=float)
        if array.shape != target.shape or not np.isfinite(array).all():
            raise ValueError(f"invalid field grid: {name}")
        target[:] = array
    return chunk


def world_to_dict(world: WorldState) -> dict:
    data = {
        "key": asdict(world.key),
        "flat_ground": world.flat_ground,
        "tick": world.tick,
        "day_ticks": world.day_ticks,
        "weather": asdict(world.weather),
        "local_weather": [[coord, asdict(value)] for coord, value in world.local_weather.items()],
        "chunks": [chunk_to_dict(c) for c in world.chunks.values()],
        "entities": [asdict(entity) for entity in world.entities.values()],
    }
    if world.cultivation_field is not None:
        data["cultivation_field"] = world.cultivation_field.to_dict()
    if world.cultivation_practice is not None:
        data["cultivation_practice"] = world.cultivation_practice.to_dict()
    if world.cultivation_runtime is not None:
        data["cultivation_runtime"] = world.cultivation_runtime.to_dict(world)
    return data


def world_from_dict(data: dict, *, generator=None) -> WorldState:
    world = WorldState(WorldKey(**data["key"]), data["flat_ground"], generator=generator)
    tick, day_ticks = data["tick"], data["day_ticks"]
    if type(tick) is not int or type(day_ticks) is not int or tick < 0 or day_ticks <= 0:
        raise ValueError("invalid world clock")
    world.tick, world.day_ticks = tick, day_ticks
    if "cultivation_field" in data:
        world.cultivation_field = CultivationField.from_dict(data["cultivation_field"])
    if "cultivation_practice" in data:
        world.cultivation_practice = CultivationPractice.from_dict(data["cultivation_practice"])
    if "cultivation_runtime" in data:
        from worldmodel.sim.m2_runtime import CultivationRuntime

        world.cultivation_runtime = CultivationRuntime.from_dict(world, data["cultivation_runtime"], saved=True)
    world.weather = weather_from_dict(data["weather"])
    world.local_weather = {coordinate(key): weather_from_dict(value) for key, value in data["local_weather"]}
    for entry in data["chunks"]:
        chunk = chunk_from_dict(entry, world)
        if chunk.coord in world.chunks:
            raise ValueError(f"duplicate chunk in save: {chunk.coord}")
        world.chunks[chunk.coord] = chunk
    for entry in data["entities"]:
        entity = entity_from_dict(entry)
        if entity.id in world.entities:
            raise ValueError(f"duplicate entity in save: {entity.id}")
        world.entities[entity.id] = entity
    return world
