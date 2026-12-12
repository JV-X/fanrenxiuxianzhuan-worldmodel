"""Material changes after contact, with water settled before heat."""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import ceil, dist, exp, expm1, hypot, isfinite

from worldmodel.schema.materials import MATERIALS, Material
from worldmodel.schema.protocol import Event, StepContext
from worldmodel.schema.units import DT, SURFACE_CELL_M, chunk_at
from worldmodel.schema.world_state import Ambient, Entity, WorldState
from worldmodel.sim.geometry import box_contact, line_blocked
from worldmodel.sim.stage_c_electric import apply_lightning, touching
from worldmodel.sim.stage_c_water import MIN_DEPTH, break_ice, move_water

IGNITION_HYSTERESIS = 24.
MAX_HEAT_DOSE = 1200.
MAX_TEMPERATURE = 1200.
EVAPORATION_HEAT = 360.
_MAX_FIRE_REACH = 17.6
_VENT_REACH_M = 2.


@dataclass(slots=True)
class Contact:
    air: Ambient
    material: Material
    rain: float
    immersion: float
    splash: float
    water_temp: float
    steam: float = 0.
    oxygen_available: bool = True


def _bound(value, lower=0., upper=1.):
    return max(lower, min(upper, value))


def _put_water(world, ctx, entities):
    splashes = defaultdict(float)
    for action in ctx.actions:
        if action.kind != "water" or action.amount <= 0.:
            continue
        target = world.entities.get(action.target)
        position = action.position if action.position is not None else (target.pos if target else None)
        if position is None:
            continue
        x, y, z = position
        if chunk_at(x, z) in world.offscreen_coords:
            continue
        chunk, row, col = world.surface_cell(x, z)
        volume = min(64., action.amount)
        chunk.water_depth[row, col] = min(12., chunk.water_depth[row, col] + volume / SURFACE_CELL_M**2)
        if ctx.records is not None:
            ctx.records.influenced_regions.add(chunk.coord)
        if target is not None:
            splashes[target.id] += volume
        else:
            for entity in entities:
                if all(abs(a - b) <= radius + .65
                       for a, b, radius in zip((x, y, z), entity.pos, entity.half)):
                    splashes[entity.id] += volume
    if ctx.records is not None:
        for target in splashes:
            x, _, z = world.entities[target].pos
            ctx.records.influenced_regions.add(chunk_at(x, z))
    return splashes


def _vented(container):
    return (
        container is not None and container.kind == "vented_container"
        and container.id.startswith("m2:") and container.integrity > 0.
    )


def _apply_ventilation(world, ctx):
    actions = {action.target: action for action in ctx.actions if action.kind in {"open_door", "close_door"}}
    for target, action in actions.items():
        container = world.entities.get(target)
        sealed = action.kind == "close_door"
        if not _vented(container) or container.sealed == sealed:
            continue
        actor = world.entities.get(action.source or "player")
        region = chunk_at(container.pos[0], container.pos[2])
        if (actor is None or actor.kind not in {"player", "character"}
                or actor.integrity <= 0. or actor.health <= 0. or dist(actor.pos, container.pos) > _VENT_REACH_M
                or chunk_at(actor.pos[0], actor.pos[2]) != region
                or (action.region is not None and action.region != region)
                or (action.position is not None and chunk_at(action.position[0], action.position[2]) != region)):
            continue
        container.sealed = sealed
        ctx.drafts.append(Event(world.tick, "ventilation_close" if sealed else "ventilation_open",
                                container.id, actor.id, container.pos))


