"""M2 地理启用时的玩家潜泳、罡风与御剑动力。"""

from dataclasses import dataclass
from math import exp, hypot, sqrt

from worldmodel.chunks.m2_geography import geography_at, sea_at
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import DT, Position
from worldmodel.schema.world_state import ZERO_VECTOR, Entity, Surface, WorldState
from worldmodel.sim.geometry import add, scale, subtract
from worldmodel.sim.stage_b_physics import CONTACT_GAP, GRAVITY, REST_SPEED, _approach, _unit

_HARD_CEILING_M = 2000.
_LIFT_FADE_M = 100.
_GALE_START_M = 300.
_TAKEOFF_MANA = 2.
_FLIGHT_CONTROLS = {"fly", "waypoint"}


@dataclass(frozen=True, slots=True)
class _FlightProfile:
    capacity_kg: float
    speed_mps: float
    acceleration: float


@dataclass(frozen=True, slots=True)
class MotionConditions:
    mode: str
    direction: Position
    medium: Position
    requested_speed: float
    motion_mass: float
    capacity: float
    speed_limit: float
    clearance: float
    starting: bool
    supported: bool


# 无挂剑的修士可使用基础御空，挂剑后按实体类型提高额定载重和控制能力。
_PROFILES = {
    "player": _FlightProfile(95., 32., 22.),
    "sword": _FlightProfile(125., 43., 27.),
    "flying_sword": _FlightProfile(185., 55., 34.),
}
_SWORDS = frozenset(_PROFILES) - {"player"}


def motion_controls_player(world: WorldState, entity: Entity) -> bool:
    player = world.entities.get("player")
    if player is None or player.health <= 0. or player.integrity <= 0. or player.static:
        return False
    if entity is player:
        return player.attached_to is None and player.container_id is None
    return entity.kind in _SWORDS and player.attached_to == entity.id


def _flight_profile(world: WorldState, entity: Entity) -> _FlightProfile:
    if entity.kind in _SWORDS:
        return _PROFILES[entity.kind]
    attached = {
        item.kind for item in world.entities.values()
        if item.attached_to == entity.id and item.kind in _SWORDS and item.integrity > 0.
    }
    if "flying_sword" in attached:
        return _PROFILES["flying_sword"]
    if "sword" in attached:
        return _PROFILES["sword"]
    return _PROFILES["player"]


def flight_wind(position: Position, surface: Surface, wind: Position) -> Position:
    """距实际地表三百米起，在原有风场上叠加有上限的东西向罡风。"""
    altitude = position[1] - surface.height
    if altitude < _GALE_START_M:
        return wind
    gale = 12. + min(18., (altitude - _GALE_START_M) / 80.)
    return wind[0] + gale, wind[1], wind[2]


def _top_extent(world: WorldState, entity: Entity) -> float:
    if entity.id == "player":
        return entity.half[1]
    return entity.half[1] + 2 * world.entities["player"].half[1]


def natural_ocean_for_player(world: WorldState, entity: Entity, surface: Surface) -> dict | None:
    """在海面附近与海中查询水柱，实际地形始终限制有效深度。"""
    if entity.id != "player" or entity.pos[1] > entity.half[1] or surface.height >= 0.:
        return None
    scene = world.cultivation_runtime
    if scene is not None and not scene.geography_seafloor:
        sea = geography_at(world.key, entity.pos, seafloor=False)
    else:
        sea = getattr(world.generator, "sea_at", sea_at)(world.key, entity.pos)
    return sea if sea["sea_depth_m"] > 0. else None


def _steer(entity, target, max_change, conditions, response):
    if response is None:
        return _approach(entity.vel, target, max_change)
    return response(entity.vel, target, max_change, conditions)


def _swim(entity: Entity, control: Action | None, force: Position,
          motion_mass: float, surface: Surface, sea: dict | None, response) -> bool:
    if sea is None or not sea["submerged"]:
        return False
    usable_depth = min(sea["sea_depth_m"], sea["sea_surface_m"] - surface.height)
    if usable_depth <= 1.4 or entity.pos[1] < sea["sea_surface_m"] - usable_depth:
        return False

    if control is not None and control.kind == "dive":
        x, y, z = control.vector
        direction = _unit((x, min(-0.25, y), z))
    else:
        direction = _unit(control.vector) if control is not None and control.kind in {"move", "run", "crouch"} else ZERO_VECTOR
    flow_x, flow_z = sea["deep_current_mps"]
    target = (direction[0] * 2.8 + flow_x, direction[1] * 2.4, direction[2] * 2.8 + flow_z)
    conditions = (MotionConditions("ocean_swim", direction, (flow_x, 0., flow_z), 2.8, motion_mass,
                                   0., 2.8, sea["sea_surface_m"] - entity.pos[1], entity.stance != "swimming", False)
                  if response is not None else None)
    entity.vel = add(_steer(entity, target, 9. * DT, conditions, response), scale(force, DT / motion_mass))
    entity.stance = "swimming"
    entity.support_parent = None
    return True


def _requested_flight(entity: Entity, control: Action | None, speed_limit: float) -> tuple[Position, float]:
    if control is None or control.kind not in _FLIGHT_CONTROLS:
        return ZERO_VECTOR, 0.
    if control.kind == "waypoint":
        travel = subtract(control.position, entity.pos) if control.position is not None else control.vector
        speed = min(speed_limit, max(0., control.amount))
        if control.position is not None:
            speed = min(speed, hypot(*travel) / DT)
        return _unit(travel), speed
    speed = min(speed_limit, control.amount) if control.amount > 0. else speed_limit
    return _unit(control.vector), speed


