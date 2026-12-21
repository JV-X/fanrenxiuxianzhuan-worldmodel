"""M2 施法参考结算，使用 M1 实体、地形、湿度和积水。"""

from collections import defaultdict
from copy import copy
from dataclasses import asdict, dataclass, field
from heapq import heappop, heappush
from math import dist, fsum, sqrt

from worldmodel.schema.cultivation_ledger import identity_key
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import DT, SURFACE_CELLS, SURFACE_CELL_M, Position, chunk_at
from worldmodel.schema.world_state import Entity, WorldState, finite_number, vector3
from worldmodel.sim.geometry import (
    EPSILON, add, box_contact, line_blocked, scale, subtract, terrain_fraction,
)
from worldmodel.sim.m2_spell_field import TemporaryField
from worldmodel.sim.stage_c_electric import touching
from worldmodel.sim.stage_c_matter import EVAPORATION_HEAT, IGNITION_HYSTERESIS, MAX_TEMPERATURE
from worldmodel.sim.stage_c_water import CONDUCTIVE_DEPTH, cell_key


@dataclass(frozen=True, slots=True)
class _Spell:
    realm: int
    cost: float
    damage: float = 0.
    impulse: float = 0.
    allows_overdraw: bool = False


_SPELLS = {
    "fire": _Spell(1, 10., 18.),
    "water": _Spell(1, 8.),
    "wood": _Spell(1, 8., 12., 240.),
    "metal": _Spell(1, 12., 20., 1_200.),
    "earth": _Spell(1, 10., 15., 480.),
    "ice": _Spell(2, 14., 10.),
    "lightning": _Spell(2, 18., 38.),
    "blue_ice_flame": _Spell(3, 48., 32.),
    "bane_lightning": _Spell(3, 42., 38., allows_overdraw=True),
    "golden_light": _Spell(2, 20.),
}
MAGIC_ACTIONS = frozenset(_SPELLS)
SPELLS = MAGIC_ACTIONS
_MAX_RANGE = 32.
_ALLOY_MELTING_POINT = 900.
_ALLOY_LATENT_HEAT = 420.
_FIRE_HEAT = 720.
_MAX_MANA_BACKLASH = 1_200.


def _fraction(value: float) -> float:
    return max(0., min(1., value))


@dataclass(slots=True)
class _TargetState:
    ghost: float = 0.
    demonic: float = 0.
    ward: float = 0.
    wounds: float = 0.
    frozen: float = 0.
    erosion: float = 0.
    melted: float = 0.


@dataclass(slots=True)
class MagicState:
    targets: dict[str, _TargetState] = field(default_factory=dict)
    recent_tick: int | None = None
    recent: set[tuple[str, str]] = field(default_factory=set)
    temporary_fields: dict[str, TemporaryField] = field(default_factory=dict)
    mana_backlash: float = 0.

    @classmethod
    def from_dict(cls, data: object) -> "MagicState":
        if not isinstance(data, dict) or data.keys() - {
            "targets", "recent_tick", "recent", "temporary_fields", "mana_backlash",
        }:
            raise ValueError("无效的术法状态字段")
        table, tick, recent = data.get("targets", {}), data.get("recent_tick"), data.get("recent", [])
        if not isinstance(table, dict) or not isinstance(recent, list):
            raise ValueError("无效的术法状态")
        if (tick is None and recent) or (tick is not None and (type(tick) is not int or tick < 0)):
            raise ValueError("无效的最近施法步")
        mana_backlash = data.get("mana_backlash", 0.)
        if not finite_number(mana_backlash) or not 0. <= mana_backlash <= _MAX_MANA_BACKLASH:
            raise ValueError("灵力反噬超出累计范围")
        targets = {}
        for target, values in table.items():
            if (not isinstance(target, str) or not target or not isinstance(values, dict)
                    or values.keys() - _TargetState.__dataclass_fields__.keys()):
                raise ValueError("无效的术法目标状态")
            if any(not finite_number(value) or not 0. <= value <= 1. for value in values.values()):
                raise ValueError("术法目标状态须在 0 至 1 之间")
            targets[target] = _TargetState(**values)
        seen = set()
        for row in recent:
            if (not isinstance(row, list) or len(row) != 2 or not all(isinstance(value, str) for value in row)
                    or row[0] not in MAGIC_ACTIONS or not row[1] or tuple(row) in seen):
                raise ValueError("无效的最近施法记录")
            seen.add(tuple(row))
        raw_fields = data.get("temporary_fields", {})
        if not isinstance(raw_fields, dict):
            raise ValueError("临时术法场须按来源编号登记")
        temporary_fields = {identity_key(key): TemporaryField.from_dict(value) for key, value in raw_fields.items()}
        return cls(targets=targets, recent_tick=tick, recent=seen, temporary_fields=temporary_fields,
                   mana_backlash=float(mana_backlash))

    def to_dict(self) -> dict:
        result = {"targets": {key: asdict(value) for key, value in sorted(self.targets.items())},
                  "recent_tick": self.recent_tick, "recent": [list(key) for key in sorted(self.recent)]}
        if self.temporary_fields:
            result["temporary_fields"] = {key: value.to_dict() for key, value in sorted(self.temporary_fields.items())}
        if self.mana_backlash > 0.:
            result["mana_backlash"] = self.mana_backlash
        return result

    def record_cast(self, tick: int, key: tuple[str, str]) -> None:
        if self.recent_tick != tick:
            self.recent_tick = tick
            self.recent.clear()
        self.recent.add(key)


