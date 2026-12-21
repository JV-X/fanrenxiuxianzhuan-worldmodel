"""法宝及阵法的确定性参考结算。"""

from collections import Counter
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field
from math import dist, fsum, hypot, prod, ulp

from worldmodel.schema.cultivation_ledger import CultivationLedger, identity_key
from worldmodel.schema.units import Position, chunk_at
from worldmodel.schema.world_state import Entity, WorldState, ZERO_VECTOR, finite_number, vector3
from worldmodel.sim.geometry import EPSILON, add, box_contact, line_blocked, scale, subtract
from worldmodel.sim.m2_wings import BURST_COOLDOWN_TICKS, BURST_DISTANCE, burst_path

_CHANNELS = ("physical", "visible", "spirit")
_EQUIPMENT = {"relic", "sword_set", "wind_thunder_wings"}
_DURABLE = _EQUIPMENT | {"sword", "array_disc"}
_TALISMAN_EFFECTS = {"attack", "shield", "escape", "concealment", "message"}
_RUIN_ACTIONS = {"pass_ruin_gate", "claim_ruin", "reset_ruin"}
_STONE_ENERGY = 20


def reference_blend_channels(prior, active):
    return {key: 1. - (1. - prior[key]) * (1. - active[key]) for key in _CHANNELS}


def _word(value: object) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("预期非空且首尾无空白的字符串")
    return value


def _boolean(value: object) -> bool:
    if type(value) is not bool:
        raise ValueError("预期布尔值")
    return value


def _number(value: object, lower: float = 0., upper: float = 2**53) -> float:
    if not finite_number(value) or not lower <= value <= upper:
        raise ValueError(f"数值须在 {lower} 至 {upper} 之间")
    return float(value)


def _positive(value: object) -> float:
    return _number(value, lower=EPSILON)


def _fraction(value: object) -> float:
    return _number(value, upper=1.)


def _integer(value: object, lower: int = 0, upper: int = 2**31 - 1) -> int:
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"预期 {lower} 至 {upper} 的整数")
    return value


def _positive_int(value: object) -> int:
    return _integer(value, lower=1)


def _extent(value: object) -> Position:
    half = vector3(value)
    if min(half) <= 0:
        raise ValueError("尺寸须为正")
    return half


def _parse(data: object, required: dict, optional: dict | None = None) -> dict:
    optional = optional or {}
    if not isinstance(data, dict) or required.keys() - data.keys() or data.keys() - (required.keys() | optional.keys()):
        raise ValueError("法宝或阵法字段不匹配")
    return {**{key: read(data[key]) for key, read in required.items()},
            **{key: read(data[key]) if key in data else default for key, (read, default) in optional.items()}}


def _definitions(data: object, read: Callable) -> dict:
    if not isinstance(data, dict):
        raise ValueError("预期以修仙身份编号为键的对象")
    return {identity_key(key): read(value) for key, value in data.items()}


def _optional_identity(value: object) -> str | None:
    return None if value is None else identity_key(value)


def _item(data: object) -> dict:
    kind = data.get("kind") if isinstance(data, dict) else None
    if not isinstance(kind, str):
        raise ValueError("物品须有明确类型")
    required = {"kind": _word}
    optional = {}
    if kind in _DURABLE:
        optional["durability"] = (_fraction, 1.)
    if kind in _EQUIPMENT:
        optional.update(realm=(lambda value: _integer(value, upper=4), 1),
                        mana_cost=(_number, 5.))
    if kind == "sword_set":
        optional["array_active"] = (_boolean, False)
    if kind == "sword":
        required["set"] = identity_key
        optional["projection"] = (_boolean, False)
    elif kind == "bag":
        required["capacity"] = _positive
    elif kind == "talisman":
        required["effect"] = _word
        optional["strength"] = (_positive, 20.)
    elif kind == "cry_soul":
        optional["last_attack"] = (_integer, 0)
    elif kind not in _DURABLE | {"permit", "spirit_stone"}:
        raise ValueError("未知法宝物品类型")
    if kind == "wind_thunder_wings":
        optional["ready_at"] = (_integer, 0)
    item = _parse(data, required, optional)
    if kind == "talisman" and item["effect"] not in _TALISMAN_EFFECTS:
        raise ValueError("未知符箓效果")
    return item


def _channels(data: object) -> dict:
    return _parse(data, {}, {key: (_fraction, 0.) for key in _CHANNELS})


def _formation(data: object) -> dict:
    row = _parse(data, {"position": vector3, "half": _extent, "channels": _channels}, {
        "cost": (_positive_int, 1), "capacity": (_positive_int, 100), "energy": (_integer, 0),
        "feedback": (_fraction, 0.), "active": (_boolean, False), "broken": (_boolean, False),
        "revision": (_integer, 0), "illusion": (_boolean, False), "active_since": (_integer, 0),
        "disc": (_optional_identity, None), "disc_operator": (_optional_identity, None),
        "signal_energy": (_fraction, 0.),
    })
    if row["energy"] > row["capacity"] or (row["broken"] and row["energy"]):
        raise ValueError("阵法储能超出可用容量")
    if row["active"] and (row["broken"] or not row["energy"]):
        raise ValueError("阵法开启须有能量且阵眼完整")
    if row["disc"] is None and row["disc_operator"] is not None:
        raise ValueError("未配置阵盘时不能登记阵盘操作者")
    if row["disc"] is not None and (not row["illusion"] or row["active"] and row["disc_operator"] is None):
        raise ValueError("千音幻化阵须配置幻象，开启时须有阵盘操作者")
    return row


def _portal(data: object) -> dict:
    return _parse(data, {"position": vector3, "destination": identity_key, "permit": identity_key}, {
        "cost": (_number, 0.), "enabled": (_boolean, True),
        "formation": (lambda value: None if value is None else identity_key(value), None),
    })


def _optional_word(value: object) -> str | None:
    return None if value is None else _word(value)


