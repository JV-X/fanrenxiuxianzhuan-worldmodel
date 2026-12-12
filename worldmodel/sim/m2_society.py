"""宗门关系、城池法度与全局剧情的参考结算。"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass
from math import dist, hypot

from worldmodel.chunks.m2_geography import LANDMARKS, permission_zone_at
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.units import Position, chunk_at
from worldmodel.schema.world_state import Entity, WorldState, ZERO_VECTOR, finite_number
from worldmodel.sim.geometry import EPSILON, line_blocked, subtract
from worldmodel.sim.m2_ecology import SensedSignal, _reference_sense
from worldmodel.sim.stage_b_physics import _actor as _is_natural_actor


_ACTION_FIELDS = {
    "city_reside": ({"layer"}, {"actor"}),
    "market_trade": (set(), {"actor"}),
    "enter_event": ({"event"}, {"actor"}),
    "report_hostility": ({"witness", "target"}, set()),
}
ACTIONS = frozenset(_ACTION_FIELDS)
_MARKET, _CITY = "tainan_market", "tianxing_city"
_MAX_LAYER = (0, 20, 40, 60, 81)
_RELIABLE_SIGHT = .55
_FACTION_RELATIONS = {("demonic_path", "seven_sects"): -1., ("mulan", "tiannan"): -1.}
_STATE_FIELDS = {
    "residences", "cases", "active_cases", "violations", "pursuits", "admissions", "battles",
}


@dataclass(frozen=True, slots=True)
class _Window:
    landmark: str
    opening: str
    opens: int
    closes: int
    period: int

    def phase(self, tick: int) -> tuple[int, int]:
        return divmod(tick - self.opens, self.period)


_WINDOWS = {
    "blood_trial": _Window("bloody-forbidden-ring", "blood-trial-open", 240, 360, 1440),
    "xutian": _Window("xutian-inner-hall", "xutian-appearance", 480, 600, 2880),
}


@dataclass(frozen=True, slots=True)
class _Battle:
    landmark: str
    attacker: str
    defender: str
    attacker_faction: str
    defender_faction: str
    contact: str
    defender_fallen: str
    attacker_fallen: str
    resolved: str


_BATTLES = (
    _Battle("ancient-battlefield-ruins", "m2:demonic-vanguard", "m2:seven-sects-guard",
            "demonic_path", "seven_sects", "demonic-invasion-contact", "demonic-defender-fallen",
            "demonic-vanguard-fallen", "demonic-invasion-resolved"),
    _Battle("huanglong-defense", "m2:mulan-vanguard", "m2:qianyin-array-eye", "mulan", "tiannan",
            "huanglong-vanguard-entered", "huanglong-eye-destroyed", "huanglong-vanguard-fallen",
            "huanglong-battle-resolved"),
)

_BATTLE_IDENTITIES = frozenset(
    f"m2:{identity}" for battle in _BATTLES
    for identity in (battle.contact, battle.defender_fallen, battle.attacker_fallen, battle.resolved)
)
_SOCIETY_PREFIXES = ("m2:law:",) + tuple(
    f"m2:{prefix}:" for name, window in _WINDOWS.items()
    for prefix in (window.opening, f"{name.replace('_', '-')}-close", f"{name.replace('_', '-')}-admission")
)


@dataclass(frozen=True, slots=True)
class _ActorRules:
    faction: str = ""
    realm: int = 0
    trader: bool = False
    enforces: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: object) -> _ActorRules:
        if not isinstance(data, dict) or data.keys() - {"faction", "realm", "trader", "enforces"}:
            raise ValueError("无效的城池角色配置")
        faction, realm = data.get("faction", ""), data.get("realm", 0)
        trader, enforces = data.get("trader", False), data.get("enforces", ())
        if not isinstance(faction, str) or faction.strip() != faction:
            raise ValueError("无效的角色阵营")
        if type(realm) is not int or not 0 <= realm < len(_MAX_LAYER) or type(trader) is not bool:
            raise ValueError("无效的城池角色身份或境界")
        if not isinstance(enforces, (list, tuple)) or any(zone not in (_MARKET, _CITY) for zone in enforces):
            raise ValueError("无效的角色执法区域")
        return cls(faction, realm, trader, tuple(enforces))

    def to_dict(self) -> dict:
        return {"faction": self.faction, "realm": self.realm, "trader": self.trader,
                "enforces": list(self.enforces)}


def _name(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value.strip() == value


def validate_action(action: object) -> None:
    if not isinstance(action, dict) or not _name(action.get("kind")) or action["kind"] not in ACTIONS:
        raise ValueError("未知的修仙社会动作")
    kind = action["kind"]
    required, optional = _ACTION_FIELDS[kind]
    fields = action.keys() - {"kind"}
    if required - fields or fields - (required | optional):
        raise ValueError(f"{kind} 的字段不匹配")
    for field in fields & {"actor", "witness", "target"}:
        if not _name(action[field]):
            raise ValueError(f"无效的角色编号 {field}")
    if kind == "city_reside" and (type(action["layer"]) is not int or not 0 <= action["layer"] <= 81):
        raise ValueError("居住层须为 0 至 81，0 表示山脚")
    if kind == "enter_event" and (not _name(action["event"]) or action["event"] not in _WINDOWS):
        raise ValueError("未知的秘境入口")


def owned_identity(identity: object) -> bool:
    """标识应由社会结算写入的身份和事件编号。"""
    return isinstance(identity, str) and (identity in _BATTLE_IDENTITIES or identity.startswith(_SOCIETY_PREFIXES))


def _dead(world: WorldState, ledger: CultivationLedger, identity: str) -> bool:
    registered = ledger.inspect(identity, world.tick)
    if registered is not None and registered.get("alive") is False:
        return True
    entity = world.entities.get(identity)
    return entity is not None and (entity.health <= 0 or entity.integrity <= 0)


def _living(world: WorldState, ledger: CultivationLedger, identity: str) -> Entity | None:
    entity = world.entities.get(identity)
    return entity if entity is not None and not _dead(world, ledger, identity) else None


def _recorded_death_now(ledger: CultivationLedger, identity: str, tick: int) -> bool:
    previous, current = ledger.inspect(identity, tick - 1), ledger.inspect(identity, tick)
    return (previous or {}).get("alive") is True and (current or {}).get("alive") is False


def _region(position: Position) -> tuple[int, int]:
    return chunk_at(position[0], position[2])


def _notice(world: WorldState, ledger: CultivationLedger, key: str, kind: str,
            position: Position, **content) -> dict | None:
    if ledger.inspect(key, world.tick) is not None:
        return None
    raw = {"event_id": key, "kind": "milestone", "identity": key, "region": _region(position)}
    ledger.commit(world.tick, ledger.prepare(world.tick, [raw]))
    return {"event_id": key, "tick": world.tick, "kind": kind, "position": list(position), **content}


def _witness_signal(world: WorldState, witness: Entity, subject: Entity) -> SensedSignal | None:
    delta = subtract(subject.pos, witness.pos)
    distance = hypot(*delta)
    if distance > 32 or witness.id == subject.id:
        return None
    moving = hypot(witness.vel[0], witness.vel[2])
    horizontal = hypot(delta[0], delta[2])
    facing = witness.vel[0] * delta[0] + witness.vel[2] * delta[2]
    if moving > .25 and horizontal > EPSILON and facing < .25 * moving * horizontal:
        return None
    if line_blocked(world, witness.pos, subject.pos, ignore=(witness.id, subject.id)):
        return None
    seen = world.ambient(subject.pos)
    direction = tuple(axis / distance for axis in delta) if distance else ZERO_VECTOR
    return SensedSignal('witness', subject.id, distance, direction, seen.light * (1 - seen.fog),
                        64., obscuration=seen.smoke, threshold=_RELIABLE_SIGHT)


class Society:
    ACTIONS = ACTIONS
    validate_action = staticmethod(validate_action)

    def __init__(self, actors: dict[str, _ActorRules], relations: dict[tuple[str, str], float],
                 windows: dict[str, _Window], state: dict[str, dict]) -> None:
        self.actors = actors
        self.relations = relations
        self.windows = windows
        self.state = state
        self.sense_signals: Callable[[int, list[SensedSignal]], Iterable[float]] | None = None

    @classmethod
    def from_dict(cls, data: object) -> Society:
        if not isinstance(data, dict) or data.keys() - {"actors", "relations", "windows", "state"}:
            raise ValueError("无效的城池与世界事件配置")
        raw_actors = data.get("actors", {})
        if not isinstance(raw_actors, dict) or any(not _name(key) for key in raw_actors):
            raise ValueError("无效的城池角色编号")
        actors = {key: _ActorRules.from_dict(value) for key, value in raw_actors.items()}
        raw_relations = data.get("relations", [])
        if not isinstance(raw_relations, (list, tuple)):
            raise ValueError("阵营条约须为数组")
        relations = {}
        for row in raw_relations:
            if not isinstance(row, (list, tuple)) or len(row) != 3:
                raise ValueError("阵营条约须包含两个阵营和关系强度")
            first, second, score = row
            if not _name(first) or not _name(second) or first == second or not finite_number(score) or not -1 <= score <= 1:
                raise ValueError("无效的阵营条约")
            key = tuple(sorted((first, second)))
            if key in relations:
                raise ValueError("重复的阵营条约")
            relations[key] = float(score)
        raw_windows = data.get("windows", {})
        if not isinstance(raw_windows, dict) or raw_windows.keys() - _WINDOWS.keys():
            raise ValueError("未知的秘境窗口")
        windows = {}
        for name, default in _WINDOWS.items():
            row = raw_windows.get(name, {})
            if not isinstance(row, dict) or row.keys() - {"opens", "closes", "period"}:
                raise ValueError("无效的秘境窗口字段")
            opens, closes, period = (row.get(key, getattr(default, key)) for key in ("opens", "closes", "period"))
            if any(type(value) is not int for value in (opens, closes, period)) or not 1 <= opens < closes < opens + period:
                raise ValueError("秘境开始、结束与周期须严格有序")
            windows[name] = _Window(default.landmark, default.opening, opens, closes, period)
        raw_state = data.get("state", {})
        if not isinstance(raw_state, dict) or raw_state.keys() - _STATE_FIELDS:
            raise ValueError("无效的城池存档")
        if any(not isinstance(value, dict) for value in raw_state.values()):
            raise ValueError("无效的城池存档项目")
        return cls(actors, relations, windows, {key: deepcopy(raw_state.get(key, {})) for key in sorted(_STATE_FIELDS)})

    def to_dict(self) -> dict:
        return {
            "actors": {key: value.to_dict() for key, value in sorted(self.actors.items())},
            "relations": [[first, second, score] for (first, second), score in sorted(self.relations.items())],
            "windows": {name: {"opens": window.opens, "closes": window.closes, "period": window.period}
                        for name, window in self.windows.items()},
            "state": deepcopy(self.state),
        }

    def relation(self, first: str, second: str) -> float:
        if not first or not second:
            return 0.
        if first == second:
            return 1.
        key = tuple(sorted((first, second)))
        return self.relations.get(key, _FACTION_RELATIONS.get(key, 0.))

    def _actor(self, identity: str) -> _ActorRules:
        return self.actors.get(identity, _ActorRules())

    def _realm(self, world: WorldState, identity: str) -> int:
        if identity == "player" and world.cultivation_practice is not None:
            return world.cultivation_practice.realm
        return self._actor(identity).realm

    def _store_pursuit(self, world: WorldState, observer: str, reporter: str,
                       subject: Entity, confidence: float) -> None:
        record = self.state["pursuits"].setdefault(observer, {})
        previous = record.get(subject.id, {}).get("hatred", 0.)
        record[subject.id] = {"position": list(subject.pos), "tick": world.tick, "reporter": reporter,
                              "confidence": confidence, "hatred": max(previous, confidence)}

    def _relay(self, world: WorldState, ledger: CultivationLedger, reporter: Entity,
               subject: Entity, confidence: float) -> None:
        faction = self._actor(reporter.id).faction
        recipients = {reporter.id}
        for identity, actor in self.actors.items():
            if identity == subject.id or not faction or actor.faction != faction:
                continue
            recipient = _living(world, ledger, identity)
            if recipient is not None and dist(recipient.pos, reporter.pos) <= 64:
                recipients.add(identity)
        for identity in sorted(recipients):
            self._store_pursuit(world, identity, reporter.id, subject, confidence)

    def _confidence(self, world: WorldState, witness: Entity, subject: Entity) -> float:
        sample = _witness_signal(world, witness, subject)
        if sample is None:
            return 0.
        if self.sense_signals is None:
            return _reference_sense(sample)
        strength, = self.sense_signals(world.tick, [sample])
        return strength

    def _report_hostility(self, world: WorldState, ledger: CultivationLedger, action: dict) -> dict:
        witness_id, target_id = action["witness"], action["target"]
        if self.relation(self._actor(witness_id).faction, self._actor(target_id).faction) >= 0:
            return {"accepted": False, "reason": "not_hostile"}
        witness, target = _living(world, ledger, witness_id), _living(world, ledger, target_id)
        if witness is None or target is None:
            return {"accepted": False, "reason": "actor_unavailable"}
        confidence = self._confidence(world, witness, target)
        if confidence < _RELIABLE_SIGHT:
            return {"accepted": False, "reason": "unreliable_evidence"}
        self._relay(world, ledger, witness, target, confidence)
        return {"accepted": True, "reporter": witness_id, "target": target_id, "confidence": confidence}

    def _offense(self, world: WorldState, ledger: CultivationLedger, actor: Entity, zone: str, behavior: str) -> dict:
        result = {"accepted": False, "reason": behavior, "zone": zone}
        case_group = f"{zone}:{behavior}:{actor.id}"
        existing = self.state["active_cases"].get(case_group)
        if existing is not None:
            return {**result, "case": deepcopy(self.state["cases"][existing]), "new_case": False}

        witnesses = []
        for identity, rules in sorted(self.actors.items()):
            if zone not in rules.enforces or identity == actor.id:
                continue
            guard = _living(world, ledger, identity)
            if guard is not None and permission_zone_at(guard.pos) == zone:
                witnesses.append((self._confidence(world, guard, actor), guard))
        evidence = [(score, guard) for score, guard in witnesses if score >= _RELIABLE_SIGHT]
        if evidence:
            confidence, witness = max(evidence, key=lambda entry: entry[0])
            reporter = witness.id
        elif zone == _CITY:
            confidence, reporter, witness = 1., "m2:tianxing-ward", None
        else:
            return result

        count = self.state["violations"].get(actor.id, 0) + 1
        key = f"m2:law:{case_group}:{count}"
        notice = _notice(world, ledger, key, "law_penalty", actor.pos,
                         actor=actor.id, zone=zone, behavior=behavior, reporter=reporter,
                         confidence=confidence, count=count)
        if notice is None:
            return result
        self.state["active_cases"][case_group] = key
        self.state["cases"][key] = notice
        self.state["violations"][actor.id] = count
        if witness is not None:
            self._relay(world, ledger, witness, actor, confidence)
        else:
            for _, guard in witnesses:
                self._store_pursuit(world, guard.id, reporter, actor, confidence)
        return {**result, "case": deepcopy(notice), "new_case": True}

    def flight_restriction(self, world: WorldState, actor: str = "player") -> tuple[str, str] | None:
        entity = world.entities.get(actor)
        if entity is None or not _is_natural_actor(entity):
            return None
        zone = permission_zone_at(entity.pos)
        if zone == _MARKET:
            return zone, "market_flight_restricted"
        practice = world.cultivation_practice
        lacks_mana = actor == "player" and practice is not None and practice.mana <= 0
        if zone == _CITY and (self._realm(world, actor) == 0 or lacks_mana):
            return zone, "city_flight_restricted"
        return None

    def check_flight(self, world: WorldState, ledger: CultivationLedger, actor: str = "player") -> dict:
        entity = _living(world, ledger, actor)
        if entity is None:
            return {"accepted": False, "reason": "actor_unavailable"}
        restriction = self.flight_restriction(world, actor)
        if restriction is not None:
            return self._offense(world, ledger, entity, *restriction)
        return {"accepted": True, "zone": permission_zone_at(entity.pos)}

    def _enter_event(self, world: WorldState, ledger: CultivationLedger, actor: Entity, name: str) -> dict:
        window = self.windows[name]
        round_id, phase = window.phase(world.tick)
        opening = f"m2:{window.opening}:{round_id}"
        if round_id < 0 or phase >= window.closes - window.opens or ledger.inspect(opening, world.tick) is None:
            return {"accepted": False, "reason": "event_closed"}
        x, z = LANDMARKS[window.landmark].entrance_xz
        if hypot(actor.pos[0] - x, actor.pos[2] - z) > 6:
            return {"accepted": False, "reason": "entrance_out_of_reach"}
        if abs(actor.pos[1] - actor.half[1] - world.surface(x, z).height) > 3:
            return {"accepted": False, "reason": "entrance_out_of_reach"}
        key = f"m2:{name.replace('_', '-')}-admission:{round_id}:{actor.id}"
        notice = _notice(world, ledger, key, f"{name}_admitted", actor.pos, actor=actor.id, round=round_id)
        if notice is not None:
            self.state["admissions"][key] = notice
        return {"accepted": True, "event_id": key, "round": round_id, "new_admission": notice is not None}

    def apply(self, world: WorldState, ledger: CultivationLedger, action: dict) -> dict:
        validate_action(action)
        return {"kind": action["kind"], **self._apply(world, ledger, action)}

    def _apply(self, world: WorldState, ledger: CultivationLedger, action: dict) -> dict:
        kind = action["kind"]
        if kind == "report_hostility":
            return self._report_hostility(world, ledger, action)
        actor = _living(world, ledger, action.get("actor", "player"))
        if actor is None:
            return {"accepted": False, "reason": "actor_unavailable"}
        if kind == "enter_event":
            return self._enter_event(world, ledger, actor, action["event"])
        zone = permission_zone_at(actor.pos)
        if kind == "market_trade":
            if zone == _MARKET and not self._actor(actor.id).trader:
                return self._offense(world, ledger, actor, zone, "market_trade_restricted")
            return {"accepted": True, "zone": zone}
        if zone != _CITY:
            return {"accepted": False, "reason": "outside_city"}
        maximum = _MAX_LAYER[self._realm(world, actor.id)]
        if action["layer"] > maximum:
            return {**self._offense(world, ledger, actor, zone, "residence_restricted"), "max_layer": maximum}
        self.state["residences"][actor.id] = action["layer"]
        return {"accepted": True, "layer": action["layer"], "max_layer": maximum}

    def _window_events(self, world: WorldState, ledger: CultivationLedger) -> list[dict]:
        notices = []
        for name, window in self.windows.items():
            round_id, phase = window.phase(world.tick)
            if round_id < 0:
                continue
            opening = f"m2:{window.opening}:{round_id}"
            if phase == 0:
                key, kind = opening, window.opening.replace("-", "_")
            elif phase == window.closes - window.opens and ledger.inspect(opening, world.tick) is not None:
                key, kind = f"m2:{name.replace('_', '-')}-close:{round_id}", f"{name}_close"
            else:
                continue
            x, z = LANDMARKS[window.landmark].entrance_xz
            notice = _notice(world, ledger, key, kind, (x, 0., z), round=round_id, landmark=window.landmark)
            if notice is not None:
                notices.append(notice)
        return notices

    def _battle_events(self, world: WorldState, ledger: CultivationLedger) -> list[dict]:
        notices = []
        for battle in _BATTLES:
            resolved = f"m2:{battle.resolved}"
            if ledger.inspect(resolved, world.tick) is not None:
                continue
            attacker_faction = self._actor(battle.attacker).faction or battle.attacker_faction
            defender_faction = self._actor(battle.defender).faction or battle.defender_faction
            if self.relation(attacker_faction, defender_faction) >= 0:
                continue
            contact = f"m2:{battle.contact}"
            attacker_down = _dead(world, ledger, battle.attacker)
            defender_down = _dead(world, ledger, battle.defender)
            x, z = LANDMARKS[battle.landmark].center_xz
            position = (x, 0., z)
            if ledger.inspect(contact, world.tick) is None:
                entrant = world.entities.get(battle.attacker)
                defender = world.entities.get(battle.defender)
                if entrant is None or defender is None:
                    continue
                if hypot(entrant.pos[0] - x, entrant.pos[2] - z) > 48 or hypot(defender.pos[0] - x, defender.pos[2] - z) > 48:
                    continue
                if attacker_down and not _recorded_death_now(ledger, battle.attacker, world.tick):
                    continue
                if defender_down and not _recorded_death_now(ledger, battle.defender, world.tick):
                    continue
                notice = _notice(world, ledger, contact, battle.contact.replace("-", "_"), position,
                                 target=battle.attacker, landmark=battle.landmark)
                if notice is not None:
                    notices.append(notice)
            if not (attacker_down or defender_down):
                continue
            for fallen, result, target in ((defender_down, battle.defender_fallen, battle.defender),
                                           (attacker_down, battle.attacker_fallen, battle.attacker)):
                if fallen:
                    notice = _notice(world, ledger, f"m2:{result}", result.replace("-", "_"), position, target=target)
                    if notice is not None:
                        notices.append(notice)
            controller = defender_faction if attacker_down else attacker_faction
            details = {"array_breached": defender_down} if battle.landmark == "huanglong-defense" else {}
            report = _notice(world, ledger, resolved, battle.resolved.replace("-", "_"), position,
                             controller=controller, attacker_fallen=attacker_down, defender_fallen=defender_down,
                             landmark=battle.landmark, **details)
            if report is not None:
                self.state["battles"][battle.landmark] = report
                notices.append(deepcopy(report))
        return notices

    def advance(self, world: WorldState, ledger: CultivationLedger) -> list[dict]:
        notices = self._window_events(world, ledger)
        for case_group, key in list(self.state["active_cases"].items()):
            case = self.state["cases"][key]
            actor = world.entities.get(case["actor"])
            if actor is not None and permission_zone_at(actor.pos) != case["zone"]:
                del self.state["active_cases"][case_group]
        for observer, targets in list(self.state["pursuits"].items()):
            if _dead(world, ledger, observer):
                del self.state["pursuits"][observer]
                continue
            for target in list(targets):
                if _dead(world, ledger, target):
                    del targets[target]
            if not targets:
                del self.state["pursuits"][observer]
        flying = (entity for entity in world.entities.values() if entity.stance == "flying" and _is_natural_actor(entity))
        for actor in sorted(flying, key=lambda entity: entity.id):
            flight = self.check_flight(world, ledger, actor.id)
            if not flight["accepted"]:
                actor.stance = "airborne"
            if flight.get("new_case"):
                notices.append(flight["case"])
        notices.extend(self._battle_events(world, ledger))
        return notices
