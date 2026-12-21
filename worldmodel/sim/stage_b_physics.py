"""Phase B integrates motion and resolves contacts before matter receives them.

Move, run, crouch and fly take a direction for the current tick. Waypoint takes
a direction (or a destination in position) and an exact speed in amount.
Push takes a force in newtons, or a direction plus force magnitude in amount.
Pickup/drop/throw use source as the actor and target as the carried entity.
A throw vector is velocity added to the carrier's velocity. With no source,
pickup finds the closest player; drop/throw can name the carried entity or the
carrier. Fire takes a world start, displacement, and input energy in amount.
"""

from collections import defaultdict, deque
from dataclasses import dataclass, replace
from math import acos, ceil, copysign, cos, exp, floor, hypot, radians, sin, sqrt, tan

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Action, Event, StepContext
from worldmodel.schema.units import DT, SURFACE_CELL_M, SURFACE_CELLS, Position, chunk_at
from worldmodel.schema.world_state import ZERO_VECTOR, Entity, Surface, WorldState
from worldmodel.sim.geometry import (
    EPSILON, BoxContact, add, box_contact, dot, loaded_segment_intervals, scale, segment_hit,
    subtract, terrain_fraction,
)
from worldmodel.sim.m2_caves import is_structure as _cave_structure
from worldmodel.sim.m2_item_custody import cross_free_item, pickup as register_pickup, release as register_release

GRAVITY = 9.8
CONTACT_GAP = 1e-5
REST_SPEED = 0.25
FLIGHT_SPEED = 55.0
SOFT_CEILING = 600.0
HARD_CEILING = 800.0
MAX_CONTACTS = 64
_M2_PLAYER_CONTROLS = {"stand", "dive", "climb", "roll"}


def _unit(vector: Position) -> Position:
    magnitude = hypot(*vector)
    return scale(vector, 1 / magnitude) if magnitude > EPSILON else ZERO_VECTOR


def _approach(current: Position, target: Position, max_change: float) -> Position:
    change = subtract(target, current)
    magnitude = hypot(*change)
    return add(current, scale(change, max_change / magnitude)) if magnitude > max_change else target


def _actor(entity: Entity) -> bool:
    return entity.kind in {"player", "character"}


def _sword(entity: Entity) -> bool:
    return entity.kind in {"sword", "flying_sword"}


def _parent_id(entity: Entity) -> str | None:
    return entity.attached_to or entity.container_id


def _alive(entity: Entity) -> bool:
    return entity.solid and entity.integrity > 0


def _mass_in_motion(entity: Entity, payload: dict[str, float]) -> float:
    return entity.mass + payload.get(entity.id, 0.0)


def _impact(ctx: StepContext, entity: Entity, energy: float) -> None:
    if not _cave_structure(entity):
        ctx.impacts[entity.id] = ctx.impacts.get(entity.id, 0.0) + energy


def _collision_impulse(ctx: StepContext, entity: Entity, impulse: float) -> None:
    ctx.collision_impulses[entity.id] = max(ctx.collision_impulses.get(entity.id, 0.0), impulse)


def _severs_support(ctx: StepContext, entity: Entity) -> bool:
    limit = MATERIALS[entity.material].impact_limit
    return not _actor(entity) and ctx.impacts.get(entity.id, 0.0) >= limit * (1 + 2 * entity.integrity)


def _release_orphans(world: WorldState, entities: list[Entity]) -> None:
    for entity in entities:
        parent = world.entities.get(_parent_id(entity))
        if _parent_id(entity) is not None and (parent is None or parent.integrity <= 0):
            entity.attached_to = entity.container_id = None
            entity.static = False


def _clear_carrier(entity: Entity, carrier: Entity) -> None:
    dx, dy, dz = subtract(entity.pos, carrier.pos)
    half = add(entity.half, carrier.half)
    if dy <= -half[1] or abs(dx) >= half[0] or abs(dz) >= half[2]:
        return
    if half[0] - abs(dx) < half[2] - abs(dz):
        x = carrier.pos[0] + copysign(half[0] + CONTACT_GAP, dx)
        entity.pos = (x, entity.pos[1], entity.pos[2])
    else:
        z = carrier.pos[2] + copysign(half[2] + CONTACT_GAP, dz)
        entity.pos = (entity.pos[0], entity.pos[1], z)