def _puppet(data: object) -> dict:
    state = _parse(data, {"energy": _integer}, {
        "control_range": (_positive, 64.), "command": (_word, "stop"), "owner": (_optional_word, None),
        "ordered_at": (_integer, 0),
    })
    if state["command"] not in {"move", "guard", "stop"} or (
        state["command"] != "stop" and (not state["energy"] or state["owner"] is None)
    ):
        raise ValueError("无效的傀儡运行状态")
    if state["owner"] is not None:
        identity_key(state["owner"])
    return state


def _swarm(data: object) -> dict:
    if not isinstance(data, dict) or data.keys() != {"groups"} or not isinstance(data["groups"], dict):
        raise ValueError("虫群须定义分组")
    groups = {_word(key): _parse(group, {"count": _positive_int}, {"target": (_optional_word, None)})
              for key, group in data["groups"].items()}
    if sum(group["count"] for group in groups.values()) > 2**31 - 1:
        raise ValueError("虫群数量超出范围")
    if groups.get("home", {}).get("target") is not None:
        raise ValueError("回收区不能黏附外部目标")
    return groups


def _gates(value: object) -> tuple[Position, Position, Position]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("虚天殿须有三个有序关卡")
    return tuple(vector3(position) for position in value)


def _gate(value: object) -> int:
    return _integer(value, lower=1, upper=3)


def _ruin(data: object) -> dict:
    return _parse(data, {"gates": _gates, "inner_formation": identity_key, "tripod": identity_key}, {
        "progress": (lambda value: _definitions(value, _gate), {}),
    })


def _identities(data: object) -> tuple[str, ...]:
    if not isinstance(data, (tuple, list)) or not data:
        raise ValueError("傀儡命令须指定编组")
    keys = tuple(identity_key(value) for value in data)
    if len(set(keys)) != len(keys):
        raise ValueError("同一傀儡只可出现在编组中一次")
    return keys


_ACTION_FIELDS = {
    "equip_relic": {"item": identity_key},
    "detach_relic": {"item": identity_key},
    "damage_relic": {"item": identity_key, "amount": _fraction},
    "nurture_relic": {"item": identity_key},
    "form_sword_array": {"item": identity_key},
    "use_talisman": {"item": identity_key, "target": _word},
    "feed_formation": {"formation": identity_key, "stone": identity_key},
    "set_formation": {"formation": identity_key, "enabled": _boolean},
    "break_formation": {"formation": identity_key},
    "repair_formation": {"formation": identity_key, "stone": identity_key},
    "teleport": {"portal": identity_key, "event_id": _word},
    "store_item": {"container": identity_key, "item": identity_key},
    "retrieve_item": {"container": identity_key, "item": identity_key},
    "burst_wings": {"item": identity_key, "direction": vector3},
    "order_puppets": {"puppets": _identities, "command": _word, "direction": vector3},
    "split_swarm": {"swarm": identity_key, "group": _word, "new_group": _word, "count": _positive_int},
    "attach_swarm": {"swarm": identity_key, "group": _word, "target": _word},
    "merge_swarm": {"swarm": identity_key, "group": _word, "into": _word},
    "recall_swarm": {"swarm": identity_key, "group": _word, "losses": _integer},
    "command_soul": {"item": identity_key, "target": _word},
    "pass_ruin_gate": {"ruin": identity_key, "gate": _gate},
    "claim_ruin": {"ruin": identity_key},
    "reset_ruin": {"ruin": identity_key},
}
ACTIONS = frozenset(_ACTION_FIELDS)


def validate_action(action: object) -> dict:
    kind = action.get("kind") if isinstance(action, dict) else None
    if not isinstance(kind, str) or kind not in ACTIONS:
        raise ValueError("未知法宝或阵法动作")
    return _parse(action, {"kind": _word, "actor": identity_key, **_ACTION_FIELDS[kind]})


def _reject(reason: str) -> dict:
    return {"applied": False, "reason": reason}


def _held(ledger: CultivationLedger, tick: int, actor: str, item: str) -> bool:
    state = ledger.inspect(item, tick)
    return state is not None and state["kind"] == "item" and state["holder"] == actor


def _entity_id(actor: str) -> str:
    return "player" if actor == "m2:player" else actor


def _society(world: WorldState):
    runtime = world.cultivation_runtime
    return runtime.components.get("society") if runtime is not None else None


def _non_hostile_soul(world: WorldState, actor: Entity, target: Entity) -> bool:
    society = _society(world)
    if society is None:
        return False
    source, recipient = society.actors.get(actor.id), society.actors.get(target.id)
    if source is None or recipient is None or not source.faction or not recipient.faction:
        return False
    if source.faction == recipient.faction:
        return True
    pair = tuple(sorted((source.faction, recipient.faction)))
    return pair in society.relations and society.relation(*pair) >= 0.


def _xutian_admitted(world: WorldState, ledger: CultivationLedger, actor: Entity) -> bool:
    society = _society(world)
    if society is None:
        return True
    window = society.windows["xutian"]
    round_id, phase = window.phase(world.tick)
    if round_id < 0 or phase >= window.closes - window.opens:
        return False
    opening = f"m2:{window.opening}:{round_id}"
    admission = f"m2:xutian-admission:{round_id}:{actor.id}"
    return (admission in society.state["admissions"]
            and (ledger.inspect(opening, world.tick) or {}).get("kind") == "milestone"
            and (ledger.inspect(admission, world.tick) or {}).get("kind") == "milestone")


def _entity_region(entity: Entity) -> tuple[int, int]:
    return chunk_at(entity.pos[0], entity.pos[2])


def _consume(world: WorldState, ledger: CultivationLedger, item: str) -> bool:
    event = {"event_id": f"relic:consume:{item}", "kind": "consume_item", "identity": item}
    try:
        batch = ledger.prepare(world.tick, [event])
    except ValueError:
        return False
    if not batch.events:
        return False
    ledger.commit(world.tick, batch)
    entity = world.entities.get(item)
    if entity is not None:
        entity.integrity = 0.
        entity.solid = False
        entity.attached_to = entity.container_id = entity.support_parent = None
    return True


