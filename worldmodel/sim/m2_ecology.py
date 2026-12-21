"""修仙生物的感知、意图与跨区生命周期。"""

from collections import OrderedDict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass, fields, replace
from math import cos, dist, hypot, radians, sin, sqrt
from types import SimpleNamespace

from worldmodel.schema.cultivation_ledger import CultivationEvent, identity_key
from worldmodel.schema.cultivation_practice import breath_gain, mana_capacity
from worldmodel.schema.protocol import Event
from worldmodel.schema.units import DT, TICK_RATE, ChunkCoord, Position, chunk_at
from worldmodel.schema.world_state import Ambient, WorldState, ZERO_VECTOR, finite_number, vector3
from worldmodel.sim.cultivation_environment import SpiritDraw, allocate_spirit
from worldmodel.sim.geometry import add, box_contact, dot, line_blocked, scale, subtract
from worldmodel.sim.m2_retreat import MILESTONE_PREFIX, retreat_draw
from worldmodel.sim.stage_a_environment import _sun_and_moon, sound_shielded


_SPIRIT_RADIUS = (0., 8., 16., 32., 64.)
_CARDINALS = ((1., 0., 0.), (0., 0., 1.), (-1., 0., 0.), (0., 0., -1.))
_CAST_COST = 8.
_NEED_THRESHOLD = .6
_CONTACT_RANGE = .5
_MELEE_RANGE = 1.5
_CAST_RANGE = 12.
_DEMONIC_DAMAGE_THRESHOLD = .35
_MALICE_REST_LIMIT = .3
_OFFSPRING_PREFIX = 'm2:ecology:offspring:'
_DROP_PREFIX = 'm2:ecology:drop:'
_INTENTS = {
    'idle', 'dead', 'frozen', 'patrol', 'turn', 'track', 'follow', 'drink', 'eat', 'rest',
    'flee', 'pursue', 'strike', 'cast',
}


def _object(data: object, model) -> dict:
    if not isinstance(data, dict) or data.keys() - {field.name for field in fields(model)}:
        raise ValueError(f'无效的生态字段（{model.__name__}）')
    return data.copy()


def _name(value: object) -> str:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError('生态编号必须为首尾无空白的非空字符串')
    return value


def _number(value: object, key: str, low: float, high: float) -> float:
    if not finite_number(value) or not low <= value <= high:
        raise ValueError(f'{key} 必须在 {low} 至 {high} 之间')
    return float(value)


def _integer(value: object, key: str, low: int, high: int = 2**53) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{key} 必须为 {low} 至 {high} 的整数')
    return value


def _unit(value: float) -> float:
    return max(0., min(1., value))


def _direction(vector: Position) -> Position:
    distance = hypot(*vector)
    return scale(vector, 1 / distance) if distance > 1e-12 else ZERO_VECTOR


def _distorted_direction(direction: Position, malice: float) -> Position:
    if not malice:
        return direction
    angle = radians(45. * malice)
    x, y, z = direction
    cosine, sine = cos(angle), sin(angle)
    return x * cosine - z * sine, y, z * cosine + x * sine


def _region(position: Position) -> ChunkCoord:
    return chunk_at(position[0], position[2])


@dataclass(frozen=True, slots=True)
class Intent:
    kind: str = 'idle'
    target: str | None = None
    position: Position | None = None

    @classmethod
    def from_dict(cls, raw: object) -> 'Intent':
        data = _object(raw, cls)
        kind = data.get('kind', 'idle')
        if not isinstance(kind, str) or kind not in _INTENTS:
            raise ValueError('未知的生态意图')
        target = data.get('target')
        position = data.get('position')
        return cls(kind, _name(target) if target is not None else None,
                   vector3(position) if position is not None else None)