def validate_magic(action: object) -> None:
    required = {"kind", "spell", "target", "strength"}
    if not isinstance(action, dict) or not required <= action.keys() <= required | {"aim", "allow_overdraw"}:
        raise ValueError("施法动作须包含 kind、spell、target 和 strength")
    if action["kind"] != "cast":
        raise ValueError("该动作须为 cast")
    spell, target, strength = action["spell"], action["target"], action["strength"]
    if not isinstance(spell, str) or spell not in MAGIC_ACTIONS:
        raise ValueError("未知术法")
    if not isinstance(target, str) or not target:
        raise ValueError("施法目标须为非空实体 ID")
    if not finite_number(strength) or not 0. <= strength <= 1.:
        raise ValueError("施法强度须在 0 至 1 之间")
    if type(action.get("allow_overdraw", False)) is not bool:
        raise ValueError("allow_overdraw 必须为布尔值")
    if "aim" in action:
        vector3(action["aim"])


def _geometry_view(world: WorldState, start: Position, end: Position) -> WorldState:
    # 被拒的请求也要检查地形，且不得因此加载区块或唤醒实体。
    view = copy(world)
    view.chunks, view.entities = dict(world.chunks), dict(world.entities)
    left, near = chunk_at(min(start[0], end[0]), min(start[2], end[2]))
    right, far = chunk_at(max(start[0], end[0]), max(start[2], end[2]))
    for cx in range(left, right + 1):
        for cz in range(near, far + 1):
            coord = (cx, cz)
            if coord in view.chunks or coord in world.passive_chunks:
                continue
            saved = world.passive_snapshot(coord) if world.passive_snapshot else None
            chunk = saved if saved is not None else world.make_chunk(coord)
            view.chunks[coord] = chunk
            if coord not in world.offscreen_coords:
                for obj in chunk.initial_objects:
                    view.entities.setdefault(obj.id, world._initial_entity(obj))
    return view


def _penetration_budget(world: WorldState, start: Position, end: Position,
                        ignore: set[str], strength: float) -> dict:
    motion = subtract(end, start)
    length = dist(start, end)
    intersections = []
    for obj in world.entities.values():
        if obj.id in ignore or not obj.solid or obj.integrity <= 0.:
            continue
        entry = box_contact(start, motion, obj.pos, obj.half)
        if entry is None:
            continue
        reverse = box_contact(end, scale(motion, -1.), obj.pos, obj.half)
        thickness = max(0., 1. - reverse.fraction - entry.fraction) * length
        intersections.append((entry.fraction, obj.id, thickness, obj.material))
    budget, contacts = strength, []
    for fraction, identity, thickness, material in sorted(intersections):
        resistance = {"dry_wood": 1., "live_wood": 1.5, "cloth": .3, "flesh": 2.}.get(material, 8.)
        cost = (.03 + thickness) * resistance
        budget = max(0., budget - cost)
        contacts.append({"target": identity, "distance": fraction * length, "thickness": thickness,
                         "material": material, "cost": cost, "remaining": budget})
        if budget <= 0.:
            break
    return {"remaining": budget, "contacts": contacts}


