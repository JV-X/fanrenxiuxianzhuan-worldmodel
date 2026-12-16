"""玩家主动神识、敛息及灵压的参考结算。"""

from collections import OrderedDict
from dataclasses import asdict, dataclass
from math import dist
from typing import TYPE_CHECKING

from worldmodel.schema.units import DT, TICK_RATE, Position, chunk_at
from worldmodel.schema.world_state import Entity, WorldState
from worldmodel.sim.geometry import box_contact, subtract
from worldmodel.sim.m2_ecology import _SPIRIT_RADIUS, Creature, _Space, _direction, _distorted_direction

if TYPE_CHECKING:
    from worldmodel.schema.cultivation_ledger import CultivationLedger


ACTIONS = frozenset({"probe_spirit", "set_concealment", "exert_spirit_pressure"})
_PROBE_COST = 4.
_PRESSURE_COST = 6.
_PRESSURE_RANGE = 32.
_PRESSURE_TICKS = TICK_RATE // 2
_CONCEALED_AURA = .15


def validate_action(action: object) -> dict:
    if (not isinstance(action, dict) or not isinstance(action.get("kind"), str)
            or action["kind"] not in ACTIONS):
        raise ValueError("未知的玩家感知动作")
    if action["kind"] == "set_concealment":
        if action.keys() != {"kind", "enabled"} or type(action["enabled"]) is not bool:
            raise ValueError("set_concealment 需要布尔值 enabled")
    elif action.keys() != {"kind"}:
        raise ValueError("神识探查和释放灵压不接受额外字段")
    return dict(action)


def _living_player(world: WorldState) -> Entity | None:
    player = world.entities.get("player")
    if player is not None and player.health > 0 and player.integrity > 0:
        return player
    return None


def _spirit_transmission(space: _Space, start: Position, end: Position, *, ignore: tuple[str, str]) -> float:
    transmission = space.transmission(start, end, "spirit")
    runtime = space.world.cultivation_runtime
    ecology = runtime.components.get("ecology") if runtime is not None else None
    field = space.world.cultivation_field
    barriers = ecology.barriers if ecology is not None else ()
    if field is not None:
        barriers += field.barriers
    delta = subtract(end, start)
    for barrier in barriers:
        if box_contact(start, delta, barrier.center, barrier.half) is not None:
            transmission *= 1. - barrier.attenuation
    if transmission and space.blocked(start, end, ignore=ignore):
        transmission *= .65
    return transmission


def _spirit_clue(space: _Space, observer_id: str, origin: Position, realm: int,
                 identity: str, position: Position, aura: float) -> dict | None:
    radius = _SPIRIT_RADIUS[realm]
    distance = dist(origin, position)
    if distance >= radius or not aura:
        return None
    transmission = _spirit_transmission(space, origin, position, ignore=(observer_id, identity))
    strength = aura * (1. - distance / radius) * transmission
    if strength < .025:
        return None
    delta = subtract(position, origin)
    if transmission == 1. and strength >= .12:
        return {"identity": identity, "position": position, "direction": _direction(delta), "strength": strength}
    half_axis = max(map(abs, delta)) * .5
    bearing = _direction(tuple(0. if abs(axis) <= half_axis else (1. if axis > 0 else -1.) for axis in delta))
    return {"direction": bearing, "strength": max(.05, round(strength, 1))}


