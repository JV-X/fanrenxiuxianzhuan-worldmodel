from collections import defaultdict
from collections.abc import Callable, Collection, Iterable
from copy import deepcopy
from dataclasses import replace

import numpy as np

from worldmodel.schema.ledger import Crossing, CrossingKey, OfflineChunk, ReplayNeighbor, WorldRecords
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.units import ChunkCoord, Position, chunk_at
from worldmodel.schema.world_state import ChunkState, Entity, WorldState
from worldmodel.sim.m2_item_custody import admit_arrival, remember_replayed_item_crossing
from worldmodel.sim.stage_c_water import MIN_DEPTH, initialize_streamed_soil_wetness
from worldmodel.sim.stage_d_records import _follows_player, render_entity


def _region(position: Position) -> ChunkCoord:
    return chunk_at(position[0], position[2])


def _neighbors(coord: ChunkCoord):
    for dx in (-1, 0, 1):
        for dz in (-1, 0, 1):
            if dx or dz:
                yield coord[0] + dx, coord[1] + dz


class _ReplayBoundary:
    def __init__(self, replayed: set[ChunkCoord]) -> None:
        self.replayed = replayed

    def __contains__(self, coord: ChunkCoord) -> bool:
        return coord not in self.replayed


def _needs_chunk_snapshot(world: WorldState, chunk: ChunkState) -> bool:
    if (
        not np.array_equal(chunk.height, chunk.base_height)
        or not np.array_equal(chunk.water_depth, chunk.base_water_depth)
        or chunk.ice.any() or chunk.soil_wetness.any() or chunk.smoke.any() or chunk.fog.any()
    ):
        return True
    baseline = world.make_chunk(chunk.coord)
    return (
        chunk.surface_material != baseline.surface_material
        or chunk.base_temp != baseline.base_temp
        or chunk.base_humidity != baseline.base_humidity
        or any(not np.array_equal(getattr(chunk, field), getattr(baseline, field)) for field in (
            'water_temp', 'water_flow', 'wind', 'rain', 'storm', 'temp', 'humidity', 'light', 'roof',
        ))
    )


def _pristine_for_streaming(
    world: WorldState, records: WorldRecords, coord: ChunkCoord, chunk: ChunkState | None,
    entities: dict[str, Entity], initial: dict[str, Entity],
) -> bool:
    if (
        coord in records.influenced_regions or coord in records.terrain_deltas
        or coord in world.local_weather
        or any(peer in world.local_weather for peer in _neighbors(coord))
        or (world.sea_weather is not None and world.sea_weather.intersects(coord))
        or entities.keys() != initial.keys()
    ):
        return False
    if chunk is None:
        return entities == initial
    if (
        chunk.surface_material != 'soil'
        or not np.array_equal(chunk.height, chunk.base_height)
        or np.any(
            (chunk.water_depth != chunk.base_water_depth)
            & ((chunk.water_depth >= MIN_DEPTH) | (chunk.base_water_depth >= MIN_DEPTH))
        )
        or chunk.ice.any() or chunk.smoke.any()
    ):
        return False
    for key, entity in entities.items():
        default = initial[key]
        # Generated rocks change temperature and get wet in ambient weather.
        # Direct water and heat separately mark the affected regions in the ledger.
        if replace(entity, temp=default.temp, heat_energy=default.heat_energy, wetness=default.wetness) != default:
            return False
    return True


def refresh_chunk_weather(
    world: WorldState, coords: Iterable[ChunkCoord], *, initialize=initialize_streamed_soil_wetness,
) -> None:
    """为刚生成的区块投影当前天气。刷新不推进时钟，也不产生事件。"""
    from worldmodel.sim.environment_geometry import geometry_for
    from worldmodel.sim.stage_a_environment import _publish_weather, _sun_and_moon

    coords = tuple(coords)
    if not coords:
        return
    geometry = geometry_for(world)
    geometry.sync(world)
    sun, warmth = _sun_and_moon(world.tick, world.day_ticks)
    for coord in coords:
        chunk = world.chunks[coord]
        _publish_weather(world, geometry, chunk, coord, sun, warmth)
        initialize(chunk)


def _capture_neighbors(world: WorldState, records: WorldRecords, coord: ChunkCoord) -> tuple[ChunkCoord, ...]:
    # 同一步离场的区块可以共享同一份邻区影子。影子只参与回访重算，不替换活动区。
    neighbors = tuple(peer for peer in _neighbors(coord) if peer in world.chunks)
    needed = {peer for peer in neighbors if (world.tick, peer) not in records.replay_neighbors}
    if needed:
        entities = defaultdict(dict)
        player = world.entities.get("player") if records.cultivation is not None else None
        for entity_id, entity in world.entities.items():
            region = _region(player.pos) if player is not None and _follows_player(world, entity) else _region(entity.pos)
            if region in needed:
                entities[region][entity_id] = replace(entity)
        for peer in sorted(needed):
            records.replay_neighbors[world.tick, peer] = ReplayNeighbor(
                deepcopy(world.chunks[peer]), entities[peer], deepcopy(world.local_weather.get(peer)),
            )
    return neighbors