def _commands(
    world: WorldState, ctx: StepContext, entities: list[Entity], ledger,
) -> tuple[dict[str, Action], dict[str, Position], set[str]]:
    controls = {}
    forces = {}
    released = set()
    players = [entity for entity in entities if _actor(entity)]
    applied_custody = {}
    for ordinal, action in enumerate(ctx.actions):
        target = world.entities.get(action.target)
        if target is None or target.integrity <= 0:
            continue
        if _cave_structure(target):
            continue
        if action.kind in {"move", "run", "crouch", "jump", "fly", "land", "waypoint"} or (
            target.id == "player" and world.cultivation_practice is not None and action.kind in _M2_PLAYER_CONTROLS
        ):
            controls[target.id] = action
        elif action.kind == "push":
            force = scale(_unit(action.vector), action.amount) if action.amount > 0 else action.vector
            forces[target.id] = add(forces.get(target.id, ZERO_VECTOR), force)
        elif action.kind == "pickup":
            carrier = world.entities.get(action.source)
            if carrier is None and not action.source and players:
                carrier = min(players, key=lambda player: hypot(*subtract(target.pos, player.pos)))
            if (
                carrier is not None and carrier is not target and carrier.integrity > 0
                and _parent_id(target) is None and target.mass <= 50
                and hypot(*subtract(carrier.pos, target.pos)) <= 3
                and not any(child.attached_to == carrier.id for child in entities)
            ):
                ancestor = carrier
                while ancestor is not None and ancestor is not target:
                    ancestor = world.entities.get(_parent_id(ancestor))
                if ancestor is None and register_pickup(world, ledger, target, carrier, ordinal):
                    if ledger is not None:
                        applied_custody[ordinal] = replace(action, target=target.id, source=carrier.id)
                    target.attached_to = carrier.id
                    target.support_parent = None
                    target.static = False
        elif action.kind in {"drop", "throw"}:
            if _parent_id(target) is None and not action.source:
                target = next((entity for entity in entities if entity.attached_to == target.id), None)
            if target is None:
                continue
            carrier = world.entities.get(_parent_id(target))
            if (carrier is not None and (not action.source or action.source == carrier.id)
                    and register_release(world, ledger, target, carrier, ordinal)):
                if ledger is not None:
                    applied_custody[ordinal] = replace(action, target=target.id, source=carrier.id)
                    ctx.released_from[target.id] = chunk_at(carrier.pos[0], carrier.pos[2])
                target.attached_to = target.container_id = target.support_parent = None
                toss = action.vector if action.kind == "throw" else ZERO_VECTOR
                if action.kind == "throw" and action.amount > 0:
                    toss = scale(_unit(toss), action.amount)
                _clear_carrier(target, carrier)
                target.vel = add(carrier.vel, toss)
                target.static = False
                released.add(target.id)
    for entity in entities:
        command = controls.get(entity.id)
        parent = world.entities.get(_parent_id(entity))
        if parent is None or command is None:
            continue
        if _actor(entity) and _sword(parent) and command.kind in {"fly", "waypoint", "land"}:
            controls[parent.id] = command
        elif command.kind in {"jump", "land"}:
            entity.attached_to = entity.container_id = entity.support_parent = None
            entity.vel = add(parent.vel, (0.0, 5.5 if command.kind == "jump" else 0.0, 0.0))
            entity.stance = "airborne"
            entity.static = False
            released.add(entity.id)
    if ledger is not None and ctx.actions:
        # 离屏影子带着旧坐标，只能复现当时真实发生的拾放。
        ctx.actions = tuple(applied_custody.get(ordinal, action) for ordinal, action in enumerate(ctx.actions)
                            if action.kind not in {"pickup", "drop", "throw"} or ordinal in applied_custody)
    return controls, forces, released


def _carried_mass(world: WorldState, entities: list[Entity]) -> dict[str, float]:
    payload = {}
    for entity in entities:
        seen = {entity.id}
        parent = _parent_id(entity)
        while parent is not None and parent not in seen:
            seen.add(parent)
            payload[parent] = payload.get(parent, 0.0) + entity.mass
            entity_parent = world.entities.get(parent)
            parent = _parent_id(entity_parent) if entity_parent is not None else None
    return payload


def _rests_on(child: Entity, parent: Entity) -> bool:
    if not _alive(parent) or _parent_id(parent) is not None:
        return False
    x, y, z = subtract(child.pos, parent.pos)
    return (
        abs(x) <= parent.half[0] and abs(z) <= parent.half[2]
        and abs(y - child.half[1] - parent.half[1]) <= CONTACT_GAP
        and child.vel[1] <= parent.vel[1] + REST_SPEED
    )


def _supported(
    world: WorldState, entities: list[Entity], payload: dict[str, float], ctx: StepContext,
) -> set[str]:
    candidates = [entity for entity in entities if _alive(entity) and _parent_id(entity) is None]
    parents = {}
    loose = set()
    for entity in sorted(candidates, key=lambda item: (item.pos[1], item.id)):
        prior = world.entities.get(entity.support_parent)
        parent = prior
        if prior is None and entity.support_parent is None and not entity.static:
            parent = next(
                (peer for peer in candidates if peer is not entity and _rests_on(entity, peer)),
                None,
            )
        parent_fixed = parent is not None and (parent.static or parent.id in parents)
        if parent is not None and not parent_fixed:
            surface = world.surface(parent.pos[0], parent.pos[2])
            parent_fixed = parent.pos[1] - parent.half[1] <= _floor(world, parent.pos, surface) + CONTACT_GAP
        if parent_fixed and parent.id not in loose and _rests_on(entity, parent):
            parents[entity.id] = parent.id
        elif entity.support_parent is not None:
            loose.add(entity.id)
            entity.support_parent = None
            entity.static = False

    if not parents:
        return set()

    total_mass = {entity.id: _mass_in_motion(entity, payload) for entity in candidates}
    moments = {entity.id: scale(entity.pos, total_mass[entity.id]) for entity in candidates}
    broken = set()
    for entity in sorted(candidates, key=lambda item: (-item.pos[1], item.id)):
        parent = world.entities.get(parents.get(entity.id))
        mass = total_mass[entity.id]
        center = scale(moments[entity.id], 1 / mass)
        if parent is not None and any(abs(center[i] - parent.pos[i]) > parent.half[i] for i in (0, 2)):
            loose.add(entity.id)
            parents.pop(entity.id)
            parent = None
        compressive_load = (mass - _mass_in_motion(entity, payload)) * GRAVITY
        if compressive_load > MATERIALS[entity.material].compression_limit and not _cave_structure(entity):
            _impact(ctx, entity, 3 * MATERIALS[entity.material].impact_limit)
            broken.add(entity.id)
        if parent is not None:
            total_mass[parent.id] += mass
            moments[parent.id] = add(moments[parent.id], moments[entity.id])

    for entity in sorted(candidates, key=lambda item: (item.pos[1], item.id)):
        parent_id = parents.get(entity.id)
        if parent_id is None:
            continue
        if parent_id in loose or parent_id in broken:
            loose.add(entity.id)
            entity.static = False
            parent_id = None
        entity.support_parent = parent_id
    for entity in candidates:
        if entity.id in loose:
            entity.support_parent = None
            entity.static = False
    return broken


def _ice_surface(world: WorldState, position: Position, surface: Surface) -> Surface | None:
    if surface.ice <= 0:
        return None
    chunk, row, col = world.surface_cell(position[0], position[2])
    thickness = float(chunk.ice[row, col])
    if thickness <= 0.012:
        return None
    return replace(surface, ice=thickness, water_depth=float(chunk.water_depth[row, col]))


def _floor(world: WorldState, position: Position, surface: Surface) -> float:
    ice = _ice_surface(world, position, surface)
    return surface.height if ice is None else ice.height + ice.water_depth