def _family(world: WorldState, root: Entity) -> dict[str, Entity]:
    children: dict[str, list[Entity]] = {}
    for entity in world.entities.values():
        parent = entity.attached_to or entity.container_id
        if parent is not None:
            children.setdefault(parent, []).append(entity)
    family = {root.id: root}
    pending = [root.id]
    while pending:
        for child in children.get(pending.pop(), ()):
            if child.id not in family:
                family[child.id] = child
                pending.append(child.id)
    return family


def _creates_cycle(world: WorldState, child: Entity, parent: Entity) -> bool:
    visited = {child.id}
    while parent is not None:
        if parent.id in visited:
            return True
        visited.add(parent.id)
        parent = world.entities.get(parent.attached_to or parent.container_id or parent.support_parent)
    return False


def _place_cargo(world: WorldState, cargo: Entity, center: Position, box: Entity) -> None:
    offset = subtract(center, cargo.pos)
    for entity in _family(world, cargo).values():
        entity.pos = add(entity.pos, offset)
        entity.vel, entity.acc = box.vel, box.acc


def _contains(point: Position, center: Position, half: Position) -> bool:
    return all(abs(value - core) <= radius for value, core, radius in zip(point, center, half, strict=True))


def _touch(first: Entity, second: Entity) -> bool:
    offset = subtract(first.pos, second.pos)
    half = add(first.half, second.half)
    return hypot(*(max(0., abs(delta) - radius) for delta, radius in zip(offset, half, strict=True))) <= .25


def _volume(entity: Entity) -> float:
    return 8. * prod(entity.half)


def _destroyed(artifact: str, entity: Entity | None) -> dict:
    if entity is not None:
        entity.integrity = 0.
        entity.attached_to = entity.container_id = entity.support_parent = None
        entity.solid = False
    return {"item": artifact, "event_id": f"relic:destroyed:{artifact}"}


def _landing_surface(world: WorldState, position: Position, half: Position) -> bool:
    x, y, z = position
    barriers = getattr(world, "landmarks", None)
    if barriers and barriers.sweep(position, position, half) < 1.:
        return False
    foot = y - half[1]
    for dx, dz in ((0., 0.), (-half[0], -half[2]), (-half[0], half[2]),
                   (half[0], -half[2]), (half[0], half[2])):
        sx, sz = x + dx, z + dz
        coord = chunk_at(sx, sz)
        chunk = world.chunks.get(coord)
        if chunk is None and world.passive_snapshot is not None:
            chunk = world.passive_snapshot(coord)
        if chunk is None:
            chunk = world.make_chunk(coord)
        height, _ = chunk.ground(sx, sz)
        if not height - EPSILON <= foot <= height + .2:
            return False
    return True