@dataclass(slots=True)
class Creature:
    id: str
    position: Position
    heading: Position = (1., 0., 0.)
    territory_center: Position | None = None
    territory_radius: float = 64.
    waypoints: tuple[Position, ...] = ()
    waypoint: int = 0
    speed: float = 2.
    vision_range: float = 32.
    vision_angle: float = 120.
    hearing_threshold: float = .20
    scent_threshold: float = .15
    sound: float = 0.
    scent: float = 0.
    sealed: bool = False
    realm: int = 0
    mana: float = 0.
    aura: float = 1.
    concealment: float = 0.
    attack_exposed_until: int = 0
    injury: float = 0.
    poison: float = 0.
    frozen: float = 0.
    demonic_guard: float = 0.
    demonic_erosion: float = 0.
    malice_alert: float = 0.
    health: float = 100.
    hunger: float = 0.
    thirst: float = 0.
    size: float = 1.
    group: str | None = None
    faction: str | None = None
    predator: bool = False
    resistance: float = 0.
    cooldown: int = 0
    escape: bool = False
    intent: Intent = Intent()
    last_scent: Position | None = None
    tracking_until: int = 0
    alert_until: int = 0
    registered: bool = False
    death_tick: int | None = None
    species: str | None = None
    born_at: int | None = None
    retreating: bool = False
    retreat_progress: float = 0.

    @property
    def alive(self) -> bool:
        return self.health > 0. and self.death_tick is None

    def breathe(self, spirit: float) -> None:
        self.mana, self.retreat_progress = breath_gain(self.realm, self.mana, self.retreat_progress, spirit)

    @classmethod
    def from_dict(cls, raw: object) -> 'Creature':
        data = _object(raw, cls)
        data['id'] = identity_key(data.get('id'))
        if data['id'].startswith(MILESTONE_PREFIX):
            raise ValueError('闭关晋阶里程碑编号不能作为修士身份')
        data['position'] = vector3(data.get('position'))
        if 'heading' in data:
            heading = vector3(data['heading'])
            if hypot(*heading) <= 1e-12:
                raise ValueError('生物朝向必须非零')
            if abs(hypot(*heading) - 1) > 1e-12:
                heading = _direction(heading)
            data['heading'] = heading
        for key in ('territory_center', 'last_scent'):
            if data.get(key) is not None:
                data[key] = vector3(data[key])
        if data.get('territory_center') is None:
            data['territory_center'] = data['position']
        if 'waypoints' in data:
            if not isinstance(data['waypoints'], (list, tuple)):
                raise ValueError('领地巡逻点须为坐标数组')
            data['waypoints'] = tuple(map(vector3, data['waypoints']))
        for key in ('hearing_threshold', 'scent_threshold', 'sound', 'scent', 'aura', 'concealment',
                    'injury', 'poison', 'frozen', 'hunger', 'thirst', 'resistance',
                    'demonic_guard', 'demonic_erosion', 'malice_alert', 'retreat_progress'):
            if key in data:
                data[key] = _number(data[key], key, 0., 1.)
        for key, low, high in (('health', 0., 100.), ('speed', 0., 64.), ('size', .01, 64.),
                               ('vision_range', .01, 256.), ('vision_angle', 1., 360.),
                               ('territory_radius', .01, 2048.)):
            if key in data:
                data[key] = _number(data[key], key, low, high)
        if 'realm' in data:
            data['realm'] = _integer(data['realm'], 'realm', 0, 4)
        if 'mana' in data:
            data['mana'] = _number(data['mana'], 'mana', 0., mana_capacity(data.get('realm', 0)))
        for key in ('waypoint', 'cooldown', 'attack_exposed_until', 'tracking_until', 'alert_until'):
            if key in data:
                data[key] = _integer(data[key], key, 0)
        for key in ('sealed', 'predator', 'escape', 'registered', 'retreating'):
            if key in data and type(data[key]) is not bool:
                raise ValueError(f'{key} 必须为布尔值')
        for key in ('group', 'faction', 'species'):
            if data.get(key) is not None:
                data[key] = _name(data[key])
        if 'intent' in data:
            data['intent'] = Intent.from_dict(data['intent'])
        if data.get('death_tick') is not None:
            data['death_tick'] = _integer(data['death_tick'], 'death_tick', 1)
            if not data.get('registered') or data.get('health', 100.) != 0:
                raise ValueError('死亡记录必须对应已登记且生命为零的生物')
        if data.get('born_at') is not None:
            data['born_at'] = _integer(data['born_at'], 'born_at', 1)
            if not data.get('registered') or data.get('species') is None or not data['id'].startswith(_OFFSPRING_PREFIX):
                raise ValueError('新生记录必须对应已登记的同种灵兽')
            if data.get('death_tick') is not None and data['death_tick'] <= data['born_at']:
                raise ValueError('新生灵兽的死亡时点须晚于出生')
        actor = cls(**data)
        if actor.retreating and (not actor.alive or actor.realm == 0):
            raise ValueError('正在闭关的生物须为存活修士')
        if any(dist(actor.territory_center, point) > actor.territory_radius for point in actor.waypoints):
            raise ValueError('巡逻点须在领地半径内')
        return actor


@dataclass(slots=True)
class Resource:
    id: str
    kind: str
    position: Position
    stock: float = 1.
    capacity: int = 1

    @classmethod
    def from_dict(cls, raw: object) -> 'Resource':
        data = _object(raw, cls)
        kind = data.get('kind')
        if not isinstance(kind, str) or kind not in {'food', 'water', 'nest'}:
            raise ValueError('生态资源必须为 food、water 或 nest')
        return cls(_name(data.get('id')), kind, vector3(data.get('position')),
                   _number(data.get('stock', 1.), 'stock', 0., 2**53),
                   _integer(data.get('capacity', 1), 'capacity', 1))


@dataclass(frozen=True, slots=True)
class Breeding:
    nests: tuple[str, ...]
    start_tick: int
    end_tick: int
    interval_ticks: int
    population_capacity: int
    maturity_ticks: int

    @classmethod
    def from_dict(cls, raw: object, resources: dict[str, Resource]) -> 'Breeding':
        data = _object(raw, cls)
        nests = data.get('nests')
        if not isinstance(nests, (list, tuple)) or not nests:
            raise ValueError('繁殖须配置至少一个巢位')
        nests = tuple(map(_name, nests))
        if len(set(nests)) != len(nests) or any(
            nest not in resources or resources[nest].kind != 'nest' for nest in nests
        ):
            raise ValueError('繁殖巢位必须存在且不得重复')
        start = _integer(data.get('start_tick'), 'start_tick', 1)
        return cls(tuple(sorted(nests)), start, _integer(data.get('end_tick'), 'end_tick', start + 1),
                   _integer(data.get('interval_ticks'), 'interval_ticks', 1),
                   _integer(data.get('population_capacity'), 'population_capacity', 1),
                   _integer(data.get('maturity_ticks', 60 * TICK_RATE), 'maturity_ticks', 1))

    def is_due(self, tick: int) -> bool:
        return self.start_tick <= tick < self.end_tick and (tick - self.start_tick) % self.interval_ticks == 0


@dataclass(frozen=True, slots=True)
class Species:
    drops: dict[str, int]
    breeding: Breeding | None

    @classmethod
    def from_dict(cls, raw: object, resources: dict[str, Resource]) -> 'Species':
        data = _object(raw, cls)
        drops = data.get('drops', {})
        if not isinstance(drops, dict):
            raise ValueError('种属掉落必须是种类到正整数数量的对象')
        amounts = {_name(kind): _integer(quantity, '掉落数量', 1) for kind, quantity in drops.items()}
        breeding = Breeding.from_dict(data['breeding'], resources) if data.get('breeding') is not None else None
        return cls(amounts, breeding)


def reserved_wildlife_identity(identity: str) -> bool:
    return identity.startswith((_OFFSPRING_PREFIX, _DROP_PREFIX))