def _immersion(entity: Entity, surface: Surface) -> float:
    if surface.water_depth <= 0:
        return 0.0
    return min(1.0, max(0.0, (surface.height + surface.water_depth - entity.pos[1] + entity.half[1])
                        / (2 * entity.half[1])))


def _air_acceleration(entity: Entity, wind: Position, mass: float) -> Position:
    relative = subtract(wind, entity.vel)
    speed = hypot(*relative)
    if speed <= EPSILON:
        return ZERO_VECTOR
    x, y, z = entity.half
    projected_area = 4 * (abs(relative[0]) * y * z + abs(relative[1]) * x * z + abs(relative[2]) * x * y) / speed
    drag = 0.55 if entity.material == "cloth" else 0.85
    if _actor(entity):
        drag = 0.4 + 0.45 * hypot(relative[0], relative[2]) / speed
    coefficient = 0.5 * 1.225 * drag * projected_area * speed / mass
    return scale(relative, min(coefficient, 1 / DT))


def _water_coefficients(entity: Entity, surface: Surface, mass: float, immersion: float):
    material = MATERIALS[entity.material]
    capacity = min(8 * entity.half[0] * entity.half[1] * entity.half[2], mass / material.density)
    buoyancy = 1000 * capacity * GRAVITY * immersion / mass
    coupling = immersion * min(9.0, 8_000 / material.density)
    # The current runs from zero at the bed to the stored surface speed.
    immersed_center = entity.pos[1] - entity.half[1] * (1 - immersion)
    flow_fraction = min(1.0, max(0.0, (immersed_center - surface.height) / surface.water_depth))
    return buoyancy, coupling, flow_fraction


def _friction(entity: Entity, surface: Surface) -> float:
    if surface.ice > 0.01:
        return MATERIALS["ice"].friction
    material = MATERIALS[entity.material]
    ground = MATERIALS.get(surface.material, MATERIALS["soil"])
    grip = sqrt(material.friction * ground.friction)
    return grip * (1 - 0.52 * surface.wetness)


def _floor_velocity(
    entity: Entity, surface: Surface, control: Action | None, acceleration: Position, payload: float,
    *, grip: float | None = None, balance: bool = False,
) -> Position:
    if grip is None:
        grip = _friction(entity, surface)
    downhill = _unit((surface.normal[0], 0.0, surface.normal[2]))
    slope = acos(min(1.0, surface.normal[1]))
    current = (entity.vel[0], 0.0, entity.vel[2])
    drive = control is not None and control.kind in {"move", "run", "crouch", "roll"}
    controlled = drive or _actor(entity)
    if controlled:
        direction = _unit((control.vector[0], 0.0, control.vector[2])) if drive else ZERO_VECTOR
        speed = {"move": 4.0, "run": 8.0, "crouch": 2.0, "roll": 5.5}[control.kind] if drive else 0.0
        speed *= entity.mass / (entity.mass + payload * 0.8)
        water = surface.water_depth if surface.ice <= 0.01 else 0.0
        if water > 0:
            speed *= 0.85 if water < 0.5 else 0.55
        uphill = max(0.0, -dot(direction, downhill))
        if slope > radians(35):
            penalty = min(0.6, 0.3 + 0.3 * (slope - radians(35)) / radians(20))
            speed *= 1 - uphill * penalty
        if slope > radians(55) and uphill > 0:
            speed = 0.0
        traction = min(1.0, 2.5 * grip)
        target = scale(direction, speed)
        if direction == ZERO_VECTOR and slope > radians(35):
            target = scale(downhill, max(0.0, dot(downhill, current)))
        acceleration_limit = 100.0 if drive and control.kind == "roll" else 20.0
        current = _approach(current, target, acceleration_limit * traction * DT)
        # 站稳后脚底静摩擦可以抵消微风，不再每帧刹停又被吹出一步。
        if (balance and current == ZERO_VECTOR and direction == ZERO_VECTOR and slope <= radians(35)
                and hypot(acceleration[0], acceleration[2]) <= grip * GRAVITY * surface.normal[1]):
            return ZERO_VECTOR
        # A driven actor balances minor drag and a current through its gait.
        if dot(current, direction) >= speed - EPSILON and speed > 0:
            acceleration = subtract(acceleration, scale(direction, dot(acceleration, direction)))
    else:
        force = (acceleration[0], 0.0, acceleration[2])
        # Gravity and friction are resolved along the slope, then projected
        # back to the horizontal component used by the terrain follower.
        force = add(force, scale(downhill, GRAVITY * sin(slope) * surface.normal[1]))
        friction = grip * GRAVITY * surface.normal[1] ** 2
        if hypot(*current) <= EPSILON and hypot(*force) <= friction:
            acceleration = (0.0, acceleration[1], 0.0)
        else:
            accelerated = add(current, scale(force, DT))
            current = _approach(accelerated, ZERO_VECTOR, friction * DT)
            acceleration = (0.0, acceleration[1], 0.0)

    if controlled and slope > radians(35):
        downhill_pull = GRAVITY * (1 - surface.normal[1]) * (0.5 + surface.wetness)
        if slope > radians(55):
            downhill_pull += 4.0
            unwanted = min(0.0, dot(current, downhill))
            current = subtract(current, scale(downhill, unwanted))
        current = add(current, scale(downhill, downhill_pull * DT))
    xz = add(current, (acceleration[0] * DT, 0.0, acceleration[2] * DT))
    y = -dot(xz, surface.normal) / surface.normal[1] if surface.normal[1] > EPSILON else 0.0
    return (xz[0], y, xz[2])