def unload(world: WorldState, records: WorldRecords, coord: ChunkCoord, *, discard_clean: bool = False) -> None:
    if coord in records.offscreen:
        return
    chunk = world.chunks.get(coord)
    physical = {entity_id: entity for entity_id, entity in world.entities.items() if _region(entity.pos) == coord}
    followers = set()
    if records.cultivation is not None:
        followers = {entity_id for entity_id, entity in physical.items() if _follows_player(world, entity)}
    active_entities = {entity_id: entity for entity_id, entity in physical.items() if entity_id not in followers}
    initial = world.initial_entities(coord)
    entities = ({key: entity for key, entity in initial.items() if key not in followers} | active_entities
                if chunk is None else active_entities)
    if discard_clean and not followers and _pristine_for_streaming(world, records, coord, chunk, entities, initial):
        world.chunks.pop(coord, None)
        world.passive_chunks.pop(coord, None)
        for entity_id in active_entities:
            del world.entities[entity_id]
            records.render.pop(entity_id, None)
        return
    unmodified = frozenset(entity_id for entity_id, entity in entities.items() if initial.get(entity_id) == entity)
    removed = frozenset(initial.keys() - entities.keys())
    snapshot = chunk if chunk is not None and _needs_chunk_snapshot(world, chunk) else None
    neighbors = _capture_neighbors(world, records, coord)
    records.offscreen[coord] = OfflineChunk(
        world.tick, deepcopy(world.weather), world.local_weather.pop(coord, None), snapshot,
        entities, unmodified, removed, neighbors, discard_clean,
    )
    world.chunks.pop(coord, None)
    for entity_id in active_entities:
        del world.entities[entity_id]
        records.render.pop(entity_id, None)
    if snapshot is not None:
        world.remember_passive(deepcopy(snapshot))
    else:
        world.passive_chunks.pop(coord, None)
    world.environment_cache.clear()


def _action_applies(action: Action, replayed: set[ChunkCoord], entities: Collection[str]) -> bool:
    if action.kind in {'weather', 'wind'}:
        return action.region is None or action.region in replayed
    if action.region is not None and action.region not in replayed:
        return False
    if action.position is not None and action.kind != 'waypoint':
        return _region(action.position) in replayed
    return action.target in entities or action.source in entities


def _heat_boundaries(boundaries, crossings, actions, replayed, entities):
    known_entities = set(entities)
    for tick in boundaries:
        incoming = crossings.get(tick, ())
        enters_heat = any(event.kind == 'heat' for event, _ in incoming)
        heat_action = any(action.kind in {'fire', 'lightning'} and _action_applies(action, replayed, known_entities)
                          for action in actions.get(tick, ()))
        if enters_heat or heat_action:
            yield tick
        known_entities.update(event.entity.id for event, _ in incoming if event.entity is not None)


def _add_crossing(world: WorldState, context: StepContext, event: Crossing) -> None:
    if event.kind == 'entity':
        if event.entity is None:
            raise ValueError('missing crossing entity')
        world.add(replace(event.entity))
    elif event.kind == 'heat':
        context.heat[event.target] = context.heat.get(event.target, 0.) + event.strength
    elif event.kind == 'water':
        context.incoming_water.append((event.position, event.strength))


def deliver_pending(world: WorldState, records: WorldRecords, context: StepContext) -> None:
    # 回访才发现的出境影响若发生在目标已算过的历史步，交给目标的下一活动步。
    tick = world.tick + 1
    for key, due in sorted(records.pending_arrivals.items(), key=lambda item: (item[1], item[0])):
        if due > tick or key[3] in records.offscreen:
            continue
        event = records.get_crossing(key)
        if (event.kind != "entity"
                or admit_arrival(world, context.cultivation_step, event.entity, event.from_region, tick)):
            _add_crossing(world, context, event)
        records.delivered_arrivals[key] = tick
        del records.pending_arrivals[key]


def _crossings_by_tick(
    records: WorldRecords, coord: ChunkCoord, replayed: set[ChunkCoord], after: int, until: int,
) -> dict[int, list[tuple[Crossing, bool]]]:
    timeline = defaultdict(list)
    for peer in sorted(replayed):
        for event in records.entering(peer, -1, until):
            pending = records.pending_arrivals.get(event.key) if peer == coord else None
            delivered = records.delivered_arrivals.get(event.key)
            if event.from_region in replayed and pending is None and delivered is None:
                continue
            arrival = event.tick if delivered is None else delivered
            if pending is not None:
                arrival = max(after + 1, pending)
            if after < arrival <= until:
                timeline[arrival].append((event, pending is not None or delivered is not None))
    return timeline


