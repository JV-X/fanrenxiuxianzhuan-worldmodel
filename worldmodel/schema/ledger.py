from dataclasses import asdict, dataclass, field
from math import isfinite
from typing import TYPE_CHECKING

from worldmodel.schema.units import ChunkCoord, Position, chunk_at

if TYPE_CHECKING:
    from worldmodel.schema.cultivation_ledger import CultivationLedger
    from worldmodel.schema.protocol import Action, Event, StepContext
    from worldmodel.schema.world_state import ChunkState, Entity, Weather, WorldState


type EventKey = tuple[int, str, str, str]
type CrossingKey = tuple[int, str, ChunkCoord, ChunkCoord, str, str]
type NeighborKey = tuple[int, ChunkCoord]


def event_key(event: 'Event') -> EventKey:
    return event.tick, event.kind, event.source, event.target


@dataclass(frozen=True, slots=True)
class Crossing:
    tick: int
    kind: str
    from_region: ChunkCoord
    to_region: ChunkCoord
    position: Position
    strength: float
    source: str = ''
    target: str = ''
    entity: 'Entity | None' = None

    @property
    def key(self) -> CrossingKey:
        return self.tick, self.kind, self.from_region, self.to_region, self.source, self.target


@dataclass(slots=True)
class OfflineChunk:
    tick: int
    weather: 'Weather'
    local_weather: 'Weather | None'
    chunk: 'ChunkState | None'
    entities: dict[str, 'Entity']
    unmodified_generated: frozenset[str] = frozenset()
    removed_generated: frozenset[str] = frozenset()
    neighbors: tuple[ChunkCoord, ...] = ()
    streamed: bool = False
    isolated_player_through: int | None = None

    def to_dict(self) -> dict:
        from worldmodel.schema.protocol import chunk_to_dict
        from worldmodel.schema.world_state import Weather

        entities = [
            asdict(entity) for entity_id, entity in sorted(self.entities.items())
            if entity_id not in self.unmodified_generated
        ]
        if (
            self.chunk is None and self.weather == Weather() and self.local_weather is None
            and not entities and not self.removed_generated and not self.neighbors and not self.streamed
            and self.isolated_player_through is None
        ):
            # 生成器可以复原全部内容。保留坐标和时刻，读档后仍能按离屏区处理未来来水。
            return {'tick': self.tick}
        data = {
            'tick': self.tick,
            'weather': asdict(self.weather),
            'local_weather': asdict(self.local_weather) if self.local_weather is not None else None,
            'chunk': chunk_to_dict(self.chunk) if self.chunk is not None else None,
            'entities': entities,
            'removed_generated': sorted(self.removed_generated),
            'neighbors': self.neighbors,
            'streamed': self.streamed,
        }
        if self.isolated_player_through is not None:
            data['isolated_player_through'] = self.isolated_player_through
        return data


@dataclass(slots=True)
class ReplayNeighbor:
    chunk: 'ChunkState'
    entities: dict[str, 'Entity']
    local_weather: 'Weather | None'


@dataclass(frozen=True, slots=True)
class EntityRender:
    wetness: float
    darkening: float
    wet_highlight: float
    drips: float
    white_smoke: float
    heat_distortion: float
    flame: float
    black_smoke: float
    firelight: float
    char_level: float
    frost: float
    wind: Position
    water_flow: tuple[float, float]
    acceleration: Position
    wake: float