def _contact(world, ctx, entity, splash):
    air, nearest_roof = world.ambient_with_roof(entity.pos)
    x, y, z = entity.pos
    chunk, row, col = world.surface_cell(x, z)
    depth = chunk.water_depth[row, col]
    immersion = ctx.immersed.get(entity.id, 0.)
    if depth > MIN_DEPTH:
        ground, _ = chunk.ground(x, z)
        immersion = max(immersion, (ground + depth - y + entity.half[1]) / (2. * entity.half[1]))
    container = world.entities.get(entity.container_id)
    rain = air.rain if nearest_roof < 1. else 0.
    if container is not None and container.sealed:
        rain, immersion = 0., 0.
    return Contact(air, MATERIALS[entity.material], rain, _bound(immersion), splash,
                   float(chunk.water_temp[row, col]),
                   oxygen_available=not (_vented(container) and container.sealed))


def _apply_water(entity, contact):
    air = contact.air
    material = contact.material
    rain, immersion, splash = contact.rain, contact.immersion, contact.splash
    wetting = DT * (rain * (.035 + 4. * material.absorbency) + immersion * (4. + 12. * material.absorbency))
    wetting += splash * (.09 + 2.9 * material.absorbency)
    if wetting > 0.:
        entity.wetness += (1. - entity.wetness) * -expm1(-wetting)
    elif entity.wetness > 0.:
        wind = hypot(*air.wind)
        retention = .065 / (1. + 24. * material.absorbency)
        drying = retention * (.35 + max(air.temp, 0.) / 40. + wind / 15. + air.light * .55)
        entity.wetness = max(0., entity.wetness - DT * drying * (1. - .55 * air.humidity))

    moisture = -expm1(-splash)
    cooling = (.07 + .12 * material.conductivity / (1. + material.conductivity)) * DT
    entity.temp += (air.temp - entity.temp) * cooling
    water_contact = immersion * .50 + rain * .035 + moisture * .55
    if entity.material == "metal" and (rain >= .78 or immersion >= .55 or moisture >= .35):
        water_contact = max(water_contact, .93)
    if immersion >= 1.:
        water_contact = max(water_contact, .94)
    if water_contact > 0.:
        drop = max(0., entity.temp - contact.water_temp) * water_contact
        if entity.temp > 60.:
            contact.steam += drop / 360.
        entity.temp -= drop
    if entity.burning:
        suppress = .075 * rain + .25 * max(0., rain - .55) + immersion * .85 + moisture * .60
        entity.fire_intensity = max(0., entity.fire_intensity - suppress)
        if immersion >= 1.:
            entity.fire_intensity = 0.

    if air.temp < 0. and entity.wetness > 0.:
        entity.surface_ice = min(.03, entity.surface_ice - DT * .0015 * air.temp * entity.wetness)
    else:
        entity.surface_ice = max(0., entity.surface_ice - DT * .003 * max(air.temp, 0.))


def _heat_doses(ctx):
    doses = defaultdict(list, {entity_id: list(sources) for entity_id, sources in ctx.heat_sources.items()})
    for entity_id, total in ctx.heat.items():
        remainder = total - sum(doses[entity_id])
        if remainder > 0.:
            doses[entity_id].append(remainder)
    return doses


def _radiant_heat(world, source, target, air, rain, offline_blockers):
    dx = target.pos[0] - source.pos[0]
    dy = target.pos[1] - source.pos[1]
    dz = target.pos[2] - source.pos[2]
    distance = hypot(dx, dy, dz)
    if distance >= _MAX_FIRE_REACH:
        return 0.
    wind_along = (dx * air.wind[0] + dy * air.wind[1] + dz * air.wind[2]) / max(.01, distance)
    reach = max(2.25, 5. + .28 * wind_along)
    if distance >= reach or line_blocked(world, source.pos, target.pos, ignore=(source.id, target.id)):
        return 0.
    if any(blocker.id != target.id and box_contact(source.pos, (dx, dy, dz), blocker.pos, blocker.half) is not None
           for blocker in offline_blockers):
        return 0.

    # 室外传播逐段积累雨损，低水沟即使没有实体遮挡也能切断贴地火线。
    samples = max(1, ceil(distance / 1.5))
    rain_integral = rain
    for index in range(1, samples):
        t = index / samples
        x, y, z = source.pos[0] + t * dx, source.pos[1] + t * dy, source.pos[2] + t * dz
        surface = world.surface(x, z)
        if (surface.water_depth >= .28 or surface.wetness >= .92) and y < surface.height + 2.25:
            return 0.
        rain_integral += world.ambient((x, y, z)).rain
    return 10. * source.fire_intensity * (1. - distance / reach) * exp(-5. * rain_integral / samples)