@dataclass(slots=True)
class Signal:
    id: str
    kind: str
    position: Position
    strength: float
    sealed: bool = False
    start_tick: int = 0
    end_tick: int | None = None

    @classmethod
    def from_dict(cls, raw: object) -> 'Signal':
        data = _object(raw, cls)
        kind = data.get('kind')
        if not isinstance(kind, str) or kind not in {'sound', 'scent'}:
            raise ValueError('生态信号必须为 sound 或 scent')
        sealed = data.get('sealed', False)
        if type(sealed) is not bool:
            raise ValueError('sealed 必须为布尔值')
        start = _integer(data.get('start_tick', 0), 'start_tick', 0)
        end = data.get('end_tick')
        if end is not None:
            end = _integer(end, 'end_tick', start + 1)
        return cls(_name(data.get('id')), kind, vector3(data.get('position')),
                   _number(data.get('strength'), 'strength', 0., 1.), sealed, start, end)


@dataclass(frozen=True, slots=True)
class SpiritBarrier:
    center: Position
    half: Position
    attenuation: float = 1.

    @classmethod
    def from_dict(cls, raw: object) -> 'SpiritBarrier':
        data = _object(raw, cls)
        half = vector3(data.get('half'))
        if min(half) <= 0:
            raise ValueError('挡识边界须有正尺寸')
        return cls(vector3(data.get('center')), half,
                   _number(data.get('attenuation', 1.), 'attenuation', 0., 1.))


class _Space:
    """合用 M1 实体、区块和遮挡查询；取用离屏几何时不改变加载窗口。"""

    def __init__(self, world: WorldState, offscreen: Mapping, generated: OrderedDict) -> None:
        self.world = world
        self.offscreen = offscreen
        self.generated = generated
        self.scene = SimpleNamespace(chunks={}, passive_chunks={}, entities=world.entities.copy())
        self.loaded: set[ChunkCoord] = set()
        self.air: dict[Position, Ambient] = {}
        runtime = world.cultivation_runtime
        self.atmosphere = runtime.components.get('atmosphere') if runtime is not None else None
        self.relics = runtime.components.get('relics') if runtime is not None else None
        self.exposures: dict[Position, tuple[float, float]] = {}
        self.formations: dict[tuple[Position, Position], dict] = {}

    def _include(self, coord: ChunkCoord) -> None:
        if coord in self.loaded:
            return
        self.loaded.add(coord)
        if coord in self.world.chunks:
            self.scene.chunks[coord] = self.world.chunks[coord]
            return
        saved = self.offscreen.get(coord)
        chunk = self.world.passive_chunks.get(coord) or (saved.chunk if saved is not None else None)
        if chunk is None:
            if coord not in self.generated:
                chunk = self.world.make_chunk(coord)
                entities = {obj.id: self.world._initial_entity(obj) for obj in chunk.initial_objects}
                self.generated[coord] = chunk, entities
                if len(self.generated) > 32:
                    self.generated.popitem(last=False)
            chunk, initial = self.generated[coord]
            self.generated.move_to_end(coord)
            if saved is None:
                self.scene.entities.update({key: entity for key, entity in initial.items()
                                            if key not in self.scene.entities})
        if saved is not None:
            self.scene.entities.update({key: entity for key, entity in saved.entities.items()
                                        if key not in self.scene.entities})
        self.scene.passive_chunks[coord] = chunk

    def geometry(self, start: Position, end: Position):
        # 线段可在靠近角点时斜穿一小段相邻区块，补入两轴的全部相交候选。
        west, east = sorted((_region(start)[0], _region(end)[0]))
        south, north = sorted((_region(start)[1], _region(end)[1]))
        for x in range(west, east + 1):
            for z in range(south, north + 1):
                self._include((x, z))
        return self.scene

    def blocked(self, start: Position, end: Position, *, ignore=()) -> bool:
        return line_blocked(self.geometry(start, end), start, end, ignore=ignore)

    def transmission(self, start: Position, end: Position, channel: str) -> float:
        if self.relics is None:
            return 1.
        pair = start, end
        if pair not in self.formations:
            self.formations[pair] = self.relics.formation_occlusion(start, end, tick=self.world.tick)
        return 1. - self.formations[pair][channel]

    def reachable(self, start: Position, end: Position, *, ignore=()) -> bool:
        return self.transmission(start, end, 'physical') > 0. and not self.blocked(start, end, ignore=ignore)

    def exposure(self, position: Position) -> tuple[float, float]:
        if self.atmosphere is None:
            return 0., 0.
        if position not in self.exposures:
            sample = self.atmosphere.sample(self.world, position)
            self.exposures[position] = sample['demonic'], sample['malice']
        return self.exposures[position]

    def ambient(self, position: Position) -> Ambient:
        if position not in self.air:
            coord = _region(position)
            if coord in self.world.chunks:
                ambient = self.world.ambient(position)
            else:
                saved = self.offscreen.get(coord)
                local = saved.local_weather if saved is not None else None
                weather = local or self.world.weather
                sun, _ = _sun_and_moon(self.world.tick, self.world.day_ticks)
                # 离场仍取当前天光；屋檐遮罩来自最近的区块快照。
                chunk = self.world.passive_chunks.get(coord) or (saved.chunk if saved else None)
                roof = 0.
                if chunk is not None:
                    # WorldState 的现有空气取样口径决定屋檐的坐标与高度层。
                    view = SimpleNamespace(chunk=lambda _: chunk)
                    sampled, layer, row, col, _ = WorldState._ambient_location(view, position)
                    roof = float(sampled.roof[layer, row, col])
                light = max(.05, sun * (1 - roof) * (1 - .42 * weather.rain - .20 * weather.storm))
                ambient = Ambient(wind=weather.wind, rain=weather.rain, storm=weather.storm, light=light, roof=roof)
            self.air[position] = ambient
        return self.air[position]


@dataclass(frozen=True, slots=True)
class EcologyDecision:
    tick: int
    actor: Creature
    perception: dict
    light: float
    options: Mapping[str, Intent]
    creatures: Mapping[str, Creature]