def _flight(entity: Entity, surface: Surface, wind: Position, control: Action | None) -> Position:
    if control is not None and control.kind == "waypoint":
        displacement = subtract(control.position, entity.pos) if control.position is not None else control.vector
        direction = _unit(displacement)
        target_speed = min(FLIGHT_SPEED, max(0.0, control.amount))
        if control.position is not None:
            target_speed = min(target_speed, hypot(*displacement) / DT)
        along = dot(direction, wind)
        if abs(along) > 15:
            target_speed = max(0.0, min(FLIGHT_SPEED, target_speed + (along - (15 if along > 0 else -15)) * 0.45))
        result = scale(direction, target_speed)
    else:
        direction = _unit(control.vector) if control is not None and control.kind == "fly" else ZERO_VECTOR
        speed = min(FLIGHT_SPEED, control.amount) if control is not None and control.amount > 0 else FLIGHT_SPEED
        target = add(scale(direction, speed), scale(wind, 0.11))
        if hypot(*target) > FLIGHT_SPEED:
            target = scale(_unit(target), FLIGHT_SPEED)
        result = _approach(entity.vel, target, (27 if direction != ZERO_VECTOR else 14) * DT)

    relative_top = entity.pos[1] + entity.half[1] - surface.height
    if relative_top > SOFT_CEILING:
        ceiling_fraction = min(1.0, (relative_top - SOFT_CEILING) / (HARD_CEILING - SOFT_CEILING))
        soft_limit = FLIGHT_SPEED * (1 - ceiling_fraction)
        result = (result[0], min(result[1], soft_limit) - ceiling_fraction * 3 * DT, result[2])
    max_up = (surface.height + HARD_CEILING - entity.half[1] - entity.pos[1]) / DT
    return (result[0], min(result[1], max_up), result[2])


def _integrate(
    world: WorldState, entity: Entity, control: Action | None, force: Position,
    payload: dict[str, float], released: bool, surface: Surface, old_immersion: float, *,
    response=None, controlled_response=None,
    pending_responses=None,
) -> None:
    mass = _mass_in_motion(entity, payload)
    wind = world.wind_at(entity.pos, ground_height=surface.height)
    original_velocity = entity.vel
    floor = _floor(world, entity.pos, surface)
    leaving_floor = entity.vel[1] if floor > surface.height else dot(entity.vel, surface.normal)
    on_terrain = entity.pos[1] - entity.half[1] <= floor + CONTACT_GAP and leaving_floor <= REST_SPEED
    supported = on_terrain or entity.support_parent is not None
    m2_player = entity.id == "player" and world.cultivation_practice is not None
    compact = False
    if m2_player:
        from worldmodel.sim.m2_ground_motion import prepare_posture

        control, compact = prepare_posture(world, entity, control, supported=supported and entity.stance != "flying")
    runtime = world.cultivation_runtime
    if runtime is not None and runtime.geography:
        from worldmodel.sim.m2_motion import (
            flight_wind, integrate_m2_motion, motion_controls_player, natural_ocean_for_player,
        )

        if motion_controls_player(world, entity):
            wind = flight_wind(entity.pos, surface, wind)
            ocean = natural_ocean_for_player(world, entity, surface)
            handled, control = integrate_m2_motion(
                world, entity, control, force, payload.get(entity.id, 0.), surface, wind,
                supported=supported, ocean=ocean, response=controlled_response,
            )
            if handled:
                entity.acc = scale(subtract(entity.vel, original_velocity), 1 / DT)
                return
            if ocean is not None and entity.pos[1] >= ocean["sea_surface_m"]:
                # 玩家中心出海后切回空气力学，仍保留碰撞和随后结算的脚部润湿。
                old_immersion = 0.
    mode = control.kind if control is not None else ""
    if mode == "fly" and entity.stance != "flying":
        entity.stance = "flying"
        if supported and control.vector[1] >= 0:
            entity.vel = add(entity.vel, (0.0, 5.5, 0.0))
        entity.support_parent = None
    elif mode == "land" and entity.stance == "flying":
        entity.stance = "airborne"
    elif mode == "waypoint":
        entity.stance = "flying"
        entity.support_parent = None

    if entity.stance == "flying":
        entity.vel = _flight(entity, surface, wind, control)
    else:
        jumps = mode == "jump" and supported and entity.stance != "swimming" and not released
        if jumps:
            entity.vel = (entity.vel[0], 5.5, entity.vel[2])
            entity.support_parent = None
            entity.stance = "airborne"
            supported = False
        swimming = (
            _actor(entity) and surface.water_depth > 1.4 and old_immersion > 0.0
            and floor == surface.height and not jumps
        )
        climbing = None
        if m2_player and mode == "climb" and not swimming:
            from worldmodel.sim.m2_ground_motion import climb_velocity

            climbing = climb_velocity(world, entity, control, floor=floor)
        contact_surface = surface
        if entity.support_parent is not None:
            parent = world.entities[entity.support_parent]
            contact_surface = Surface(surface.height, (0.0, 1.0, 0.0), 0.0, (0.0, 0.0), 0.0, 0.0, parent.material)
        immersion = old_immersion if floor == surface.height else 0.

        def finish(acceleration, grip, flow):
            if swimming:
                entity.support_parent = None
                entity.stance = "swimming"
                direction = _unit((control.vector[0], 0.0, control.vector[2])) if control is not None else ZERO_VECTOR
                target = scale(direction, 2.8)
                horizontal = add(target, scale(flow, 0.65))
                planar = _approach((entity.vel[0], 0.0, entity.vel[2]), horizontal, 9 * DT)
                desired_y = (surface.height + entity.half[1] if m2_player and mode == "dive"
                             else surface.height + surface.water_depth - entity.half[1] * 0.25)
                lift = max(-25.0, min(25.0, (desired_y - entity.pos[1]) * 12 - entity.vel[1] * 6))
                entity.vel = (planar[0], entity.vel[1] + lift * DT, planar[2])
            elif climbing is not None:
                entity.support_parent = None
                entity.stance = "climbing"
                entity.vel = climbing
            elif supported and acceleration[1] <= GRAVITY:
                entity.vel = _floor_velocity(
                    entity, contact_surface, control, acceleration, payload.get(entity.id, 0.0), grip=grip,
                    # 和御剑、海泳一致，主动站稳属于地理世界的角色控制。
                    # 普通受力场景保留微风对实体的直接作用。
                    balance=(m2_player and runtime is not None and runtime.geography
                             and force == ZERO_VECTOR and immersion == 0.),
                )
                if _actor(entity):
                    entity.stance = ("rolling" if mode == "roll" else "crouching"
                                     if compact or mode == "crouch" else "ground")
            else:
                if _actor(entity):
                    entity.stance = "airborne"
                acceleration = add(acceleration, (0.0, -GRAVITY, 0.0))
                entity.vel = add(entity.vel, scale(acceleration, DT))
            entity.acc = scale(subtract(entity.vel, original_velocity), 1 / DT)

        if pending_responses is not None or response is not None:
            def apply_prediction(prediction):
                acceleration = add(add(prediction.air, scale(force, 1 / mass)), prediction.water)
                finish(acceleration, prediction.grip, prediction.flow)

            request = (entity, surface, contact_surface, wind, mass, immersion, released)
            if pending_responses is not None:
                pending_responses.append((request, apply_prediction))
            else:
                apply_prediction(response(*request))
            return

        flow = ZERO_VECTOR
        acceleration = ZERO_VECTOR if released else _air_acceleration(entity, wind, mass)
        acceleration = add(acceleration, scale(force, 1 / mass))
        if immersion > 0.:
            buoyancy, coupling, flow_fraction = _water_coefficients(entity, surface, mass, immersion)
            flow = (surface.water_flow[0] * flow_fraction, 0.0, surface.water_flow[1] * flow_fraction)
            acceleration = add(acceleration, scale(subtract(flow, entity.vel), coupling))
            acceleration = add(acceleration, (0.0, buoyancy, 0.0))
        finish(acceleration, None, flow)
        return
    entity.acc = scale(subtract(entity.vel, original_velocity), 1 / DT)


