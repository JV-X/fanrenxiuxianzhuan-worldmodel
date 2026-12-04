"""为 F 构造剧情候选、读取训练标签并提交模型预测。"""

from itertools import combinations
from math import hypot

import numpy as np

from stage2.encounters import SUMMON_OFFSETS, _find_role, _has_role, _summon_position
from stage2.layouts import ENTITY_KINDS, MEETING_DISTANCE, MEETING_HEIGHT


SUMMON_NONE, SUMMON_ARRIVAL, SUMMON_DEAD, SUMMON_NO_CASTER, SUMMON_UNKNOWN = range(5)
DEATH_NONE, DEATH_ORDINARY, DEATH_ENCOUNTER = range(3)
SUMMON_SIZE, DEATH_SIZE, VEIL_SIZE = 4, 6, 2
DEATH_CAUSES = {DEATH_ORDINARY: "ordinary", DEATH_ENCOUNTER: "encounter"}
REJECTIONS = {
    SUMMON_DEAD: "dead", SUMMON_NO_CASTER: "no_caster", SUMMON_UNKNOWN: "unknown_target",
}
DEAD_MESSAGES = {"nangong-wan": "南宫婉已死", "mo-jiao": "墨蛟已死"}


def _alive(entity):
    return entity is not None and entity["alive"]


def _present(entity):
    return _alive(entity) and entity.get("present", True)


def _summon_candidates(entities, actions):
    for action in actions:
        if action["kind"] != "summon":
            continue
        target = action.get("target")
        role = target if target in SUMMON_OFFSETS else None
        if role is None and target in entities:
            role = next((role for role in SUMMON_OFFSETS if _has_role(target, entities[target], role)), None)
        target_id, actor = (target, None) if role is None else _find_role(entities, role)
        yield role, target_id, actor, action.get("arrival_direction")


def _arrival(world, role, target_id, actor, player, direction):
    if role is None or not _alive(player) or (actor is not None and not _alive(actor)):
        return None
    if actor is None and target_id in world["entities"]:
        return None
    return _summon_position(world, player, SUMMON_OFFSETS[role], direction)


def _land(entities, role, target_id, previous, landing):
    actor = entities.get(target_id, previous)
    if actor is None:
        actor = {"role": role, "kind": ENTITY_KINDS[role], "alive": True, "injury": 0.0, "phase": "idle"}
    position, region = landing
    entities[target_id] = {
        **actor, "present": True, "position": list(position), "region": region, "velocity": [0.0, 0.0, 0.0],
    }


def _gap(first, second):
    if first is None or second is None:
        return 8.0
    x, y, z = first["position"]
    a, b, c = second["position"]
    return max(hypot(x - a, z - c) / MEETING_DISTANCE, abs(y - b) / MEETING_HEIGHT)


def _combat_death(old, proposal):
    return (_alive(old) and proposal is not None and not _alive(proposal)
            and proposal.get("death_cause") == "ordinary")


def story_features(world, proposed_entities, actions, *, summon_predictions=None):
    """以当前动作和 F 的提议状态提取候选特征。

    召唤的四列是目标支持、目标存活、目标已死和韩立存活。
    死亡的六列是参与资格、最大间隔比、原伤势、提议伤势、原存活和普通致死提议。
    摘纱的两列是参与资格和最大间隔比。未提供召唤选择时使用可行的候选落位。
    """
    prior = world["entities"]
    entities = {**prior, **proposed_entities}
    _, player = _find_role(prior, "han-li")
    summons = list(_summon_candidates(prior, actions))
    summon = np.asarray([
        (role is not None, _alive(actor), actor is not None and not _alive(actor), _alive(player))
        for role, _, actor, _ in summons
    ], dtype=np.float32).reshape(-1, SUMMON_SIZE)
    selections = [SUMMON_ARRIVAL] * len(summons) if summon_predictions is None else summon_predictions
    for (role, target_id, actor, direction), selected in zip(summons, selections, strict=True):
        if selected == SUMMON_ARRIVAL and (landing := _arrival(world, role, target_id, actor, player, direction)) is not None:
            _land(entities, role, target_id, actor, landing)

    _, player = _find_role(entities, "han-li")
    _, visitor = _find_role(entities, "nangong-wan")
    dragon_id, dragon = _find_role(entities, "mo-jiao")
    veil_id, witch = _find_role(entities, "zi-ling")
    prior_dragon = prior.get(dragon_id)
    combat_death = _combat_death(prior_dragon, dragon)
    can_encounter = (
        _present(player) and _present(visitor)
        and dragon is not None and (_alive(prior_dragon) if prior_dragon is not None else _alive(dragon))
        and dragon.get("present", True)
    )
    death = np.asarray([
        can_encounter, max(_gap(left, right) for left, right in combinations((player, visitor, dragon), 2)),
        (prior_dragon or {}).get("injury", 0.0), (dragon or {}).get("injury", 0.0),
        _alive(prior_dragon), combat_death,
    ], dtype=np.float32)
    veiled = _present(player) and _present(witch) and prior.get(veil_id, {}).get("veiled", False)
    veil = np.asarray([veiled, _gap(player, witch)], dtype=np.float32)
    return {"summon": summon, "death": death, "veil": veil}