def _is_actor(target: Entity) -> bool:
    return target.material == "flesh" or target.kind in {"player", "character"}


def _damage(state: MagicState, target: Entity, amount: float) -> float:
    damage = min(max(0., target.health), amount)
    if damage <= 0.:
        return 0.
    target.health -= damage
    if _is_actor(target):
        status = state.targets.setdefault(target.id, _TargetState())
        status.wounds = _fraction(status.wounds + damage / 100.)
    return damage


def _sync_heat_reserve(world: WorldState, target: Entity) -> None:
    conductivity = MATERIALS[target.material].conductivity
    gain = 1. + 4. * conductivity / (conductivity + 8.)
    target.heat_energy = max(0., (target.temp - world.ambient(target.pos).temp) / gain)


def _water_cell(world: WorldState, target: Entity):
    x, _, z = target.pos
    return world.surface_cell(x, z)


def _immersion(chunk, row: int, col: int, target: Entity) -> float:
    x, y, z = target.pos
    ground, _ = chunk.ground(x, z)
    depth = float(chunk.water_depth[row, col])
    return _fraction((ground + depth - y + target.half[1]) / (2. * target.half[1])) if depth > 0. else 0.


def reference_thermal(channel, target, power, medium_temp, tick):
    """在命中和五行抵消后，计算可进入材质相变的热量。"""
    if channel == "fire":
        return power * _FIRE_HEAT
    if channel == "water":
        return -max(0., target.temp - medium_temp) * (.6 * power)
    if channel == "ice":
        return -100. * power
    return 35. * power  # Conductive charge has already been allocated to this target.


def _fire(world: WorldState, target: Entity, status: _TargetState, power: float, thermal) -> dict:
    before = target.temp
    chunk, row, col = _water_cell(world, target)
    immersion = _immersion(chunk, row, col, target)
    water = max(immersion, target.wetness)
    negated = min(power, water)
    evaporated = min(target.wetness, negated)
    target.wetness -= evaporated
    quenched = min(power - negated, status.frozen)
    status.frozen -= quenched
    residual = power - negated - quenched
    heat = thermal("fire", target, residual, 0., world.tick) if residual > 0. else 0.
    # 同刻对消的水火离开可燃通道，蒸发和升温共用本次法术的预算。
    melt_energy = melted = 0.
    if residual > 0. and target.material == "metal":
        warmup = min(heat, max(0., _ALLOY_MELTING_POINT - target.temp))
        available = heat - warmup
        melt_energy = min(available, (1. - status.melted) * _ALLOY_LATENT_HEAT)
        melted = melt_energy / _ALLOY_LATENT_HEAT
        status.melted = _fraction(status.melted + melted)
        if melted > 0.:
            hx, hy, hz = target.half
            slump = 1. - .25 * melted
            spread = 1. / sqrt(slump)
            target.half = (hx * spread, hy * slump, hz * spread)
            target.integrity = max(.01, target.integrity - .3 * melted)
    if residual > 0.:
        target.temp = min(MAX_TEMPERATURE, target.temp + heat - melt_energy)
    ignition = MATERIALS[target.material].ignition
    if residual > 0. and ignition is not None and target.fuel > 0. and immersion < 1.:
        threshold = ignition + 90. * target.wetness
        if target.temp >= threshold:
            target.burning = True
            target.fire_intensity = max(target.fire_intensity, _fraction(.22 + .004 * (target.temp - threshold)))
    return {"fire_remaining": residual, "steam": negated, "heat_input": heat + negated * EVAPORATION_HEAT,
            "melt_energy": melt_energy, "melted": melted, "temp_delta": target.temp - before,
            "burning": target.burning}


def _quench(target: Entity, power: float) -> float:
    canceled = min(target.fire_intensity, power)
    target.fire_intensity -= canceled
    if target.burning and target.fire_intensity <= 0.:
        ignition = MATERIALS[target.material].ignition
        if ignition is not None:
            target.temp = min(target.temp, ignition + 90. * target.wetness - IGNITION_HYSTERESIS - .01)
        target.burning = False
    return canceled