@dataclass(frozen=True, slots=True)
class Contact:
    fraction: float
    body: Entity
    normal: Position
    peer: Entity | None = None
    overlap: float = 0.0
    surface: Surface | None = None
    ice: bool = False


def _clear_flat_cell(world: WorldState, start: Position, end: Position) -> bool:
    """整段留在活动平格且脚底始终在格面以上时，不会撞到地面。"""
    col, row = floor(start[0] / SURFACE_CELL_M), floor(start[2] / SURFACE_CELL_M)
    if col != floor(end[0] / SURFACE_CELL_M) or row != floor(end[2] / SURFACE_CELL_M):
        return False
    cx, col = divmod(col, SURFACE_CELLS)
    cz, row = divmod(row, SURFACE_CELLS)
    chunk = world.chunks.get((cx, cz))
    if chunk is None:
        return False
    height = chunk.height
    level = height[row, col]
    final_y = start[1] + (end[1] - start[1])
    return (min(start[1], final_y) >= level
            and level == height[row, col + 1] == height[row + 1, col] == height[row + 1, col + 1])


def _ground_contact(
    world: WorldState, entity: Entity, delta: Position,
) -> Contact | None:
    end = add(entity.pos, delta)
    height = entity.half[1]
    floor_start = (entity.pos[0], entity.pos[1] - height, entity.pos[2])
    floor_end = (end[0], end[1] - height, end[2])
    if delta == ZERO_VECTOR:
        return None
    can_hit_ice = delta[1] < -EPSILON
    if not can_hit_ice and _clear_flat_cell(world, floor_start, floor_end):
        return None
    terrain = terrain_fraction(world, floor_start, floor_end, load=True)
    if terrain is None and not can_hit_ice and chunk_at(end[0], end[2]) in world.chunks:
        return None
    surface = world.surface(end[0], end[2])
    ice = _ice_surface(world, end, surface) if can_hit_ice else None
    ice_y = ice.height + ice.water_depth if ice is not None else 0.0
    if (
        ice is not None and ice.water_depth > 0
        and floor_start[1] >= ice_y - CONTACT_GAP and floor_end[1] < ice_y - EPSILON
    ):
        ice_fraction = max(0.0, min(1.0, (ice_y - floor_start[1]) / delta[1]))
        if terrain is None or ice_fraction < terrain:
            return Contact(ice_fraction, entity, (0.0, 1.0, 0.0), surface=ice, ice=True)
    if terrain is None:
        return None
    point = add(floor_start, scale(delta, terrain))
    if point[0] != end[0] or point[2] != end[2]:
        surface = world.surface(point[0], point[2])
    normal = surface.normal
    overlap = max(0.0, (surface.height - point[1]) * normal[1])
    if normal[1] < cos(radians(55)) and dot(delta, (normal[0], 0.0, normal[2])) < -EPSILON:
        normal = _unit((normal[0], 0.0, normal[2]))
    return Contact(terrain, entity, normal, overlap=overlap, surface=surface)


def _pair_contact(body: Entity, peer: Entity, delta: Position, other_delta: Position) -> BoxContact | None:
    motion = subtract(delta, other_delta)
    extent = add(body.half, peer.half)
    offsets = subtract(body.pos, peer.pos)
    if (abs(offsets[0]) > extent[0] + abs(motion[0]) or abs(offsets[2]) > extent[2] + abs(motion[2])
            or abs(offsets[1]) > extent[1] + abs(motion[1])):
        return None
    return box_contact(body.pos, motion, peer.pos, extent, sweep=True)


def _crater(world: WorldState, ctx: StepContext, point: Position, energy: float) -> None:
    if energy < 100_000:
        return
    x, _, z = point
    center_x, center_z = round(x / SURFACE_CELL_M), round(z / SURFACE_CELL_M)
    carve = min(2.0, energy / 300_000)
    for dx, dz, factor in ((0, 0, 1.0), (-1, 0, .5), (1, 0, .5), (0, -1, .5), (0, 1, .5)):
        cx, col = divmod(center_x + dx, SURFACE_CELLS)
        cz, row = divmod(center_z + dz, SURFACE_CELLS)
        columns = ((cx, col), (cx - 1, SURFACE_CELLS)) if col == 0 else ((cx, col),)
        rows = ((cz, row), (cz - 1, SURFACE_CELLS)) if row == 0 else ((cz, row),)
        for chunk_x, local_col in columns:
            for chunk_z, local_row in rows:
                coord = (chunk_x, chunk_z)
                chunk = world.chunk(coord)
                index = (local_row, local_col)
                previous = chunk.height[index]
                chunk.height[index] = max(chunk.base_height[index] - 8, previous - carve * factor)
                if chunk.height[index] != previous:
                    ctx.terrain_changes.add(coord)


