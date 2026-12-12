"""从 M2 已结算的世界状态读取外显信号和角色失能状态。"""

from collections.abc import Iterable, Mapping
from math import dist, hypot

from worldmodel.schema.ledger import WorldRecords
from worldmodel.schema.protocol import Action, Event
from worldmodel.schema.units import DT, Position, chunk_at
from worldmodel.schema.world_state import Entity, WorldState
from worldmodel.sim.geometry import dot, subtract
from worldmodel.sim.m2_ecology import _direction
from worldmodel.sim.m2_formation_signals import formation_pulses, illusion_signals


_FIELDS = {"spirit": "cyan", "scent": "amber", "miasma": "purple", "ghost": "gray"}
_VISIBLE_THRESHOLD = .05
_FROZEN_THRESHOLD = .8
_DYING_HEALTH = 20.
_POISON_RESIDUE_PER_SECOND = .01
_MOVEMENT = frozenset({"move", "run", "crouch", "jump", "fly", "land", "waypoint", "dive", "climb", "roll", "stand"})
_DOOR_INTERACTIONS = frozenset({"open_door", "close_door"})
_SOURCED_INTERACTIONS = frozenset({"fire", "impact", "push", "throw", "pickup"}) | _DOOR_INTERACTIONS
_SWORDS = frozenset({"sword", "flying_sword"})
_NOTICE_TTL = 120
_NOTICE_CUES = {
    "formation_break": ("formation_shatter", "formation_crack"),
    "portal_travel": ("portal_flash", "portal_chime"),
    "nascent_soul_omen": ("nascent_soul_omen", "breakthrough_peal"),
    "nascent_soul_escape": ("nascent_soul_escape", "soul_departure"),
}


def _unit(value: float) -> float:
    return min(1., max(0., value))


def _region(position: Position) -> tuple[int, int]:
    return chunk_at(position[0], position[2])


def _components(world: WorldState) -> dict:
    scene = world.cultivation_runtime
    return scene.components if scene is not None else {}


def field_signals(sample: Mapping[str, float], *, thresholds: Mapping[str, float] | None = None) -> dict:
    """外显使用配置阈值，达到阈值后的强度沿用真实浓度。"""
    signals = {}
    for name, color in _FIELDS.items():
        threshold = thresholds.get(name, _VISIBLE_THRESHOLD) if thresholds is not None else _VISIBLE_THRESHOLD
        strength = _unit(sample.get(name, 0.))
        signals[name] = {"strength": strength if strength >= threshold else 0., "color": color}
    return signals


def sample_scent(world: WorldState, position: Position) -> float:
    """读取当前位置最明显的气味，沿用生态的活跃气味源和风向衰减。"""
    ecology = _components(world).get("ecology")
    if ecology is None:
        return 0.
    signals = ecology._signals(world.tick, ())
    if not signals:
        return 0.
    local_wind = world.ambient(position).wind
    wind_direction = _direction(local_wind)
    wind_bias = min(.75, hypot(*local_wind) / 8.)
    strongest = 0.
    for signal in signals:
        if signal.kind != "scent" or signal.sealed or not signal.strength:
            continue
        distance = dist(position, signal.position)
        if distance <= 64.:
            toward = _direction(subtract(signal.position, position))
            strength = signal.strength * (1. - wind_bias * dot(toward, wind_direction)) / (1. + (distance / 12.) ** 2)
            strongest = max(strongest, strength)
    return _unit(strongest)


def _actor(entity: Entity) -> bool:
    return entity.material == "flesh" or entity.kind in {"player", "character"}


def _ledger_dead(state: dict | None) -> bool:
    return state is not None and state["kind"] == "creature" and not state["alive"]


def _entity_id(identity: str) -> str:
    return "player" if identity == "m2:player" else identity


def _identity_state(world: WorldState, records: WorldRecords, entity_id: str) -> dict | None:
    ledger = records.cultivation
    identity = "m2:player" if entity_id == "player" else entity_id
    return ledger.inspect(identity, world.tick) if ledger is not None else None