def _readonly_targets(
    world: WorldState, records: WorldRecords, replayed: set[ChunkCoord],
) -> dict[ChunkCoord, OfflineChunk]:
    fringe = {neighbor for coord in replayed for neighbor in _neighbors(coord)} - replayed
    targets = {coord: records.offscreen[coord] for coord in fringe & records.offscreen.keys()}
    for entity in world.entities.values():
        coord = _region(entity.pos)
        if entity.static and coord in fringe and coord not in records.offscreen:
            if coord not in targets:
                targets[coord] = OfflineChunk(world.tick, world.weather, None, None, {})
            targets[coord].entities[entity.id] = replace(entity)
    return targets


def _prepare_replay(world: WorldState, records: WorldRecords, coord: ChunkCoord, saved: OfflineChunk) -> WorldState:
    replay = WorldState(world.key, world.flat_ground, generator=world.generator)
    replay.tick = saved.tick
    replay.day_ticks = world.day_ticks
    replay.sea_weather = world.sea_weather
    replay.weather = deepcopy(saved.weather)
    replay.chunks[coord] = deepcopy(saved.chunk) if saved.chunk is not None else world.make_chunk(coord)
    replay.entities = {entity_id: replace(entity) for entity_id, entity in saved.entities.items()}
    if saved.local_weather is not None:
        replay.local_weather[coord] = deepcopy(saved.local_weather)
    for peer in saved.neighbors:
        neighbor = records.replay_neighbors[saved.tick, peer]
        replay.chunks[peer] = deepcopy(neighbor.chunk)
        replay.entities.update({entity_id: replace(entity) for entity_id, entity in neighbor.entities.items()})
        if neighbor.local_weather is not None:
            replay.local_weather[peer] = deepcopy(neighbor.local_weather)
    replay.offscreen_coords = _ReplayBoundary(set(replay.chunks))
    return replay


def _run_replay_step(
    replay, replay_records, replayed, run_tick, actions, incoming, on_arrival, *, boundary_reads=None,
):
    context = StepContext(tuple(action for action in actions if _action_applies(action, replayed, replay.entities)),
                          records=replay_records, replaying=True, replay_boundary_reads=boundary_reads)
    for event, at_start in incoming:
        on_arrival(event)
        if at_start or event.kind != 'entity':
            _add_crossing(replay, context, event)
    run_tick(replay, context)
    # 自定义阶段 C 若没有消费来水，则在该步末尾合入。
    for position, amount in context.incoming_water:
        chunk, row, col = replay.surface_cell(position[0], position[2])
        chunk.water_depth[row, col] += amount
    for event, at_start in incoming:
        if not at_start and event.kind == 'entity':
            _add_crossing(replay, context, event)