def _resolve_ground(
    world: WorldState, ctx: StepContext, contact: Contact, payload: dict[str, float],
) -> None:
    entity, normal, surface = contact.body, contact.normal, contact.surface
    inward_speed = max(0.0, -dot(entity.vel, normal))
    y = surface.height + (surface.water_depth if contact.ice else 0.0)
    if normal[1] > 0 and entity.pos[1] - entity.half[1] < y:
        entity.pos = (entity.pos[0], y + entity.half[1], entity.pos[2])
    if inward_speed <= EPSILON:
        return
    material = MATERIALS[entity.material]
    floor_material = "ice" if contact.ice else surface.material
    floor_properties = MATERIALS.get(floor_material, MATERIALS["soil"])
    impact = 0.5 * _mass_in_motion(entity, payload) * inward_speed ** 2
    immersion = _immersion(entity, surface)
    cushion = 0.2 if immersion > 0.5 and not contact.ice else 0.7 if floor_material == "soil" else 1.0
    _impact(ctx, entity, impact * cushion)
    if not contact.ice and normal[1] > 0:
        _crater(world, ctx, entity.pos, impact * cushion)
    if _actor(entity):
        if inward_speed > 8 and normal[1] > 0:
            entity.health = max(0.0, entity.health - (inward_speed - 8) * 4 * cushion)
            ctx.drafts.append(Event(world.tick, "heavy_landing", entity.id, position=entity.pos, strength=inward_speed))
        bounce = 0.0
    else:
        bounce = sqrt(material.restitution * floor_properties.restitution) * (1 - 0.8 * entity.wetness)
        weak_ice = contact.ice and _mass_in_motion(entity, payload) + impact / GRAVITY > 3800 * surface.ice
        if weak_ice or cushion == 0.2 or inward_speed * bounce < REST_SPEED:
            bounce = 0.0
    change = inward_speed * (1 + bounce)
    entity.vel = add(entity.vel, scale(normal, change))
    _collision_impulse(ctx, entity, change * _mass_in_motion(entity, payload))


def _penetrates(projectile: Entity, barrier: Entity, normal: Position, speed: float, energy: float) -> bool:
    axis = max(range(3), key=lambda index: abs(normal[index]))
    impact_area = 4.0
    for index in range(3):
        if index != axis:
            impact_area *= projectile.half[index]
    resistance = MATERIALS[barrier.material].impact_limit * (1 + barrier.half[axis] * 4)
    return (
        not _actor(projectile) and barrier.material in {"dry_wood", "live_wood"}
        and barrier.half[axis] <= 0.12 and impact_area <= 0.25 and speed >= 28
        and energy >= resistance * max(0.25, impact_area * 4)
    )


def _resolve_pair(
    ctx: StepContext, contact: Contact, payload: dict[str, float], destroyed: set[str],
    at_start: bool,
) -> None:
    body, peer, normal = contact.body, contact.peer, contact.normal
    body_mass = _mass_in_motion(body, payload)
    peer_mass = _mass_in_motion(peer, payload)
    inv_body = 0.0 if body.static else 1 / body_mass
    inv_peer = 0.0 if peer.static else 1 / peer_mass
    mobility = inv_body + inv_peer
    if contact.overlap > 0:
        correction = scale(normal, (contact.overlap + CONTACT_GAP) / mobility)
        body.pos = add(body.pos, scale(correction, inv_body))
        peer.pos = subtract(peer.pos, scale(correction, inv_peer))
    body_velocity = ZERO_VECTOR if body.static else body.vel
    peer_velocity = ZERO_VECTOR if peer.static else peer.vel
    speed = -dot(subtract(body_velocity, peer_velocity), normal)
    if speed <= EPSILON:
        return
    energy = 0.5 * speed * speed / mobility
    for projectile, wall, axis in ((body, peer, normal), (peer, body, scale(normal, -1))):
        if not projectile.static and _penetrates(projectile, wall, axis, speed, energy):
            limit = MATERIALS[wall.material].impact_limit
            _impact(ctx, wall, max(3 * limit, energy))
            destroyed.add(wall.id)
            loss = min(speed * 0.8, speed * limit / energy)
            projectile.vel = add(projectile.vel, scale(axis, loss))
            _collision_impulse(ctx, projectile, loss * _mass_in_motion(projectile, payload))
            return
    actor_contact = _actor(body) or _actor(peer)
    if not actor_contact:
        _impact(ctx, body, energy)
        _impact(ctx, peer, energy)
    elif not at_start:
        for entity, other in ((body, peer), (peer, body)):
            if _actor(entity):
                _impact(ctx, entity, energy)
                if speed > 8:
                    entity.health = max(0.0, entity.health - min(100.0, (speed - 8) * 0.7))
            elif not other.static:
                _impact(ctx, entity, energy * 0.08)
    bounce = sqrt(MATERIALS[body.material].restitution * MATERIALS[peer.material].restitution)
    bounce *= 1 - 0.8 * max(body.wetness, peer.wetness)
    if _actor(body) or _actor(peer) or bounce * speed < REST_SPEED:
        bounce = 0.0
    magnitude = speed * (1 + bounce) / mobility
    impulse = scale(normal, magnitude)
    body.vel = add(body.vel, scale(impulse, inv_body))
    peer.vel = subtract(peer.vel, scale(impulse, inv_peer))
    _collision_impulse(ctx, body, magnitude)
    _collision_impulse(ctx, peer, magnitude)
    for entity in (body, peer):
        if _severs_support(ctx, entity):
            destroyed.add(entity.id)


def _release_stack(
    supports: dict[str, list[Entity]], broken: set[str], release_time: float,
) -> None:
    pending = deque(entity for parent in sorted(broken) for entity in supports.pop(parent, []))
    while pending:
        entity = pending.popleft()
        entity.support_parent = None
        entity.static = False
        entity.vel = (entity.vel[0], min(0.0, entity.vel[1]) - GRAVITY * release_time, entity.vel[2])
        entity.acc = (entity.acc[0], -GRAVITY, entity.acc[2])
        pending.extend(supports.pop(entity.id, []))


