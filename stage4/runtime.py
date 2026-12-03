"""用 F 的前一步预测构成下一步输入，并发布世界快照和事件。"""

from collections import defaultdict, deque
from copy import deepcopy
from math import hypot, isfinite

import numpy as np

from stage2.dataset import (
    ACTION_COLUMNS, CATEGORIES, CATEGORY_CODES, EFFORT, ENTITY_COLUMNS, PLAYER_CONTROL_COLUMNS,
    REGIONS, TICK_RATE, WEATHER_COLUMNS, _action_row, _encode_rows, _slot_lookup,
)
from stage2.layouts import region_at
from stage2.simulator import RULES_VERSION as TERRAIN_VERSION, VISIBLE_DISTANCE, fingerprint, visible_entities
from stage2.weather import CLEAR

from .data import ENTITY_SLOTS, HISTORY, MAX_ACTIONS
from .fire_features import fire_setup


RULES_VERSION = "stage4-wt-v1"
SLOT_LOOKUP = _slot_lookup(ENTITY_SLOTS)
ACTION_LOOKUP = {**SLOT_LOOKUP, "kind": CATEGORY_CODES["action"]}
STATE_COLUMNS = {"entity": ENTITY_COLUMNS, "weather": WEATHER_COLUMNS}
BOUNDS = {"0–1": (0.0, 1.0), "0–3": (0.0, 3.0), "−1–1": (-1.0, 1.0)}
BEAST_KINDS = {"fire_fox", "fire_crow", "fox", "crow"}


def _group_actions(actions, ticks):
    by_tick = defaultdict(list)
    previous = 0
    for action in actions:
        tick = action.get("tick")
        if type(tick) is not int or not 1 <= tick <= ticks or tick < previous:
            raise ValueError(f"无效或失序的动作步：{tick!r}")
        kind = action.get("kind")
        if kind not in CATEGORY_CODES["action"]:
            raise ValueError(f"未知的 F 操作：{kind!r}")
        by_tick[tick].append(action)
        previous = tick
    return by_tick


def _action_array(actions):
    shape = (MAX_ACTIONS, len(ACTION_COLUMNS))
    values, valid = np.zeros(shape, dtype=np.float32), np.zeros(shape, dtype=bool)
    if actions:
        values[:len(actions)], valid[:len(actions)] = _encode_rows(
            (_action_row(action) for action in actions), "action_values", ACTION_LOOKUP,
        )
    return values, valid


def _remember_commands(commands, actions):
    for action in actions:
        kind = action["kind"]
        if kind == "navigate":
            key = (kind, action.get("entity", "han-li"))
        elif kind == "aim_fire" and action.get("source") in ENTITY_SLOTS:
            key = (kind, action["source"])
        elif kind == "steer":
            commands.pop(("navigate", "han-li"), None)
            continue
        else:
            continue
        commands.pop(key, None)
        commands[key] = action


def _starting_world(initial):
    world = deepcopy(initial)
    world["world_id"] = initial.get("world_id") or f"{initial['layout_family']}:{initial['seed']}"
    world["terrain_id"] = fingerprint(initial["terrain"])
    world.setdefault("terrain_version", TERRAIN_VERSION)
    world.setdefault("fire_streams", {})
    world.setdefault("smoke", {})
    world.setdefault("view", None)
    for region in REGIONS:
        state = world["weather"].setdefault(region, {})
        for name, default in CLEAR.items():
            state.setdefault(name, default)
        state.setdefault("wind", [0.0, 0.0, 0.0])
        state["target"] = {**{name: state[name] for name in CLEAR}, "wind": list(state["wind"]),
                           **state.get("target", {})}
        state.setdefault("rain_history", 0.0)
        state.setdefault("last_rain_tick", 0 if state["rain"] > 0 else None)
    extra_ids = world["entities"].keys() - set(ENTITY_SLOTS)
    if extra_ids:
        raise ValueError(f"F 初态使用了未声明的实体槽位：{sorted(extra_ids)}")
    return world


def _state_arrays(frame, hide_actions):
    visible = set(frame["visible_ids"])
    rows = []
    for entity_id in ENTITY_SLOTS:
        entity = frame["entities"].get(entity_id)
        rows.append({} if entity is None else {
            **entity, "region": entity.get("region", entity.get("region_id")),
            "present": entity.get("present", True), "visible": entity_id in visible,
        })
    entities, entity_valid = _encode_rows(rows, "entity_values", SLOT_LOOKUP)
    if hide_actions:
        entities[:, PLAYER_CONTROL_COLUMNS] = 0
        entity_valid[:, PLAYER_CONTROL_COLUMNS] = False
    weather, weather_valid = _encode_rows((frame["weather"][region] for region in REGIONS),
                                          "weather_values", SLOT_LOOKUP)
    return {"entity": entities, "entity_valid": entity_valid, "weather": weather, "weather_valid": weather_valid}