def _spread_fire(world, entities, contacts, doses, ctx):
    sources = [entity for entity in entities if entity.burning and entity.fire_intensity > 0.]
    if not sources:
        return
    offline = ctx.records.offscreen if ctx.records is not None else {}
    for source in sources:
        region = chunk_at(source.pos[0], source.pos[2])
        if ctx.replay_boundary_reads is not None:
            for dx in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    peer = region[0] + dx, region[1] + dz
                    if peer not in world.chunks:
                        ctx.replay_boundary_reads.add(('heat', peer))
        contact = contacts[source.id]
        neighbors = [(coord, entry) for coord, entry in offline.items()
                     if max(abs(region[0] - coord[0]), abs(region[1] - coord[1])) <= 1]
        blockers = tuple(entity for _, entry in neighbors for entity in entry.entities.values()
                         if entity.static and entity.solid and entity.integrity > 0.)
        for target in entities:
            if target.id == source.id or target.integrity <= 0. or contacts[target.id].immersion >= 1.:
                continue
            dose = _radiant_heat(world, source, target, contact.air, contact.rain, blockers)
            if dose <= 0.:
                continue
            doses[target.id].append(dose)
            target_region = chunk_at(target.pos[0], target.pos[2])
            if ctx.records is not None and target_region != region:
                _record_heat(world, ctx, source, target, region, target_region, dose)
        for target_region, entry in neighbors:
            for target in entry.entities.values():
                if target.integrity <= 0.:
                    continue
                dose = _radiant_heat(world, source, target, contact.air, contact.rain, blockers)
                if dose > 0.:
                    _record_heat(world, ctx, source, target, region, target_region, dose)


def _record_heat(world, ctx, source, target, region, target_region, dose):
    from worldmodel.schema.ledger import Crossing

    ctx.records.record_crossing(Crossing(world.tick, "heat", region, target_region,
                                         target.pos, dose, source.id, target.id))


def _conduct_heat(world, entities, doses, ctx):
    losses = defaultdict(float)
    for metal in entities:
        if metal.material != "metal" or metal.temp <= 60.:
            continue
        conductivity = MATERIALS[metal.material].conductivity
        for target in entities:
            if target is metal or target.integrity <= 0. or not touching(metal, target):
                continue
            material = MATERIALS[target.material]
            if target.material == "flesh" or target.kind == "character":
                damage = min(target.health, (metal.temp - 60.) * .65 * DT)
                if damage > 0.:
                    target.health -= damage
                    ctx.drafts.append(Event(world.tick, "scald", metal.id, target.id, target.pos,
                                            min(1., damage / 10.), 12))
            if metal.temp > 300. and material.ignition is not None and metal.temp > target.temp:
                transfer = (metal.temp - target.temp) * .58 * conductivity / (conductivity + 5.)
                doses[target.id].append(transfer)
                losses[metal.id] += transfer * .14
    for entity_id, loss in losses.items():
        entity = world.entities[entity_id]
        entity.temp -= min(entity.temp - 60., loss)


