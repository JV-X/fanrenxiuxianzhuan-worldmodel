"""从第二阶段保留的原始轨迹批量取 F 的历史输入及单步监督。"""

from collections import defaultdict
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

from stage2.dataset import (
    ACTION_COLUMNS, CATEGORY_CODES, COLUMNS, ENTITY_COLUMNS, EVENT_COLUMNS, REGIONS, SURFACE_CATEGORIES,
    TICK_RATE, WEATHER_COLUMNS, Trajectory, _decode_grid, _read_manifest,
)
from stage2.layouts import ENTITY_KINDS

HISTORY = 4
MAX_ACTIONS = 4
ENTITY_SLOTS = tuple(ENTITY_KINDS)
_FIRE_SETUP_SHAPE = (len(ENTITY_SLOTS), 14)
_STATE_SHAPES = {
    "entity": (len(ENTITY_SLOTS), len(ENTITY_COLUMNS)),
    "weather": (len(REGIONS), len(WEATHER_COLUMNS)),
}
_COLUMNS = {
    key: tuple(COLUMNS[key]) for key in ("entity_values", "weather_values", "action_values", "event_values")
}
_ARRAY_KEYS = (
    "state_tick", "entity_values", "entity_valid", "weather_values", "weather_valid",
    "action_offsets", "action_values", "action_valid", "event_offsets", "event_values", "event_valid",
)
_ACTION = {name: i for i, (name, _) in enumerate(ACTION_COLUMNS)}
_EVENT = {name: i for i, (name, _) in enumerate(EVENT_COLUMNS)}
_COMMAND_KINDS = [CATEGORY_CODES["action"][name] for name in ("navigate", "aim_fire")]
_PRIORITY_EVENTS = [CATEGORY_CODES["event"][name] for name in (
    "spell_cast", "spell_hit", "spell_miss", "entity_death", "fire_contact", "fire_contact_ended", "pine_ignited",
    "pine_extinguished", "weather_set", "weather_lightning", "summon_arrival", "summon_rejected", "mo_jiao_encounter",
    "veil_removed",
)]


def _check_columns(metadata):
    for key, columns in _COLUMNS.items():
        actual = metadata.get("columns", {}).get(key, ())
        if tuple(tuple(column) for column in actual) != columns:
            raise ValueError(f"F 的原始列与第二阶段数据不匹配：{key}")


def _check_track(track):
    _check_columns(track.metadata)
    if tuple(track.metadata.get("entity_slots", ())) != ENTITY_SLOTS:
        raise ValueError("F 的实体槽位和顺序必须与第二阶段布局一致")
    arrays = track.arrays
    ticks = arrays["state_tick"]
    if ticks.ndim != 1 or not np.array_equal(ticks, np.arange(ticks.size)) or not ticks.size:
        raise ValueError("F 轨迹须从第 0 世界步起逐步记录")
    for name, shape in _STATE_SHAPES.items():
        if arrays[f"{name}_values"].shape != (ticks.size, *shape) or arrays[f"{name}_valid"].shape != (ticks.size, *shape):
            raise ValueError(f"F 的状态矩阵尺寸不匹配：{name}")
    for name, columns in (("action", ACTION_COLUMNS), ("event", EVENT_COLUMNS)):
        values, valid, offsets = (arrays[f"{name}_{key}"] for key in ("values", "valid", "offsets"))
        if (values.shape != (len(values), len(columns)) or valid.shape != values.shape or offsets.shape != ticks.shape
                or offsets[0] != 0 or offsets[-1] != len(values) or np.any(offsets[1:] < offsets[:-1])):
            raise ValueError(f"F 的分步记录尺寸不匹配：{name}")


def _gather_action_rows(arrays, rows, present):
    values = np.zeros((*rows.shape, len(ACTION_COLUMNS)), dtype=np.float32)
    valid = np.zeros(values.shape, dtype=np.bool_)
    values[present] = arrays["action_values"][rows[present]]
    valid[present] = arrays["action_valid"][rows[present]]
    return values, valid