def _movement_blocked(world: WorldState, records: WorldRecords, identity: str) -> bool:
    entity_id = _entity_id(identity)
    if _ledger_dead(_identity_state(world, records, entity_id)):
        return True
    entity = world.entities.get(entity_id)
    if entity is not None and _actor(entity) and (entity.health <= 0. or entity.integrity <= 0.):
        return True
    magic = world.magic_state
    status = magic.targets.get(entity_id) if magic is not None else None
    return status is not None and status.frozen >= _FROZEN_THRESHOLD


def filter_natural(world: WorldState, records: WorldRecords, actions: Iterable[Action]) -> tuple[Action, ...]:
    """吞掉失能角色发出的运动和攻击，保留作用到他们身上的环境输入。"""
    admitted = []
    for action in actions:
        if action.kind in _MOVEMENT:
            target = world.entities.get(_entity_id(action.target))
            if target is not None and target.kind in _SWORDS:
                player = world.entities.get("player")
                if player is not None and player.attached_to == target.id and _movement_blocked(world, records, player.id):
                    continue
            if _movement_blocked(world, records, action.target) or (
                action.source and _movement_blocked(world, records, action.source)
            ):
                continue
        elif action.kind in _SOURCED_INTERACTIONS:
            source = action.source
            if not source and action.kind in _DOOR_INTERACTIONS:
                source = "player"
            if action.kind == "throw" and not source:
                target = world.entities.get(_entity_id(action.target))
                if target is not None:
                    parent = target.attached_to or target.container_id
                    source = target.id if _actor(target) else parent or target.id
            if source and _movement_blocked(world, records, source):
                continue
        admitted.append(action)
    return tuple(admitted)


def _actor_signal(position: Position, health: float, injury: float, frozen: float, poison: float, dead: bool) -> dict:
    injury = _unit(max(injury, 1. - health / 100.))
    frozen, poison = _unit(frozen), _unit(poison)
    if dead:
        action = "death"
    elif health <= _DYING_HEALTH:
        action = "dying"
    elif frozen >= _FROZEN_THRESHOLD:
        action = "frozen"
    elif poison > 0.:
        action = "poisoned"
    elif injury > 0.:
        action = "hit"
    else:
        action = "normal"
    return {"position": position, "action": action, "injury": injury, "frozen": frozen,
            "poison": poison, "death": float(dead)}


def _location(position: Position | None, region: tuple[int, int]) -> dict:
    return {"position": position if position is not None and _region(position) == region else None, "region": region}


def emit_notice(world: WorldState, records: WorldRecords, events: list[Event], kind: str,
                source: str, event_id: str, position: Position) -> None:
    event = Event(world.tick, kind, source, event_id, position, ttl=_NOTICE_TTL)
    if records.emit(event):
        events.append(event)


def _active_notices(world: WorldState, records: WorldRecords) -> list[dict]:
    notices = []
    for event in records.transients.values():
        cues = _NOTICE_CUES.get(event.kind)
        expiration = event.tick + event.ttl
        if cues is None or not event.tick <= world.tick < expiration or _region(event.position) not in world.chunks:
            continue
        visual, sound = cues
        notices.append({"event_id": event.target, "kind": event.kind, "position": event.position,
                        "tick": event.tick, "expires_tick": expiration, "visual": visual, "sound": sound})
    return notices


def _equipment_signals(world: WorldState, records: WorldRecords, relics) -> dict:
    mounts, arrays, swarms = {}, {}, {}
    ledger = records.cultivation
    if relics is None or ledger is None:
        return {"mounts": mounts, "sword_arrays": arrays, "swarms": swarms}
    for identity, entity in sorted(world.entities.items()):
        item = relics.items.get(identity)
        parent = world.entities.get(entity.attached_to)
        if (item is None or item.get("projection", False) or parent is None or entity.container_id is not None or entity.integrity <= 0.
                or item.get("durability", 0.) <= 0. or _region(entity.pos) not in world.chunks):
            continue
        state = ledger.inspect(identity, world.tick)
        owner = state.get("holder") if state is not None else None
        if owner is None or _entity_id(owner) != parent.id or parent.health <= 0. or parent.integrity <= 0.:
            continue
        mounts[identity] = {"parent": parent.id, "kind": item["kind"], "position": entity.pos}
        array = relics.array_status(world, ledger, identity)
        if array is not None:
            arrays[identity] = array
    for identity, groups in sorted(relics.swarms.items()):
        state = ledger.inspect(identity, world.tick)
        owner = state.get("holder") if state is not None else None
        holder = world.entities.get(_entity_id(owner)) if owner is not None else None
        if holder is None or holder.health <= 0. or holder.integrity <= 0. or _region(holder.pos) not in world.chunks:
            continue
        visible_groups = {name: dict(group) for name, group in sorted(groups.items()) if group["count"] > 0}
        if visible_groups:
            swarms[identity] = {"holder": owner, "count": sum(group["count"] for group in visible_groups.values()),
                                "groups": visible_groups}
    return {"mounts": mounts, "sword_arrays": arrays, "swarms": swarms}


