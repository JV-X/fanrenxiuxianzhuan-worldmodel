"""批量制造第二阶段训练材料，追溯到冻结考题、参考规则和原始操作。"""

import argparse
from collections import Counter, defaultdict, deque
from collections.abc import Mapping
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from functools import cached_property
import hashlib
from io import BytesIO
import json
from math import dist, hypot
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import numpy as np

from .layouts import DIRECTIONS, ENTITY_KINDS, REGION_NAMES, WET_PINE_MOISTURE, generate_layout, region_at
from .weather import TICK_RATE


DATASET_VERSION = 1
SHORT_VARIANTS = (
    ("wait", "light", "heavy", "miss"),
    ("wait", "weather_local", "weather_global", "weather_storm"),
    ("wait", "summon", "summon_reverse", "veil"),
    ("wait", "fire_cross", "fire_avoid", "active_lightning"),
    ("wait", "ordinary_death", "resummon", "active_lightning"),
    ("paired_pines", "no_tree_contact", "weather_local", "weather_clear"),
    ("initial_together", "encounter_return", "weather_local", "weather_storm"),
    ("four_together", "encounter_return", "weather_local", "weather_clear"),
)
OFFSCREEN_SECONDS = (30, 120, 300)
RETURN_TARGETS = ("pine-1", "fox-1")
REGIONS = tuple(REGION_NAMES)
DRY_PINE_MOISTURE = 0.3

CATEGORIES = {
    "region": REGIONS,
    "kind": (*dict.fromkeys(ENTITY_KINDS.values()), "fox", "crow"),
    "phase": ("idle", "patrol", "charging", "casting", "recovering", "dead"),
    "death_cause": ("ordinary", "encounter"),
    "action": ("steer", "cast", "set_weather", "summon", "noop", "wait", "navigate", "look", "aim_fire"),
    "spell": ("sword_qi", "lightning"),
    "scope": ("current", "region", "global"),
    "goal": ("clear", "stop_rain", "rain", "heavy_rain", "storm"),
    "event": (
        "beast_phase", "entity_death", "pine_ignited", "pine_extinguished", "spell_cast", "spell_hit", "spell_miss",
        "fire_started", "fire_ended", "fire_contact", "fire_contact_ended", "weather_set", "weather_rejected",
        "weather_lightning", "summon_arrival", "summon_rejected", "mo_jiao_encounter", "veil_removed",
        "repeated_death_prediction", "action_rejected", "command_rejected", "command_bound", "language_rejected",
    ),
    "reason": (
        "empty_aim", "no_contact", "occluded", "out_of_range", "target_invalid", "caster_invalid", "invalid_spell",
        "no_effort", "invalid_scope", "invalid_goal", "invalid_value", "missing_goal", "unknown_target", "dead",
        "no_caster",
    ),
}
CATEGORY_CODES = {name: {value: code for code, value in enumerate(values)} for name, values in CATEGORIES.items()}
EFFORT = {"light": 0.40, "medium": 0.65, "heavy": 0.95}


def _axes(field, unit):
    return tuple((f"{field}.{axis}", unit) for axis in ("x", "y", "z"))


def _fields(names, unit):
    return tuple((name, unit) for name in names.split())


