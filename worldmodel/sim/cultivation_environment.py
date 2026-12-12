"""从当前世界时钟和自然天气计算修仙场采样。"""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from math import cos, floor, fsum, tau

from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.units import AIR_CELL_M, Position, chunk_at
from worldmodel.schema.world_state import WorldState, air_layer


def _spirit_surface_bonus(field: CultivationField, world: WorldState, position: Position) -> float:
    scene = world.cultivation_runtime
    if scene is not None and scene.geography and field.sources:
        from worldmodel.chunks.m2_geography import spirit_surface_bonus_at

        bonus_at = getattr(world.generator, 'spirit_surface_bonus_at', spirit_surface_bonus_at)
        return bonus_at(world.key, position[0], position[2])
    return 0.


def _temporary_sources(world: WorldState):
    if world.magic_state is not None:
        for field in world.magic_state.temporary_fields.values():
            if field.active_at(world.tick):
                yield field.source


def sample_spirit(field: CultivationField, world: WorldState, position: Position) -> float:
    """灵气不依赖月相和屋檐，可从尚未加载的区块取样。"""
    base = field.sample(position, moon_phase=0., rain=0., roof=0.,
                        spirit_surface_bonus=_spirit_surface_bonus(field, world, position),
                        temporary_sources=_temporary_sources(world))["spirit"]
    scene = world.cultivation_runtime
    atmosphere = scene.components.get("atmosphere") if scene is not None else None
    return min(1., base + atmosphere.sample(world, position)["spirit"]) if atmosphere is not None else base


@dataclass(frozen=True, slots=True)
class SpiritDraw:
    position: Position
    supply: float
    demand: float
    absorb: Callable[[float], None]


def allocate_spirit(world: WorldState, draws: Iterable[SpiritDraw]) -> None:
    """同一空气格由所有需求者分用这一拍的灵气。"""
    cells = defaultdict(list)
    terrain = {}
    for draw in draws:
        if draw.demand <= 0.:
            continue
        x, y, z = draw.position
        coord = chunk_at(x, z)
        if coord not in terrain:
            chunk = world.chunks.get(coord) or world.passive_chunks.get(coord)
            if chunk is None and world.passive_snapshot is not None:
                chunk = world.passive_snapshot(coord)
            if chunk is None and world.flat_ground is None:
                chunk = world.make_chunk(coord)
            terrain[coord] = chunk
        chunk = terrain[coord]
        ground = chunk.ground(x, z)[0] if chunk is not None else world.flat_ground
        cells[floor(x / AIR_CELL_M), air_layer(y - ground), floor(z / AIR_CELL_M)].append(draw)
    for requests in cells.values():
        total = fsum(draw.demand for draw in requests)
        share = min(1., max(draw.supply for draw in requests) / total)
        for draw in requests:
            draw.absorb(draw.demand * share)


def sample_field(field: CultivationField, world: WorldState, position: Position) -> dict:
    day_phase = (world.tick % world.day_ticks) / world.day_ticks
    moon = 0. if .25 <= day_phase <= .75 else cos(tau * day_phase)
    ambient = world.ambient(position)
    roof = min(1., max(0., ambient.roof))
    open_sky = 1. - roof
    # M1 的局地雨量已被屋檐减弱。先还原露天雨量，再分别应用云量和遮挡。
    exposed_rain = ambient.rain / open_sky if open_sky > 0. else 0.
    cloud = min(1., max(0., exposed_rain, ambient.storm))
    scene = world.cultivation_runtime
    static = field.sample(position, moon_phase=moon, rain=cloud, roof=roof,
                          spirit_surface_bonus=_spirit_surface_bonus(field, world, position),
                          temporary_sources=_temporary_sources(world))
    atmosphere = scene.components.get("atmosphere") if scene is not None else None
    if atmosphere is not None:
        for name, value in atmosphere.sample(world, position).items():
            static[name] = min(1., static[name] + value) if name in static else value
    return static