def _water(world: WorldState, target: Entity, power: float, thermal) -> dict:
    before = target.temp
    steam = _quench(target, power)
    residual = power - steam
    target.wetness += (1. - target.wetness) * residual
    if residual > 0.:
        chunk, row, col = _water_cell(world, target)
        water_temp = float(chunk.water_temp[row, col])
        if target.temp > water_temp:
            target.temp += thermal("water", target, residual, water_temp, world.tick)
        chunk.water_depth[row, col] = min(12., float(chunk.water_depth[row, col]) + .1 * residual)
    return {"steam": steam, "water_remaining": residual, "fire_remaining": target.fire_intensity,
            "temp_delta": target.temp - before, "burning": target.burning}


def _ice(world: WorldState, target: Entity, status: _TargetState, power: float, *, erosion: float, thermal) -> dict:
    before = target.temp
    cold = power - _quench(target, power)
    if cold > 0.:
        target.temp = max(-100., target.temp + thermal("ice", target, cold, 0., world.tick))
        status.frozen = _fraction(status.frozen + cold)
    status.erosion = _fraction(status.erosion + erosion)
    return {"cold_flux": -cold, "erosion": erosion, "frozen": status.frozen,
            "temp_delta": target.temp - before, "burning": target.burning}


def _conduction(world: WorldState, target: Entity, power: float) -> dict[str, float]:
    if power <= 0.:
        return {}
    candidates = {entity.id: entity for entity in world.entities.values()
                  if (dist(target.pos, entity.pos) <= _MAX_RANGE and entity.integrity > 0.
                      and (entity.health > 0. or not _is_actor(entity)) and entity.container_id is None
                      and MATERIALS[entity.material].electrical >= .65)}
    barriers = copy(world)
    barriers.entities = {entity.id: entity for entity in world.entities.values()
                         if entity.solid and entity.material in {"soil", "rock"}}
    wet_pos = {}
    waters = defaultdict(list)
    origin = cell_key(target.pos[0], target.pos[2])

    def water_pos(key):
        if key not in wet_pos:
            row, col = key
            cz, row = divmod(row, SURFACE_CELLS)
            cx, col = divmod(col, SURFACE_CELLS)
            chunk = world.chunks.get((cx, cz))
            point = None
            if chunk is not None and chunk.water_depth[row, col] >= CONDUCTIVE_DEPTH:
                x, z = (key[1] + .5) * SURFACE_CELL_M, (key[0] + .5) * SURFACE_CELL_M
                ground, _ = chunk.ground(x, z)
                point = (x, ground + float(chunk.water_depth[row, col]) * .5, z)
            wet_pos[key] = point
        return wet_pos[key]

    for entity in candidates.values():
        x, _, z = entity.pos
        key = cell_key(x, z)
        point = water_pos(key)
        if point is None:
            continue
        cx, cz = chunk_at(x, z)
        row, col = key[0] % SURFACE_CELLS, key[1] % SURFACE_CELLS
        if _immersion(world.chunks[(cx, cz)], row, col, entity) > 0. and not line_blocked(barriers, entity.pos, point):
            waters[key].append(entity.id)

    def neighbors(node):
        kind, value = node
        if kind == "entity":
            entity = candidates.get(value)
            if entity is None:
                return
            conductivity = MATERIALS[entity.material].electrical
            key = cell_key(entity.pos[0], entity.pos[2])
            if value in waters[key]:
                yield ("water", key), .85 * conductivity
            for other in candidates.values():
                if (other.id != value and "metal" in (entity.material, other.material)
                        and touching(entity, other) and not line_blocked(barriers, entity.pos, other.pos)):
                    yield ("entity", other.id), .72 * conductivity
        else:
            row, col = value
            for key in ((row - 1, col), (row + 1, col), (row, col - 1), (row, col + 1)):
                if dist(origin, key) * SURFACE_CELL_M <= _MAX_RANGE:
                    point = water_pos(key)
                    if point is not None and not line_blocked(barriers, water_pos(value), point):
                        yield ("water", key), .79
            for entity_id in waters[value]:
                yield ("entity", entity_id), .8

    first = ("entity", target.id)
    reached = {first: power}
    pending = [(-power, first)]
    while pending:
        queued, node = heappop(pending)
        if -queued != reached[node]:
            continue
        for other, transmission in neighbors(node):
            charge = reached[node] * transmission
            if charge > reached.get(other, 0.):
                reached[other] = charge
                heappush(pending, (-charge, other))
    charges = {value: reached[(kind, value)] for kind, value in reached if kind == "entity"}
    factor = power / fsum(charges.values())
    return {entity_id: charge * factor for entity_id, charge in sorted(charges.items())}