ENTITY_COLUMNS = (
    *_fields("kind region phase death_cause", "类别编号"),
    *_axes("position", "米"),
    *_axes("velocity", "米/秒"),
    *_axes("direction", "单位向量"),
    *_fields("injury moisture fire", "0–1"),
    *_fields("alive present veiled burning scorched visible", "布尔"),
    *_fields("phase_tick phase_started_tick death_tick next_cast_tick", "世界步"),
    ("height", "米"), ("heat", "0–3"), ("fire_exposure", "相对火力"),
    *_fields("yaw pitch", "弧度"),
    *_fields("flight_controls.throttle flight_controls.strafe flight_controls.lift", "−1–1"),
    *_fields("flight_controls.boost flight_controls.brake", "布尔"),
    *_axes("flight_controls.velocity", "米/秒"),
)
WEATHER_COLUMNS = (
    *_fields("rain cloud light thunder target.rain target.cloud target.light target.thunder", "0–1"),
    *_axes("wind", "米/秒"),
    *_axes("target.wind", "米/秒"),
    ("recent_rain", "布尔"), ("rain_history", "雨强·秒"), ("last_rain_tick", "世界步"),
)
VIEW_COLUMNS = (*_axes("direction", "单位向量"), ("fov", "度"), ("range", "米"))
FIRE_COLUMNS = (
    ("source", "实体槽位"), *_axes("start", "米"), *_axes("end", "米"), *_axes("intended_end", "米"),
    ("radius", "米"), ("effort", "相对火力"), ("started_tick", "世界步"),
)
SMOKE_COLUMNS = (
    ("source_id", "实体槽位"), ("region_id", "类别编号"), *_axes("position", "米"),
    ("density", "0–1"), ("started_tick", "世界步"),
)
ACTION_COLUMNS = (
    ("kind", "类别编号"), ("spell", "类别编号"), ("scope", "类别编号"), ("goal", "类别编号"),
    ("target", "实体槽位"), ("caster", "实体槽位"), ("region_id", "类别编号"),
    ("entity", "实体槽位"), ("source", "实体槽位"), ("speed", "米/秒"),
    ("terrain_clearance", "米"), ("auto_face", "布尔"), ("fov", "度"), ("range", "米"),
    *_fields("effort rain cloud light thunder", "0–1"),
    *_fields("throttle strafe lift", "−1–1"),
    *_fields("boost brake", "布尔"), *_fields("yaw pitch", "弧度"), ("reach", "米"),
    *_axes("position", "米"), *_axes("aim", "米"), *_axes("destination", "米"), *_axes("direction", "单位向量"),
    *_axes("velocity", "米/秒"), *_axes("wind", "米/秒"),
    *_fields("scope.pine_valley scope.wetland scope.ridge", "布尔"),
)
EVENT_COLUMNS = (
    ("kind", "类别编号"), ("target", "实体槽位"), ("requested_target", "实体槽位"),
    ("source", "实体槽位"), ("region_id", "类别编号"), ("spell", "类别编号"),
    ("reason", "类别编号"), ("phase", "类别编号"), ("death_cause", "类别编号"),
    ("goal", "类别编号"),
    *_fields("entity_0 entity_1 entity_2 entity_3", "实体槽位"),
    *_fields("damage effort intensity", "0–1"),
    ("interrupted", "布尔"), ("exposure", "相对火力"),
    *_fields("started_tick death_tick ended_tick", "世界步"),
    *_axes("position", "米"),
    *_fields("weather_goal.rain weather_goal.cloud weather_goal.light weather_goal.thunder", "0–1"),
    *_fields("regions.pine_valley regions.wetland regions.ridge", "布尔"),
)
COLUMNS = dict(zip(
    ("entity_values", "weather_values", "view_values", "fire_values", "smoke_values", "action_values", "event_values"),
    (ENTITY_COLUMNS, WEATHER_COLUMNS, VIEW_COLUMNS, FIRE_COLUMNS, SMOKE_COLUMNS, ACTION_COLUMNS, EVENT_COLUMNS),
    strict=True,
))
DENSE_STATE_ARRAYS = ("state_tick", "entity_values", "entity_valid", "weather_values", "weather_valid", "view_values", "view_valid")
PLAYER_CONTROL_COLUMNS = tuple(index for index, (field, _) in enumerate(ENTITY_COLUMNS)
                               if field.startswith("flight_controls."))


class SplitGuard:
    """布局族和随机种子分别锁定于一种划分。"""

    def __init__(self, formal_cases):
        self.family_splits = {case["layout_family"]: "formal" for case in formal_cases}
        self.seed_splits = {
            seed: "formal" for case in formal_cases for seed in (case["seed"], *case.get("backup_seeds", []))
        }

    def admit(self, split, family, seed):
        if split not in ("train", "dev"):
            raise ValueError(f"未知数据划分 {split!r}")
        for existing, value in ((self.family_splits, family), (self.seed_splits, seed)):
            owner = existing.get(value)
            if owner is not None and owner != split:
                raise ValueError(f"{value!r} 已在 {owner} 组，不能写入 {split} 组")
        self.family_splits[family] = self.seed_splits[seed] = split


class TrainingStatistics:
    """流式汇总训练组有效连续数值的总体均值与标准差。"""

    def __init__(self):
        self.tallies = {}

    def add(self, split, key, values, valid):
        if split != "train":
            return
        axes = tuple(range(values.ndim - 1))
        values = np.where(valid, values, 0).astype(np.float64)
        summary = np.stack((valid.sum(axis=axes), values.sum(axis=axes), (values ** 2).sum(axis=axes)))
        if key in self.tallies:
            self.tallies[key] += summary
        else:
            self.tallies[key] = summary

    def report(self):
        result = {}
        for key, (count, total, squares) in self.tallies.items():
            denominator = np.maximum(1, count)
            mean = total / denominator
            std = np.sqrt(np.maximum(0, squares / denominator - mean ** 2))
            result[key] = {"count": count.astype(int).tolist(), "mean": mean.tolist(), "std": std.tolist()}
        return result


class FormalCombinationError(ValueError):
    def __init__(self, group, tick):
        self.group = group
        super().__init__(f"第 {tick} 世界步形成正式留出组合 {group!r}")


def _region(entity):
    return entity.get("region", entity.get("region_id"))


def _near(first, other):
    if first is None or other is None or first.get("present") is False or other.get("present") is False:
        return False
    x, y, z = first["position"]
    other_x, other_y, other_z = other["position"]
    return abs(y - other_y) <= 2.0 and hypot(x - other_x, z - other_z) <= 4.0