def _command_rows(track, indices):
    rows = np.full((len(indices), MAX_ACTIONS), -1, dtype=np.intp)
    values, valid = track.arrays["action_values"], track.arrays["action_valid"]
    kind = _ACTION["kind"]
    if np.any(valid[:, kind] & np.isin(values[:, kind], _COMMAND_KINDS)):
        by_state = track._command_rows_by_state
        for result, index in zip(rows, indices, strict=True):
            active = by_state[index][-MAX_ACTIONS:]
            result[:len(active)] = [row for row, _ in active]
    return rows


def _event_steps(arrays, rows):
    return np.searchsorted(arrays["event_offsets"][1:], rows, side="right")


def _combat_labels(arrays, indices):
    values, valid = arrays["event_values"], arrays["event_valid"]
    kind, target, damage, interrupted = (_EVENT[name] for name in ("kind", "target", "damage", "interrupted"))
    rows = np.flatnonzero(valid[:, kind] & valid[:, target] & (values[:, kind] == CATEGORY_CODES["event"]["spell_hit"]))
    slots = values[rows, target].astype(np.intp)
    if np.any((slots < 0) | (slots >= len(ENTITY_SLOTS))):
        raise ValueError("F 的命中事件使用了无效的目标槽位")
    targets = (_event_steps(arrays, rows), slots)
    shape = (len(arrays["state_tick"]) - 1, len(ENTITY_SLOTS))
    hit_values = np.zeros(shape, dtype=np.bool_)
    damage_values = np.zeros(shape, dtype=np.float32)
    interrupted_values = np.zeros(shape, dtype=np.bool_)
    hit_values[targets] = True
    np.add.at(damage_values, targets, np.where(valid[rows, damage], values[rows, damage], 0))
    np.logical_or.at(interrupted_values, targets, valid[rows, interrupted] & (values[rows, interrupted] != 0))
    return {"hits": hit_values[indices], "damage": damage_values[indices], "interrupted": interrupted_values[indices]}


def samples_from_track(track, indices, *, fire_setup=None):
    """每个索引 t 输入截至 t 的四帧与拟执行动作，监督 t+1 的状态和事件。"""
    _check_track(track)
    arrays = track.arrays
    indices = np.asarray(indices)
    if (indices.ndim != 1 or (indices.size and indices.dtype.kind not in "iu")
            or np.any(indices < 0) or np.any(indices >= len(arrays["state_tick"]) - 1)):
        raise ValueError("F 的转移步号须为轨迹范围内的一维整数序列")
    indices = indices.astype(np.intp, copy=False)
    history = indices[:, None] + np.arange(1 - HISTORY, 1)
    history_valid = history >= 0
    states = np.maximum(0, history)
    result = {"history_valid": history_valid}
    for name in _STATE_SHAPES:
        values, valid = arrays[f"{name}_values"], arrays[f"{name}_valid"]
        result[name] = np.where(history_valid[..., None, None], values[states], 0)
        result[f"{name}_valid"] = valid[states] & history_valid[..., None, None]
        result[f"next_{name}"] = values[indices + 1]
        result[f"next_{name}_valid"] = valid[indices + 1]

    offsets = arrays["action_offsets"]
    rows = offsets[states, None] + np.arange(MAX_ACTIONS)
    present = history_valid[..., None] & (rows < offsets[states + 1, None])
    result["actions"], result["action_valid"] = _gather_action_rows(arrays, rows, present)
    commands = _command_rows(track, indices)
    result["commands"], result["command_valid"] = _gather_action_rows(arrays, commands, commands >= 0)
    result.update(_combat_labels(arrays, indices))
    if fire_setup is not None:
        fire_setup = np.asarray(fire_setup, dtype=np.float32)
        if fire_setup.shape != _FIRE_SETUP_SHAPE:
            raise ValueError(f"F 的固定火流配置尺寸须为 {_FIRE_SETUP_SHAPE}")
        result["fire_setup"] = np.broadcast_to(fire_setup, (len(indices), *_FIRE_SETUP_SHAPE))
    return result