def _lightning(world: WorldState, state: MagicState, target: Entity, status: _TargetState,
               power: float, *, bane: bool, multiplier: float, base_damage: float, thermal) -> tuple[float, dict]:
    demonic = ghost = 0.
    exorcism = 2. * (1. - status.ward)
    if bane and exorcism > 0.:
        demonic = min(status.demonic, power * exorcism)
        ghost = min(status.ghost, power * exorcism - demonic)
        status.demonic -= demonic
        status.ghost -= ghost
        power = max(0., power - (demonic + ghost) / exorcism)
    charges = _conduction(world, target, power)
    shock_damage = {}
    for entity_id, charge in charges.items():
        entity = world.entities[entity_id]
        if _is_actor(entity):
            shock_damage[entity_id] = _damage(state, entity, charge * base_damage * multiplier)
        entity.temp = min(MAX_TEMPERATURE, entity.temp + thermal("lightning", entity, charge, 0., world.tick))
        _sync_heat_reserve(world, entity)
    purified = _damage(state, target, (demonic + ghost) * 30. * multiplier)
    return shock_damage.get(target.id, 0.) + purified, {
        "ordinary_lightning": power, "charges": charges, "shock_damage": shock_damage,
        "demonic_removed": demonic, "ghost_removed": ghost,
    }


def advance_magic(world: WorldState) -> None:
    """更新在场目标的相态和世界时钟上的术法来源。"""
    state = world.magic_state
    if state is None:
        return
    if state.temporary_fields:
        state.temporary_fields = {key: value for key, value in state.temporary_fields.items()
                                  if value.active_at(world.tick)}
    for entity_id, status in state.targets.items():
        target = world.entities.get(entity_id)
        if target is None or chunk_at(target.pos[0], target.pos[2]) in world.offscreen_coords:
            continue
        if status.melted > 0. and target.temp < _ALLOY_MELTING_POINT:
            status.melted = 0.
        if status.frozen > 0. and target.temp > 0.:
            status.frozen = max(0., status.frozen - .2 * DT * min(1., target.temp / 20.))


def can_cast(world: WorldState) -> bool:
    player = world.entities.get("player")
    state = world.magic_state
    status = state.targets.get("player") if state is not None else None
    return (world.cultivation_practice is not None and player is not None and player.health > 0.
            and player.integrity > 0. and (status is None or status.frozen < .8))


def cast_rejection(world: WorldState, action: dict, *, check_duplicate: bool = True) -> str | None:
    """校验已通过格式检查的施法请求，命中在释放时结算。"""
    spell, target_id, strength = action["spell"], action["target"], float(action["strength"])
    practice = world.cultivation_practice
    player = world.entities.get("player")
    target = world.entities.get(target_id)
    skill = _SPELLS[spell]
    if not can_cast(world):
        return "invalid_caster"
    free = target_id == "@point" and "aim" in action and spell in {"fire", "water", "wood", "metal", "earth"}
    if not free and (target is None or target is player or target.health <= 0. or target.integrity <= 0.
            or target.container_id is not None or chunk_at(target.pos[0], target.pos[2]) in world.offscreen_coords):
        return "invalid_target"
    if strength <= 0.:
        return "zero_strength"
    if practice.realm < skill.realm:
        return "realm_too_low"
    if dist(player.pos, vector3(action["aim"]) if free else target.pos) > _MAX_RANGE + 1e-5:
        return "out_of_range"
    state = world.magic_state
    if (check_duplicate and state is not None and world.tick == state.recent_tick
            and (spell, target_id) in state.recent):
        return "duplicate"
    overdraw_allowed = skill.allows_overdraw and action.get("allow_overdraw") is True
    if practice.mana < strength * skill.cost and not overdraw_allowed:
        return "insufficient_mana"
    return None