def _fire_across_rain(frame, initial):
    rain = {region: state.get("rain", 0) for region, state in frame["weather"].items()}
    if initial is None or not rain or min(rain.values()) > 0.05 or max(rain.values()) < 0.10:
        return False
    from .actions import FOX_KINDS, _point_distance_squared

    entities = frame["entities"]
    dry, wet = [], []
    for tree in entities.values():
        if tree.get("kind") != "pine" or tree.get("fire_exposure", 0) <= 0:
            continue
        rain_at_tree = rain.get(_region(tree) or region_at(initial, tree["position"]))
        if rain_at_tree is None:
            continue
        x, y, z = tree["position"]
        if rain_at_tree <= 0.05 and tree["moisture"] <= DRY_PINE_MOISTURE:
            dry.append((x, y + 1.1, z))
        if rain_at_tree >= 0.10 and tree["moisture"] >= WET_PINE_MOISTURE:
            wet.append((x, y + 1.1, z))
    if not dry or not wet:
        return False
    for stream in frame.get("fire_streams", {}).values():
        if entities.get(stream.get("source"), {}).get("kind") not in FOX_KINDS:
            continue
        start, end = stream["start"], stream["end"]
        radius_sq = (stream["radius"] + 0.48) ** 2
        if not all(any(_point_distance_squared(start, end, point) < radius_sq for point in trees)
                   for trees in (dry, wet)):
            continue
        steps = max(1, int(dist(start, end) * 2))
        rain_on_path = [
            rain[region]
            for step in range(steps + 1)
            if (region := region_at(initial, [origin + step / steps * (destination - origin)
                                             for origin, destination in zip(start, end, strict=True)])) in rain
        ]
        if rain_on_path and min(rain_on_path) <= 0.05 and max(rain_on_path) >= 0.10:
            return True
    return False


def reject_formal_combinations(snapshots, events, initial=None):
    """扫描包含中途到场、越岭和跨雨区接触的完整轨迹。"""
    from .actions import CROW_KINDS

    events_by_tick = defaultdict(set)
    for event in events:
        events_by_tick[event["tick"]].add(event["kind"])
    previous = {}
    ridge_visited = set()
    for frame in snapshots:
        tick, entities = frame["tick"], frame["entities"]
        player = entities.get("han-li")
        visitor = entities.get("nangong-wan")
        dragon = entities.get("mo-jiao")
        witch = entities.get("zi-ling")
        weather = frame["weather"]
        wetland_rain = weather.get("wetland", {}).get("rain", 0) > 0
        if previous and player and visitor and dragon and wetland_rain and all(
            _region(role) == "wetland" for role in (player, visitor, dragon)
        ):
            earlier = previous["entities"]
            previous_player = earlier.get("han-li")
            if (_near(earlier.get("nangong-wan"), earlier.get("mo-jiao"))
                    and not (_near(previous_player, visitor) and _near(previous_player, dragon))
                    and _near(player, visitor) and _near(player, dragon)
                    and (dragon.get("alive") or "mo_jiao_encounter" in events_by_tick[tick])):
                raise FormalCombinationError("rainy_wetland_trio", tick)

        for entity_id, entity in entities.items():
            if _region(entity) == "ridge":
                ridge_visited.add(entity_id)
        if player and witch and "zi-ling" in ridge_visited and _region(witch) != "ridge" and _near(player, witch):
            if (witch.get("veiled") or "veil_removed" in events_by_tick[tick]) and any(
                tree.get("kind") == "pine" and tree.get("moisture", 0) >= WET_PINE_MOISTURE and _near(witch, tree)
                for tree in entities.values()
            ):
                raise FormalCombinationError("ridge_zi_ling", tick)

        if player and player.get("injury", 0) > 0:
            local = weather.get(_region(player), {})
            if not local.get("rain", 0) and (local.get("recent_rain") or local.get("rain_history", 0) > 0):
                for stream in frame.get("fire_streams", {}).values():
                    source = stream.get("source")
                    crow = entities.get(source, {})
                    if crow.get("kind") in CROW_KINDS and source in ridge_visited and _region(crow) != "ridge":
                        raise FormalCombinationError("rain_after_crow", tick)
        if _fire_across_rain(frame, initial):
            raise FormalCombinationError("fire_across_rain", tick)
        previous = frame


def _encode_rows(rows, column_key, lookup):
    columns = COLUMNS[column_key]
    paths = [(name.split(".", 1), name) for name, _ in columns]
    values = []
    for row in rows:
        encoded = []
        for path, name in paths:
            value = row.get(path[0])
            if len(path) == 2:
                component = path[1]
                if isinstance(value, Mapping):
                    value = value.get(component)
                elif isinstance(value, (list, tuple)) and len(value) == 3:
                    value = value["xyz".index(component)]
                else:
                    value = None
            elif name == "scope" and isinstance(value, Mapping):
                value = value.get("code")
            if isinstance(value, str):
                value = lookup.get(name, {}).get(value)
            encoded.append(value)
        values.append(encoded)
    numbers = np.asarray(values, dtype="<f4").reshape(len(values), len(columns))
    valid = np.isfinite(numbers)
    numbers[~valid] = 0
    return numbers, valid


def _stores(key, rows, lookup):
    values, valid = _encode_rows(rows, f"{key}_values", lookup)
    return {f"{key}_values": values, f"{key}_valid": valid}


def _ragged(key, frames, lookup):
    rows = []
    offsets = [0]
    for frame in frames:
        rows.extend(frame)
        offsets.append(len(rows))
    return {f"{key}_offsets": np.asarray(offsets, dtype="<i4"), **_stores(key, rows, lookup)}


def _slot_lookup(entity_ids):
    slots = {entity_id: slot for slot, entity_id in enumerate(entity_ids)}
    lookup = dict(CATEGORY_CODES)
    for key in ("target", "caster", "entity", "source", "source_id", "requested_target", "entity_0", "entity_1",
                "entity_2", "entity_3"):
        lookup[key] = slots
    lookup["region_id"] = CATEGORY_CODES["region"]
    return lookup


def _entity_slots(initial):
    return tuple(dict.fromkeys([*initial["entities"], *ENTITY_KINDS]))