@dataclass(frozen=True, slots=True)
class SensedSignal:
    channel: str
    identity: str
    distance: float
    direction: Position
    emission: float
    range_m: float
    transmission: float = 1.
    obscuration: float = 0.
    direction_bias: float = 0.
    threshold: float = 0.
    further_transmissions: tuple[float, ...] = ()


def _reference_sense(sample: SensedSignal) -> float:
    unoccluded = sample.emission * sample.transmission
    scaled_distance = sample.distance / sample.range_m
    if sample.channel == 'vision':
        luminosity = _unit(sample.emission * (1 - sample.obscuration)) * sample.transmission
        if sample.distance > sample.range_m * sqrt(luminosity):
            return 0.
        return luminosity / (1 + scaled_distance)
    if sample.channel == 'spirit':
        strength = sample.emission * (1 - scaled_distance) * sample.transmission
        for attenuation in sample.further_transmissions:
            strength *= attenuation
        return strength
    if sample.channel == 'witness':
        return _unit(sample.emission * (1 - sample.obscuration) * (1 - scaled_distance))
    if sample.channel == 'smell':
        unoccluded = sample.emission * (1 + sample.direction_bias)
    return _unit(unoccluded / (1 + scaled_distance**2))


def _indexed(raw, model) -> dict:
    if not isinstance(raw, list):
        raise ValueError('生态生物、资源、信号和挡识配置必须为数组')
    parsed = {}
    for item in raw:
        value = model.from_dict(item)
        if value.id in parsed:
            raise ValueError(f'重复的生态编号 {value.id}')
        parsed[value.id] = value
    return parsed


