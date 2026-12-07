from collections import defaultdict
from enum import IntEnum
from heapq import heappop, heappush
from math import dist, hypot

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Event
from worldmodel.schema.units import SURFACE_CELLS, SURFACE_CELL_M, chunk_at
from worldmodel.sim.geometry import line_blocked
from worldmodel.sim.stage_c_water import CONDUCTIVE_DEPTH, cell_key

_MAX_CONDUCTION_M = 32.


def touching(left, right, tolerance=.04):
    return all(abs(a - b) <= ra + rb + tolerance
               for a, b, ra, rb in zip(left.pos, right.pos, left.half, right.half))


def _top(entity):
    x, y, z = entity.pos
    return (x, y + entity.half[1], z)


def _struck_object(world, entities, position, target, natural):
    if target:
        return world.entities.get(target)
    x, _, z = position
    if not natural:
        candidates = [entity for entity in entities if entity.solid and not entity.container_id
                      and abs(entity.pos[0] - x) <= entity.half[0]
                      and abs(entity.pos[2] - z) <= entity.half[2]]
        return max(candidates, key=lambda entity: (_top(entity)[1], entity.id), default=None)
    ground = world.surface(x, z).height
    candidates = []
    for entity in entities:
        if not entity.solid or entity.container_id or entity.material not in {"metal", "flesh", "live_wood", "dry_wood"}:
            continue
        px, py, pz = _top(entity)
        distance = hypot(px - x, pz - z)
        if distance > 14. or py - ground < .5:
            continue
        if line_blocked(world, (px, py + .01, pz), (px, py + 40., pz), ignore=(entity.id,)):
            continue
        attraction = py - ground + 6. * MATERIALS[entity.material].electrical - .15 * distance
        candidates.append((attraction, entity.id, entity))
    return max(candidates, default=(0., "", None))[2]


def _water_near_strike(world, key):
    row, col = key
    cz, row = divmod(row, SURFACE_CELLS)
    cx, col = divmod(col, SURFACE_CELLS)
    chunk = world.chunks.get((cx, cz))
    return chunk is not None and chunk.water_depth[row, col] >= CONDUCTIVE_DEPTH


class ElectricEdge(IntEnum):
    BETWEEN_WATER_CELLS = 0
    WATER_TO_ENTITY = 1
    ENTITY_TO_WATER = 2
    METAL_CONTACT = 3


def _attenuate_reference(edge, conductivity, charge):
    match edge:
        case ElectricEdge.BETWEEN_WATER_CELLS:
            return .79 * charge
        case ElectricEdge.WATER_TO_ENTITY:
            return .8 * charge
        case ElectricEdge.ENTITY_TO_WATER:
            return .85 * conductivity * charge
        case ElectricEdge.METAL_CONTACT:
            return .72 * conductivity * charge
    raise ValueError("未知的导电边类型")


def _effects_reference(charge, direct):
    return charge * (850. if direct else 380.), charge * 65.


def _conduct(world, entities, position, struck, strength, contacts):
    return route_conduction(
        world, entities, position, struck, strength, contacts,
        attenuate=_attenuate_reference, event_floor=.035,
    )


def route_conduction(world, entities, position, struck, strength, contacts, *, attenuate, event_floor):
    x, y, z = position
    neighbors = [e for e in entities if e.integrity > 0. and dist(e.pos, position) <= _MAX_CONDUCTION_M]
    by_water = defaultdict(list)
    for entity in neighbors:
        if contacts[entity.id].immersion > 0.:
            by_water[cell_key(entity.pos[0], entity.pos[2])].append(entity)

    # 单条路径的能量沿水格及接触导体减弱，每个目标取抵达的最强路径。
    queue = []
    charges = {}

    def energize(node, charge):
        if charge > max(event_floor, charges.get(node, 0.)):
            charges[node] = charge
            heappush(queue, (-charge, node))

    key = cell_key(x, z)
    if struck is not None:
        energize(("entity", struck.id), strength)
    else:
        surface = world.surface(x, z)
        if y <= surface.height + surface.water_depth + 1. and _water_near_strike(world, key):
            energize(("water", key), strength)

    while queue:
        queued, node = heappop(queue)
        charge = -queued
        if charge != charges[node]:
            continue
        kind, value = node
        if kind == "water":
            row, col = value
            for next_key in ((row - 1, col), (row + 1, col), (row, col - 1), (row, col + 1)):
                if (hypot(next_key[0] - key[0], next_key[1] - key[1]) * SURFACE_CELL_M <= _MAX_CONDUCTION_M
                        and _water_near_strike(world, next_key)):
                    energize(("water", next_key), attenuate(ElectricEdge.BETWEEN_WATER_CELLS, 1., charge))
            for entity in by_water[value]:
                energize(("entity", entity.id), attenuate(ElectricEdge.WATER_TO_ENTITY, 1., charge))
        else:
            entity = world.entities[value]
            conductivity = MATERIALS[entity.material].electrical
            if conductivity < .65:
                continue
            if contacts[entity.id].immersion > 0.:
                water_key = cell_key(entity.pos[0], entity.pos[2])
                if _water_near_strike(world, water_key):
                    energize(("water", water_key), attenuate(ElectricEdge.ENTITY_TO_WATER, conductivity, charge))
            if entity.material == "metal":
                for other in neighbors:
                    if other.id != entity.id and touching(entity, other):
                        energize(("entity", other.id), attenuate(ElectricEdge.METAL_CONTACT, conductivity, charge))

    return {value: charge for (kind, value), charge in charges.items() if kind == "entity"}


def apply_lightning(world, entities, contacts, heat, ctx):
    resolve_lightning(world, entities, contacts, heat, ctx, conduct=_conduct, effects=_effects_reference)


def resolve_lightning(world, entities, contacts, heat, ctx, *, conduct, effects):
    from worldmodel.sim.stage_a_environment import add_light

    strikes = [(position, "", "", 1., True) for position in ctx.lightning]
    strikes.extend((action.position, action.source, action.target, action.amount or 1., False)
                   for action in ctx.actions if action.kind == "lightning" and action.position is not None)
    for position, source, target, strength, natural in strikes:
        if chunk_at(position[0], position[2]) in world.offscreen_coords:
            continue
        strength = max(0., min(1., strength))
        if not strength:
            continue
        if not natural and ctx.records is not None:
            ctx.records.influenced_regions.add(chunk_at(position[0], position[2]))
        struck = _struck_object(world, entities, position, target, natural)
        if struck is not None and struck.id not in contacts:
            struck = None
        if struck is not None:
            position = _top(struck)
        if not source:
            row, col = cell_key(position[0], position[2])
            source = f"lightning:{row},{col}"
        target = struck.id if struck is not None else ""
        ctx.drafts.append(Event(world.tick, "lightning", source, target, position, strength, 6))
        ctx.drafts.append(Event(world.tick, "sound", source, target, position, strength, 24))
        add_light(world, position, strength, radius=40., source=target)
        for entity_id, charge in conduct(world, entities, position, struck, strength, contacts).items():
            entity = world.entities[entity_id]
            dose, injury = effects(charge, entity_id == target)
            actor = entity.material == "flesh" or entity.kind == "character"
            if ctx.records is not None and (dose > 0. or (actor and injury > 0.)):
                ctx.records.influenced_regions.add(chunk_at(entity.pos[0], entity.pos[2]))
            if dose > 0.:
                heat[entity_id].append(dose)
            if actor and injury > 0.:
                entity.health = max(0., entity.health - injury)
                ctx.drafts.append(Event(world.tick, "electric_shock", source, entity_id, entity.pos, charge, 12))