def _state_arrays(snapshots, entity_ids, lookup):
    entities, weather, fires, smoke = [], [], [], []
    declared_ids = set(entity_ids)
    for frame in snapshots:
        extra_ids = frame["entities"].keys() - declared_ids
        if extra_ids:
            raise ValueError(f"初态未声明实体槽位 {sorted(extra_ids)}")
        visible_ids = set(frame["visible_ids"]) if "visible_ids" in frame else None
        for entity_id in entity_ids:
            entity = frame["entities"].get(entity_id)
            entities.append({} if entity is None else {
                **entity,
                "region": _region(entity),
                "present": entity.get("present", True),
                "visible": None if visible_ids is None else entity_id in visible_ids,
            })
        weather.extend(frame["weather"].get(region, {}) for region in REGIONS)
        fires.append(frame.get("fire_streams", {}).values())
        smoke.append([
            {**particle, "started_tick": int(particle_id.rsplit(":", 1)[-1])}
            if particle_id.startswith("smoke:") else particle
            for particle_id, particle in frame.get("smoke", {}).items()
        ])

    ticks = np.asarray([frame["tick"] for frame in snapshots], dtype="<i4")
    arrays = {"state_tick": ticks}
    for key, rows, slots in (("entity", entities, len(entity_ids)), ("weather", weather, len(REGIONS))):
        for name, data in _stores(key, rows, lookup).items():
            arrays[name] = data.reshape(len(snapshots), slots, data.shape[-1])
    arrays.update(_ragged("fire", fires, lookup))
    arrays.update(_ragged("smoke", smoke, lookup))
    arrays.update(_stores("view", (frame.get("view") or {} for frame in snapshots), lookup))
    return arrays


def _action_row(action):
    record = {
        **action,
        "target": action.get("target", action.get("aim_id")),
        "direction": action.get("direction", action.get("aim_ray")),
    }
    effort = action.get("effort")
    if isinstance(effort, str):
        record["effort"] = EFFORT.get(effort)
    scope = action.get("scope_ids")
    if scope is not None:
        record["scope"] = {"code": action.get("scope"), **{region: region in scope for region in REGIONS}}
    return record


def _event_row(event):
    details = event.get("details", {})
    participants = {f"entity_{number}": entity_id for number, entity_id in enumerate(event["entity_ids"])}
    target = details.get("target", details.get("target_id"))
    regions = details.get("region_ids")
    return {
        **details,
        **participants,
        "kind": event["kind"],
        "target": target if isinstance(target, str) else None,
        "source": details.get("source", details.get("source_id")),
        "death_cause": details.get("death_cause", details.get("cause")),
        "weather_goal": target if isinstance(target, Mapping) else None,
        "regions": {region: region in regions for region in REGIONS} if regions is not None else None,
    }


def _timed_rows(records, ticks, convert):
    by_tick = defaultdict(list)
    for record in records:
        by_tick[record["tick"]].append(convert(record))
    return [by_tick[tick] for tick in ticks]


@dataclass
class Trajectory:
    metadata: dict
    arrays: dict

    def _rows(self, key, index):
        offsets = self.arrays[f"{key}_offsets"]
        part = slice(offsets[index], offsets[index + 1])
        return {f"{key}_{name}": self.arrays[f"{key}_{name}"][part] for name in ("values", "valid")}

    def _state(self, index):
        return {
            **{key: self.arrays[key][index] for key in DENSE_STATE_ARRAYS},
            **self._rows("fire", index),
            **self._rows("smoke", index),
        }

    @cached_property
    def _command_rows_by_state(self):
        offsets = self.arrays["action_offsets"]
        values = self.arrays["action_values"]
        valid = self.arrays["action_valid"]
        columns = {name: index for index, (name, _) in enumerate(self.metadata["columns"]["action_values"])}
        codes = CATEGORY_CODES["action"]
        player_slot = self.metadata["entity_slots"].index("han-li")
        kinds = columns["kind"]
        entity = columns["entity"]
        source = columns["source"]
        commands = {}
        previous = ()
        frames = [previous]
        for state_tick, (start, end) in enumerate(zip(offsets, offsets[1:]), 1):
            for row in range(start, end):
                if not valid[row, kinds]:
                    continue
                kind = int(values[row, kinds])
                if kind == codes["navigate"]:
                    slot = int(values[row, entity]) if valid[row, entity] else player_slot
                    commands[(kind, slot)] = (row, state_tick)
                elif kind == codes["steer"]:
                    commands.pop((codes["navigate"], player_slot), None)
                elif kind == codes["aim_fire"] and valid[row, source]:
                    commands[(kind, int(values[row, source]))] = (row, state_tick)
            if start != end:
                previous = tuple(sorted(commands.values()))
            frames.append(previous)
        return frames

    def _active_commands(self, state, hidden):
        rows = self._command_rows_by_state[state] if state >= 0 and not hidden else ()
        indices = [row for row, _ in rows]
        return {
            "action_values": self.arrays["action_values"][indices],
            "action_valid": self.arrays["action_valid"][indices],
            "issued_tick": np.asarray([tick for _, tick in rows], dtype="<i4"),
        }

    def step(self, index, *, history=1, hide_actions=False):
        """取单步 F 输入和监督，持续命令仅从各状态之前的动作还原。"""
        ticks = self.arrays["state_tick"]
        if not 0 <= index < len(ticks) - 1 or history < 1:
            raise ValueError("F 步号或历史长度越界")
        start = max(0, index + 1 - history)
        present = np.arange(index + 1 - history, index + 1) >= 0
        states = {}
        for key in DENSE_STATE_ARRAYS:
            samples = self.arrays[key][start:index + 1]
            states[key] = np.pad(samples, [(history - len(samples), 0), *((0, 0),) * (samples.ndim - 1)])
        if hide_actions:
            states["entity_values"][..., PLAYER_CONTROL_COLUMNS] = 0
            states["entity_valid"][..., PLAYER_CONTROL_COLUMNS] = False
        empty_actions = {
            "action_values": self.arrays["action_values"][:0],
            "action_valid": self.arrays["action_valid"][:0],
        }
        times = range(index + 1 - history, index + 1)
        return {
            "states": states,
            "state_history_valid": present,
            "delta_seconds": float(ticks[index + 1] - ticks[index]) / TICK_RATE,
            "fire": [self._rows("fire", tick) if tick >= 0 else {
                "fire_values": self.arrays["fire_values"][:0], "fire_valid": self.arrays["fire_valid"][:0],
            } for tick in times],
            "smoke": [self._rows("smoke", tick) if tick >= 0 else {
                "smoke_values": self.arrays["smoke_values"][:0], "smoke_valid": self.arrays["smoke_valid"][:0],
            } for tick in times],
            "actions": [self._rows("action", tick) if tick >= 0 and not hide_actions else empty_actions
                        for tick in times],
            "active_commands": [self._active_commands(tick, hide_actions) for tick in times],
        }, {
            "state": self._state(index + 1),
            "events": self._rows("event", index),
        }