def _spend_heat(world, entity, contact, sources):
    raw_heat = sum(value for value in sources if value > 0. and isfinite(value))
    heat = MAX_HEAT_DOSE * -expm1(-raw_heat / MAX_HEAT_DOSE)
    if heat and contact.immersion >= 1.:
        x, _, z = entity.pos
        chunk, row, col = world.surface_cell(x, z)
        remaining = max(0., 95. - chunk.water_temp[row, col])
        chunk.water_temp[row, col] += remaining * -expm1(-heat * .000018 / max(.25, chunk.water_depth[row, col]))
        contact.steam += heat / MAX_HEAT_DOSE
        entity.temp = min(94., entity.temp + heat * .003)
        heat = 0.

    if heat > 0. and entity.wetness > 0.:
        evaporated = min(entity.wetness, heat / EVAPORATION_HEAT)
        entity.wetness -= evaporated
        heat = max(0., heat - evaporated * EVAPORATION_HEAT)
        contact.steam += evaporated * .9
    conductivity = contact.material.conductivity
    gain = 1. + 4. * conductivity / (conductivity + 8.)
    entity.temp = _bound(entity.temp + heat * gain, -100., MAX_TEMPERATURE)
    return gain


def _burn(entity, contact):
    ignition = contact.material.ignition
    if ignition is None:
        entity.fire_intensity = 0.
        entity.burning = False
        return False
    threshold = ignition + 90. * entity.wetness
    extinguish_at = threshold - IGNITION_HYSTERESIS
    if not entity.burning:
        if entity.temp >= threshold and contact.immersion < 1. and entity.fuel > 0.:
            entity.fire_intensity = _bound(.22 + .004 * (entity.temp - threshold))
            entity.burning = True
        return False

    can_sustain = entity.temp >= threshold and contact.rain < .65 and contact.immersion < .35 and contact.splash < .5
    if can_sustain:
        entity.fire_intensity = min(1., entity.fire_intensity + .65 * DT)
        entity.temp = min(MAX_TEMPERATURE, entity.temp + 34. * entity.fire_intensity * DT)
    elif entity.temp < extinguish_at:
        entity.fire_intensity = max(0., entity.fire_intensity - (.4 + 6. * contact.immersion) * DT)

    used = (.035 if entity.material == "cloth" else .018) * entity.fire_intensity * DT
    entity.fuel = max(0., entity.fuel - used)
    entity.char_level = min(1., max(entity.char_level + used * .72, 1. - entity.fuel))
    entity.integrity = max(.01, entity.integrity - used * .6)
    if entity.fuel <= 0.:
        entity.fire_intensity = 0.
        entity.temp = min(extinguish_at - .01, entity.temp)
    if entity.fire_intensity <= 0. and entity.temp < extinguish_at:
        entity.burning = False
    return entity.fuel <= 0.


def _release(world, entity):
    entity.solid = False
    entity.integrity = 0.
    entity.burning = False
    entity.fire_intensity = 0.
    supports = defaultdict(list)
    for child in world.entities.values():
        supports[child.support_parent].append(child)
        if child.container_id == entity.id:
            child.container_id = None
        if child.attached_to == entity.id:
            child.attached_to = None
    pending = deque(supports[entity.id])
    released = {entity.id}
    while pending:
        child = pending.popleft()
        if child.id in released:
            continue
        released.add(child.id)
        child.static = False
        child.support_parent = None
        child.stance = "airborne"
        child.acc = (child.acc[0], -9.8, child.acc[2])
        child.vel = (child.vel[0], min(child.vel[1], -9.8 * DT), child.vel[2])
        pending.extend(supports[child.id])


