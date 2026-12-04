"""参考模拟器的召唤、指定角色相遇和专属播放事件。"""

from itertools import combinations
from math import hypot, isfinite

from .layouts import ENTITY_KINDS, MEETING_DISTANCE, MEETING_HEIGHT, height_at, region_at

SUMMON_OFFSETS = {"nangong-wan": 1.25, "mo-jiao": -1.25}


def _has_role(entity_id, entity, role):
    if "role" in entity:
        return entity["role"] == role
    return entity_id == role or entity["kind"] == ENTITY_KINDS[role]


def _find_role(entities, role):
    default = entities.get(role)
    if default is not None and _has_role(role, default, role):
        return role, default
    for entity_id, entity in entities.items():
        if _has_role(entity_id, entity, role):
            return entity_id, entity
    return role, None


def _close(first, second):
    return (
        abs(first[1] - second[1]) <= MEETING_HEIGHT
        and hypot(first[0] - second[0], first[2] - second[2]) <= MEETING_DISTANCE
    )


def _summon_position(world, player, offset, direction=None):
    position = player["position"]
    grounded = position[1] <= height_at(world, position) + 0.5
    offsets = [(offset, 0), (-offset, 0)]
    if (isinstance(direction, (list, tuple)) and len(direction) == 3
            and all(type(axis) in (int, float) and isfinite(axis) for axis in direction)):
        x, _, z = direction
        length = hypot(x, z)
        if length > 1e-6:
            x, z = x / length, z / length
            side = 0.78 if offset > 0 else -0.78
            offsets[:0] = [(x * distance - z * side, z * distance + x * side)
                           for distance in (2.65, 1.8, 1.1)]
    for dx, dz in offsets:
        candidate = [position[0] + dx, position[1], position[2] + dz]
        region = region_at(world, candidate)
        if not region:
            continue
        ground = height_at(world, candidate)
        candidate[1] = ground if grounded else max(ground, position[1])
        if _close(position, candidate):
            return candidate, region
    return list(position), player["region"]


def apply_summon(world, action, emit):
    """在动作执行步落位，保留已存在角色的实体与伤势。"""
    target = action.get("target")
    entities = world["entities"]
    role = target
    if role not in SUMMON_OFFSETS and target in entities:
        role = next(
            (role for role in SUMMON_OFFSETS if _has_role(target, entities[target], role)),
            None,
        )
    if role not in SUMMON_OFFSETS:
        emit("summon_rejected", [], target_id=target, reason="unknown_target", message="无法召唤指定角色")
        return

    target_id, actor = _find_role(entities, role)
    if actor is not None and not actor["alive"]:
        message = "墨蛟已死" if role == "mo-jiao" else "南宫婉已死"
        emit("summon_rejected", [target_id], target_id=target_id, reason="dead", message=message)
        return

    player_id, player = _find_role(entities, "han-li")
    if player is None or not player["alive"]:
        emit("summon_rejected", [], target_id=target_id, reason="no_caster", message="韩立当前无法召唤")
        return

    position, region = _summon_position(world, player, SUMMON_OFFSETS[role], action.get("arrival_direction"))
    if actor is None:
        actor = {"role": role, "kind": ENTITY_KINDS[role], "alive": True, "injury": 0.0, "phase": "idle"}
        entities[target_id] = actor
    actor.update(position=position, region=region, velocity=[0.0, 0.0, 0.0])
    emit("summon_arrival", [player_id, target_id], target_id=target_id, position=list(position))


def update_encounters(world, emit):
    """在移动和伤势应用后，用当步实际位置判定两种相遇。"""
    entities = world["entities"]
    player_id, player = _find_role(entities, "han-li")
    mo_jiao_id, mo_jiao = _find_role(entities, "mo-jiao")
    if mo_jiao is not None and mo_jiao["alive"] and mo_jiao["injury"] >= 1.0:
        commit_mo_jiao_death(world, mo_jiao_id, "ordinary", emit)

    if player is None or not player["alive"]:
        return

    if mo_jiao is not None and mo_jiao["alive"]:
        visitor_id, visitor = _find_role(entities, "nangong-wan")
        if visitor is not None and visitor["alive"]:
            positions = (player["position"], visitor["position"], mo_jiao["position"])
            if all(_close(first, second) for first, second in combinations(positions, 2)):
                commit_mo_jiao_death(world, mo_jiao_id, "encounter", emit, (player_id, visitor_id))

    zi_ling_id, zi_ling = _find_role(entities, "zi-ling")
    if (
        zi_ling is not None and zi_ling["alive"] and zi_ling.get("veiled", False)
        and _close(player["position"], zi_ling["position"])
    ):
        zi_ling["veiled"] = False
        emit("veil_removed", [player_id, zi_ling_id], target_id=zi_ling_id)


def commit_mo_jiao_death(world, target_id, cause, emit, participants=None):
    """提交墨蛟的一次死亡转移，同步写入状态与事件。"""
    if cause not in {"ordinary", "encounter"}:
        raise ValueError(f"未知死因 {cause!r}")
    entities = world["entities"]
    target = entities.get(target_id)
    if target is None or not _has_role(target_id, target, "mo-jiao"):
        return False
    if not target["alive"]:
        emit(
            "repeated_death_prediction", [target_id], target_id=target_id,
            death_tick=target.get("death_tick"), predicted_cause=cause,
        )
        return False

    death_tick = world["tick"]
    target.update(
        alive=False, death_cause=cause, death_tick=death_tick, phase="dead", velocity=[0.0, 0.0, 0.0]
    )
    emit("entity_death", [target_id], target_id=target_id, death_tick=death_tick, death_cause=cause)
    if cause == "encounter":
        if participants is None:
            participants = tuple(_find_role(entities, role)[0] for role in ("han-li", "nangong-wan"))
        emit("mo_jiao_encounter", [*participants, target_id], target_id=target_id, death_tick=death_tick)
    return True


class EncounterPlayback:
    """无图形回放消费者，用死亡记录去重并等待对应快照。"""

    def __init__(self, world_id=None):
        self.world_id = world_id
        self.starts = []
        self._confirmed = set()
        self._pending = set()
        self._played = set()

    def receive_snapshot(self, snapshot):
        world_id = snapshot["world_id"]
        if self.world_id is not None and self.world_id != world_id:
            return
        entity_id, actor = _find_role(snapshot["entities"], "mo-jiao")
        tick = snapshot["tick"]
        if (
            actor is not None and actor["alive"] is False
            and actor.get("death_cause") == "encounter" and actor.get("death_tick") == tick
        ):
            key = (world_id, entity_id, tick)
            self._confirmed.add(key)
            self._start_if_ready(key)

    def receive_event(self, event):
        if event["kind"] != "mo_jiao_encounter":
            return
        world_id = event["world_id"]
        if self.world_id is not None and self.world_id != world_id:
            return
        details = event.get("details", event)
        entity_id, tick = details.get("target_id"), details.get("death_tick")
        if entity_id is None or type(tick) is not int:
            return
        key = (world_id, entity_id, tick)
        if key not in self._played:
            self._pending.add(key)
            self._start_if_ready(key)

    def _start_if_ready(self, key):
        if key in self._confirmed and key in self._pending:
            self._pending.remove(key)
            self._played.add(key)
            self.starts.append(key)