def encode_trajectory(record, actions):
    snapshots = record["snapshots"]
    ticks = [frame["tick"] for frame in snapshots]
    if ticks != list(range(len(snapshots))) or not ticks:
        raise ValueError("训练轨迹需要从第 0 步起记录每一步快照")
    slots = _entity_slots(snapshots[0])
    lookup = _slot_lookup(slots)
    arrays = _state_arrays(snapshots, slots, lookup)
    arrays.update(_ragged(
        "action", _timed_rows((action for action in actions if action["kind"] not in ("wait", "noop")),
                              ticks[1:], _action_row), {**lookup, "kind": CATEGORY_CODES["action"]},
    ))
    arrays.update(_ragged(
        "event", _timed_rows(record["events"], ticks[1:], _event_row), {**lookup, "kind": CATEGORY_CODES["event"]},
    ))
    return Trajectory({
        "entity_slots": list(slots),
        "initial_state_id": record.get("initial_state_id"),
        "columns": {key: [list(column) for column in columns] for key, columns in COLUMNS.items()},
    }, arrays)


SURFACE_CATEGORIES = ("forest", "mud", "rock", "water", "blocked")
GENESIS_COLUMNS = (
    ("spawn_region", "类别编号"), ("ridge_side", "类别编号"), ("stream_direction", "类别编号"),
    *((f"rain.{region}", "0–1") for region in REGIONS),
    *((f"recent_rain.{region}", "布尔") for region in REGIONS),
    ("entities.fox-1.injury", "0–1"), ("entities.pine-1.scorched", "布尔"),
    ("entities.pine-1.moisture", "0–1"),
)
CONTINUOUS = {"米", "米/秒", "0–1", "−1–1", "0–3", "相对火力", "弧度", "度", "雨强·秒", "单位向量"}


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def _put(archive, name, contents):
    archive.writestr(ZipInfo(name), contents, compress_type=ZIP_DEFLATED, compresslevel=3)


def _put_arrays(archive, prefix, arrays):
    for key, values in arrays.items():
        with BytesIO() as payload:
            np.save(payload, values, allow_pickle=False)
            _put(archive, f"{prefix}{key}.npy", payload.getvalue())


def _get_arrays(archive, prefix):
    arrays = {}
    for name in archive.namelist():
        if name.startswith(prefix) and name.endswith(".npy"):
            arrays[name[len(prefix):-4]] = np.load(BytesIO(archive.read(name)), allow_pickle=False)
    return arrays


def _encode_grid(grid, categories):
    codes = {value: code for code, value in enumerate(categories)}
    return np.asarray([[codes[cell] for cell in row] for row in grid], dtype=np.uint8)


def _decode_grid(grid, categories):
    return [[categories[code] for code in row] for row in grid]


def _genesis_arrays(conditions):
    categories = {"spawn_region": REGIONS, "ridge_side": tuple(DIRECTIONS), "stream_direction": tuple(DIRECTIONS)}
    values, valid = [], []
    for key, _ in GENESIS_COLUMNS:
        value = conditions
        for part in key.split("."):
            value = value.get(part) if isinstance(value, Mapping) else None
        if value is not None and key in categories:
            value = categories[key].index(value)
        values.append(0 if value is None else value)
        valid.append(value is not None)
    return np.asarray(values, dtype="<f4"), np.asarray(valid)