def apply_magic(world: WorldState, action: dict, *, thermal=reference_thermal) -> dict:
    validate_magic(action)
    spell, target_id, strength = action["spell"], action["target"], float(action["strength"])
    result = {"applied": False, "spell": spell, "target": target_id, "mana_spent": 0., "damage": 0., "effects": {}}

    def rejected(reason):
        return result | {"reason": reason}

    reason = cast_rejection(world, action)
    if reason is not None:
        return rejected(reason)

    practice = world.cultivation_practice
    player = world.entities["player"]
    if target_id == "@point":
        aim = vector3(action["aim"])
        if dist(player.pos, aim) <= EPSILON:
            return rejected("miss")
        cost = strength * _SPELLS[spell].cost
        practice.mana -= cost
        practice.meditating = False
        if world.magic_state is None:
            world.magic_state = MagicState()
        world.magic_state.record_cast(world.tick, (spell, target_id))
        return result | {"applied": True, "mana_spent": cost, "endpoint": aim, "hit": False}
    target = world.entities[target_id]
    state = world.magic_state
    key = (spell, target_id)
    skill = _SPELLS[spell]
    cost = strength * skill.cost
    aim = vector3(action.get("aim", target.pos))
    distance = dist(aim, player.pos)
    delta = subtract(aim, player.pos)
    if distance > _MAX_RANGE:
        delta = scale(delta, _MAX_RANGE / distance)
    contact = box_contact(player.pos, delta, target.pos, target.half)
    if contact is None or distance <= EPSILON:
        return rejected("miss")
    end = add(player.pos, scale(delta, contact.fraction))
    barriers = getattr(world, "landmarks", None)
    if barriers and barriers.sweep(player.pos, end, (.015, .015, .015)) < 1.:
        return rejected("blocked")
    geometry = _geometry_view(world, player.pos, end)
    ignore = {player.id, target.id}
    if spell == "metal":
        if terrain_fraction(geometry, player.pos, end) is not None:
            return rejected("blocked")
        penetration = _penetration_budget(geometry, player.pos, end, ignore, strength)
        power = penetration["remaining"]
        if power <= 0.:
            return rejected("blocked") | {"effects": {"penetration": penetration}}
    else:
        if line_blocked(geometry, player.pos, end, ignore=ignore):
            return rejected("blocked")
        power = strength

    if state is None:
        state = world.magic_state = MagicState()
    state.record_cast(world.tick, key)
    status = state.targets.setdefault(target.id, _TargetState())
    mana_spent = min(practice.mana, cost)
    practice.mana -= mana_spent
    mana_backlash = cost - mana_spent
    practice.meditating = False
    multiplier = 1. + .25 * practice.realm
    damage = 0.
    before_temp = target.temp
    if spell == "fire":
        effects = _fire(world, target, status, power, thermal)
        damage = _damage(state, target, effects["fire_remaining"] * skill.damage * multiplier)
    elif spell == "water":
        effects = _water(world, target, power, thermal)
    elif spell in {"ice", "blue_ice_flame"}:
        erosion = power if spell == "blue_ice_flame" else 0.
        effects = _ice(world, target, status, power, erosion=erosion, thermal=thermal)
        damage = _damage(state, target, (erosion or -effects["cold_flux"]) * skill.damage * multiplier)
    elif spell in {"lightning", "bane_lightning"}:
        damage, effects = _lightning(world, state, target, status, power, bane=spell == "bane_lightning",
                                     multiplier=multiplier, base_damage=skill.damage, thermal=thermal)
    elif spell == "golden_light":
        removed = min(status.ghost, power * (1. - status.ward))
        status.ghost -= removed
        effects = {"ghost_removed": removed, "light": power}
    else:
        impulse = min(4_000., skill.impulse * power * multiplier) if not target.static else 0.
        vector = subtract(target.pos, player.pos)
        length = dist(player.pos, target.pos)
        if impulse > 0. and length > EPSILON:
            target.vel = add(target.vel, scale(vector, impulse / (length * target.mass)))
        damage = _damage(state, target, power * skill.damage * multiplier)
        effects = {"impulse": impulse}
        if spell == "metal":
            effects["penetration"] = penetration
    if target.temp != before_temp and spell not in {"lightning", "bane_lightning"}:
        _sync_heat_reserve(world, target)
    if mana_backlash > 0.:
        state.mana_backlash = min(_MAX_MANA_BACKLASH, state.mana_backlash + mana_backlash)
        effects["mana_backlash"] = mana_backlash
    return result | {"applied": True, "mana_spent": mana_spent, "damage": damage, "effects": effects}