@dataclass(slots=True)
class PlayerSense:
    concealing: bool = False
    exposed_until: int = 0
    pressure_until: int = 0
    last_tick: int = 0

    @classmethod
    def from_dict(cls, data: object) -> "PlayerSense":
        timings = {"exposed_until", "pressure_until", "last_tick"}
        if not isinstance(data, dict) or data.keys() - (timings | {"concealing"}):
            raise ValueError("无效的玩家感知状态")
        if type(data.get("concealing", False)) is not bool:
            raise ValueError("concealing 必须为布尔值")
        for key in timings:
            tick = data.get(key, 0)
            if type(tick) is not int or not 0 <= tick <= 2**53:
                raise ValueError(f"{key} 必须为有效的世界步")
        return cls(**data)

    def to_dict(self) -> dict:
        return asdict(self)

    def apply(self, world: WorldState, ledger: "CultivationLedger", action: dict, *, offscreen=None) -> dict:
        action = validate_action(action)
        kind = action["kind"]
        result = {"kind": kind, "applied": False, "mana_spent": 0.}
        practice, player = world.cultivation_practice, _living_player(world)
        if player is None or practice is None:
            return result | {"reason": "invalid_player"}
        if kind == "set_concealment" and not action["enabled"]:
            self.concealing = False
            return result | {"applied": True, "enabled": False}
        if practice.realm == 0:
            return result | {"reason": "realm_too_low"}
        if kind == "set_concealment" and self.concealing:
            return result | {"applied": True, "enabled": True}
        if kind == "exert_spirit_pressure" and self.pressure_until == world.tick + _PRESSURE_TICKS:
            return result | {"reason": "duplicate"}

        cost = {"probe_spirit": _PROBE_COST, "set_concealment": DT, "exert_spirit_pressure": _PRESSURE_COST}[kind]
        if practice.mana < cost:
            return result | {"reason": "insufficient_mana"}
        practice.mana -= cost
        result |= {"applied": True, "mana_spent": cost}

        if kind == "probe_spirit":
            return result | {"origin": player.pos, "radius": _SPIRIT_RADIUS[practice.realm],
                             "clues": self._probe(world, player, practice.realm, offscreen)}
        if kind == "set_concealment":
            self.concealing = True
            self.last_tick = world.tick
            return result | {"enabled": True}
        self.pressure_until = world.tick + _PRESSURE_TICKS
        return result | {"until": self.pressure_until}

    def advance(self, world: WorldState, ledger: "CultivationLedger") -> list[dict]:
        if world.tick <= self.last_tick:
            return []
        paid_ticks = world.tick - max(self.last_tick, self.exposed_until - 1)
        self.last_tick = world.tick
        if not self.concealing:
            return []
        practice = world.cultivation_practice
        if _living_player(world) is None or practice is None or practice.realm == 0:
            self.concealing = False
            return []
        if paid_ticks <= 0:
            return []
        cost = paid_ticks * DT
        if practice.mana >= cost:
            practice.mana -= cost
            return []
        affordable_ticks = int(practice.mana / DT)
        if affordable_ticks * DT > practice.mana:
            affordable_ticks -= 1
        practice.mana -= affordable_ticks * DT
        self.concealing = False
        return [{"kind": "concealment_depleted", "enabled": False}]

    def note_attack(self, world: WorldState) -> None:
        self.exposed_until = world.tick + TICK_RATE

    def clue_to_player(self, world: WorldState, observer: Creature, space: _Space) -> dict | None:
        player = _living_player(world)
        if player is None or observer.id in {"player", "m2:player"} or not observer.alive:
            return None
        aura = _CONCEALED_AURA if self.concealing and world.tick >= self.exposed_until else 1.
        clue = _spirit_clue(space, observer.id, observer.position, observer.realm, player.id, player.pos, aura)
        if clue is None:
            return None
        clue.pop("position", None)
        _, malice = space.exposure(observer.position)
        clue["direction"] = _distorted_direction(clue["direction"], malice)
        return clue

    def movement_multiplier(self, world: WorldState, subject_id: str, position: Position, realm: int, *,
                            space: _Space | None = None) -> float:
        if world.tick >= self.pressure_until or subject_id in {"player", "m2:player"}:
            return 1.
        practice, player = world.cultivation_practice, _living_player(world)
        if player is None or practice is None or realm >= practice.realm:
            return 1.
        distance = dist(player.pos, position)
        if distance >= _PRESSURE_RANGE:
            return 1.
        if space is None:
            space = _Space(world, {}, OrderedDict())
        transmission = _spirit_transmission(space, player.pos, position, ignore=(player.id, subject_id))
        pressure = .75 * (practice.realm - realm) / 4 * (1 - distance / _PRESSURE_RANGE) * transmission
        return 1. - pressure

    @staticmethod
    def _probe(world: WorldState, player: Entity, realm: int, offscreen) -> list[dict]:
        runtime = world.cultivation_runtime
        ecology = runtime.components.get("ecology") if runtime is not None else None
        space = _Space(world, offscreen or {}, ecology._generated if ecology is not None else OrderedDict())
        targets = {}
        for entity in world.entities.values():
            if (entity.id not in {"player", "m2:player"} and entity.health > 0 and entity.integrity > 0
                    and (entity.material == "flesh" or entity.kind == "character")
                    and entity.container_id is None
                    and chunk_at(entity.pos[0], entity.pos[2]) not in world.offscreen_coords):
                targets[entity.id] = entity.pos, 1.
        if ecology is not None:
            for target in ecology.creatures.values():
                if target.id in {"player", "m2:player"} or not target.alive:
                    continue
                hiding = target.mana >= DT and world.tick >= target.attack_exposed_until
                targets[target.id] = target.position, target.aura * (1 - target.concealment if hiding else 1.)
        clues = []
        for identity, (position, aura) in sorted(targets.items()):
            clue = _spirit_clue(space, player.id, player.pos, realm, identity, position, aura)
            if clue is not None:
                clues.append(clue)
        return clues