def story_targets(record, tick):
    """从当步参考事件读取监督标签，召唤位置按绑定后的执行序排列。"""
    events = [event for event in record["events"] if event["tick"] == tick]
    summon_count = sum(action["kind"] == "summon" and action["tick"] == tick
                       for action in record.get("applied_actions", ()))
    summon = np.zeros(summon_count, dtype=np.int32)
    summon_index = 0
    rejection_codes = {reason: code for code, reason in REJECTIONS.items()}
    death_codes = {cause: code for code, cause in DEATH_CAUSES.items()}
    snapshots = record.get("snapshots", ())
    snapshot = next((frame for frame in snapshots if frame["tick"] == tick), next(iter(snapshots), None))
    dragon_id, _ = _find_role(snapshot["entities"] if snapshot else {}, "mo-jiao")
    death, veil = DEATH_NONE, 0
    for event in events:
        kind, details = event["kind"], event["details"]
        if kind in {"summon_arrival", "summon_rejected"}:
            if summon_index >= len(summon):
                raise ValueError(f"第 {tick} 步的召唤事件没有对应的已绑定动作")
            summon[summon_index] = (SUMMON_ARRIVAL if kind == "summon_arrival"
                                    else rejection_codes[details["reason"]])
            summon_index += 1
        elif kind == "entity_death" and details["target_id"] == dragon_id:
            death = death_codes.get(details["death_cause"], DEATH_NONE)
        elif kind == "veil_removed":
            veil = 1
    return {"summon": summon, "death": np.int32(death), "veil": np.int32(veil)}


def _publish_summons(world, entities, actions, predictions, emit):
    prior = world["entities"]
    player_id, player = _find_role(prior, "han-li")
    summons = list(_summon_candidates(prior, actions))
    selections = predictions.get("summon", [SUMMON_NONE] * len(summons))
    if len(selections) != len(summons):
        raise ValueError("F 的召唤预测数与当步召唤动作数不一致")
    for (role, target_id, actor, direction), selected in zip(summons, selections, strict=True):
        if selected == SUMMON_ARRIVAL:
            landing = _arrival(world, role, target_id, actor, player, direction)
            if landing is not None:
                _land(entities, role, target_id, actor, landing)
                emit("summon_arrival", [player_id, target_id], target_id=target_id, position=list(landing[0]))
        elif selected == SUMMON_DEAD:
            emit("summon_rejected", [target_id], target_id=target_id, reason=REJECTIONS[selected],
                 message=DEAD_MESSAGES.get(role, "指定角色已死"))
        elif selected in {SUMMON_NO_CASTER, SUMMON_UNKNOWN}:
            message = "韩立当前无法召唤" if selected == SUMMON_NO_CASTER else "无法召唤指定角色"
            emit("summon_rejected", [], target_id=target_id, reason=REJECTIONS[selected], message=message)


def _publish_dragon(world, entities, prediction, tick, emit):
    prior = world["entities"]
    target_id, actor = _find_role(entities, "mo-jiao")
    old = prior.get(target_id)
    if old is not None and not _alive(old):
        entities[target_id] = old.copy()
        if prediction in DEATH_CAUSES:
            emit("repeated_death_prediction", [target_id], target_id=target_id,
                 death_tick=old.get("death_tick"), predicted_cause=DEATH_CAUSES[prediction])
        return
    if actor is None:
        return
    player_id, player = _find_role(entities, "han-li")
    visitor_id, visitor = _find_role(entities, "nangong-wan")
    cause = "ordinary" if _combat_death(old, actor) else DEATH_CAUSES.get(prediction)
    if cause == "encounter" and not (_present(player) and _present(visitor) and actor.get("present", True)):
        cause = None
    if cause is None:
        if not _alive(actor) or actor["phase"] == "dead" or "death_cause" in actor or "death_tick" in actor:
            actor = entities[target_id] = {**actor, "alive": True}
            if actor["phase"] == "dead":
                actor["phase"] = "idle" if old is None else old["phase"]
            actor.pop("death_tick", None)
            actor.pop("death_cause", None)
        return
    entities[target_id] = {
        **actor, "alive": False, "phase": "dead", "velocity": [0.0, 0.0, 0.0],
        "death_tick": tick, "death_cause": cause,
    }
    emit("entity_death", [target_id], target_id=target_id, death_tick=tick, death_cause=cause)
    if cause == "encounter":
        emit("mo_jiao_encounter", [player_id, visitor_id, target_id], target_id=target_id, death_tick=tick)


def publish_story(world, proposed_entities, actions, predictions, tick, emit):
    """按到场、死亡、相遇播放、摘纱的顺序提交当步状态与事件。

    predictions 采用同训练标签的离散选择。proposed_entities 接收当步提交，
    world 继续保存上步状态，emit 收到带显式 tick 的事件。
    """
    def publish(kind, ids, **details):
        emit(tick, kind, ids, **details)

    _publish_summons(world, proposed_entities, actions, predictions, publish)
    _publish_dragon(world, proposed_entities, predictions.get("death", DEATH_NONE), tick, publish)
    player_id, player = _find_role(proposed_entities, "han-li")
    target_id, actor = _find_role(proposed_entities, "zi-ling")
    old = world["entities"].get(target_id)
    if actor is None or old is None or "veiled" not in old:
        return
    remove_veil = old["veiled"] and _present(actor) and _present(player) and bool(predictions.get("veil", 0))
    proposed_entities[target_id] = {**actor, "veiled": old["veiled"] and not remove_veil}
    if remove_veil:
        publish("veil_removed", [player_id, target_id], target_id=target_id)