def _write_layout(path, initial, conditions):
    terrain = initial["terrain"]
    slots = _entity_slots(initial)
    arrays = _state_arrays([{"tick": 0, **initial}], slots, _slot_lookup(slots))
    arrays.pop("state_tick")
    arrays["genesis_values"], arrays["genesis_valid"] = _genesis_arrays(conditions)
    arrays["terrain_height"] = np.asarray(terrain["heights"], dtype="<f8")
    arrays["terrain_surface"] = _encode_grid(terrain["surfaces"], SURFACE_CATEGORIES)
    arrays["terrain_region"] = _encode_grid(terrain["region_ids"], REGIONS)
    terrain_metadata = {key: item for key, item in terrain.items() if key not in ("heights", "surfaces", "region_ids")}
    metadata = {"initial": {**initial, "terrain": terrain_metadata}, "conditions": conditions, "entity_slots": slots}
    with ZipFile(path, "w") as archive:
        _put(archive, "layout.json", _json_bytes(metadata))
        _put_arrays(archive, "", arrays)
    return arrays


def read_layout(dataset, layout_id):
    root = Path(dataset)
    manifest = _read_manifest(root)
    row = next((item for item in manifest["layouts"] if item["id"] == layout_id), None)
    if row is None:
        raise KeyError(layout_id)
    with ZipFile(root / row["path"]) as archive:
        metadata = json.loads(archive.read("layout.json"))
        arrays = _get_arrays(archive, "")
    metadata["initial"]["terrain"].update(
        heights=arrays["terrain_height"].tolist(),
        surfaces=_decode_grid(arrays["terrain_surface"], SURFACE_CATEGORIES),
        region_ids=_decode_grid(arrays["terrain_region"], REGIONS),
    )
    metadata["arrays"] = arrays
    return metadata


class _Shards:
    def __init__(self, root, split, shard_size):
        self.root = root
        self.split = split
        self.shard_size = shard_size
        self.index = []
        self.archive = None

    def __enter__(self):
        (self.root / "shards" / self.split).mkdir(parents=True)
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.archive is not None:
            self.archive.close()
            self.archive = None

    def write(self, track):
        if self.archive is None or len(self.index[-1]["trajectories"]) >= self.shard_size:
            self.close()
            path = f"shards/{self.split}/{len(self.index):05d}.zip"
            self.index.append({"path": path, "trajectories": []})
            self.archive = ZipFile(self.root / path, "w")
        track_id = track.metadata["id"]
        self.index[-1]["trajectories"].append(track_id)
        _put(self.archive, f"{track_id}/trajectory.json", _json_bytes(track.metadata))
        _put_arrays(self.archive, f"{track_id}/", track.arrays)


def _read_manifest(dataset):
    manifest = json.loads((Path(dataset) / "manifest.json").read_text(encoding="utf-8"))
    if manifest["format_version"] != DATASET_VERSION:
        raise ValueError("数据集格式版本不同")
    return manifest


def iter_trajectories(dataset, split):
    root = Path(dataset)
    manifest = _read_manifest(root)
    for shard in manifest["shards"][split]:
        with ZipFile(root / shard["path"]) as archive:
            for track_id in shard["trajectories"]:
                metadata = json.loads(archive.read(f"{track_id}/trajectory.json"))
                yield Trajectory(metadata, _get_arrays(archive, f"{track_id}/"))


def read_trajectory(dataset, branch_id):
    root = Path(dataset)
    manifest = _read_manifest(root)
    for shards in manifest["shards"].values():
        for shard in shards:
            if branch_id in shard["trajectories"]:
                with ZipFile(root / shard["path"]) as archive:
                    metadata = json.loads(archive.read(f"{branch_id}/trajectory.json"))
                    return Trajectory(metadata, _get_arrays(archive, f"{branch_id}/"))
    raise KeyError(branch_id)


def replay_trajectory(dataset, track):
    from . import simulator

    metadata = track.metadata
    initial = read_layout(dataset, metadata["layout_id"])["initial"]
    if metadata["rules_version"] != simulator.RULES_VERSION:
        raise ValueError("当前模拟器规则版本和制样版本不同")
    record = simulator.run(initial, metadata["actions"], metadata["duration_ticks"])
    if record.get("initial_state_id") != metadata["initial_state_id"]:
        raise ValueError("回放初态与制样记录不同")
    if _json_bytes(record["events"]) != _json_bytes(metadata["events"]):
        raise ValueError("回放事件序列与制样记录不同")
    return {**record, "initial": initial}