def _sample_indices(arrays, per_track, rng):
    steps = len(arrays["state_tick"]) - 1
    if steps <= per_track:
        return np.arange(steps)
    boundaries = np.arange(per_track + 1) * steps // per_track
    baseline = rng.integers(boundaries[:-1], boundaries[1:])
    action_steps = np.flatnonzero(np.diff(arrays["action_offsets"]))
    kind = _EVENT["kind"]
    important = arrays["event_valid"][:, kind] & np.isin(arrays["event_values"][:, kind], _PRIORITY_EVENTS)
    event_steps = _event_steps(arrays, np.flatnonzero(important))
    return np.unique(np.concatenate(([0], baseline, action_steps, event_steps)))


def _read_tracks(root, shards, split):
    for shard in shards:
        with ZipFile(root / shard["path"]) as archive:
            for track_id in shard["trajectories"]:
                metadata = json.loads(archive.read(f"{track_id}/trajectory.json"))
                if metadata.get("split") != split:
                    raise ValueError(f"F 轨迹 {track_id} 的划分与数据清单不一致")
                arrays = {
                    key: np.load(BytesIO(archive.read(f"{track_id}/{key}.npy")), allow_pickle=False)
                    for key in _ARRAY_KEYS
                }
                yield Trajectory(metadata, arrays)


def _read_initial(path):
    with ZipFile(path) as archive:
        initial = json.loads(archive.read("layout.json"))["initial"]
        grids = {
            name: np.load(BytesIO(archive.read(f"terrain_{name}.npy")), allow_pickle=False)
            for name in ("height", "surface", "region")
        }
    initial["terrain"].update(
        heights=grids["height"].tolist(),
        surfaces=_decode_grid(grids["surface"], SURFACE_CATEGORIES),
        region_ids=_decode_grid(grids["region"], REGIONS),
    )
    return initial


def read_split(dataset, split, *, per_track=16, seed=0, progress=None, context_factory=None):
    """逐轨抽取均匀样本和稀有步，可为同布局样本提供固定火流配置。"""
    if split not in ("train", "dev") or not isinstance(per_track, (int, np.integer)) or per_track < 1:
        raise ValueError("F 仅支持 train 或 dev，且每轨基准样本数须为正整数")
    root = Path(dataset)
    manifest = _read_manifest(root)
    if manifest.get("tick_rate") != TICK_RATE:
        raise ValueError(f"F 需要 {TICK_RATE} Hz 的第二阶段轨迹")
    _check_columns(manifest)
    shards = manifest["shards"][split]
    total = sum(len(shard["trajectories"]) for shard in shards)
    if not total:
        raise ValueError(f"F 的 {split} 划分缺少轨迹")
    rng = np.random.default_rng(seed)
    chunks = defaultdict(list)
    layouts = {}
    if context_factory is not None:
        layouts = {row["id"]: row["path"] for row in manifest.get("layouts", ()) if row.get("split", split) == split}
    context_by_layout = {}
    summary = {"trajectories": 0, "steps": 0, "samples": 0}
    for track in _read_tracks(root, shards, split):
        indices = _sample_indices(track.arrays, per_track, rng)
        fire_setup = None
        if context_factory is not None:
            layout_id = track.metadata.get("layout_id")
            if layout_id not in context_by_layout:
                if layout_id not in layouts:
                    raise ValueError(f"F 轨迹 {track.metadata['id']} 对应的布局不在 {split} 划分")
                initial = _read_initial(root / layouts[layout_id])
                context_by_layout[layout_id] = np.array(context_factory(initial), dtype=np.float32, copy=True)
            fire_setup = context_by_layout[layout_id]
        for name, values in samples_from_track(track, indices, fire_setup=fire_setup).items():
            chunks[name].append(values)
        summary["trajectories"] += 1
        summary["steps"] += len(track.arrays["state_tick"]) - 1
        summary["samples"] += len(indices)
        if progress is not None:
            progress(summary["trajectories"], total)
    for key in ("trajectories", "steps"):
        expected = manifest.get("counts", {}).get(split, {}).get(key, summary[key])
        if summary[key] != expected:
            raise ValueError(f"F 的 {split} 划分统计与数据清单不一致：{key}")
    return {name: np.concatenate(chunks.pop(name)) for name in tuple(chunks)}, summary