@dataclass(slots=True)
class WorldRecords:
    entity_deltas: dict[str, dict] = field(default_factory=dict)
    terrain_deltas: dict[ChunkCoord, dict[tuple[int, int], float]] = field(default_factory=dict)
    offscreen: dict[ChunkCoord, OfflineChunk] = field(default_factory=dict)
    replay_neighbors: dict[NeighborKey, ReplayNeighbor] = field(default_factory=dict)
    events: dict[EventKey, 'Event'] = field(default_factory=dict)
    transients: dict[EventKey, 'Event'] = field(default_factory=dict)
    render: dict[str, EntityRender] = field(default_factory=dict)
    actions_by_tick: dict[int, tuple['Action', ...]] = field(default_factory=dict)
    pending_arrivals: dict[CrossingKey, int] = field(default_factory=dict)
    delivered_arrivals: dict[CrossingKey, int] = field(default_factory=dict)
    influenced_regions: set[ChunkCoord] = field(default_factory=set)
    isolated_player_regions: set[ChunkCoord] = field(default_factory=set)
    _crossings_by_region: dict[ChunkCoord, dict[CrossingKey, Crossing]] = field(default_factory=dict)
    cultivation: 'CultivationLedger | None' = None

    @property
    def crossings(self) -> tuple[Crossing, ...]:
        return tuple(sorted(
            (event for records in self._crossings_by_region.values() for event in records.values()),
            key=lambda event: event.key,
        ))

    def record_crossing(self, event: Crossing) -> bool:
        if event.from_region == event.to_region:
            raise ValueError('crossing must enter a different chunk')
        if event.kind not in {'entity', 'heat', 'water'}:
            raise ValueError(f'unknown crossing kind: {event.kind}')
        if event.tick < 1 or not isfinite(event.strength) or event.strength <= 0.0:
            return False
        if event.kind == 'entity' and (event.entity is None or event.entity.id != event.target):
            raise ValueError('crossing entity must match its target ID')
        incoming = self._crossings_by_region.setdefault(event.to_region, {})
        if event.key in incoming:
            return False
        incoming[event.key] = event
        self.influenced_regions.add(event.to_region)
        return True

    def entering(self, coord: ChunkCoord, after: int, until: int) -> tuple[Crossing, ...]:
        return tuple(sorted(
            (event for event in self._crossings_by_region.get(coord, {}).values()
             if after < event.tick <= until),
            key=lambda event: event.key,
        ))

    def get_crossing(self, key: CrossingKey) -> Crossing:
        return self._crossings_by_region[key[3]][key]

    def prepare_effect_targets(self, world: 'WorldState', context: 'StepContext') -> None:
        for action in context.actions:
            if action.kind in {'weather', 'wind'} and action.region is not None and action.region not in self.offscreen:
                world.chunk(action.region)

    def record_actions(self, tick: int, actions: tuple['Action', ...]) -> None:
        if not self.offscreen or not actions:
            return
        if any(not chunk.streamed for chunk in self.offscreen.values()):
            self.actions_by_tick[tick] = tuple(actions)
            return
        regions = set(self.offscreen)
        identities = set()
        for saved in self.offscreen.values():
            identities.update(saved.entities)
            regions.update(saved.neighbors)
            for peer in saved.neighbors:
                identities.update(self.replay_neighbors[saved.tick, peer].entities)
        relevant = tuple(action for action in actions if (
            (action.kind in {'weather', 'wind'} and action.region is None)
            or action.region in regions
            or (action.position is not None and chunk_at(action.position[0], action.position[2]) in regions)
            or action.target in identities
            or action.source in identities
        ))
        if relevant:
            self.actions_by_tick[tick] = relevant

    def mark_effects(self, world: 'WorldState', context: 'StepContext') -> None:
        # 通常不改变地形的热量、局地天气和瞬时作用，也可能留下需要回访的状态。
        for target in context.heat:
            entity = world.entities.get(target)
            if entity is not None:
                self.influenced_regions.add(chunk_at(entity.pos[0], entity.pos[2]))
        for event in context.events:
            if event.kind in {'ignition', 'extinguish', 'burnout', 'steam', 'fracture'}:
                self.influenced_regions.add(chunk_at(event.position[0], event.position[2]))
        for action in context.actions:
            if action.kind in {'weather', 'wind'} and action.region is not None:
                self.influenced_regions.add(action.region)

    def prune_actions(self) -> None:
        if not self.offscreen:
            self.actions_by_tick.clear()
            return
        oldest = min(item.tick for item in self.offscreen.values())
        self.actions_by_tick = {
            tick: actions for tick, actions in self.actions_by_tick.items() if tick > oldest
        }

    def prune_neighbors(self) -> None:
        retained = {(item.tick, coord) for item in self.offscreen.values() for coord in item.neighbors}
        for key in self.replay_neighbors.keys() - retained:
            del self.replay_neighbors[key]

    def emit(self, event: 'Event') -> bool:
        key = event_key(event)
        if not isfinite(event.strength) or event.strength <= 0.0:
            return False
        history = self.transients if event.ttl else self.events
        if key in history:
            return False
        history[key] = event
        return True

    def expire(self, tick: int) -> None:
        for key, event in tuple(self.transients.items()):
            if tick >= event.tick + event.ttl:
                del self.transients[key]

    def to_dict(self) -> dict:
        from worldmodel.schema.protocol import chunk_to_dict

        data = {
            'entity_deltas': self.entity_deltas,
            'terrain_deltas': [
                [coord, [[row, col, value] for (row, col), value in sorted(heights.items())]]
                for coord, heights in sorted(self.terrain_deltas.items())
            ],
            'crossings': [asdict(event) for event in self.crossings],
            'pending_arrivals': [[*key, tick] for key, tick in sorted(self.pending_arrivals.items())],
            'delivered_arrivals': [[*key, tick] for key, tick in sorted(self.delivered_arrivals.items())],
            'influenced_regions': sorted(self.influenced_regions),
            'events': [asdict(event) for _, event in sorted(self.events.items())],
            'transients': [asdict(event) for _, event in sorted(self.transients.items())],
            'actions': [
                [tick, [asdict(action) for action in actions]]
                for tick, actions in sorted(self.actions_by_tick.items())
            ],
            'replay_neighbors': [
                [tick, coord, {
                    'chunk': chunk_to_dict(neighbor.chunk),
                    'entities': [asdict(entity) for _, entity in sorted(neighbor.entities.items())],
                    'local_weather': asdict(neighbor.local_weather) if neighbor.local_weather is not None else None,
                }]
                for (tick, coord), neighbor in sorted(self.replay_neighbors.items())
            ],
            'offscreen': [[coord, item.to_dict()] for coord, item in sorted(self.offscreen.items())],
        }
        if self.cultivation is not None:
            data['cultivation'] = self.cultivation.to_data()
        return data

    @classmethod
    def from_dict(cls, data: dict, world: 'WorldState') -> 'WorldRecords':
        from worldmodel.schema.protocol import action_from_dict, chunk_from_dict, entity_from_dict
        from worldmodel.schema.protocol import event_from_dict, weather_from_dict
        from worldmodel.schema.world_state import Weather

        records = cls()
        for entity_id, delta in data['entity_deltas'].items():
            record = dict(delta)
            if 'pos' in record:
                record['pos'] = tuple(record['pos'])
            if 'entity' in record:
                record['entity'] = asdict(entity_from_dict(record['entity']))
            records.entity_deltas[entity_id] = record
        records.terrain_deltas = {
            tuple(coord): {(row, col): value for row, col, value in heights}
            for coord, heights in data['terrain_deltas']
        }
        for saved in data['crossings']:
            records.record_crossing(Crossing(
                saved['tick'], saved['kind'], tuple(saved['from_region']), tuple(saved['to_region']),
                tuple(saved['position']), saved['strength'], saved['source'], saved['target'],
                entity_from_dict(saved['entity']) if saved['entity'] is not None else None,
            ))
        if 'influenced_regions' in data:
            records.influenced_regions = set(map(tuple, data['influenced_regions']))
        for name in ('pending_arrivals', 'delivered_arrivals'):
            arrivals = getattr(records, name)
            for tick, kind, origin, destination, source, target, delivery_tick in data.get(name, []):
                key = tick, kind, tuple(origin), tuple(destination), source, target
                records.get_crossing(key)
                arrivals[key] = delivery_tick
        for saved in data['events'] + data['transients']:
            records.emit(event_from_dict(saved))
        records.expire(world.tick)
        records.actions_by_tick = {
            tick: tuple(action_from_dict(action) for action in actions)
            for tick, actions in data['actions']
        }
        for tick, coord, saved in data.get('replay_neighbors', []):
            entities = [entity_from_dict(entity) for entity in saved['entities']]
            records.replay_neighbors[tick, tuple(coord)] = ReplayNeighbor(
                chunk_from_dict(saved['chunk'], world), {entity.id: entity for entity in entities},
                weather_from_dict(saved['local_weather']) if saved['local_weather'] is not None else None,
            )
        identities = set(world.entities)
        for coord, saved in data['offscreen']:
            coord = tuple(coord)
            generated = world.initial_entities(coord)
            removed = frozenset(saved.get('removed_generated', ()))
            entities = {entity_id: entity for entity_id, entity in generated.items() if entity_id not in removed}
            persisted = [entity_from_dict(entity) for entity in saved.get('entities', ())]
            persisted_ids = {entity.id for entity in persisted}
            if len(persisted_ids) != len(persisted) or removed & persisted_ids:
                raise ValueError('conflicting entity identities in offline chunk')
            unmodified = frozenset(entities.keys() - persisted_ids)
            entities.update({entity.id: entity for entity in persisted})
            if identities.intersection(entities):
                raise ValueError('offline entity is already present in another chunk')
            identities.update(entities)
            isolated_through = saved.get('isolated_player_through')
            if isolated_through is not None:
                if type(isolated_through) is not int or not saved['tick'] <= isolated_through <= world.tick:
                    raise ValueError('隔离玩家的世界步无效')
                records.isolated_player_regions.add(coord)
            records.offscreen[coord] = OfflineChunk(
                saved['tick'], weather_from_dict(saved['weather']) if 'weather' in saved else Weather(),
                weather_from_dict(saved['local_weather']) if saved.get('local_weather') is not None else None,
                chunk_from_dict(saved['chunk'], world) if saved.get('chunk') is not None else None,
                entities, unmodified, removed, tuple(map(tuple, saved.get('neighbors', ()))),
                saved.get('streamed', False), isolated_through,
            )
        if 'cultivation' in data:
            from worldmodel.schema.cultivation_ledger import CultivationLedger

            records.cultivation = CultivationLedger.from_data(data['cultivation'], world.tick)
        return records
