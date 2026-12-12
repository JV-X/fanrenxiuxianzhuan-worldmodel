"""依来源叠加到天地灵场的限时术法。"""

from dataclasses import dataclass
from math import dist
from typing import TYPE_CHECKING

from worldmodel.schema.cultivation_field import FieldSource
from worldmodel.schema.cultivation_ledger import identity_key
from worldmodel.schema.units import TICK_RATE

if TYPE_CHECKING:
    from worldmodel.schema.world_state import WorldState


_MAX_RANGE = 32.
_MAX_DURATION = 60 * TICK_RATE
_COST_PER_STRENGTH = 10.
_ACTION_FIELDS = {"kind", "source_id", "channel", "position", "radius", "strength", "duration_ticks"}


@dataclass(frozen=True, slots=True)
class TemporaryField:
    source: FieldSource
    start_tick: int
    end_tick: int

    @classmethod
    def from_dict(cls, data: object) -> "TemporaryField":
        if not isinstance(data, dict) or data.keys() != {"source", "start_tick", "end_tick"}:
            raise ValueError("无效的临时术法场存档")
        start, end = data["start_tick"], data["end_tick"]
        if type(start) is not int or start < 1 or type(end) is not int or not 1 <= end - start <= _MAX_DURATION:
            raise ValueError("无效的临时术法场生效时段")
        source = FieldSource.from_dict(data["source"])
        if not source.strength or source.radius > _MAX_RANGE:
            raise ValueError("无效的临时术法场强度或半径")
        return cls(source, start, end)

    def to_dict(self) -> dict:
        return {"source": self.source.to_dict(), "start_tick": self.start_tick, "end_tick": self.end_tick}

    def active_at(self, tick: int) -> bool:
        return self.start_tick <= tick < self.end_tick


def validate_field_cast(action: dict) -> dict:
    if action.keys() != _ACTION_FIELDS:
        raise ValueError("cast_field 需要 source_id、channel、position、radius、strength 和 duration_ticks")
    source = FieldSource.from_dict({"kind": action["channel"], "position": action["position"],
                                    "radius": action["radius"], "strength": action["strength"]})
    duration = action["duration_ticks"]
    if type(duration) is not int or not 1 <= duration <= _MAX_DURATION or source.radius > _MAX_RANGE:
        raise ValueError("术法场半径须在 0 至 32 米之间，时长须为 1 至 1440 步的整数")
    return dict(action, source_id=identity_key(action["source_id"]), position=source.position,
                radius=source.radius, strength=source.strength)


def apply_field_cast(world: "WorldState", action: dict, *, busy: bool) -> dict:
    from worldmodel.sim.m2_magic import can_cast

    identity, strength = action["source_id"], action["strength"]
    result = {"kind": "cast_field", "source_id": identity, "applied": False, "mana_spent": 0.}
    state = world.magic_state
    player, practice = world.entities.get("player"), world.cultivation_practice
    cost = strength * _COST_PER_STRENGTH
    if busy:
        return result | {"reason": "busy"}
    if not can_cast(world):
        return result | {"reason": "invalid_caster"}
    if practice.realm < 1:
        return result | {"reason": "realm_too_low"}
    if not strength:
        return result | {"reason": "zero_strength"}
    if identity in state.temporary_fields:
        return result | {"reason": "duplicate"}
    if dist(player.pos, action["position"]) > _MAX_RANGE:
        return result | {"reason": "out_of_range"}
    if practice.mana < cost:
        return result | {"reason": "insufficient_mana"}

    source = FieldSource(action["channel"], action["position"], action["radius"], strength)
    end = world.tick + action["duration_ticks"]
    state.temporary_fields[identity] = TemporaryField(source, world.tick, end)
    practice.mana -= cost
    practice.meditating = False
    return result | {"applied": True, "mana_spent": cost, "end_tick": end}