def _brake_descent(entity: Entity, surface: Surface, velocity: Position) -> Position:
    """按剩余高度倒推制动速度，最后一米低速入水或触地。"""
    vx, vy, vz = velocity
    if vy >= 0.:
        return velocity
    height = entity.pos[1] - entity.half[1] - surface.height - surface.water_depth
    # 预留一步扫掠距离，避免高速按住下降时越过减速区。
    clearance = max(0., height - 1. + vy * DT)
    speed = sqrt(3. ** 2 + 2. * GRAVITY * clearance)
    return vx, max(vy, -speed), vz


def _glide(entity: Entity, surface: Surface, force: Position, mass: float) -> None:
    """收剑后失去升力，保留惯性并持续减速，不能靠滑降悬停。"""
    entity.stance = "airborne"
    entity.sword_gliding = True
    vx, vy, vz = entity.vel
    drag = exp(-DT)
    velocity = add((vx * drag, vy - GRAVITY * DT, vz * drag), scale(force, DT / mass))
    entity.vel = _brake_descent(entity, surface, velocity)


def integrate_m2_motion(
    world: WorldState, entity: Entity, control: Action | None, force: Position, payload_mass: float,
    surface: Surface, wind: Position, *, supported: bool, ocean: dict | None, response=None,
) -> tuple[bool, Action | None]:
    """结算受控速度，或把经许可检查的控制交还原空气和地面动力。"""
    mass = entity.mass + payload_mass
    flight_requested = control is not None and control.kind in _FLIGHT_CONTROLS
    landing = control is not None and control.kind == "land"
    if supported or entity.stance != "airborne":
        entity.sword_gliding = False
    # 下压入海仍可转为游泳。水下主动御剑时让起飞先走正常的境界、载重和灵力检查。
    surfacing = (ocean is not None and control is not None and control.kind == "fly"
                 and control.vector[1] >= 0. and entity.pos[1] - entity.half[1] < ocean["sea_surface_m"])
    if not surfacing and _swim(entity, control, force, mass, surface, ocean, response):
        entity.sword_gliding = False
        return True, control
    if ((landing and entity.stance == "flying" and not supported)
            or (entity.sword_gliding and not flight_requested)):
        _glide(entity, surface, force, mass)
        return True, control
    if landing or (entity.stance != "flying" and not flight_requested):
        return False, control

    practice = world.cultivation_practice
    profile = _flight_profile(world, entity)
    starting = entity.stance != "flying"
    direction, speed = _requested_flight(entity, control, profile.speed_mps)
    if surfacing:
        # 出水前先向上托起，保留水平操纵。跨越水面后由正常飞行逐步刹停。
        direction = _unit((direction[0], 1., direction[2]))
        speed = min(speed, 8.)
    if practice is None or practice.realm == 0 or mass > profile.capacity_kg or (starting and supported and direction[1] < 0.):
        if surfacing and _swim(entity, None, force, mass, surface, ocean, response):
            return True, control
        return False, Action("land", entity.id)

    cost = (1.8 + .018 * mass + 2.2 * max(0., direction[1]) + .045 * hypot(wind[0], wind[2])) * DT
    if starting:
        cost += _TAKEOFF_MANA
    if practice.mana < cost:
        if not starting:
            practice.mana = 0.
        if (not starting and not supported) or entity.sword_gliding:
            _glide(entity, surface, force, mass)
            return True, control
        if surfacing and _swim(entity, None, force, mass, surface, ocean, response):
            return True, control
        return False, Action("land", entity.id)

    practice.mana -= cost
    entity.sword_gliding = False
    entity.stance = "flying"
    entity.support_parent = None
    remaining = _HARD_CEILING_M - (entity.pos[1] + _top_extent(world, entity) - surface.height)
    lift = max(0., min(1., remaining / _LIFT_FADE_M))
    agility = 1. - .65 * (mass / profile.capacity_kg) ** 2
    target = add(scale(direction, speed), scale(wind, .11))
    target = (target[0], min(target[1], profile.speed_mps * lift), target[2])
    if hypot(*target) > profile.speed_mps:
        target = scale(_unit(target), profile.speed_mps)
    conditions = (MotionConditions("sword_flight", direction, wind, speed, mass, profile.capacity_kg, profile.speed_mps,
                                   remaining, starting, supported) if response is not None else None)
    velocity = _steer(entity, target, profile.acceleration * agility * DT, conditions, response)
    if starting and supported:
        velocity = (velocity[0], max(velocity[1], 4. * agility * lift), velocity[2])
    velocity = add(velocity, scale(force, DT / mass))
    max_rise = min(profile.speed_mps * lift, max(0., remaining) / DT)
    entity.vel = _brake_descent(entity, surface, (velocity[0], min(velocity[1], max_rise), velocity[2]))
    return True, control


def settle_flight(world: WorldState, entity: Entity, *, floor: float, ground: float) -> None:
    """在扫掠碰撞后按落点地表限高，接地停止维持升力。"""
    extent = _top_extent(world, entity)
    ceiling = ground + _HARD_CEILING_M
    if entity.pos[1] + extent > ceiling:
        entity.pos = (entity.pos[0], ceiling - extent, entity.pos[2])
        entity.vel = (entity.vel[0], min(0., entity.vel[1]), entity.vel[2])
    if entity.pos[1] - entity.half[1] <= floor + CONTACT_GAP and entity.vel[1] <= REST_SPEED:
        entity.stance = "ground"
