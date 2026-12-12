"""修士定坐、伤势中断与境界流水。"""

from typing import TYPE_CHECKING

from worldmodel.schema.cultivation_ledger import identity_key
from worldmodel.schema.cultivation_practice import mana_capacity
from worldmodel.schema.units import chunk_at
from worldmodel.sim.cultivation_environment import SpiritDraw, sample_spirit

if TYPE_CHECKING:
    from worldmodel.schema.cultivation_ledger import CultivationLedger
    from worldmodel.schema.units import Position
    from worldmodel.schema.world_state import WorldState
    from worldmodel.sim.m2_ecology import Ecology, Creature


MILESTONE_PREFIX = "m2:retreat-breakthrough:"


def validate_action(action: dict) -> dict:
    if action["kind"] == "set_retreat":
        if action.keys() != {"kind", "actor", "enabled"} or type(action["enabled"]) is not bool:
            raise ValueError("set_retreat 需要修士编号和布尔值 enabled")
    elif action.keys() != {"kind", "actor", "realm"} or type(action["realm"]) is not int or not 2 <= action["realm"] <= 4:
        raise ValueError("指定修士突破时须给出 2 至 4 的目标境界")
    return dict(action, actor=identity_key(action["actor"]))


def retreat_draw(world: "WorldState", actor: "Creature", health_before: float) -> SpiritDraw | None:
    if not actor.retreating:
        return None
    if not actor.alive or actor.health < health_before or actor.frozen >= .8:
        actor.retreating = False
        return None
    if world.cultivation_field is None or (actor.mana == mana_capacity(actor.realm) and actor.retreat_progress == 1):
        return None
    spirit = sample_spirit(world.cultivation_field, world, actor.position)
    return SpiritDraw(actor.position, spirit, spirit, actor.breathe)


def breakthrough_cost(world: "WorldState", position: "Position", *, realm: int, mana: float, progress: float,
                      ready: bool) -> tuple[float, str | None]:
    field = world.cultivation_field
    if not ready or field is None or progress < 1 or not 1 <= realm < 4:
        return 0., "requirements_not_met"
    cost = mana_capacity(realm) * .5
    if mana < cost:
        return 0., "insufficient_mana"
    if sample_spirit(field, world, position) < .4:
        return 0., "spirit_too_low"
    return cost, None


def apply(world: "WorldState", ledger: "CultivationLedger", ecology: "Ecology", action: dict) -> dict:
    from worldmodel.sim.m2_ecology import Intent

    kind, actor_id = action["kind"], action["actor"]
    result = {"kind": kind, "actor": actor_id, "applied": False}
    actor = ecology.creatures.get(actor_id)
    if actor is None:
        return result | {"reason": "unknown_cultivator"}
    if kind == "set_retreat":
        enable = action["enabled"]
        if enable and (not actor.alive or actor.realm == 0 or actor.frozen >= .8):
            return result | {"reason": "requirements_not_met"}
        actor.retreating = enable
        if enable:
            actor.intent = Intent()
        return result | {"applied": True, "enabled": enable}

    destination = action["realm"]
    milestone = f"{MILESTONE_PREFIX}{actor_id.removeprefix('m2:')}:{destination}"
    if ledger.inspect(milestone, world.tick) is not None:
        return result | {"reason": "already_recorded"}
    if destination != actor.realm + 1:
        return result | {"reason": "requirements_not_met"}
    cost, reason = breakthrough_cost(world, actor.position, realm=actor.realm, mana=actor.mana,
                                     progress=actor.retreat_progress, ready=actor.retreating and actor.alive)
    if reason is not None:
        return result | {"reason": reason}

    event_id = f"practice:retreat:{actor_id}:{destination}"
    region = chunk_at(actor.position[0], actor.position[2])
    batch = ledger.prepare(world.tick, [{"kind": "milestone", "event_id": event_id,
                                        "identity": milestone, "region": region}])
    actor.mana -= cost
    actor.realm = destination
    actor.retreat_progress = 0.
    actor.retreating = False
    ledger.commit(world.tick, batch)
    return result | {"applied": True, "realm": destination, "event_id": event_id}