def _scatter_fragments(world, entity, burning_material=None, flame=0., *, fragment_prefix=None):
    prefix = entity.id if fragment_prefix is None else fragment_prefix
    for index, offset in enumerate((-.38, 0., .38)):
        debris_id = f"{prefix}:debris:{index}"
        if debris_id in world.entities:
            continue
        x, y, z = entity.pos
        debris = Entity(debris_id, entity.material, (x + offset * entity.half[0], y, z),
                        mass=entity.mass / 3., half=tuple(size * .22 for size in entity.half),
                        vel=(entity.vel[0] + 2. * offset, entity.vel[1], entity.vel[2]),
                        solid=False, kind="debris", fuel=0., wetness=entity.wetness,
                        char_level=entity.char_level, temp=entity.temp)
        if entity.kind in {"pine", "trial_rock"}:
            debris.kind = f"{entity.kind}_fragment"
            debris.solid = True
            debris.vel = (offset * 9., 1.2 + index * .22, (index - 1) * 1.3)
            debris.pos = (x + offset * (entity.half[0] + .45), y + index * .17, z + (index - 1) * .19)
            if flame > 0.:
                if entity.kind == "trial_rock":
                    # 矿石保持不可燃，热源是附在碎石上随行的引火物。
                    fuel = Entity(debris_id + ":fuel", "dry_wood",
                                  (debris.pos[0], debris.pos[1] + debris.half[1], debris.pos[2]),
                                  mass=.6, half=(.16, .08, .16), solid=False, kind="ember",
                                  attached_to=debris.id, temp=burning_material.temp,
                                  burning=True, fire_intensity=flame * .70, fuel=min(.45, burning_material.fuel))
                    world.add(fuel)
                else:
                    debris.burning = True
                    debris.fire_intensity = flame * .70
                    debris.fuel = min(.55, entity.fuel)
        world.add(debris)


def _fracture(world, entity, ctx, burning_material=None, flame=0., *, fragment_prefix=None):
    _release(world, entity)
    ctx.drafts.append(Event(world.tick, "fracture", entity.id, entity.id, entity.pos, 1., 0))
    ctx.drafts.append(Event(world.tick, "dust", entity.id, entity.id, entity.pos, .65, 48))
    _scatter_fragments(world, entity, burning_material, flame, fragment_prefix=fragment_prefix)


def _impacts(world, entities, ctx):
    scene = world.cultivation_runtime
    materials = scene.components.get("materials") if scene is not None else None
    atmosphere = scene.components.get("atmosphere") if materials is not None else None
    for entity in entities:
        energy = ctx.impacts.get(entity.id, 0.)
        limit = MATERIALS[entity.material].impact_limit
        if materials is not None and entity.integrity > 0.:
            brittleness = materials.update_brittleness(world, entity, atmosphere)
            # 以冲量确认实际碰撞，破裂损伤仍按能量计算。
            if brittleness and ctx.collision_impulses.get(entity.id, 0.) > 0.:
                limit *= 1. - .92 * brittleness
        if energy >= 400.:
            ctx.drafts.append(Event(world.tick, "sound", entity.id, entity.id, entity.pos,
                                    min(1., energy / 6000.), 24))
        if entity.kind in {"player", "character"} or energy <= limit or entity.integrity <= 0.:
            continue
        previous = entity.integrity
        entity.integrity = max(0., previous - (energy - limit) / (2. * limit))
        if entity.material == "flesh":
            entity.health = max(0., entity.health - 100. * (previous - entity.integrity))
        if entity.integrity == 0.:
            burning_material = entity if entity.kind == "pine" else None
            if entity.kind == "trial_rock":
                burning_material = next(
                    (item for item in entities if item.attached_to == entity.id and item.kind == "rock_fuel"), None,
                )
            flame = burning_material.fire_intensity if burning_material and burning_material.burning else 0.
            if burning_material is not None:
                entity.char_level = max(entity.char_level, burning_material.char_level, min(1., flame * .7))
                if burning_material is not entity:
                    _release(world, burning_material)
            _fracture(world, entity, ctx, burning_material, flame)
        elif previous > .6 >= entity.integrity:
            ctx.drafts.append(Event(world.tick, "crack", entity.id, entity.id, entity.pos,
                                    1. - entity.integrity, 0))

    if materials is not None:
        for formation, pillar, revision in materials.fail_overloaded_columns(world):
            _fracture(world, pillar, ctx, fragment_prefix=f"{pillar.id}:revision:{revision}")
            ctx.drafts.append(Event(world.tick, "formation_overload", pillar.id, formation, pillar.pos))


