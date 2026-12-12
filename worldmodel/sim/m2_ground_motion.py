"""M2 玩家贴地姿态和攀爬支点复用阶段 B 的实体碰撞盒。"""

from dataclasses import replace
from itertools import chain

from worldmodel.schema.protocol import Action
from worldmodel.schema.units import DT, Position
from worldmodel.schema.world_state import Entity, WorldState
from worldmodel.sim.geometry import add, scale
from worldmodel.sim.stage_b_physics import CONTACT_GAP, _alive, _pair_contact, _parent_id, _unit


_STANDING_HALF_HEIGHT = .875
COMPACT_HALF_HEIGHT = .525
_CLIMB_REACH = .25
_CLIMB_SPEED = 1.8


def _obstacles(world: WorldState, actor: Entity):
    runtime = world.cultivation_runtime
    caves = runtime.components.get("caves") if runtime is not None else None
    edges = caves.edge_obstacles if caves is not None else ()
    return (peer for peer in chain(world.entities.values(), edges)
            if peer is not actor and _alive(peer) and _parent_id(peer) is None)


def prepare_posture(world: WorldState, actor: Entity, control: Action | None, *,
                    supported: bool) -> tuple[Action | None, bool]:
    compact = actor.half[1] == COMPACT_HALF_HEIGHT
    mode = control.kind if control is not None else ""
    if not supported:
        return (None if mode in {"crouch", "roll", "stand"} else control), compact
    if compact and mode in {"dive", "climb"}:
        return control, True
    shrink = mode in {"crouch", "roll"} or (mode == "" and actor.stance == "crouching")
    if shrink:
        if actor.half[1] > COMPACT_HALF_HEIGHT:
            actor.pos = add(actor.pos, (0., COMPACT_HALF_HEIGHT - actor.half[1], 0.))
            actor.half = actor.half[0], COMPACT_HALF_HEIGHT, actor.half[2]
        return control, True
    if not compact:
        return control, False

    rise = _STANDING_HALF_HEIGHT - actor.half[1]
    position = add(actor.pos, (0., rise, 0.))
    half = actor.half[0], _STANDING_HALF_HEIGHT, actor.half[2]
    if any(all(abs(x - y) < a + b - CONTACT_GAP for x, y, a, b in zip(position, peer.pos, half, peer.half, strict=True))
           for peer in _obstacles(world, actor)):
        return replace(control, kind="crouch") if mode in {"move", "run"} else None, True
    actor.pos, actor.half = position, half
    return control, False


def climb_velocity(world: WorldState, actor: Entity, control: Action, *, floor: float) -> Position | None:
    """抓住可接触的实体侧面后，沿有净空的竖直方向移动。"""
    x, y, z = control.vector
    direction = _unit((x, 0., z))
    if not any(direction) or y == 0.:
        return None
    speed = _CLIMB_SPEED * max(-1., min(1., y))
    reach = scale(direction, _CLIMB_REACH)
    delta = (0., speed * DT, 0.)
    if speed < 0. and actor.pos[1] - actor.half[1] + delta[1] < floor - CONTACT_GAP:
        return None
    peers = list(_obstacles(world, actor))
    if not any(peer.static and (hit := _pair_contact(actor, peer, reach, (0., 0., 0.))) is not None
               and hit.normal[1] == 0. for peer in peers):
        return None
    if any((hit := _pair_contact(actor, peer, delta, (0., 0., 0.))) is not None and hit.fraction < 1.
           for peer in peers):
        return None
    return (0., speed, 0.)
