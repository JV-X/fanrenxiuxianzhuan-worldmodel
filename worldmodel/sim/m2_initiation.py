"""凡人在灵气充足时初次引气入体。"""

from math import hypot

from worldmodel.schema.units import chunk_at
from worldmodel.sim.cultivation_environment import sample_spirit


ACTION = "initiate_practice"
IDENTITY = "m2:player-initiated"
EVENT = "practice:initiation"


def apply(world, ledger, *, health_before):
    result = {"kind": ACTION, "applied": False}
    practice = world.cultivation_practice
    player = world.entities.get("player")
    if (practice is None or player is None or player.health <= 0 or player.health < health_before
            or player.stance != "ground" or hypot(*player.vel) > .15 or world.cultivation_field is None):
        return result | {"reason": "requirements_not_met"}
    if ledger.inspect(IDENTITY, world.tick) is not None or practice.realm != 0:
        return result | {"reason": "already_initiated"}
    if sample_spirit(world.cultivation_field, world, player.pos) < .4:
        return result | {"reason": "spirit_too_low"}
    region = chunk_at(player.pos[0], player.pos[2])
    batch = ledger.prepare(world.tick, [
        {"kind": "milestone", "event_id": EVENT, "identity": IDENTITY, "region": region},
    ])
    ledger.commit(world.tick, batch)
    practice.realm = 1
    practice.progress = 0.
    practice.meditating = False
    return result | {"applied": True, "realm": 1, "event_id": EVENT}