def _field_value(name, unit, value):
    if unit == "布尔":
        return bool(value >= 0.5)
    if unit == "类别编号":
        choices = CATEGORIES[name]
        code = round(float(value))
        if 0 <= code < len(choices):
            return choices[code]
        raise ValueError(f"F 预测的 {name} 类别编号越界：{code}")
    if unit == "世界步":
        return round(float(value))
    if unit in BOUNDS:
        low, high = BOUNDS[unit]
        return min(high, max(low, float(value)))
    return float(value)


def _decode_row(previous, columns, values, valid):
    row = previous.copy()
    for index in np.flatnonzero(valid):
        name, unit = columns[index]
        if name == "visible":
            continue
        path = name.split(".")
        fields = row
        if path[0] in {"target", "flight_controls"} and len(path) > 1:
            parent = path.pop(0)
            fields = row[parent] = row.get(parent, {}).copy()
        field = path[0]
        value = _field_value(name, unit, values[index])
        if len(path) == 1:
            fields[field] = value
        else:
            vector = list(fields.get(field, (0.0, 0.0, 0.0)))
            vector["xyz".index(path[1])] = value
            fields[field] = vector
    return row


def _decode_prediction(prediction, previous_arrays, previous, name, ids):
    values = np.asarray(prediction[name], dtype=np.float32)
    valid = prediction.get(f"{name}_valid")
    if values.shape != previous_arrays[name].shape:
        raise ValueError(f"F 预测的 {name} 矩阵尺寸不匹配：{values.shape}")
    if valid is None:
        valid = previous_arrays[f"{name}_valid"] | (values != previous_arrays[name])
    else:
        valid = np.asarray(valid, dtype=bool)
    if values.shape != valid.shape or not np.isfinite(values[valid]).all():
        raise ValueError(f"F 预测的 {name} 包含无效字段或掩码")
    return {key: _decode_row(previous[key], STATE_COLUMNS[name], row, mask)
            for key, row, mask in zip(ids, values, valid, strict=True) if key in previous}


def _view_after_actions(view, actions):
    for action in actions:
        if action["kind"] != "look":
            continue
        direction = action["direction"]
        length = hypot(*direction)
        fov = action.get("fov", 120)
        distance = action.get("range", VISIBLE_DISTANCE)
        if len(direction) != 3 or not isfinite(length) or not length or not 0 < fov <= 360 or not 0 < distance <= 128:
            raise ValueError("无效的 F 镜头朝向或视野角")
        view = {"direction": [axis / length for axis in direction], "fov": fov, "range": distance}
    return view


def _publish_combat(tick, actions, prediction, emit):
    cast = next((action for action in actions if action["kind"] == "cast"), None)
    if cast is None:
        return
    caster = cast.get("caster", "han-li")
    magnitude = cast.get("effort", 0.65)
    effort = EFFORT.get(magnitude, 0.0) if isinstance(magnitude, str) else float(magnitude)
    details = {"action_id": cast.get("action_id"), "spell": cast["spell"],
               "requested_target": cast.get("target", cast.get("aim_id")),
               "effort": min(1.0, max(0.0, effort))}
    emit(tick, "spell_cast", [caster], **details)
    hit = prediction["hit"]
    if hit is None:
        emit(tick, "spell_miss", [caster], **details, target=None, reason=prediction.get("miss_reason", "no_contact"))
        return
    if not isinstance(hit, (int, np.integer)) or not 0 <= hit < len(ENTITY_SLOTS):
        raise ValueError(f"F 预测的命中实体槽位越界：{hit!r}")
    target = ENTITY_SLOTS[hit]
    emit(tick, "spell_hit", [caster, target], **details, target=target,
         damage=float(prediction["damage"]), interrupted=bool(prediction["interrupted"]))


def _is_casting(entity):
    return entity.get("present", True) and entity.get("alive", False) and entity.get("phase") == "casting"