def _ground_stride(world: WorldState, body: Entity, delta: Position) -> Position | None:
    """短距离步行跟随可行走的坡面，角色和墙体仍按同一段位移扫掠。"""
    # 奔跑目标是每秒 8 米，横风可能使合速度略高于目标。
    distance = hypot(delta[0], delta[2])
    if (body.stance not in {"ground", "crouching", "rolling"} or body.support_parent is not None
            or not 0. < distance <= (8. + REST_SPEED) * DT):
        return None
    x, y, z = body.pos
    start = world.surface(x, z)
    walkable = cos(radians(35))
    if (start.ice > 0. or start.normal[1] < walkable or abs(y - body.half[1] - start.height) > CONTACT_GAP
            or abs(dot(body.vel, start.normal)) > REST_SPEED):
        return None
    end = world.surface(x + delta[0], z + delta[2])
    rise = end.height + body.half[1] - y
    if end.ice > 0. or end.normal[1] < walkable or abs(rise) > distance * tan(radians(35)) + CONTACT_GAP:
        return None
    # 双线性地形沿斜向是曲线，按起点切线扫掠会在原地反复命中地面。
    return delta[0], rise, delta[2]


def _advance_swept(
    world: WorldState, ctx: StepContext, entities: list[Entity],
    payload: dict[str, float], destroyed: set[str],
) -> None:
    runtime = world.cultivation_runtime
    caves = runtime.components.get("caves") if runtime is not None else None
    solids = [entity for entity in entities if _alive(entity) and _parent_id(entity) is None]
    if caves is not None:
        solids.extend(entity for entity in caves.edge_obstacles if _alive(entity))
    supports = defaultdict(list)
    for entity in entities:
        if entity.support_parent is not None:
            supports[entity.support_parent].append(entity)
    remaining = DT
    for _ in range(MAX_CONTACTS):
        movers = [entity for entity in entities if not entity.static and entity.integrity > 0 and _parent_id(entity) is None]
        movements = {entity.id: scale(entity.vel, remaining) for entity in movers}
        contact = None
        for body in movers:
            if body.id not in destroyed:
                if body.id == "player" and world.cultivation_practice is not None:
                    stride = _ground_stride(world, body, movements[body.id])
                    if stride is not None:
                        movements[body.id] = stride
                        continue
                ground = _ground_contact(world, body, movements[body.id])
                if ground is not None and (contact is None or ground.fraction < contact.fraction):
                    contact = ground
        for body in movers:
            if body.id in destroyed or not _alive(body):
                continue
            motion = movements[body.id]
            barriers = getattr(world, "landmarks", None)
            if body.id == "player" and barriers and motion != ZERO_VECTOR:
                hit = barriers.sweep(body.pos, add(body.pos, motion), body.half)
                if hit < 1.:
                    # 分轴滑行仍交给下方实体扫掠，不能绕过世界中的可破坏物。
                    for axis in sorted(range(3), key=lambda i: -abs(motion[i])):
                        slide = tuple(0. if i == axis else v for i, v in enumerate(motion))
                        if slide != ZERO_VECTOR and barriers.sweep(body.pos, add(body.pos, slide), body.half) == 1.:
                            motion = slide
                            body.vel = tuple(0. if i == axis else v for i, v in enumerate(body.vel))
                            break
                    else:
                        motion = scale(motion, max(0., hit - .0001))
                        body.vel = ZERO_VECTOR
                    movements[body.id] = motion
            for peer in solids:
                if peer.id in destroyed or (not peer.static and peer.id <= body.id):
                    continue
                pair = _pair_contact(body, peer, motion, movements.get(peer.id, ZERO_VECTOR))
                if pair is not None and (contact is None or pair.fraction < contact.fraction):
                    contact = Contact(pair.fraction, body, pair.normal, peer=peer, overlap=pair.overlap)
        fraction = contact.fraction if contact is not None else 1.0
        for entity in movers:
            entity.pos = add(entity.pos, scale(movements[entity.id], fraction))
        if contact is None:
            return
        before = destroyed.copy()
        if contact.peer is None:
            _resolve_ground(world, ctx, contact, payload)
            if _severs_support(ctx, contact.body):
                destroyed.add(contact.body.id)
        else:
            at_start = remaining == DT and fraction <= EPSILON
            if caves is not None and contact.peer.kind == "cave_door":
                caves.collision_cue(world, ctx, contact.peer, contact.body)
            _resolve_pair(ctx, contact, payload, destroyed, at_start)
        remaining *= 1 - fraction
        _release_stack(supports, destroyed - before, remaining)
        if remaining <= EPSILON:
            return


def _sync_associations(world: WorldState, entities: list[Entity], previous: dict[str, Position]) -> None:
    synced = set()

    def sync(entity: Entity, visiting: set[str]) -> None:
        if entity.id in synced or entity.id in visiting:
            return
        parent = world.entities.get(_parent_id(entity))
        if parent is not None:
            visiting.add(entity.id)
            sync(parent, visiting)
            offset = subtract(previous[entity.id], previous[parent.id])
            if _sword(entity) and _actor(parent) and parent.stance == "flying":
                offset = (offset[0], -parent.half[1] - entity.half[1], offset[2])
            if _actor(entity) and _sword(parent) and entity.attached_to == parent.id:
                offset = (offset[0], parent.half[1] + entity.half[1], offset[2])
                entity.stance = parent.stance
            entity.pos = add(parent.pos, offset)
            entity.vel, entity.acc = parent.vel, parent.acc
            visiting.remove(entity.id)
        synced.add(entity.id)

    for entity in entities:
        sync(entity, set())


