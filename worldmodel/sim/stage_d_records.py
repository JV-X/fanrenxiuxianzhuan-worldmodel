from dataclasses import asdict, replace
from math import hypot

import numpy as np

from worldmodel.schema.ledger import Crossing, EntityRender, WorldRecords
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Event, PriorEntity, StepContext
from worldmodel.schema.units import TICK_RATE, chunk_at
from worldmodel.schema.world_state import Entity, WorldState


_TTL = {
    'lightning': int(.25 * TICK_RATE),
    'splash': int(.8 * TICK_RATE),
    'steam': 3 * TICK_RATE,
    'dust': 2 * TICK_RATE,
}


def _unit(value: float) -> float:
    return min(1., max(0., value))


def render_entity(world: WorldState, entity: Entity) -> EntityRender:
    x, y, z = entity.pos
    surface = world.surface(x, z)
    wind = world.wind_at(entity.pos, ground_height=surface.height)
    ignition = MATERIALS[entity.material].ignition
    near_ignition = 0.0
    if ignition is not None and not entity.burning and entity.integrity > 0:
        near_ignition = _unit((entity.temp - .72 * ignition) / (.28 * ignition))
    flame = _unit(entity.fire_intensity) if entity.burning else 0.0
    wetness = _unit(entity.wetness)
    above_water = y - entity.half[1] - surface.height - surface.water_depth
    wake = 0.0
    if entity.stance == 'flying' and surface.water_depth > 0 and -.3 <= above_water < 1.5:
        wake = _unit(hypot(entity.vel[0], entity.vel[2]) / 20.) * _unit(1. - above_water / 1.5)
    return EntityRender(
        wetness=wetness,
        darkening=.45 * wetness,
        wet_highlight=wetness,
        drips=_unit((wetness - .55) / .45),
        white_smoke=near_ignition,
        heat_distortion=max(near_ignition, flame),
        flame=flame,
        black_smoke=flame,
        firelight=flame,
        char_level=_unit(entity.char_level),
        frost=_unit(max(entity.surface_ice, surface.ice if y - entity.half[1] < surface.height + 1. else 0.)),
        wind=wind,
        water_flow=tuple(map(float, surface.water_flow)),
        acceleration=entity.acc,
        wake=wake,
    )


def _edge_events(tick: int, entity: Entity, before: PriorEntity, *, burned_out: bool) -> list[Event]:
    events = []

    def emit(kind: str, strength: float = 1.) -> None:
        events.append(Event(tick, kind, entity.id, entity.id, entity.pos, strength))

    if entity.burning and not before.burning:
        emit('ignition', entity.fire_intensity)
    if before.burning and not entity.burning:
        emit('extinguish')
        if entity.wetness >= .35 and entity.wetness > before.wetness:
            emit('steam', entity.wetness)
    if before.integrity > 0. and entity.integrity <= 0. and not burned_out:
        emit('fracture')
        if entity.char_level < .95:
            emit('dust')
    return events


def _remember_entity(records: WorldRecords, entity: Entity, before: PriorEntity) -> None:
    delta = {
        name: getattr(entity, name)
        for name in ('pos', 'integrity', 'char_level')
        if getattr(entity, name) != getattr(before, name)
    }
    if before.integrity > 0. and entity.integrity <= 0.:
        delta.update({'solid': entity.solid, 'static': entity.static, 'kind': entity.kind})
    if delta:
        records.entity_deltas.setdefault(entity.id, {}).update(delta)


def _remember_terrain(world: WorldState, ctx: StepContext, records: WorldRecords) -> None:
    for coord in sorted(ctx.terrain_changes):
        chunk = world.chunks.get(coord)
        if chunk is None:
            continue
        changed = np.argwhere(chunk.height != chunk.base_height)
        if changed.size:
            records.terrain_deltas[coord] = {
                (int(row), int(col)): float(chunk.height[row, col]) for row, col in changed
            }
        else:
            records.terrain_deltas.pop(coord, None)


def _follows_player(world: WorldState, entity: Entity) -> bool:
    visited = set()
    while entity is not None and entity.id not in visited:
        if entity.kind == 'player':
            return True
        visited.add(entity.id)
        entity = world.entities.get(entity.attached_to or entity.container_id)
    return False


def _release_region(world: WorldState, entity: Entity, released: dict):
    visited = set()
    while entity is not None and entity.id not in visited:
        if entity.id in released:
            return released[entity.id]
        visited.add(entity.id)
        entity = world.entities.get(entity.attached_to or entity.container_id)
    return None


def step(world: WorldState, ctx: StepContext) -> None:
    records = ctx.records if ctx.records is not None else WorldRecords()
    records.expire(world.tick)
    _remember_terrain(world, ctx, records)
    drafts = list(ctx.drafts)
    burned_out = {event.target for event in drafts if event.kind == 'burnout' and event.tick == world.tick}
    drafts.extend(replace(event, kind='splash', ttl=0) for event in ctx.drafts if event.kind == 'water_entry')
    transfers = []
    render = {}
    scheduled = set(world.scheduled_chunks()) if world.tiered_active else None

    for entity_id in sorted(world.entities):
        entity = world.entities[entity_id]
        before = ctx.previous.get(entity_id)
        new_region = chunk_at(entity.pos[0], entity.pos[2])
        if before is None and entity.kind != 'player':
            records.entity_deltas[entity_id] = {'entity': asdict(entity)}
        if before is not None:
            if entity.kind != 'player':
                _remember_entity(records, entity, before)
            drafts.extend(_edge_events(world.tick, entity, before, burned_out=entity_id in burned_out))
            old_region = chunk_at(before.pos[0], before.pos[2])
            if ctx.released_from:
                old_region = _release_region(world, entity, ctx.released_from) or old_region
            if (
                old_region != new_region and (ctx.replaying or new_region in world.offscreen_coords)
                and not _follows_player(world, entity)
            ):
                records.record_crossing(Crossing(
                    world.tick, 'entity', old_region, new_region, entity.pos, 1.,
                    entity_id, entity_id, replace(entity),
                ))
                if new_region in world.offscreen_coords:
                    transfers.append(entity_id)
                    continue
        if ctx.replaying:
            continue
        if (ctx.render_window is not None and new_region not in ctx.render_window and entity.kind != 'player'
                and not ((entity.attached_to or entity.container_id) and _follows_player(world, entity))):
            # 水网保留远处实体用于结算。玩家能看到该区时，快照会读取当时的表现。
            continue
        if (scheduled is not None and entity.static and entity.kind != 'player' and before is not None
                and not entity.burning and entity.wetness == before.wetness
                and entity.char_level == before.char_level and entity.integrity == before.integrity
                and entity.pos == before.pos and new_region not in scheduled and entity_id in records.render):
            render[entity_id] = records.render[entity_id]
        else:
            render[entity_id] = render_entity(world, entity)

    for entity_id in transfers:
        del world.entities[entity_id]
    for entity_id in ctx.previous.keys() - world.entities.keys() - set(transfers):
        records.entity_deltas.setdefault(entity_id, {})['removed'] = True
    if not ctx.replaying:
        records.render = render

    for event in drafts:
        if event.tick != world.tick:
            continue
        if event.kind in _TTL:
            ttl = _TTL[event.kind]
            event = replace(event, ttl=min(event.ttl, ttl) if event.ttl > 0 else ttl)
        if event.ttl >= 0 and records.emit(event):
            ctx.events.append(event)