def restore(
    world: WorldState,
    records: WorldRecords,
    coord: ChunkCoord,
    run_tick: Callable[[WorldState, StepContext], None],
    *,
    advance_gap: Callable[[WorldState, WorldRecords, int], bool] | None = None,
    settle_before_heat: int = 0,
    omit_neighbor_player: bool = False,
) -> ChunkState:
    if type(settle_before_heat) is not int or settle_before_heat < 0:
        raise ValueError("time skip settling window must be a non-negative number of ticks")
    saved = records.offscreen.get(coord)
    if saved is None:
        return world.chunk(coord)
    replay = _prepare_replay(world, records, coord, saved)
    if omit_neighbor_player and 'player' not in saved.entities:
        replay.entities.pop('player', None)
    replayed = set(replay.chunks)
    if advance_gap is not None and replay.sea_weather is not None and replay.sea_weather.overlaps_steps(
        replayed, saved.tick, world.tick,
    ):
        # M1 的候选快进没有局地海风暴输入，相关区块要逐步结算降水、受风和积湿。
        advance_gap = None
    replay_records = WorldRecords(offscreen=_readonly_targets(world, records, replayed))
    crossings = _crossings_by_tick(records, coord, replayed, saved.tick, world.tick)
    cultivation = records.cultivation
    origins = {}
    if cultivation is not None:
        origins = {entity.id: _region(entity.pos) for entity in replay.entities.values()}
        for tick in sorted(crossings):
            incoming = crossings[tick]
            for event, _ in incoming:
                if event.kind == "entity" and event.to_region == coord:
                    origins[event.target] = event.from_region
    delivered: dict[CrossingKey, int] = {}

    def replay_tick(tick):
        def on_arrival(event):
            if event.key in records.pending_arrivals and event.to_region == coord:
                delivered[event.key] = tick

        _run_replay_step(replay, replay_records, replayed, run_tick, records.actions_by_tick.get(tick, ()),
                         crossings.get(tick, ()), on_arrival)

    if advance_gap is None:
        for tick in range(saved.tick + 1, world.tick + 1):
            replay_tick(tick)
    else:
        boundaries = {*crossings, world.tick + 1}
        # 航点坐标是目的地。玩家既不在影子区，也不会通过流水进入时，
        # 只给玩家下达的航点仍保留在账本里，但不需要切开这个影子区的快进。
        player_can_enter = "player" in replay.entities or any(
            event.entity is not None and event.entity.id == "player"
            for incoming in crossings.values() for event, _ in incoming
        )
        boundaries.update(
            tick for tick, actions in records.actions_by_tick.items()
            if saved.tick < tick <= world.tick and (
                player_can_enter or any(action.kind != "waypoint" or action.target != "player" or action.source
                                        for action in actions)
            )
        )
        ordered = sorted(boundaries)
        heat_ticks = (iter(_heat_boundaries(ordered[:-1], crossings, records.actions_by_tick, replayed, replay.entities))
                      if settle_before_heat else iter(()))
        next_heat = next(heat_ticks, None)
        # 仅合并连续的空档。作用和越界的前后顺序由同一流水保留。
        for boundary in ordered:
            end = boundary - 1
            learned_end = min(end, next_heat - settle_before_heat - 1) if next_heat is not None else end
            while replay.tick < learned_end:
                start = replay.tick
                if advance_gap(replay, replay_records, learned_end):
                    if not start < replay.tick <= learned_end:
                        raise ValueError('time skip advanced outside an event-free interval')
                else:
                    if replay.tick != start:
                        raise ValueError('time skip rejected an interval after advancing its clock')
                    replay_tick(start + 1)
            # 外部热量进入前，让已配置的实时阶段收敛近似状态，不移动越界事件时间戳。
            while replay.tick < end:
                replay_tick(replay.tick + 1)
            if boundary <= world.tick:
                replay_tick(boundary)
            if boundary == next_heat:
                next_heat = next(heat_ticks, None)

    return _merge_replay(world, records, coord, saved, replay, replay_records, origins, delivered)


def _merge_replay(world, records, coord, saved, replay, replay_records, origins, delivered):
    cultivation = records.cultivation
    returning = {entity_id: entity for entity_id, entity in replay.entities.items() if _region(entity.pos) == coord}
    duplicates = returning.keys() & world.entities.keys()
    if cultivation is not None:
        duplicates = {key for key in duplicates if admit_arrival(
            world, cultivation, returning[key], origins.get(key, coord), world.tick,
        )}
    if duplicates:
        transferred = {
            event.target for event in records.entering(coord, saved.tick, world.tick) if event.kind == 'entity'
        }
        conflicts = duplicates & (saved.entities.keys() | transferred)
        if conflicts:
            raise ValueError(f'returning chunk contains active entities: {sorted(conflicts)}')
        # 玩家和随行物从活动区跨入时始终保留在活动表，影子中的旧副本不能覆盖它们。
        for entity_id in duplicates:
            del returning[entity_id]
    outgoing = tuple(event for event in replay_records.crossings if event.from_region == coord
                     and remember_replayed_item_crossing(world, cultivation, event))
    if cultivation is not None:
        returning = {
            key: entity for key, entity in returning.items()
            if admit_arrival(world, cultivation, entity, origins.get(key, coord), world.tick)
        }
    # 只有请求的区块加入活动世界。影子结果只用于提供当时的邻区边界条件。
    world.chunks[coord] = replay.chunks[coord]
    world.entities.update(returning)
    if coord in replay.local_weather:
        world.local_weather[coord] = replay.local_weather[coord]
    else:
        world.local_weather.pop(coord, None)
    world.passive_chunks.pop(coord, None)
    del records.offscreen[coord]
    records.isolated_player_regions.discard(coord)
    world.environment_cache.clear()
    for entity_id in saved.entities.keys() | returning.keys():
        if entity_id in replay_records.entity_deltas:
            records.entity_deltas.setdefault(entity_id, {}).update(replay_records.entity_deltas[entity_id])
    if coord in replay_records.terrain_deltas:
        records.terrain_deltas[coord] = replay_records.terrain_deltas[coord]
    for key, tick in delivered.items():
        records.delivered_arrivals[key] = tick
        del records.pending_arrivals[key]
    for event in outgoing:
        if records.record_crossing(event):
            destination = records.offscreen.get(event.to_region)
            if destination is None or destination.tick >= event.tick:
                records.pending_arrivals[event.key] = world.tick + 1
    for event in (*replay_records.events.values(), *replay_records.transients.values()):
        if _region(event.position) == coord:
            records.emit(event)
    records.expire(world.tick)
    records.render.update({entity_id: render_entity(world, entity) for entity_id, entity in returning.items()})
    records.prune_actions()
    records.prune_neighbors()
    return world.chunks[coord]