def _effects(world, entity, contact, was_burning, ctx):
    from worldmodel.sim.stage_a_environment import add_light, add_smoke

    x, y, z = entity.pos
    plume = (x, y + entity.half[1] * .75, z)
    if contact.steam > .025:
        strength = min(1., contact.steam)
        add_smoke(world, plume, strength * .35)
        ctx.drafts.append(Event(world.tick, "steam", entity.id, entity.id, plume, strength, 72))
    if entity.burning and entity.fire_intensity > 0.:
        add_smoke(world, plume, entity.fire_intensity * .055)
        add_light(world, plume, entity.fire_intensity * .82, radius=18., source=entity.id)
        if entity.fire_intensity >= .65 and (not was_burning or world.tick % 24 == 1):
            ctx.drafts.append(Event(world.tick, "sound", entity.id, entity.id, plume, entity.fire_intensity * .28, 24))
    elif contact.material.ignition is not None and entity.temp >= contact.material.ignition - 65. and contact.immersion < 1.:
        add_smoke(world, plume, .007)


def prepare_contacts(world: WorldState, ctx: StepContext, *, move=move_water):
    entities = tuple(sorted(world.entities.values(), key=lambda item: item.id))
    broken_ice = break_ice(world, entities, ctx)
    splashes = _put_water(world, ctx, entities)
    move(world, ctx)
    for chunk, row, col in broken_ice:
        chunk.ice[row, col] = 0.
    _impacts(world, entities, ctx)
    _apply_ventilation(world, ctx)
    entities = tuple(entity for entity in entities if entity.integrity > 0.)
    if world.tiered_active and not (ctx.lightning or any(action.kind == "lightning" for action in ctx.actions)) and not any(entity.burning for entity in entities):
        scheduled = set(world.scheduled_chunks())
        entities = tuple(
            entity for entity in entities
            if (not entity.static or entity.id in splashes or entity.id in ctx.heat
                or entity.id in ctx.heat_sources or entity.id in ctx.immersed
                or chunk_at(entity.pos[0], entity.pos[2]) in scheduled)
        )
    contacts = {}
    for entity in entities:
        contact = _contact(world, ctx, entity, splashes.get(entity.id, 0.))
        if not contact.oxygen_available:
            # 当步断氧应先于火焰传播，保留燃料和余热供之后开门。
            entity.burning = False
            entity.fire_intensity = 0.
        contacts[entity.id] = contact
    return entities, contacts


def settle_contacts(entities, contacts):
    for entity in entities:
        _apply_water(entity, contacts[entity.id])


def step(
    world: WorldState, ctx: StepContext, *, settle=settle_contacts, spread=_spread_fire,
    conduct=_conduct_heat, spend=_spend_heat, burn=_burn, move=move_water, electric=apply_lightning,
) -> None:
    entities, contacts = prepare_contacts(world, ctx, move=move)
    settle(entities, contacts)
    doses = _heat_doses(ctx)
    spread(world, entities, contacts, doses, ctx)
    conduct(world, entities, doses, ctx)
    if ctx.lightning or any(action.kind == "lightning" for action in ctx.actions):
        electric(world, entities, contacts, doses, ctx)
    for entity in entities:
        contact = contacts[entity.id]
        was_burning = entity.burning
        gain = spend(world, entity, contact, doses.get(entity.id, ()))
        exhausted = contact.oxygen_available and burn(entity, contact)
        entity.heat_energy = max(0., (entity.temp - contact.air.temp) / gain)
        _effects(world, entity, contact, was_burning, ctx)
        if exhausted:
            _release(world, entity)
            if entity.kind == "pine":
                _scatter_fragments(world, entity)
                ctx.drafts.append(Event(world.tick, "dust", entity.id, entity.id, entity.pos, .45, 36))
            ctx.drafts.append(Event(world.tick, "burnout", entity.id, entity.id, entity.pos))