def _finalize(
    world: WorldState, ctx: StepContext, entities: list[Entity], prior_immersion: dict[str, float],
    reusable_surfaces: dict[tuple[float, float], Surface], sampled_chunks: int,
) -> None:
    for entity in entities:
        if entity.static or entity.integrity <= 0:
            continue
        x, _, z = entity.pos
        surface = reusable_surfaces.get((x, z))
        if surface is None or len(world.chunks) != sampled_chunks or world.passive_chunks:
            surface = world.surface(x, z)
        floor = _floor(world, entity.pos, surface)
        foot = entity.pos[1] - entity.half[1]
        if _parent_id(entity) is None and foot < surface.height:
            entity.pos = (entity.pos[0], surface.height + entity.half[1], entity.pos[2])
            if foot < surface.height - CONTACT_GAP and entity.vel[1] < 0:
                entity.vel = (entity.vel[0], 0.0, entity.vel[2])
        fraction = _immersion(entity, surface)
        ctx.immersed[entity.id] = fraction
        if fraction > 0.03 and prior_immersion.get(entity.id, 0.0) <= 0:
            speed = abs(entity.vel[1])
            ctx.drafts.append(Event(world.tick, "water_entry", entity.id, position=entity.pos, strength=speed))
            if _actor(entity) and surface.water_depth > 1.4 and speed > 8:
                entity.health = max(0.0, entity.health - (speed - 8) * 0.8)
        if (_actor(entity) or _sword(entity)) and entity.stance == "airborne" and foot <= floor + CONTACT_GAP and abs(entity.vel[1]) <= REST_SPEED:
            stance = "ground"
            if entity.id == "player" and world.cultivation_practice is not None:
                from worldmodel.sim.m2_ground_motion import COMPACT_HALF_HEIGHT

                if entity.half[1] == COMPACT_HALF_HEIGHT:
                    stance = "crouching"
            entity.stance = stance
            entity.sword_gliding = False


def _fire(world: WorldState, ctx: StepContext, action: Action, destroyed: set[str]) -> None:
    if action.position is None or action.amount <= 0 or hypot(*action.vector) <= EPSILON:
        return
    end = add(action.position, action.vector)
    hit = segment_hit(world, action.position, end, ignore=(*destroyed, action.source))
    if hit is None:
        return
    fraction, target = hit
    path = scale(action.vector, fraction)
    length = hypot(*path)
    rain = 0.0
    for start_t, end_t in loaded_segment_intervals(world, action.position, path):
        span = end_t - start_t
        samples = max(1, ceil(length * span / (SURFACE_CELL_M / 2)))
        for index in range(samples):
            point = add(action.position, scale(path, start_t + span * (index + 0.5) / samples))
            rain += world.ambient(point).rain * length * span / samples
    dose = action.amount * exp(-0.12 * rain)
    ctx.heat[target.id] = ctx.heat.get(target.id, 0.0) + dose
    ctx.heat_sources.setdefault(target.id, []).append(dose)


def step(world: WorldState, ctx: StepContext, *, response=None, batch_response=None, controlled_response=None,
         read_only_response=False) -> None:
    runtime = world.cultivation_runtime
    caves = runtime.components.get("caves") if runtime is not None else None
    if caves is not None:
        caves.apply_doors(world, ctx)
    entities = sorted(world.entities.values(), key=lambda entity: entity.id)
    previous = {entity.id: entity.pos for entity in entities}
    ledger = ctx.cultivation_step
    _release_orphans(world, entities)
    controls, forces, released = _commands(world, ctx, entities, ledger)
    payload = _carried_mass(world, entities)
    destroyed = _supported(world, entities, payload, ctx)
    before_motion = {}
    prior_immersion = {}
    # 任意外部回调可能改动地表，只有正式只读预测或无回调的结算可复用。
    reuse_surface = read_only_response or (response is None and batch_response is None and controlled_response is None)
    sampled_chunks = len(world.chunks)
    sampled_only_active = not world.passive_chunks
    for entity in entities:
        if entity.static or entity.integrity <= 0:
            continue
        x, _, z = entity.pos
        # 第一轮采样可能因贴边放物而加载邻区或替换被动地块。此时受力阶段重新读取接缝。
        reuse_surface = reuse_surface and chunk_at(x, z) in world.chunks
        surface = world.surface(x, z)
        before_motion[x, z] = surface
        prior_immersion[entity.id] = _immersion(entity, surface)
    pending_responses = [] if batch_response is not None else None
    for entity in entities:
        if entity.static or entity.integrity <= 0 or _parent_id(entity) is not None or entity.id in destroyed:
            continue
        x, _, z = entity.pos
        surface = before_motion[x, z] if reuse_surface and len(world.chunks) == sampled_chunks else world.surface(x, z)
        _integrate(
            world, entity, controls.get(entity.id), forces.get(entity.id, ZERO_VECTOR),
            payload, entity.id in released, surface, prior_immersion[entity.id], response=response,
            controlled_response=controlled_response, pending_responses=pending_responses,
        )
    if pending_responses:
        # 同一步内各介质请求先取状态，再将每一行结果应用给原实体。
        requests, publish = zip(*pending_responses, strict=True)
        for apply, prediction in zip(publish, batch_response(requests), strict=True):
            apply(prediction)
    _advance_swept(world, ctx, entities, payload, destroyed)
    if runtime is not None and runtime.geography:
        from worldmodel.sim.m2_motion import motion_controls_player, settle_flight

        for entity in entities:
            if entity.stance == "flying" and motion_controls_player(world, entity):
                surface = world.surface(entity.pos[0], entity.pos[2])
                settle_flight(world, entity, floor=_floor(world, entity.pos, surface), ground=surface.height)
    _sync_associations(world, entities, previous)
    # 扫掠可能撞出坑或新加载邻区。仅复用同坐标且出处仍相同的地表。
    reusable = before_motion if reuse_surface and sampled_only_active and not ctx.terrain_changes else {}
    _finalize(world, ctx, entities, prior_immersion, reusable, sampled_chunks)
    if ledger is not None:
        for entity in entities:
            old_x, _, old_z = previous[entity.id]
            x, _, z = entity.pos
            old_region, region = chunk_at(old_x, old_z), chunk_at(x, z)
            if old_region != region or entity.id in released:
                cross_free_item(world, ledger, entity, region)
    for action in ctx.actions:
        if action.kind == "fire":
            _fire(world, ctx, action, destroyed)
        elif action.kind == "impact":
            target = world.entities.get(action.target)
            source = world.entities.get(action.source)
            if (target is not None and target.kind in {"pine", "trial_rock"} and source is not None
                    and hypot(*subtract(target.pos, source.pos)) <= 12.):
                ctx.impacts[target.id] = ctx.impacts.get(target.id, 0.) + min(80_000., max(0., action.amount))