class Ecology:
    def __init__(self, creatures: dict, resources: dict, signals: dict, barriers: tuple, tick: int,
                 species: dict[str, Species]) -> None:
        self.creatures: dict[str, Creature] = creatures
        self.resources: dict[str, Resource] = resources
        self.signals: dict[str, Signal] = signals
        self.barriers: tuple[SpiritBarrier, ...] = barriers
        self.tick = tick
        self.species = species
        self._generated = OrderedDict()
        self.select_intent: Callable[[EcologyDecision], str] | None = None
        self.sense_signals: Callable[[int, list[SensedSignal]], Iterable[float]] | None = None

    @classmethod
    def from_dict(cls, data: object) -> 'Ecology':
        keys = {'creatures', 'resources', 'signals', 'barriers', 'tick', 'species', 'drops'}
        if not isinstance(data, dict) or data.keys() - keys:
            raise ValueError('无效的生态状态字段')
        tick = _integer(data.get('tick', 0), 'tick', 0)
        creatures = _indexed(data.get('creatures', []), Creature)
        if any(actor.death_tick is not None and actor.death_tick > tick for actor in creatures.values()):
            raise ValueError('生态死亡时点不得晚于生态已结算时点')
        barriers = data.get('barriers', [])
        if not isinstance(barriers, list):
            raise ValueError('挡识范围必须为数组')
        resources = _indexed(data.get('resources', []), Resource)
        species = data.get('species', {})
        if not isinstance(species, dict):
            raise ValueError('灵兽种属配置必须为对象')
        species = {_name(key): Species.from_dict(value, resources) for key, value in species.items()}
        for actor in creatures.values():
            if actor.id.startswith(_DROP_PREFIX) or (actor.id.startswith(_OFFSPRING_PREFIX) != (actor.born_at is not None)):
                raise ValueError('生态生物占用了新生或掉落的保留身份')
            remains = resources.get(f'{actor.id}:remains')
            if remains is not None and (actor.death_tick is None or remains.kind != 'food'
                                        or remains.position != actor.position or remains.stock > actor.size):
                raise ValueError('可食尸体的库存、位置须对应已死亡的生物')
            if actor.born_at is not None:
                recipe = species.get(actor.species)
                if (actor.born_at > tick or recipe is None or recipe.breeding is None
                        or not recipe.breeding.is_due(actor.born_at)):
                    raise ValueError('新生灵兽的出生时点与种属繁殖配置不符')
        ecology = cls(creatures, resources, _indexed(data.get('signals', []), Signal),
                      tuple(map(SpiritBarrier.from_dict, barriers)), tick, species)
        if 'drops' in data and data['drops'] != ecology.drops():
            raise ValueError('掉落明细与种属及死亡状态不符')
        return ecology

    def to_dict(self) -> dict:
        data = {'creatures': [asdict(self.creatures[key]) for key in sorted(self.creatures)],
                'resources': [asdict(self.resources[key]) for key in sorted(self.resources)],
                'signals': [asdict(self.signals[key]) for key in sorted(self.signals)],
                'barriers': [asdict(barrier) for barrier in self.barriers], 'tick': self.tick}
        if self.species:
            data['species'] = {name: asdict(self.species[name]) for name in sorted(self.species)}
            data['drops'] = self.drops()
        return data

    def _death_drops(self, actor: Creature) -> dict:
        species = self.species.get(actor.species)
        if species is None:
            return {}
        return {
            f'{_DROP_PREFIX}{len(actor.id)}:{actor.id}:{kind}': {
                'kind': kind, 'quantity': quantity, 'creature': actor.id,
                'position': list(actor.position), 'death_tick': actor.death_tick,
            }
            for kind, quantity in sorted(species.drops.items())
        }

    def drops(self) -> dict:
        return {identity: drop for actor in self.creatures.values() if actor.death_tick is not None
                for identity, drop in self._death_drops(actor).items()}

    def _signals(self, tick: int, sounds: Iterable[Event]) -> tuple[Signal, ...]:
        active = [signal for signal in self.signals.values()
                  if signal.start_tick <= tick and (signal.end_tick is None or tick < signal.end_tick)]
        for actor in self.creatures.values():
            if actor.alive:
                if actor.sound > 0:
                    active.append(Signal(actor.id, 'sound', actor.position, actor.sound))
                if actor.scent > 0:
                    active.append(Signal(actor.id, 'scent', actor.position, actor.scent, actor.sealed))
        seen = set()
        for event in sounds:
            if event.kind == 'sound' and event.tick <= tick < event.tick + max(1, event.ttl) and event.key not in seen:
                active.append(Signal(event.source, 'sound', event.position, _unit(event.strength)))
                seen.add(event.key)
        return tuple(active)

    def _spirit_signal(self, observer, target, space, distance, direction) -> SensedSignal | None:
        radius = _SPIRIT_RADIUS[observer.realm]
        if not radius or distance >= radius or not target.aura:
            return None
        tick = space.world.tick
        hidden = target.mana >= DT and tick >= target.attack_exposed_until
        aura = target.aura * (1 - target.concealment if hidden else 1.)
        transmission = space.transmission(observer.position, target.position, 'spirit')
        further = []
        start, delta = observer.position, subtract(target.position, observer.position)
        barriers = self.barriers
        if space.world.cultivation_field is not None:
            barriers += space.world.cultivation_field.barriers
        for barrier in barriers:
            if box_contact(start, delta, barrier.center, barrier.half) is not None:
                further.append(1 - barrier.attenuation)
        if not aura or not transmission or 0. in further:
            return None
        if space.blocked(start, target.position, ignore=(observer.id, target.id)):
            further.append(.65)
        return SensedSignal('spirit', target.id, distance, direction, aura, radius, transmission, threshold=.025,
                            further_transmissions=tuple(further))

    @staticmethod
    def _vision_signal(actor, target, space, distance, direction) -> SensedSignal | None:
        cone = cos(radians(actor.vision_angle / 2))
        if distance > actor.vision_range or (distance and dot(actor.heading, direction) < cone - 1e-12):
            return None
        ambient = space.ambient(target.position)
        obscuration = max(ambient.fog, ambient.smoke)
        transmission = space.transmission(actor.position, target.position, 'visible')
        light = transmission * _unit(ambient.light * (1 - obscuration))
        if (not light or distance > actor.vision_range * sqrt(light)
                or space.blocked(actor.position, target.position, ignore=(actor.id, target.id))):
            return None
        return SensedSignal('vision', target.id, distance, direction, ambient.light,
                            actor.vision_range, transmission, obscuration)

    @staticmethod
    def _vision(actor: Creature, target: Creature, space: _Space, distance: float, direction: Position) -> float:
        signal = Ecology._vision_signal(actor, target, space, distance, direction)
        return _reference_sense(signal) if signal is not None else 0.

    def _perceive(self, actor: Creature, space: _Space, signals: tuple[Signal, ...]) -> dict:
        result = {'vision': {}, 'hearing': [], 'smell': [], 'spirit': []}
        if not actor.alive:
            return result
        start = actor.position
        _, malice = space.exposure(start)
        samples = []
        for target in sorted(self.creatures.values(), key=lambda item: item.id):
            if target.id == actor.id or not target.alive:
                continue
            distance = dist(start, target.position)
            direction = _distorted_direction(_direction(subtract(target.position, start)), malice)
            for sample in (self._vision_signal(actor, target, space, distance, direction),
                           self._spirit_signal(actor, target, space, distance, direction)):
                if sample is not None:
                    samples.append(sample)
        scene = space.world.cultivation_runtime
        player_sense = scene.components.get("player_sense") if scene is not None else None
        if player_sense is not None:
            clue = player_sense.clue_to_player(space.world, actor, space)
            if clue:
                result['spirit'].append(clue)
        for signal in signals:
            if signal.id == actor.id or not signal.strength:
                continue
            distance = dist(start, signal.position)
            toward = subtract(signal.position, start)
            if signal.kind == 'sound':
                if signal.strength / (1 + (distance / 8.)**2) < actor.hearing_threshold:
                    continue
                scene = space.geometry(signal.position, start)
                transmission = .12 if sound_shielded(scene, signal.position, start, source=signal.id, target=actor.id) else 1.
                direction = _distorted_direction(_direction(toward), malice)
                samples.append(SensedSignal('hearing', signal.id, distance, direction, signal.strength, 8.,
                                            transmission, threshold=actor.hearing_threshold))
            elif not signal.sealed and distance <= 64.:
                wind = space.ambient(start).wind
                downstream = -dot(_direction(toward), _direction(wind))
                bias = min(.75, hypot(*wind) / 8.) * downstream
                sample_direction = _direction(subtract(toward, scale(wind, min(2., distance / 8.))))
                direction = _distorted_direction(sample_direction, malice)
                samples.append(SensedSignal('smell', signal.id, distance, direction, signal.strength, 12.,
                                            direction_bias=bias, threshold=actor.scent_threshold))
        strengths = (self.sense_signals(space.world.tick, samples) if self.sense_signals is not None and samples
                     else map(_reference_sense, samples))
        for sample, strength in zip(samples, strengths, strict=True):
            if sample.channel == 'vision':
                if strength > 0:
                    result['vision'][sample.identity] = strength
            elif strength >= sample.threshold:
                clue = {'direction': sample.direction, 'strength': strength}
                if sample.channel == 'spirit' and strength >= .12:
                    clue['identity'] = sample.identity
                result[sample.channel].append(clue)
        for channel in ('hearing', 'smell', 'spirit'):
            result[channel].sort(key=lambda clue: (-clue['strength'], clue['direction'], clue.get('identity', '')))
        return result

    def perceive(self, world: WorldState, creature_id: str, *, sounds=(), offscreen=None) -> dict:
        actor = self.creatures.get(creature_id)
        if actor is None:
            raise ValueError(f'未知生态生物 {creature_id}')
        return self._perceive(actor, _Space(world, offscreen or {}, self._generated), self._signals(world.tick, sounds))

    def _motion(self, actor: Creature, space: _Space) -> None:
        if actor.frozen >= .8:
            return
        intent = actor.intent
        if intent.kind == 'turn' and intent.position is not None:
            actor.heading = intent.position
            return
        destination = intent.position
        if intent.kind in {'follow', 'pursue'}:
            target = self.creatures.get(intent.target)
            if target is None or not target.alive:
                return
        if intent.kind in {'idle', 'dead', 'frozen', 'strike', 'cast'} or destination is None:
            return
        delta = subtract(destination, actor.position)
        distance = hypot(*delta)
        separation = 2. if intent.kind == 'follow' else _CONTACT_RANGE if intent.kind == 'pursue' else 0.
        pace = actor.speed * (1 - .8 * actor.injury) * (1.3 if intent.kind == 'flee' else 1.)
        scene = space.world.cultivation_runtime
        sense = scene.components.get("player_sense") if scene is not None else None
        if sense is not None:
            pace *= sense.movement_multiplier(space.world, actor.id, actor.position, actor.realm, space=space)
        travel = min(pace * DT, max(0., distance - separation))
        if travel <= 0.:
            return
        direction = _direction(delta)
        next_position = add(actor.position, scale(direction, travel))
        transmission = space.transmission(actor.position, next_position, 'physical')
        if transmission < 1.:
            next_position = add(actor.position, scale(direction, travel * transmission))
        barriers = getattr(space.world, "landmarks", None)
        if barriers and actor.id.startswith(("m2:story:", "m2:crowd:")) and transmission:
            next_position = barriers.steer(actor, direction, travel * transmission, space)
            if next_position != actor.position:
                direction = _direction(subtract(next_position, actor.position))
            else:
                transmission = 0.
        if not transmission or space.blocked(actor.position, next_position, ignore=(actor.id,)):
            if intent.kind == 'patrol':
                actor.waypoint = (actor.waypoint + 1) % (len(actor.waypoints) or len(_CARDINALS))
        else:
            actor.position = next_position
            actor.heading = direction

    def _apply_intent(self, actor: Creature, space: _Space, deaths: dict) -> None:
        intent = actor.intent
        if actor.frozen >= .8:
            return
        if intent.kind in {'drink', 'eat'}:
            resource = self.resources.get(intent.target)
            need = 'thirst' if intent.kind == 'drink' else 'hunger'
            kind = 'water' if intent.kind == 'drink' else 'food'
            if (resource is not None and resource.kind == kind and resource.stock > 0
                    and dist(actor.position, resource.position) <= _CONTACT_RANGE
                    and space.reachable(actor.position, resource.position, ignore=(actor.id,))):
                portion = min(getattr(actor, need), resource.stock, .75)
                resource.stock -= portion
                setattr(actor, need, getattr(actor, need) - portion)
        if actor.cooldown or intent.kind not in {'strike', 'cast'}:
            return
        target = self.creatures.get(intent.target)
        if target is None or not target.alive or target is actor:
            return
        casting = intent.kind == 'cast'
        distance = dist(actor.position, target.position)
        if (distance > (_CAST_RANGE if casting else _MELEE_RANGE)
                or (casting and (actor.realm < 1 or actor.mana < _CAST_COST))
                or not space.reachable(actor.position, target.position, ignore=(actor.id, target.id))):
            return
        direction = _direction(subtract(target.position, actor.position))
        if distance and dot(actor.heading, direction) < cos(radians(actor.vision_angle / 2)) - 1e-12:
            return
        if self._can_hunt(actor, target):
            _, malice = space.exposure(actor.position)
            if not self._vision(actor, target, space, distance, _distorted_direction(direction, malice)):
                return
        if casting:
            actor.mana -= _CAST_COST
        actor.cooldown = TICK_RATE if casting else TICK_RATE // 2
        actor.attack_exposed_until = space.world.tick + TICK_RATE
        damage = 14. * (1 + .25 * actor.realm) * (1 - target.resistance) if casting else 10. * actor.size
        target.health = max(0., target.health - damage)
        if target.health <= 0:
            deaths[target.id] = actor.id

    @staticmethod
    def _can_hunt(hunter: Creature, prey: Creature) -> bool:
        return (hunter.predator and not prey.predator and hunter.hunger > _NEED_THRESHOLD
                and (prey.group is None or hunter.group != prey.group)
                and prey.size / hunter.size <= hunter.hunger + .2)

    @staticmethod
    def _flee_destination(actor: Creature, other: Creature, space: _Space) -> Position:
        origin = actor.position
        heading = _direction(subtract(origin, other.position))
        if heading == ZERO_VECTOR:
            heading = actor.heading
        straight = add(origin, scale(heading, 4.))
        if _region(straight) == _region(origin) or space.reachable(origin, straight, ignore=(actor.id,)):
            return straight
        x, y, z = heading
        # 跨区直路被堵时，先试两侧仍远离威胁的方向。
        for direction in ((x - z, y, z + x), (x + z, y, z - x)):
            detour = add(origin, scale(_direction(direction), 4.))
            if space.reachable(origin, detour, ignore=(actor.id,)):
                return detour
        return origin

    def _choose(self, actor: Creature, space: _Space, view: dict, leaders: dict, nests: dict) -> Intent:
        now = space.world.tick
        if actor.frozen >= .8:
            return Intent('frozen')
        if view['smell']:
            actor.last_scent = view['smell'][0]['direction']
            actor.tracking_until = now + 2 * TICK_RATE
        if view['hearing']:
            actor.alert_until = now + TICK_RATE
        choices = self._intent_options(actor, space, view, leaders, nests)
        if self.select_intent is None:
            intent = next(choices)
        else:
            available = {}
            for option in choices:
                available.setdefault(option.kind, option)
            decision = EcologyDecision(now, actor, view, space.ambient(actor.position).light, available, self.creatures)
            kind = self.select_intent(decision)
            if kind not in available:
                raise ValueError(f'生态候选选择了不可用意图：{kind!r}')
            intent = available[kind]
        if intent.kind == 'rest':
            nests.setdefault(intent.target, set()).add(actor.id)
        if intent.kind == 'patrol':
            return self._patrol(actor)
        return intent

    def _intent_options(self, actor: Creature, space: _Space, view: dict, leaders: dict, nests: dict):
        visible = set(view['vision'])
        known = visible | {clue['identity'] for clue in view['spirit'] if 'identity' in clue}
        nearest = sorted((self.creatures[key] for key in known if key in self.creatures),
                         key=lambda row: (dist(actor.position, row.position), row.id))
        for other in nearest:
            hostile = actor.faction is not None and other.faction is not None and actor.faction != other.faction
            prey = other.id in visible and self._can_hunt(actor, other)
            threat = other.id in visible and self._can_hunt(other, actor)
            if threat or ((hostile or prey) and actor.health <= 25.):
                yield Intent('flee', other.id, self._flee_destination(actor, other, space))
                continue
            if hostile or prey:
                distance = dist(actor.position, other.position)
                if (not actor.cooldown and distance <= _CAST_RANGE and space.reachable(
                        actor.position, other.position, ignore=(actor.id, other.id))):
                    direction = _direction(subtract(other.position, actor.position))
                    if distance and dot(actor.heading, direction) < cos(radians(actor.vision_angle / 2)) - 1e-12:
                        yield Intent('turn', position=direction)
                    elif distance <= _MELEE_RANGE:
                        yield Intent('strike', other.id)
                    elif actor.realm >= 1 and actor.mana >= _CAST_COST and other.resistance < .85:
                        yield Intent('cast', other.id)
                yield Intent('pursue', other.id, other.position)
        if view['hearing']:
            toward = view['hearing'][0]['direction']
            if toward != ZERO_VECTOR and dot(toward, actor.heading) < .999:
                yield Intent('turn', position=toward)
        needs = [('drink', 'water', actor.thirst), ('eat', 'food', actor.hunger)]
        for intent, kind, value in sorted(needs, key=lambda row: -row[2]):
            if value <= _NEED_THRESHOLD:
                continue
            resource = self._nearest_resource(actor, space, kind, lambda item: item.stock > 0)
            if resource is not None:
                yield Intent(intent, resource.id, resource.position)
        leader = leaders.get(actor.group)
        if leader is not None and leader != actor.id:
            yield Intent('follow', leader, self.creatures[leader].position)
        if (space.world.tick >= actor.alert_until and actor.malice_alert < _MALICE_REST_LIMIT
                and space.ambient(actor.position).light <= .15):
            def available(item: Resource) -> bool:
                occupants = nests.get(item.id, ())
                return actor.id in occupants or len(occupants) < item.capacity

            nest = self._nearest_resource(actor, space, 'nest', available)
            if nest is not None:
                yield Intent('rest', nest.id, nest.position)
        if actor.hunger > _NEED_THRESHOLD and actor.last_scent and space.world.tick < actor.tracking_until:
            yield Intent('track', position=add(actor.position, scale(actor.last_scent, 2.)))
        yield Intent('patrol')

    def _nearest_resource(self, actor: Creature, space: _Space, kind: str, available) -> Resource | None:
        options = []
        for item in self.resources.values():
            if item.kind != kind or not available(item):
                continue
            distance = dist(actor.position, item.position)
            if distance > 32. or (kind == 'nest' and dist(actor.territory_center, item.position) > actor.territory_radius):
                continue
            if space.reachable(actor.position, item.position, ignore=(actor.id,)):
                options.append((distance, item.id, item))
        return min(options, default=(0., '', None))[2]

    @staticmethod
    def _patrol(actor: Creature) -> Intent:
        positions = actor.waypoints or tuple(add(actor.territory_center, scale(direction, actor.territory_radius * .5))
                                             for direction in _CARDINALS)
        index = actor.waypoint % len(positions)
        if dist(actor.position, positions[index]) <= _CONTACT_RANGE:
            index = (index + 1) % len(positions)
            actor.waypoint = index
        return Intent('patrol', position=positions[index])

    @staticmethod
    def _physiology(actor: Creature, space: _Space) -> None:
        demonic, malice = space.exposure(actor.position)
        penetration = demonic * (1. - actor.demonic_guard)
        actor.demonic_erosion = _unit(actor.demonic_erosion + DT * (penetration if penetration else -.10))
        actor.malice_alert = _unit(actor.malice_alert + DT * (malice if malice else -.25))
        erosion = max(0., actor.demonic_erosion - _DEMONIC_DAMAGE_THRESHOLD)
        actor.health = max(0., actor.health - (4. * actor.poison + 10. * erosion) * DT)
        actor.poison = max(0., actor.poison - .01 * DT)
        actor.frozen = max(0., actor.frozen - .008 * DT)
        actor.hunger = _unit(actor.hunger + .006 * DT)
        actor.thirst = _unit(actor.thirst + .01 * DT)
        actor.cooldown = max(0, actor.cooldown - 1)

    def _death(self, actor: Creature, space: _Space, events: list[dict]) -> None:
        actor.health = 0.
        actor.death_tick = space.world.tick
        actor.intent = Intent('dead')
        actor.retreating = False
        events.append(CultivationEvent(f'ecology:death:{actor.id}', 'kill_creature', actor.id).to_dict())
        for identity in self._death_drops(actor):
            events.append(CultivationEvent(f'ecology:drop:{identity}', 'spawn_item', identity,
                                           _region(actor.position)).to_dict())
        identity = f'{actor.id}:nascent_soul'
        if not actor.escape or actor.realm != 4 or identity in self.creatures:
            return
        barriers = self.barriers
        if space.world.cultivation_field is not None:
            barriers += space.world.cultivation_field.barriers
        if any(barrier.attenuation == 1. and box_contact(actor.position, ZERO_VECTOR, barrier.center, barrier.half)
               is not None for barrier in barriers):
            return
        for direction in _CARDINALS:
            destination = add(actor.position, direction)
            if (not space.reachable(actor.position, destination, ignore=(actor.id,))
                    or not space.transmission(actor.position, destination, 'spirit')):
                continue
            if any(barrier.attenuation == 1. and box_contact(actor.position, direction, barrier.center, barrier.half)
                   is not None for barrier in barriers):
                continue
            soul = replace(actor, id=identity, position=destination, territory_center=destination, waypoint=0,
                           waypoints=(), health=35., injury=0., poison=0., frozen=0., demonic_erosion=0.,
                           escape=False, intent=Intent(), death_tick=None, retreat_progress=0., species=None,
                           born_at=None)
            self.creatures[identity] = soul
            events.append(CultivationEvent(f'ecology:spawn:{identity}', 'spawn_creature', identity,
                                           _region(destination)).to_dict())
            return

    def _breed(self, space: _Space, events: list[dict]) -> None:
        now = space.world.tick
        used_nests = set()
        used_parents = set()
        population = [actor for actor in self.creatures.values() if actor.alive]
        for name, species in sorted(self.species.items()):
            plan = species.breeding
            if plan is None or not plan.is_due(now):
                continue
            remaining = plan.population_capacity - sum(actor.species == name for actor in population)
            for nest_id in plan.nests:
                if remaining <= 0:
                    break
                nest = self.resources[nest_id]
                if nest_id in used_nests or not nest.stock:
                    continue
                occupants = [actor for actor in population if dist(actor.position, nest.position) <= _CONTACT_RANGE]
                if len(occupants) >= nest.capacity:
                    continue
                parents = [actor for actor in occupants if actor.species == name and actor.frozen < .8
                           and actor.id not in used_parents and not actor.retreating
                           and (actor.born_at is None or actor.born_at + plan.maturity_ticks <= now)
                           and space.reachable(actor.position, nest.position, ignore=(actor.id,))]
                if len(parents) < 2:
                    continue
                identity = f'{_OFFSPRING_PREFIX}{now}:{len(name)}:{name}:{nest.id}'
                child = Creature(identity, nest.position, territory_center=nest.position, species=name,
                                 registered=True, born_at=now)
                self.creatures[identity] = child
                population.append(child)
                used_nests.add(nest_id)
                used_parents.update(actor.id for actor in sorted(parents, key=lambda actor: actor.id)[:2])
                remaining -= 1
                events.append(CultivationEvent(f'ecology:spawn:{identity}', 'spawn_creature', identity,
                                               _region(nest.position)).to_dict())

    def step(self, world: WorldState, sounds: Iterable[Event] = (), *, offscreen=None,
             allocate_breaths: Callable[[list[SpiritDraw]], None] | None = None) -> list[dict]:
        """一个世界步。调用方以 world.tick 将返回的事件并入身份账本。"""
        if world.tick == self.tick:
            return []
        if world.tick < self.tick or (self.creatures and self.tick and world.tick != self.tick + 1):
            raise ValueError('生态须按递增的世界步结算')
        self.tick = world.tick
        if not self.creatures:
            if allocate_breaths is not None:
                allocate_breaths([])
            return []
        space = _Space(world, offscreen or {}, self._generated)
        actors = [self.creatures[key] for key in sorted(self.creatures)]
        health_before = {actor.id: actor.health for actor in actors}
        events = []
        for actor in actors:
            old_region = _region(actor.position)
            if not actor.registered:
                events.append(CultivationEvent(f'ecology:spawn:{actor.id}', 'spawn_creature', actor.id, old_region).to_dict())
                actor.registered = True
            if not actor.alive:
                continue
            if not actor.retreating:
                self._motion(actor, space)
            new_region = _region(actor.position)
            if old_region != new_region:
                events.append(CultivationEvent(f'ecology:move:{world.tick}:{actor.id}', 'move_creature',
                                               actor.id, new_region).to_dict())
        for actor in actors:
            if actor.alive:
                self._physiology(actor, space)
        deaths = {}
        for actor in actors:
            if actor.alive and not actor.retreating:
                self._apply_intent(actor, space, deaths)
        for actor in actors:
            damage = health_before[actor.id] - actor.health
            if damage > 0.:
                actor.injury = _unit(actor.injury + damage / 100.)
            elif actor.alive and not actor.poison:
                actor.injury = max(0., actor.injury - .005 * DT)
            if not actor.alive and actor.death_tick is None:
                self._death(actor, space, events)
                predator = self.creatures.get(deaths.get(actor.id))
                if predator is not None and predator.alive and self._can_hunt(predator, actor):
                    remains = Resource(f'{actor.id}:remains', 'food', actor.position, stock=actor.size)
                    portion = min(predator.hunger, remains.stock, .75)
                    remains.stock -= portion
                    predator.hunger -= portion
                    self.resources[remains.id] = remains
        if self.species:
            self._breed(space, events)
        draws = [draw for actor in actors if (draw := retreat_draw(world, actor, health_before[actor.id])) is not None]
        if allocate_breaths is None:
            allocate_spirit(world, draws)
        else:
            allocate_breaths(draws)
        leaders = {}
        for actor in actors:
            if actor.alive and actor.group is not None:
                leaders.setdefault(actor.group, actor.id)
        signals = self._signals(world.tick, sounds)
        nests = {}
        for actor in actors:
            if actor.alive and not actor.retreating and actor.intent.kind == 'rest':
                nest = self.resources.get(actor.intent.target)
                if nest is not None and nest.kind == 'nest':
                    occupants = nests.setdefault(nest.id, set())
                    if len(occupants) < nest.capacity:
                        occupants.add(actor.id)
        for actor in actors:
            if actor.alive and not actor.retreating:
                view = self._perceive(actor, space, signals)
                actor.intent = self._choose(actor, space, view, leaders, nests)
        for actor in actors:
            if actor.alive and actor.concealment and world.tick >= actor.attack_exposed_until and actor.mana >= DT:
                actor.mana -= DT
        return events