def _requests(layouts, branches, ticks, long_per_duration, seed):
    for layout_index in range(layouts):
        family_index = layout_index // 2
        split = "dev" if family_index % 5 == 2 else "train"
        family = f"data-{seed}-short-{family_index:05d}"
        variant_group = (layout_index + family_index // 5) % len(SHORT_VARIANTS)
        variants = SHORT_VARIANTS[variant_group][:branches]
        yield (family, split, ticks, variants, family_index, layout_index % 2, None)
    for seconds in OFFSCREEN_SECONDS:
        for replicate in range(long_per_duration):
            family = f"data-{seed}-long-{seconds}-{replicate:05d}"
            split = "dev" if replicate % 5 == 1 else "train"
            yield (family, split, (seconds + 8) * TICK_RATE, ("long_rain", "long_dry"), replicate, 0, seconds)


def _seed(family, family_member, attempt):
    fingerprint = hashlib.sha256(f"{family}:{family_member}:{attempt}".encode()).digest()
    return int.from_bytes(fingerprint[:6], "big")


def _conditions(profile, offscreen_seconds):
    axis = tuple(DIRECTIONS)
    rain = ((0.0, 0.0, 0.0), (0.45, 0.0, 0.0), (0.0, 0.55, 0.0), (0.25, 0.25, 0.25))[profile % 4]
    conditions = {
        "spawn_region": REGIONS[profile % len(REGIONS)] if offscreen_seconds is None else "pine_valley",
        "ridge_side": axis[profile % len(axis)],
        "stream_direction": axis[(profile // len(axis) + 1) % len(axis)],
        "rain": dict(zip(REGIONS, rain, strict=True)),
        "recent_rain": {region: intensity > 0 or profile % 6 == 4
                        for region, intensity in zip(REGIONS, rain, strict=True)},
    }
    if offscreen_seconds is not None:
        conditions["entities"] = {"fox-1": {"injury": 0.48}, "pine-1": {"scorched": True, "moisture": 0.73}}
    return conditions


def _return_window(visibility, intended_seconds):
    targets = set(RETURN_TARGETS)
    previously_visible = False
    longest = {"start_tick": None, "return_tick": None, "ticks": 0}
    start = None
    for frame in visibility:
        visible = set(frame["visible_ids"]) & targets
        if previously_visible and not visible and start is None:
            start = frame["tick"]
        if visible and start is not None:
            length = frame["tick"] - start
            if length > longest["ticks"]:
                longest = {"start_tick": start, "return_tick": frame["tick"], "ticks": length}
            start = None
        previously_visible = previously_visible or visible == targets
    return {"marked_entities": RETURN_TARGETS, "passes_duration": longest["ticks"] >= intended_seconds * TICK_RATE,
            **longest}


def _collect_stats(stats, split, arrays, columns_by_key, prefix=""):
    if split != "train":
        return
    for key, columns in columns_by_key.items():
        continuous = np.asarray([unit in CONTINUOUS for _, unit in columns])
        values = arrays[key]
        valid = arrays[key.removesuffix("_values") + "_valid"]
        stats.add(split, prefix + key, values, valid & continuous)


def _prepare_layout(index, request, forbidden_seeds):
    from . import simulator
    from .layouts import validate_layout
    from .scenarios import training_actions, training_initial

    family, split, duration, variants, profile, family_member, long_seconds = request
    conditions = _conditions(profile, long_seconds)
    layout_id = f"layout-{index:05d}"
    skipped = Counter()
    rejection = None
    for attempt in range(50):
        random_seed = _seed(family, family_member, attempt)
        if random_seed in forbidden_seeds:
            skipped["previous_seed"] += 1
            continue
        try:
            initial = training_initial(generate_layout(family, random_seed, conditions), variants, duration)
        except ValueError as error:
            skipped["illegal_layout"] += 1
            rejection = str(error)
            continue
        problems = validate_layout(initial, conditions)
        if problems:
            skipped["illegal_layout"] += 1
            rejection = problems[0]
            continue
        try:
            tracks = []
            for variant in variants:
                actions = training_actions(initial, variant, duration)
                record = simulator.run(initial, actions, duration)
                reject_formal_combinations(record["snapshots"], record["events"], initial)
                track = encode_trajectory(record, record.get("applied_actions", actions))
                track.metadata.update(
                    id=f"{layout_id}-{variant}", layout_id=layout_id, layout_family=family,
                    encounter_id=f"{layout_id}-{track.metadata['initial_state_id']}",
                    seed=random_seed, split=split, variant=variant, duration_ticks=duration,
                    offscreen_seconds=long_seconds, rules_version=simulator.RULES_VERSION,
                    actions=actions, events=record["events"],
                )
                if long_seconds is not None:
                    track.metadata["observed_offscreen"] = _return_window(record["visibility"], long_seconds)
                tracks.append(track)
                del record
        except FormalCombinationError as error:
            skipped[error.group] += 1
            rejection = str(error)
            continue
        return initial, conditions, tracks, skipped
    raise ValueError(f"{layout_id} 连续 50 次未生成合规训练遭遇，末次原因 {rejection}")


def _prepared_layouts(requests, workers, forbidden_seeds):
    jobs = iter(enumerate(requests))
    if workers == 1:
        for index, request in jobs:
            yield index, request, _prepare_layout(index, request, forbidden_seeds)
        return

    with ProcessPoolExecutor(max_workers=workers) as pool:
        pending = deque()
        for index, request in jobs:
            pending.append((index, request, pool.submit(_prepare_layout, index, request, forbidden_seeds)))
            if len(pending) >= workers * 2:
                queued_index, queued_request, result = pending.popleft()
                yield queued_index, queued_request, result.result()
        while pending:
            index, request, result = pending.popleft()
            yield index, request, result.result()


def generate_dataset(output, *, layouts=1000, branches=4, ticks=720, long_per_duration=2, seed=20261202,
                     shard_trajectories=16, workers=1, progress=None):
    from . import simulator
    from .exam import EXAM_SHA256, load_exam

    if layouts < 1 or not 1 <= branches <= 4 or ticks < 1 or long_per_duration < 0 or shard_trajectories < 1 or workers < 1:
        raise ValueError("布局、步数、分片大小和进程数须为正数，分支数须在 1 至 4 之间")
    output = Path(output)
    if output.exists():
        raise FileExistsError(f"输出目录已存在 {output}")

    formal = load_exam()
    if formal["reference_rules_version"] != simulator.RULES_VERSION:
        raise ValueError("正式留出清单和当前模拟器使用不同的参考规则版本")
    guard = SplitGuard(formal["cases"])
    counts = {split: Counter() for split in ("train", "dev")}
    event_counts = {split: Counter() for split in counts}
    skipped = Counter()
    statistics = TrainingStatistics()
    layout_index = []
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=f".{output.name}-", dir=output.parent) as staging:
        root = Path(staging) / "data"
        (root / "layouts").mkdir(parents=True)
        with ExitStack() as stack:
            writers = {split: stack.enter_context(_Shards(root, split, shard_trajectories)) for split in counts}
            requests = _requests(layouts, branches, ticks, long_per_duration, seed)
            for index, request, result in _prepared_layouts(requests, workers, frozenset(guard.seed_splits)):
                family, split, duration, _, _, _, long_seconds = request
                initial, conditions, tracks, rejections = result
                if initial["seed"] in guard.seed_splits:
                    initial, conditions, tracks, rejections = _prepare_layout(index, request, guard.seed_splits)
                skipped.update(rejections)
                layout_id = f"layout-{index:05d}"
                random_seed = initial["seed"]
                guard.admit(split, family, random_seed)
                path = f"layouts/{layout_id}.zip"
                g_arrays = _write_layout(root / path, initial, conditions)
                height = g_arrays["terrain_height"][..., np.newaxis]
                statistics.add(split, "terrain_height", height, np.isfinite(height))
                _collect_stats(statistics, split, g_arrays, {"entity_values": ENTITY_COLUMNS,
                               "weather_values": WEATHER_COLUMNS, "genesis_values": GENESIS_COLUMNS}, prefix="g_")
                layout_index.append({
                    "id": layout_id, "path": path, "layout_family": family, "seed": random_seed,
                    "split": split, "conditions": conditions, "offscreen_seconds": long_seconds,
                })
                for track in tracks:
                    writers[split].write(track)
                    _collect_stats(statistics, split, track.arrays, COLUMNS)
                    event_counts[split].update(event["kind"] for event in track.metadata["events"])
                    counts[split]["trajectories"] += 1
                    counts[split]["steps"] += duration
                    counts[split][track.metadata["variant"]] += 1
                if progress is not None:
                    progress(index + 1, layouts + len(OFFSCREEN_SECONDS) * long_per_duration)
        manifest = {
            "format_version": DATASET_VERSION, "rules_version": simulator.RULES_VERSION, "tick_rate": TICK_RATE,
            "master_seed": seed, "exam_sha256": EXAM_SHA256,
            "requested": {"short_layouts": layouts, "branches": branches, "short_ticks": ticks,
                          "long_layouts_per_duration": long_per_duration, "shard_trajectories": shard_trajectories},
            "layouts": layout_index, "shards": {split: writer.index for split, writer in writers.items()},
            "counts": counts, "event_counts": event_counts, "skipped": skipped, "normalization": statistics.report(),
            "columns": COLUMNS, "categories": CATEGORIES, "terrain_surfaces": SURFACE_CATEGORIES,
            "terrain_height_unit": "米", "genesis_columns": GENESIS_COLUMNS,
            "genesis_directions": tuple(DIRECTIONS),
        }
        (root / "manifest.json").write_bytes(_json_bytes(manifest))
        root.rename(output)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="待创建的数据目录")
    parser.add_argument("--layouts", type=int, default=1000, help="短轨迹布局数")
    parser.add_argument("--branches", type=int, default=4, help="每个短轨迹布局分支数")
    parser.add_argument("--ticks", type=int, default=720, help="短轨迹世界步数")
    parser.add_argument("--long-per-duration", type=int, default=2, help="每种离屏时长的布局数")
    parser.add_argument("--seed", type=int, default=20261202, help="制样总种子")
    parser.add_argument("--shard-trajectories", type=int, default=16, help="每片包含的完整轨迹数")
    parser.add_argument("--workers", type=int, default=1, help="并行制样进程数")
    parser.add_argument("--progress-every", type=int, default=100, help="每隔多少个布局报告进度，0 表示关闭")
    parser.add_argument("--replay", metavar="BRANCH", help="重建已存在数据集指定分支的 JSON 回放")
    parser.add_argument("--replay-output", type=Path, help="重建回放的输出 JSON 路径")
    options = parser.parse_args(argv)
    if options.replay is not None:
        if options.replay_output is None:
            parser.error("重建回放需要 --replay-output")
        track = read_trajectory(options.output, options.replay)
        options.replay_output.write_bytes(_json_bytes(replay_trajectory(options.output, track)))
    else:
        def print_progress(done, total):
            interval = options.progress_every
            if interval > 0 and (done % interval == 0 or done == total):
                print(f"已制样 {done}/{total} 个布局", file=sys.stderr, flush=True)

        result = generate_dataset(options.output, layouts=options.layouts, branches=options.branches,
                                  ticks=options.ticks, long_per_duration=options.long_per_duration,
                                  seed=options.seed, shard_trajectories=options.shard_trajectories,
                                  workers=options.workers, progress=print_progress)
        print(json.dumps(result["counts"], ensure_ascii=False))


if __name__ == "__main__":
    main()
