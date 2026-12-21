"""玩家法术前摇、打断以及到期释放。"""

from dataclasses import dataclass

from worldmodel.schema.units import Position
from worldmodel.schema.world_state import WorldState, vector3
from worldmodel.sim.m2_magic import apply_magic, can_cast, cast_rejection, validate_magic


_DEFAULT_WINDUP_TICKS = 2
_MAX_WINDUP_TICKS = 240
_INTERRUPT_IMPULSE = 100.


def _cast_action(action: dict) -> dict:
    return {key: value for key, value in action.items() if key != "windup_ticks"} | {"kind": "cast"}


def validate_cast_intent(action: object) -> None:
    if not isinstance(action, dict) or action.get("kind") != "begin_cast":
        raise ValueError("施法前摇动作须为 begin_cast")
    windup = action.get("windup_ticks", _DEFAULT_WINDUP_TICKS)
    if type(windup) is not int or not 1 <= windup <= _MAX_WINDUP_TICKS:
        raise ValueError("windup_ticks 必须为 1 至 240 的整数")
    validate_magic(_cast_action(action))


@dataclass(frozen=True, slots=True)
class _Intent:
    spell: str
    target: str
    strength: float
    aim: Position
    release_tick: int
    allow_overdraw: bool = False

    @classmethod
    def from_dict(cls, data: object) -> "_Intent":
        required = {"spell", "target", "strength", "aim", "release_tick"}
        if not isinstance(data, dict) or not required <= data.keys() <= required | {"allow_overdraw"}:
            raise ValueError("无效的施法前摇记录")
        values = dict(data)
        release_tick = values.pop("release_tick")
        if type(release_tick) is not int or release_tick < 1:
            raise ValueError("release_tick 必须为正整数")
        validate_magic(values | {"kind": "cast"})
        if values["strength"] <= 0.:
            raise ValueError("前摇中的施法强度须大于 0")
        return cls(values["spell"], values["target"], float(values["strength"]), vector3(values["aim"]), release_tick,
                   values.get("allow_overdraw", False))

    def to_action(self) -> dict:
        action = {"kind": "cast", "spell": self.spell, "target": self.target,
                  "strength": self.strength, "aim": list(self.aim)}
        if self.allow_overdraw:
            action["allow_overdraw"] = True
        return action

    def to_dict(self) -> dict:
        action = self.to_action()
        del action["kind"]
        return action | {"release_tick": self.release_tick}


@dataclass(slots=True)
class CastQueue:
    pending: _Intent | None = None
    ready_tick: int = 0

    @classmethod
    def from_dict(cls, data: object) -> "CastQueue":
        if not isinstance(data, dict) or data.keys() - {"pending", "ready_tick"}:
            raise ValueError("无效的施法队列字段")
        ready_tick = data.get("ready_tick", 0)
        if type(ready_tick) is not int or ready_tick < 0:
            raise ValueError("ready_tick 必须为非负整数")
        pending = _Intent.from_dict(data["pending"]) if "pending" in data else None
        if pending is not None and pending.release_tick <= ready_tick:
            raise ValueError("施法释放时点须晚于可开始时点")
        return cls(pending, ready_tick)

    def to_dict(self) -> dict:
        result = {"ready_tick": self.ready_tick} if self.ready_tick else {}
        if self.pending is not None:
            result["pending"] = self.pending.to_dict()
        return result

    def begin(self, world: WorldState, action: dict) -> dict:
        validate_cast_intent(action)
        spell, target_id = action["spell"], action["target"]
        result = {"applied": False, "spell": spell, "target": target_id, "mana_spent": 0., "damage": 0., "effects": {}}
        pending = self.pending
        if pending is not None:
            reason = "duplicate" if (pending.spell, pending.target) == (spell, target_id) else "busy"
            return result | {"reason": reason}
        if world.tick < self.ready_tick:
            return result | {"reason": "cooldown"}
        reason = cast_rejection(world, _cast_action(action), check_duplicate=False)
        if reason is not None:
            return result | {"reason": reason}

        aim = vector3(action["aim"] if "aim" in action else world.entities[target_id].pos)
        release_tick = world.tick + action.get("windup_ticks", _DEFAULT_WINDUP_TICKS)
        self.pending = _Intent(spell, target_id, float(action["strength"]), aim, release_tick,
                               action.get("allow_overdraw", False))
        return result | {"applied": True, "phase": "windup", "release_tick": release_tick}

    def advance(self, world: WorldState, *, health_before: float, impact: float, release_spell=apply_magic) -> list[dict]:
        intent = self.pending
        if intent is None:
            return []
        if (not can_cast(world) or world.entities["player"].health < health_before
                or impact >= _INTERRUPT_IMPULSE):
            self.pending = None
            self.ready_tick = world.tick + 1
            if getattr(world, "landmarks", None):
                return [{"spell": intent.spell, "target": intent.target, "applied": False, "reason": "interrupted"}]
            return []
        if world.tick < intent.release_tick:
            return []

        self.pending = None
        self.ready_tick = world.tick + 1
        result = release_spell(world, intent.to_action())
        if getattr(world, "landmarks", None):
            return [result | {"phase": "released", "endpoint": intent.aim}]
        return [result | {"phase": "released"}] if result["applied"] else []