def entity_signals(world: WorldState, records: WorldRecords, *, visible=None) -> dict:
    """投影活动区块中的人物动作、持久遗迹和短时通知。"""
    components = _components(world)
    ecology, materials = components.get("ecology"), components.get("materials")
    resources, relics = components.get("resources"), components.get("relics")
    active = world.chunks if visible is None else visible
    magic = world.magic_state.targets if world.magic_state is not None else {}
    toxins = materials.targets if materials is not None else {}
    signals, corpses, items, scorch, formations = {}, {}, {}, {}, {}

    for identity, entity in sorted(world.entities.items()):
        region = _region(entity.pos)
        if region not in active:
            continue
        state = _identity_state(world, records, identity)
        if _actor(entity) or (state is not None and state["kind"] == "creature"):
            status, toxin = magic.get(identity), toxins.get(identity)
            dead = entity.health <= 0. or entity.integrity <= 0. or _ledger_dead(state)
            signals[identity] = _actor_signal(entity.pos, entity.health, status.wounds if status else 0.,
                                              status.frozen if status else 0., toxin.toxin if toxin else 0., dead)
            if dead and (not _ledger_dead(state) or state["region"] == region):
                corpses[identity] = _location(entity.pos, region)
        if entity.char_level > 0. and not (state and state.get("consumed")):
            scorch[identity] = {**_location(entity.pos, region), "strength": _unit(entity.char_level)}

    if ecology is not None:
        for identity, creature in sorted(ecology.creatures.items()):
            region = _region(creature.position)
            if region not in active:
                continue
            poison = creature.poison
            if creature.death_tick is not None:
                poison -= (world.tick - creature.death_tick) * DT * _POISON_RESIDUE_PER_SECOND
            signals[identity] = _actor_signal(creature.position, creature.health, creature.injury,
                                              creature.frozen, poison, not creature.alive)
            if not creature.alive:
                corpses[identity] = _location(creature.position, region)

    if records.cultivation is not None:
        ledger = records.cultivation
        identities = {event["identity"] for _, event in ledger.to_data()
                      if event["kind"] in {"spawn_item", "kill_creature"}}
        for identity in sorted(identities):
            state = ledger.inspect(identity, world.tick)
            if state is None or state["region"] not in active:
                continue
            entity_id = _entity_id(identity)
            entity = world.entities.get(entity_id)
            location = _location(entity.pos if entity is not None else None, state["region"])
            if state["kind"] == "item" and not state.get("consumed") and state["holder"] is None:
                items[identity] = location
            elif _ledger_dead(state):
                corpses.setdefault(entity_id, location)

    if resources is not None:
        for identity, tree in sorted(resources.trees.items()):
            region = _region(tree.position)
            if tree.char_scar > 0. and region in active:
                generation = tree.identity(identity)
                if generation != identity:
                    scorch.pop(generation, None)
                scorch[identity] = {**_location(tree.position, region), "strength": _unit(tree.char_scar)}
    if relics is not None:
        for identity, formation in sorted(relics.formations.items()):
            region = _region(formation["position"])
            if formation["broken"] and region in active:
                formations[identity] = {**_location(formation["position"], region), "revision": formation["revision"]}

    fronts, illusions = illusion_signals(world, relics)
    return {"entities": signals, "remains": {"relics": items, "corpses": corpses,
                                              "scorch": scorch, "broken_formations": formations},
            "notifications": _active_notices(world, records), "equipment": _equipment_signals(world, records, relics),
            "formation_fronts": fronts, "formation_illusions": illusions,
            "formation_pulses": formation_pulses(world, records)}