def _publish_entities(world, entities, tick, hide_actions, emit):
    for entity_id, entity in entities.items():
        prior = world["entities"][entity_id]
        entity["kind"] = prior["kind"]
        if prior.get("alive") is False:
            changed_death = any(entity.get(field) != prior.get(field) for field in ("death_tick", "death_cause"))
            if entity.get("alive") is False and changed_death:
                emit(tick, "repeated_death_prediction", [entity_id], target_id=entity_id,
                     death_tick=prior.get("death_tick"), predicted_cause=entity.get("death_cause"))
            entity.clear()
            entity.update(prior)
        elif entity.get("alive") is False:
            cause = entity.get("death_cause", "ordinary")
            entity.update(phase="dead", death_cause=cause, death_tick=tick, velocity=[0.0, 0.0, 0.0])
            emit(tick, "entity_death", [entity_id], target_id=entity_id, death_tick=tick, death_cause=cause)
            if entity_id == "mo-jiao" and cause == "encounter":
                emit(tick, "mo_jiao_encounter", ["han-li", "nangong-wan", entity_id],
                     target_id=entity_id, death_tick=tick)
        elif entity["phase"] != prior["phase"] and entity["kind"] in BEAST_KINDS:
            entity["phase_started_tick"] = tick
            emit(tick, "beast_phase", [entity_id], target=entity_id, phase=entity["phase"], started_tick=tick)
        if entity["kind"] in BEAST_KINDS:
            stream_id = f"fire-{entity_id}"
            # 开局没有火流时，首个预测步仍在喷火才发布开始事件。
            was_casting = stream_id in world["fire_streams"] or (tick > 1 and _is_casting(prior))
            casting = _is_casting(entity)
            if casting != was_casting:
                kind = "fire_started" if casting else "fire_ended"
                emit(tick, kind, [entity_id], source=entity_id, stream_id=stream_id, phase_step=tick)
        if prior.get("veiled") is False:
            entity["veiled"] = False
        elif prior.get("veiled") is True and entity.get("veiled") is False:
            emit(tick, "veil_removed", ["han-li", entity_id], target_id=entity_id)
        if entity["kind"] == "pine":
            burning = entity.get("burning", False)
            if burning or prior.get("scorched", False):
                entity["scorched"] = True
            if burning != prior.get("burning", False):
                kind = "pine_ignited" if burning else "pine_extinguished"
                emit(tick, kind, [entity_id], target=entity_id, at_tick=tick)
        if hide_actions:
            entity.pop("flight_controls", None)
        entity["region"] = region_at(world, entity["position"])


def _snapshot(world, tick):
    fields = ("world_id", "terrain_id", "terrain_version", "regions", "entities", "weather", "fire_streams",
              "smoke", "view")
    return {**{field: world[field] for field in fields}, "tick": tick, "stepped_seconds": tick / TICK_RATE,
            "visible_ids": visible_entities(world)}


def roll_out(model, initial, actions, ticks, *, hide_actions=False):
    """从静态初态运行 F，连续状态只使用模型预测。"""
    if type(ticks) is not int or ticks < 0:
        raise ValueError("F 推演步数须为非负整数")
    input_actions = deepcopy(list(actions))
    grouped = _group_actions(input_actions, ticks)
    world = _starting_world(initial)
    snapshots, events, applied = [_snapshot(world, 0)], [], []
    initial_fire_setup = fire_setup(initial)[None]
    commands = {}

    def emit(tick, kind, entity_ids, **details):
        events.append({"event_id": len(events) + 1, "world_id": world["world_id"], "tick": tick,
                       "kind": kind, "entity_ids": entity_ids, "details": details})

    current = _state_arrays(snapshots[0], hide_actions)
    empty = {field: np.zeros_like(values) for field, values in current.items()}
    states = deque([empty] * (HISTORY - 1) + [current], maxlen=HISTORY)
    action_window = deque([_action_array(())] * (HISTORY - 1), maxlen=HISTORY)
    for tick in range(1, ticks + 1):
        steps = () if hide_actions else grouped.get(tick, ())
        visible_actions = [action for action in steps if action["kind"] not in {"wait", "noop"}][:MAX_ACTIONS]
        action_window.append(_action_array(visible_actions))
        action_values, action_valid = zip(*action_window, strict=True)
        command_values, command_valid = _action_array(list(commands.values())[-MAX_ACTIONS:])
        batch = {field: np.stack([state[field] for state in states])[None] for field in current}
        batch.update(history_valid=np.arange(tick - HISTORY, tick)[None] >= 0,
                     actions=np.stack(action_values)[None], action_valid=np.stack(action_valid)[None],
                     commands=command_values[None], command_valid=command_valid[None], fire_setup=initial_fire_setup)
        prediction = model.predict(batch)
        entities = _decode_prediction(prediction, current, world["entities"], "entity", ENTITY_SLOTS)
        weather = _decode_prediction(prediction, current, world["weather"], "weather", REGIONS)
        _publish_combat(tick, visible_actions, prediction, emit)
        _publish_entities(world, entities, tick, hide_actions, emit)
        _remember_commands(commands, steps)
        applied.extend(steps)
        world.update(entities=entities, weather=weather, view=_view_after_actions(world["view"], steps),
                     fire_streams={}, smoke={})
        snapshots.append(_snapshot(world, tick))
        current = _state_arrays(snapshots[-1], hide_actions)
        states.append(current)

    return {"rules_version": RULES_VERSION, "initial_state_id": fingerprint(initial), "actions": input_actions,
            "applied_actions": applied, "snapshots": snapshots, "events": events,
            "visibility": [{"tick": frame["tick"], "visible_ids": frame["visible_ids"]} for frame in snapshots]}