@dataclass(slots=True)
class Relics:
    items: dict[str, dict] = field(default_factory=dict)
    formations: dict[str, dict] = field(default_factory=dict)
    portals: dict[str, dict] = field(default_factory=dict)
    effects: dict[str, dict] = field(default_factory=dict)
    stored: dict[str, bool] = field(default_factory=dict)
    puppets: dict[str, dict] = field(default_factory=dict)
    swarms: dict[str, dict] = field(default_factory=dict)
    ruins: dict[str, dict] = field(default_factory=dict)
    last_tick: int = 0
    last_wing_burst: int = 0
    blend_channels: Callable[[dict, dict, int], dict] | None = field(default=None, repr=False)

    @classmethod
    def from_dict(cls, data: object) -> "Relics":
        rows = _parse(data, {}, {
            "items": (lambda body: _definitions(body, _item), {}),
            "formations": (lambda body: _definitions(body, _formation), {}),
            "portals": (lambda body: _definitions(body, _portal), {}),
            "effects": (_effects, {}),
            "stored": (lambda body: _definitions(body, _boolean), {}),
            "puppets": (lambda body: _definitions(body, _puppet), {}),
            "swarms": (lambda body: _definitions(body, _swarm), {}),
            "ruins": (lambda body: _definitions(body, _ruin), {}),
            "last_tick": (_integer, 0),
            "last_wing_burst": (_integer, 0),
        })
        sword_counts = Counter()
        for key, item in rows["items"].items():
            if item["kind"] == "sword":
                if rows["items"].get(item["set"], {}).get("kind") != "sword_set":
                    raise ValueError(f"飞剑 {key} 未配置有效的剑阵法宝")
                if not item["projection"]:
                    sword_counts[item["set"]] += 1
        if any(count > 72 for count in sword_counts.values()):
            raise ValueError("同一套青竹蜂云剑最多有 72 柄实体剑")
        discs = [row["disc"] for row in rows["formations"].values() if row["disc"] is not None]
        if (len(discs) != len(set(discs))
                or any(rows["items"].get(disc, {}).get("kind") != "array_disc" for disc in discs)):
            raise ValueError("每道千音幻化阵须绑定独有且有效的阵盘")
        for portal in rows["portals"].values():
            if portal["formation"] is not None and portal["formation"] not in rows["formations"]:
                raise ValueError("传送阵的供能阵眼未配置")
        for ruin in rows["ruins"].values():
            if ruin["inner_formation"] not in rows["formations"]:
                raise ValueError("虚天殿的内殿阵眼未配置")
        return cls(**rows)

    def to_dict(self) -> dict:
        return deepcopy({"items": self.items, "formations": self.formations, "portals": self.portals,
                         "effects": self.effects, "stored": self.stored, "puppets": self.puppets,
                         "swarms": {key: {"groups": groups} for key, groups in self.swarms.items()},
                         "ruins": self.ruins, "last_tick": self.last_tick, "last_wing_burst": self.last_wing_burst})

    def apply(self, world: WorldState, ledger: CultivationLedger, action: dict, *,
              landing_entities: Callable[[WorldState, tuple[int, int]], Iterable[Entity]] | None = None) -> dict:
        args = validate_action(action)
        kind, actor_id = args.pop("kind"), args.pop("actor")
        state = ledger.inspect(actor_id, world.tick)
        actor = world.entities.get(_entity_id(actor_id))
        if (world.tick < 1 or actor is None or actor.health <= 0 or actor.integrity <= 0
                or state is None or state["kind"] != "creature" or not state["alive"]):
            return _reject("无可行动的修仙角色")
        if kind in {"equip_relic", "teleport", "burst_wings"}:
            args["landing_entities"] = landing_entities
        inner_core = kind == "break_formation" and any(
            ruin["inner_formation"] == args["formation"] for ruin in self.ruins.values()
        )
        if (kind in _RUIN_ACTIONS or inner_core) and not _xutian_admitted(world, ledger, actor):
            return {"kind": kind, **_reject("虚天殿须持本轮有效的入场资格")}
        handler = getattr(self, f"_{kind}")
        return {"kind": kind, **handler(world, ledger, actor_id, actor, **args)}

    def advance(self, world: WorldState, ledger: CultivationLedger) -> list[dict]:
        if world.tick <= self.last_tick:
            return []
        elapsed = world.tick - self.last_tick
        self.last_tick = world.tick
        events = self.close_inoperable_formations(world, ledger)
        for identity, formation in self.formations.items():
            if formation["active"]:
                powered_steps = max(0, min(elapsed, world.tick - formation["active_since"]))
                formation["energy"] = max(0, formation["energy"] - formation["cost"] * powered_steps)
                if not formation["energy"]:
                    formation["active"] = False
                    formation["disc_operator"] = None
                    events.append({"kind": "formation_depleted", "formation": identity})
        self.effects = {key: value for key, value in self.effects.items() if value["until"] > world.tick}
        for identity, item in self.items.items():
            entity = world.entities.get(identity)
            if item["kind"] not in _DURABLE or entity is None:
                continue
            if item["durability"] > 0 and entity.integrity <= 0:
                events.append({"kind": "relic_destroyed", **_destroyed(identity, entity)})
            item["durability"] = min(item["durability"], entity.integrity)
            if entity.attached_to == "player" and not _held(ledger, world.tick, "m2:player", identity):
                entity.attached_to = None
                entity.solid = item["durability"] > 0
            if item["kind"] == "sword_set" and not entity.attached_to:
                item["array_active"] = False
        for identity in tuple(self.stored):
            entity = world.entities.get(identity)
            if entity is not None and entity.container_id is None:
                entity.solid = self.stored.pop(identity) and entity.integrity > 0
        self._advance_puppets(world, ledger, elapsed)
        self._advance_swarms(world, ledger)
        return events

    def formation_at(self, position: Position) -> list[dict]:
        return [{"formation": key, "illusion": row["illusion"], "channels": dict(row["channels"])}
                for key, row in sorted(self.formations.items())
                if row["active"] and _contains(position, row["position"], row["half"])]

    def _valid_disc(self, world, ledger, row, owner):
        disc = row["disc"]
        item = self._owned_item(world, ledger, disc, owner, "array_disc")
        if item is None or item["durability"] <= 0:
            return False
        disc_entity = world.entities.get(disc)
        operator = world.entities.get(_entity_id(owner))
        return ((disc_entity is None or disc_entity.integrity > 0)
                and (operator is None or operator.integrity > 0 and operator.health > 0)
                and ledger.inspect(owner, world.tick)["alive"])

    def inoperable_formations(self, world, ledger):
        for identity, row in self.formations.items():
            if row["active"] and row["disc"] is not None and not self._valid_disc(
                world, ledger, row, row["disc_operator"]
            ):
                yield identity

    def close_inoperable_formations(self, world, ledger):
        results = []
        for identity in self.inoperable_formations(world, ledger):
            self.formations[identity].update(active=False, disc_operator=None)
            results.append({"kind": "formation_disc_lost", "formation": identity})
        return results

    def occlusion(self, world: WorldState, start: Position, end: Position) -> dict:
        endpoint_entities = (entity.id for entity in world.entities.values()
                             if _contains(start, entity.pos, entity.half) or _contains(end, entity.pos, entity.half))
        geometry = float(line_blocked(world, start, end, ignore=endpoint_entities))
        signals = self.formation_occlusion(start, end, tick=world.tick)
        if geometry:
            signals.update(physical=1., visible=1.)
        return signals

    def formation_occlusion(self, start: Position, end: Position, *, via: Position | None = None,
                            tick: int | None = None) -> dict:
        signals = {"physical": 0., "visible": 0., "spirit": 0.}
        segments = ((start, subtract(end, start)),) if via is None else (
            (start, subtract(via, start)), (via, subtract(end, via)),
        )
        for formation in self.formations.values():
            if formation["active"] and any(box_contact(origin, delta, formation["position"], formation["half"])
                                           for origin, delta in segments):
                active = formation["channels"]
                if self.blend_channels is None:
                    signals = reference_blend_channels(signals, active)
                else:
                    signals = self.blend_channels(signals, active, self.last_tick if tick is None else tick)
        return signals

    def _owned_item(self, world, ledger, identity, actor, kind=None):
        item = self.items.get(identity)
        if (item is not None and (kind is None or item["kind"] == kind)
                and _held(ledger, world.tick, actor, identity)):
            return item
        return None

    def _equip_relic(self, world, ledger, owner, actor, *, item, landing_entities):
        spec = self._owned_item(world, ledger, item, owner)
        practice = world.cultivation_practice
        if (spec is None or spec["kind"] not in _EQUIPMENT or not spec["durability"] or actor.id != "player"
                or practice is None or practice.realm < spec["realm"] or practice.mana < spec["mana_cost"]):
            return _reject("祭宝要求持有完好法宝，且修为和灵力足够")
        entity = world.entities.get(item)
        if entity is not None and (entity.attached_to or entity.container_id or entity.integrity <= 0
                                   or _creates_cycle(world, entity, actor)):
            return _reject("法宝不能重复挂载或形成循环")
        if entity is None:
            if landing_entities is not None and any(
                saved.id == item for region in world.offscreen_coords for saved in landing_entities(world, region)
            ):
                return _reject("法宝原件在其他区块")
            entity = Entity(item, "metal", actor.pos, half=(.2, .2, .2), kind=spec["kind"],
                            integrity=spec["durability"], solid=False)
            world.add(entity)
        position = add(actor.pos, (actor.half[0] + entity.half[0] + .01, 0., 0.))
        entity.pos, entity.vel, entity.acc = position, actor.vel, actor.acc
        entity.attached_to, entity.support_parent, entity.static = actor.id, None, False
        practice.mana -= spec["mana_cost"]
        return {"applied": True, "item": item}

    def _detach_relic(self, world, ledger, owner, actor, *, item):
        entity = world.entities.get(item)
        if self._owned_item(world, ledger, item, owner) is None or entity is None or entity.attached_to != actor.id:
            return _reject("未挂载这件法宝")
        entity.attached_to = None
        entity.static = False
        entity.solid = entity.integrity > 0
        if self.items[item]["kind"] == "sword_set":
            self.items[item]["array_active"] = False
        return {"applied": True}

    def _open_container(self, world, ledger, owner, actor, container, item):
        config = self._owned_item(world, ledger, container, owner, "bag")
        bag, cargo = world.entities.get(container), world.entities.get(item)
        if (config is None or bag is None or cargo is None or bag is cargo
                or bag.sealed or bag.integrity <= 0 or bag.container_id or not _touch(actor, bag)
                or cargo.integrity <= 0 or not _held(ledger, world.tick, owner, item)):
            return None
        return config, bag, cargo

    def _store_item(self, world, ledger, owner, actor, *, container, item):
        state = self._open_container(world, ledger, owner, actor, container, item)
        if state is None:
            return _reject("需要接触正常开启且归自己持有的容器与物品")
        config, bag, cargo = state
        if (cargo.container_id or cargo.attached_to not in {None, actor.id} or not _touch(bag, cargo)
                or _creates_cycle(world, cargo, bag)):
            return _reject("收纳距离、父体或循环关系不符")
        volumes = [_volume(entity) for entity in world.entities.values() if entity.container_id == container]
        occupied = fsum((*volumes, _volume(cargo)))
        capacity = config["capacity"]
        # 允许正好装满时半长相乘的浮点舍入误差。
        if occupied > capacity + 4 * ulp(capacity):
            return _reject("容器容量不足")
        self.stored[item] = cargo.solid
        _place_cargo(world, cargo, bag.pos, bag)
        cargo.container_id = container
        cargo.attached_to = cargo.support_parent = None
        cargo.solid = False
        return {"applied": True, "occupied": min(occupied, capacity)}

    def _retrieve_item(self, world, ledger, owner, actor, *, container, item):
        state = self._open_container(world, ledger, owner, actor, container, item)
        if state is None or state[2].container_id != container:
            return _reject("容器中没有可取的物品")
        _, bag, cargo = state
        opening = add(bag.pos, (0., bag.half[1] + cargo.half[1] + .01, 0.))
        _place_cargo(world, cargo, opening, bag)
        cargo.static = False
        cargo.container_id = None
        cargo.solid = self.stored.pop(item, True)
        return {"applied": True}

    def _burst_wings(self, world, ledger, owner, actor, *, item, direction, landing_entities=None):
        config = self._owned_item(world, ledger, item, owner, "wind_thunder_wings")
        wings = world.entities.get(item)
        practice = world.cultivation_practice
        magnitude = hypot(*direction)
        if (config is None or wings is None or not config["durability"] or wings.integrity <= 0
                or wings.attached_to != actor.id or wings.container_id is not None
                or actor.stance not in {"airborne", "flying"} or actor.static
                or actor.attached_to is not None or actor.container_id is not None or actor.support_parent is not None
                or world.tick < config["ready_at"] or actor.id != "player" or practice is None
                or world.tick == self.last_wing_burst
                or practice.realm < config["realm"] or practice.mana < config["mana_cost"] or magnitude <= EPSILON):
            return _reject("风雷翅冲刺需要挂载、腾空、足够灵力和冷却结束")
        start = actor.pos
        family = _family(world, actor)
        delta = scale(direction, BURST_DISTANCE / magnitude)
        travel, blocker = burst_path(world, actor, wings, family, delta, self.formations, landing_entities)
        shift = scale(delta, travel / BURST_DISTANCE)
        end = add(start, shift)
        distance = dist(start, end)
        if not EPSILON < distance <= BURST_DISTANCE + EPSILON:
            return {**_reject("风雷翅前方没有可用的冲刺距离"), "blocked_by": blocker}
        region = chunk_at(end[0], end[2])
        if region != ledger.inspect(owner, world.tick)["region"]:
            event = {"event_id": f"relic:wing-travel:{owner}:{world.tick}", "kind": "move_creature",
                     "identity": owner, "region": region}
            try:
                batch = ledger.prepare(world.tick, [event])
            except ValueError:
                return _reject("风雷翅跨区与已有因果记录冲突")
            if not batch.events:
                return _reject("风雷翅跨区已经结算")
            ledger.commit(world.tick, batch)
        if blocker is not None:
            actor.vel, actor.acc = ZERO_VECTOR, ZERO_VECTOR
        for entity in family.values():
            entity.pos = add(entity.pos, shift)
            entity.vel, entity.acc = actor.vel, actor.acc
        practice.mana -= config["mana_cost"]
        self.last_wing_burst = world.tick
        config["ready_at"] = world.tick + BURST_COOLDOWN_TICKS
        return {"applied": True, "item": item, "tick": world.tick, "ready_at": config["ready_at"],
                "start": start, "end": end, "distance": distance, "blocked_by": blocker,
                "wing_states": ["extended", "folded"]}

    def _change_durability(self, world, ledger, owner, item, amount):
        spec = self._owned_item(world, ledger, item, owner)
        if spec is None or spec["kind"] not in _DURABLE:
            return _reject("未持有可结算耐久的法宝")
        entity = world.entities.get(item)
        prior = min(spec["durability"], entity.integrity) if entity is not None else spec["durability"]
        if prior <= 0:
            return _reject("法宝已经报废")
        durability = spec["durability"] = max(0., min(1., prior + amount))
        if entity is not None:
            entity.integrity = durability
        result = {"applied": True, "item": item, "durability": durability}
        if durability == 0:
            result.update(_destroyed(item, entity))
        return result

    def _damage_relic(self, world, ledger, owner, actor, *, item, amount):
        return self._change_durability(world, ledger, owner, item, -amount)

    def _nurture_relic(self, world, ledger, owner, actor, *, item):
        practice = world.cultivation_practice
        if actor.id != "player" or practice is None or practice.mana < 2:
            return _reject("温养所需灵力不足")
        result = self._change_durability(world, ledger, owner, item, .25)
        if result["applied"]:
            practice.mana -= 2
        return result

    def _form_sword_array(self, world, ledger, owner, actor, *, item):
        entity = world.entities.get(item)
        spec = self._owned_item(world, ledger, item, owner, "sword_set")
        if (spec is None or not spec["durability"] or entity is None or entity.integrity <= 0
                or entity.attached_to != actor.id):
            return _reject("剑阵要求祭起整套法宝")
        spec["array_active"] = True
        return {"applied": True, **self._usable_swords(world, ledger, owner, item)}

    def array_status(self, world: WorldState, ledger: CultivationLedger, item: str) -> dict | None:
        spec, entity = self.items.get(item), world.entities.get(item)
        owner = "m2:player"
        if (spec is None or spec["kind"] != "sword_set" or not spec["array_active"] or spec["durability"] <= 0
                or entity is None or entity.attached_to != "player" or entity.integrity <= 0
                or not _held(ledger, world.tick, owner, item)):
            return None
        return self._usable_swords(world, ledger, owner, item)

    def _usable_swords(self, world, ledger, owner, item):
        available = []
        for identity, sword in self.items.items():
            blade = world.entities.get(identity)
            if (sword["kind"] == "sword" and sword["set"] == item and not sword["projection"]
                    and sword["durability"] > 0 and (blade is None or (blade.integrity > 0 and not blade.container_id))
                    and _held(ledger, world.tick, owner, identity)):
                available.append(identity)
        return {"available": len(available), "complete": len(available) == 72, "swords": sorted(available)}

    def _use_talisman(self, world, ledger, owner, actor, *, item, target):
        spec = self._owned_item(world, ledger, item, owner, "talisman")
        if spec is None:
            return _reject("未持有可用的符箓")
        entity = world.entities.get(_entity_id(target))
        effect = spec["effect"]
        personal = effect in {"shield", "concealment", "escape"}
        if (entity is None or entity.integrity <= 0 or entity.health <= 0 or
                (personal and entity.id != actor.id) or (not personal and entity.id == actor.id) or
                (not personal and dist(actor.pos, entity.pos) > 64.)):
            return _reject("符箓目标无效")
        if effect == "attack" and self.occlusion(world, actor.pos, entity.pos)["physical"] >= 1.:
            return _reject("符箓施法路线被遮挡")
        if not _consume(world, ledger, item):
            return _reject("符箓已耗尽")
        if effect == "attack":
            shield = self.effects.get(f"shield:{entity.id}", {})
            blocked = 0.
            if shield and shield["until"] > world.tick:
                blocked = min(shield["strength"], spec["strength"])
                shield["strength"] -= blocked
            entity.health = max(0., entity.health - (spec["strength"] - blocked))
        elif effect == "escape":
            entity.vel = add(entity.vel, (0., min(12., spec["strength"]), 0.))
            entity.stance = "airborne"
        elif effect != "message":
            self.effects[f"{effect}:{entity.id}"] = {"strength": spec["strength"], "until": world.tick + 24}
        return {"applied": True, "item": item, "effect": effect, "target": entity.id,
                "event_id": f"relic:consume:{item}"}

    def _command_soul(self, world, ledger, owner, actor, *, item, target):
        spec = self._owned_item(world, ledger, item, owner, "cry_soul")
        enemy = world.entities.get(_entity_id(target))
        if (spec is None or spec["last_attack"] == world.tick or enemy is None or enemy is actor
                or enemy.kind != "yin_soul" or enemy.integrity <= 0 or enemy.health <= 0
                or dist(actor.pos, enemy.pos) > 64. or self.occlusion(world, actor.pos, enemy.pos)["spirit"] >= 1.):
            return _reject("啼魂未受当前主人有效控制，或目标不可攻击")
        if _non_hostile_soul(world, actor, enemy):
            return _reject("啼魂不能攻击同阵营或有非敌对条约的阴魂")
        spec["last_attack"] = world.tick
        enemy.health = max(0., enemy.health - 20.)
        return {"applied": True, "target": enemy.id, "event_id": f"relic:soul:{item}:{world.tick}"}

    def _puppet_in_control(self, world, ledger, identity, state, actor, owner):
        entity = world.entities.get(identity)
        if (actor is not None and actor.health > 0 and actor.integrity > 0 and entity is not None
                and entity.integrity > 0 and entity.health > 0 and
                dist(actor.pos, entity.pos) <= state["control_range"] and _held(ledger, world.tick, owner, identity)):
            return entity
        return None

    def _order_puppets(self, world, ledger, owner, actor, *, puppets, command, direction):
        magnitude = hypot(*direction)
        if command not in {"guard", "move", "stop"} or (command == "move" and magnitude <= EPSILON):
            return _reject("傀儡命令无效")
        group = []
        for identity in puppets:
            state = self.puppets.get(identity)
            entity = None if state is None else self._puppet_in_control(world, ledger, identity, state, actor, owner)
            if entity is None or (command != "stop" and state["energy"] <= 0):
                return _reject("有傀儡脱离控制、损坏或缺少供能")
            group.append((state, entity))
        velocity = scale(direction, 3. / magnitude) if command == "move" else ZERO_VECTOR
        for state, entity in group:
            ordered_at = world.tick if state["command"] == "stop" else state["ordered_at"]
            state.update(command=command, owner=owner if command != "stop" else None, ordered_at=ordered_at)
            entity.vel = velocity
        return {"applied": True, "puppets": list(puppets), "command": command}

    def _advance_puppets(self, world, ledger, elapsed):
        for identity, state in self.puppets.items():
            if state["command"] == "stop":
                continue
            owner = state["owner"]
            actor = world.entities.get(_entity_id(owner))
            entity = self._puppet_in_control(world, ledger, identity, state, actor, owner)
            if entity is not None:
                working_steps = max(0, min(elapsed, world.tick - state["ordered_at"]))
                state["energy"] = max(0, state["energy"] - working_steps)
                if state["energy"]:
                    continue
            state.update(command="stop", owner=None)
            entity = world.entities.get(identity)
            if entity is not None:
                entity.vel = entity.acc = ZERO_VECTOR

    def _swarm_owned(self, world, ledger, owner, swarm):
        return self.swarms.get(swarm) if _held(ledger, world.tick, owner, swarm) else None

    def _swarm_total(self, groups):
        return {"applied": True, "total": sum(group["count"] for group in groups.values())}

    def _split_swarm(self, world, ledger, owner, actor, *, swarm, group, new_group, count):
        groups = self._swarm_owned(world, ledger, owner, swarm)
        if (groups is None or group not in groups or new_group in groups or new_group == "home"
                or not count < groups[group]["count"]):
            return _reject("只有足量活虫才能拆出尚不存在的分组")
        source = groups[group]
        source["count"] -= count
        groups[new_group] = {"count": count, "target": source["target"]}
        return self._swarm_total(groups)

    def _attach_swarm(self, world, ledger, owner, actor, *, swarm, group, target):
        groups = self._swarm_owned(world, ledger, owner, swarm)
        entity = world.entities.get(_entity_id(target))
        if (groups is None or group == "home" or group not in groups or entity is None or entity is actor
                or entity.integrity <= 0 or entity.health <= 0 or dist(actor.pos, entity.pos) > 64.):
            return _reject("虫群分组或黏附目标不可用")
        groups[group]["target"] = entity.id
        return self._swarm_total(groups)

    def _merge_swarm(self, world, ledger, owner, actor, *, swarm, group, into):
        groups = self._swarm_owned(world, ledger, owner, swarm)
        if groups is None or group == into or group not in groups or into not in groups:
            return _reject("只能合并两个现存分组")
        if groups[group]["target"] != groups[into]["target"]:
            return _reject("合并前须让两组脱离不同的黏附目标")
        groups[into]["count"] += groups.pop(group)["count"]
        return self._swarm_total(groups)

    def _recall_swarm(self, world, ledger, owner, actor, *, swarm, group, losses):
        groups = self._swarm_owned(world, ledger, owner, swarm)
        if groups is None or group == "home" or group not in groups or losses > groups[group]["count"]:
            return _reject("回收损失不能超出当前分组活虫数")
        returned = groups.pop(group)["count"] - losses
        if returned:
            home = groups.setdefault("home", {"count": 0, "target": None})
            home["count"] += returned
        return self._swarm_total(groups)

    def _advance_swarms(self, world, ledger):
        for identity, groups in self.swarms.items():
            state = ledger.inspect(identity, world.tick)
            owner = state.get("holder") if state is not None else None
            actor = world.entities.get(_entity_id(owner)) if owner is not None else None
            for group in groups.values():
                if group["target"] is None:
                    continue
                target = world.entities.get(group["target"])
                if actor is None or target is None or target.health <= 0 or target.integrity <= 0 or dist(
                    actor.pos, target.pos
                ) > 64.:
                    group["target"] = None

    def _near_formation(self, formation, actor):
        config = self.formations.get(formation)
        return config if config is not None and dist(actor.pos, config["position"]) <= 3. else None

    def _feed_formation(self, world, ledger, owner, actor, *, formation, stone):
        row = self._near_formation(formation, actor)
        if row is None or row["broken"] or row["energy"] + _STONE_ENERGY > row["capacity"]:
            return _reject("阵眼无法收纳这份灵力")
        if (self._owned_item(world, ledger, stone, owner, "spirit_stone") is None
                or not _consume(world, ledger, stone)):
            return _reject("没有可用的灵石")
        row["energy"] += _STONE_ENERGY
        return {"applied": True, "energy": row["energy"]}

    def _set_formation(self, world, ledger, owner, actor, *, formation, enabled):
        row = self._near_formation(formation, actor)
        if row is None or (enabled and (row["broken"] or row["energy"] <= 0)):
            return _reject("阵眼损坏、供能不足或无法接触")
        result = {"applied": True, "active": enabled}
        if enabled and row["disc"] is not None:
            if not self._valid_disc(world, ledger, row, owner):
                return _reject("启阵须由持有有效核心阵盘的人操作")
            row["disc_operator"] = owner
        if enabled and not row["active"]:
            row["active_since"] = world.tick
            if row["signal_energy"]:
                result["signal_energy"] = row["signal_energy"]
        if not enabled:
            row["disc_operator"] = None
        row["active"] = enabled
        return result

    def _break_formation(self, world, ledger, owner, actor, *, formation):
        row = self._near_formation(formation, actor)
        if row is None or row["broken"]:
            return _reject("阵眼已破或无法接触")
        event_id = f"relic:break:{formation}:{row['revision']}"
        x, _, z = row["position"]
        event = {"event_id": event_id, "kind": "milestone", "identity": f"m2:{event_id}", "region": chunk_at(x, z)}
        try:
            batch = ledger.prepare(world.tick, [event])
        except ValueError:
            return _reject("破阵因果记录冲突")
        if not batch.events:
            return _reject("该次破阵已经结算")
        ledger.commit(world.tick, batch)
        feedback = row["energy"] * row["feedback"]
        row.update(active=False, broken=True, energy=0, disc_operator=None)
        actor.health = max(0., actor.health - feedback)
        return {"applied": True, "feedback": feedback, "event_id": event_id}

    def _repair_formation(self, world, ledger, owner, actor, *, formation, stone):
        row = self._near_formation(formation, actor)
        if row is None or not row["broken"] or self._owned_item(world, ledger, stone, owner, "spirit_stone") is None:
            return _reject("修阵需要接触破损阵眼及一枚灵石")
        if not _consume(world, ledger, stone):
            return _reject("没有可用的灵石")
        row["broken"] = False
        row["revision"] += 1
        return {"applied": True}

    def _pass_ruin_gate(self, world, ledger, owner, actor, *, ruin, gate):
        row = self.ruins.get(ruin)
        if (row is None or row["progress"].get(owner, 0) != gate - 1
                or dist(actor.pos, row["gates"][gate - 1]) > 1.):
            return _reject("须依次到达外殿三关")
        row["progress"][owner] = gate
        return {"applied": True, "gate": gate}

    def _claim_ruin(self, world, ledger, owner, actor, *, ruin):
        row = self.ruins.get(ruin)
        if row is None or row["progress"].get(owner) != 3:
            return _reject("尚未通过外殿三关")
        core = self.formations[row["inner_formation"]]
        region = _entity_region(actor)
        if not core["broken"] or dist(actor.pos, core["position"]) > 1. or ledger.inspect(owner, world.tick)["region"] != region:
            return _reject("须破开内殿核心并到达鼎位")
        item = row["tripod"]
        if ledger.inspect(item, world.tick) is not None:
            return _reject("此鼎已有唯一身份且已经启出")
        events = [
            {"event_id": f"relic:ruin:spawn:{ruin}", "kind": "spawn_item", "identity": item, "region": region},
            {"event_id": f"relic:ruin:claim:{ruin}", "kind": "transfer_item", "identity": item, "holder": owner},
        ]
        try:
            batch = ledger.prepare(world.tick, events)
        except ValueError:
            return _reject("取鼎因果记录冲突")
        if len(batch.events) != len(events):
            return _reject("取鼎动作已经结算")
        ledger.commit(world.tick, batch)
        return {"applied": True, "item": item, "event_id": events[1]["event_id"]}

    def _reset_ruin(self, world, ledger, owner, actor, *, ruin):
        row = self.ruins.get(ruin)
        if (row is None or owner not in row["progress"] or
                not any(dist(actor.pos, gate) <= 1. for gate in row["gates"])):
            return _reject("须在机关处复位本人通关进度")
        del row["progress"][owner]
        return {"applied": True}

    def _portal_active(self, portal):
        formation = portal["formation"]
        return portal["enabled"] and (formation is None or self.formations[formation]["active"])

    def _teleport(self, world, ledger, owner, actor, *, portal, event_id, landing_entities):
        source = self.portals.get(portal)
        if source is None or not self._portal_active(source):
            return _reject("起阵失效")
        end = self.portals.get(source["destination"])
        if end is None or not self._portal_active(end) or end["destination"] != portal:
            return _reject("无法确认对端阵位")
        if (not _held(ledger, world.tick, owner, source["permit"])
                or not _held(ledger, world.tick, owner, end["permit"])):
            return _reject("未持有两端认可的传送凭证")
        practice = world.cultivation_practice
        if (dist(actor.pos, source["position"]) > 1.5 or actor.attached_to or actor.container_id
                or actor.id != "player" or practice is None or practice.mana < source["cost"]):
            return _reject("开启古阵要求到场且灵力足够")
        position = end["position"]
        region = chunk_at(position[0], position[2])
        state = ledger.inspect(owner, world.tick)
        if state["region"] != _entity_region(actor) or region == state["region"]:
            return _reject("出发区块不符或目标没有跨区")
        if not _landing_surface(world, position, actor.half):
            return _reject("对端没有稳固落脚面")
        family = _family(world, actor)
        if any(key != actor.id and key.startswith("m2:") and not _held(ledger, world.tick, owner, key)
               for key in family):
            return _reject("随行修仙物品的持有权不符")
        if landing_entities is None:
            initial = {} if region in world.chunks else world.initial_entities(region)
            peers = (*initial.values(), *world.entities.values())
        else:
            peers = (*landing_entities(world, region), *world.entities.values())
        delta = subtract(position, actor.pos)
        placements = {key: add(entity.pos, delta) for key, entity in family.items()}
        for peer in peers:
            if peer.id in family or not peer.solid or peer.integrity <= 0 or peer.container_id:
                continue
            for key, landing in placements.items():
                member = family[key]
                if member.solid and not member.container_id and all(
                    abs(offset) < radius - EPSILON
                    for offset, radius in zip(subtract(landing, peer.pos), add(member.half, peer.half), strict=True)
                ):
                    return _reject("对端落点受到阻挡")
        for formation in self.formations.values():
            if formation["active"] and formation["channels"]["physical"] >= 1. and (
                _contains(actor.pos, formation["position"], formation["half"]) or
                _contains(position, formation["position"], formation["half"])
            ):
                return _reject("阵法禁止传送")
        stable_id = f"relic:teleport:{event_id}"
        event = {"event_id": stable_id, "kind": "move_creature", "identity": owner, "region": region}
        try:
            batch = ledger.prepare(world.tick, [event])
        except ValueError:
            return _reject("跃迁请求与已有因果记录冲突")
        if not batch.events:
            return _reject("跃迁请求已经结算")
        ledger.commit(world.tick, batch)
        for key, entity in family.items():
            entity.pos, entity.vel, entity.acc = placements[key], ZERO_VECTOR, ZERO_VECTOR
        actor.support_parent = None
        actor.stance = "ground"
        practice.mana -= source["cost"]
        return {"applied": True, "event_id": stable_id, "moved": sorted(family), "region": region}


def _effects(data: object) -> dict:
    if not isinstance(data, dict):
        raise ValueError("无效的符箓状态")
    return {_word(key): _parse(effect, {"strength": _number, "until": _positive_int})
            for key, effect in data.items()}
