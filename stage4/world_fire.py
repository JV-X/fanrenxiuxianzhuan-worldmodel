"""将火流和烟雾对齐固定实体槽位，并发布 F 预测的连续状态。"""

import numpy as np

from stage2.actions import CROW_KINDS, _along, _fire_axis, _ground_limit
from stage2.dataset import FIRE_COLUMNS, SMOKE_COLUMNS, _encode_rows, _slot_lookup
from stage2.layouts import region_at

from .fire_features import BEAST_KINDS, ENTITY_SLOTS


FIRE_ACTIVE = 8
FIRE_STATE_SIZE = 12
SMOKE_ACTIVE = 4
SMOKE_STATE_SIZE = 5
_SLOTS = {name: index for index, name in enumerate(ENTITY_SLOTS)}
_LOOKUP = _slot_lookup(ENTITY_SLOTS)
_FIRE_COLUMNS = {name: index for index, (name, _) in enumerate(FIRE_COLUMNS)}
_SMOKE_COLUMNS = {name: index for index, (name, _) in enumerate(SMOKE_COLUMNS)}
_FIRE_FIELDS = tuple(_FIRE_COLUMNS[name] for name in (
    "start.x", "start.y", "start.z", "end.x", "end.y", "end.z", "radius", "effort",
    "intended_end.x", "intended_end.y", "intended_end.z",
))
_SMOKE_FIELDS = tuple(_SMOKE_COLUMNS[name] for name in ("position.x", "position.y", "position.z", "density"))
_SMOKE_RANK = (_SMOKE_COLUMNS["started_tick"], _SMOKE_COLUMNS["density"])


def _pack(values, valid, entity_slots, offsets, fields, active, rank_by=()):
    values = np.asarray(values, np.float32)
    valid = np.asarray(valid, bool)
    if values.ndim != 2 or values.shape != valid.shape or values.shape[1] <= max((*fields, *rank_by)):
        raise ValueError("火流和烟雾的行矩阵须与第二阶段列和有效位对齐")
    valid = valid & np.isfinite(values)
    single_frame = offsets is None
    offsets = np.asarray([0, len(values)] if single_frame else offsets)
    if (offsets.ndim != 1 or offsets.dtype.kind not in "iu" or not len(offsets) or offsets[0] != 0
            or offsets[-1] != len(values) or np.any(offsets[1:] < offsets[:-1])):
        raise ValueError("火流和烟雾的行偏移须按顺序覆盖全部记录")

    packed = np.zeros((len(offsets) - 1, len(ENTITY_SLOTS), len(fields) + 1), np.float32)
    packed_valid = np.zeros_like(packed, dtype=bool)
    packed_valid[..., active] = True
    source = values[:, 0]
    rows = np.flatnonzero(valid[:, 0] & (source >= 0) & (source < len(entity_slots)) & (source == np.floor(source)))
    source_slots = np.asarray([_SLOTS.get(entity, -1) for entity in entity_slots], dtype=np.intp)
    slots = source_slots[source[rows].astype(np.intp)]
    known = slots >= 0
    rows, slots = rows[known], slots[known]
    ticks = np.searchsorted(offsets[1:], rows, side="right")

    if rank_by and len(rows):
        ranks = [np.where(valid[rows, column], values[rows, column], -np.inf) for column in rank_by]
        order = np.lexsort((*ranks, slots, ticks))
        ordered_ticks, ordered_slots = ticks[order], slots[order]
        last_in_group = np.r_[((ordered_ticks[1:] != ordered_ticks[:-1])
                               | (ordered_slots[1:] != ordered_slots[:-1])), True]
        chosen = order[last_in_group]
        rows, slots, ticks = rows[chosen], slots[chosen], ticks[chosen]

    packed[ticks, slots, active] = 1
    columns = np.delete(np.arange(len(fields) + 1), active)
    source_fields = np.ix_(rows, fields)
    packed[ticks[:, None], slots[:, None], columns] = np.where(valid[source_fields], values[source_fields], 0)
    packed_valid[ticks[:, None], slots[:, None], columns] = valid[source_fields]
    return (packed[0], packed_valid[0]) if single_frame else (packed, packed_valid)


def packed_fire(values, valid, entity_slots, *, offsets=None):
    """将第二阶段的火流记录转为定长槽位，支持单帧或带偏移的整条轨迹。"""
    return _pack(values, valid, entity_slots, offsets, _FIRE_FIELDS, FIRE_ACTIVE)


def packed_smoke(values, valid, entity_slots, *, offsets=None):
    """每源保留最强烟雾，同密度时保留最新一团。"""
    return _pack(values, valid, entity_slots, offsets, _SMOKE_FIELDS, SMOKE_ACTIVE, rank_by=_SMOKE_RANK)


def fire_arrays(frame):
    """转为起点、实际终点、半径、力度、活动标记和预定终点。"""
    values, valid = _encode_rows(frame.get("fire_streams", {}).values(), "fire_values", _LOOKUP)
    return packed_fire(values, valid, ENTITY_SLOTS)


def _smoke_start(particle_id, particle):
    if "started_tick" in particle:
        return particle["started_tick"]
    suffix = particle_id.rpartition(":")[2]
    return int(suffix) if suffix.isdecimal() else 0


def smoke_arrays(frame):
    """转为每源代表烟团的位置、密度和活动标记。"""
    particles = ({**particle, "started_tick": _smoke_start(particle_id, particle)}
                 for particle_id, particle in frame.get("smoke", {}).items())
    values, valid = _encode_rows(particles, "smoke_values", _LOOKUP)
    return packed_smoke(values, valid, ENTITY_SLOTS)


def _fire_source(actor):
    return actor.get("kind") in BEAST_KINDS and actor.get("alive", True) and actor.get("present", True)


def fire_candidates(world, actions=()):
    """从已知瞄点和地形构造火流候选，槽位标记表示可构造几何。"""
    aims = {action.get("source"): action for action in actions if action.get("kind") == "aim_fire"}
    candidates = np.zeros((len(ENTITY_SLOTS), FIRE_STATE_SIZE), np.float32)
    for slot, source in enumerate(ENTITY_SLOTS):
        actor = world["entities"].get(source, {})
        if not _fire_source(actor):
            continue
        if source in aims:
            action = aims[source]
            actor = {**actor, "fire_aim": action.get("aim"), "fire_direction": action.get("direction")}
        start, heading = _fire_axis(world, actor)
        airborne = actor["kind"] in CROW_KINDS
        reach = max(0.0, actor.get("fire_reach", 20.0 if airborne else 13.0))
        end = _along(start, heading, _ground_limit(world, start, heading, reach))
        intended = _along(start, heading, reach)
        radius = actor.get("fire_radius", 0.90 if airborne else 0.72)
        effort = actor.get("fire_effort", 1.45 if airborne else 1.75)
        candidates[slot] = [*start, *end, radius, effort, 1, *intended]
    return candidates


def _active_rows(values, active, size):
    values = np.asarray(values, dtype=float)
    if values.shape != (len(ENTITY_SLOTS), size):
        raise ValueError(f"F 的火流或烟雾预测尺寸不匹配：{values.shape}")
    return ((ENTITY_SLOTS[slot], values[slot])
            for slot in np.flatnonzero((values[:, active] >= 0.5) & np.isfinite(values).all(axis=1)))


def publish_fire(values, previous, world, tick, emit):
    """发布预测火线，并在活动标记改变时发布起止事件。"""
    streams = {}
    active_rows = _active_rows(values, FIRE_ACTIVE, FIRE_STATE_SIZE)
    for source, row in sorted(active_rows, key=lambda item: item[0]):
        if not _fire_source(world["entities"].get(source, {})):
            continue
        stream_id = f"fire-{source}"
        old = previous.get(stream_id)
        streams[stream_id] = {
            "source": source, "start": row[:3].tolist(), "end": row[3:6].tolist(),
            "radius": max(0.0, float(row[6])), "effort": max(0.0, float(row[7])),
            "intended_end": row[9:].tolist(), "started_tick": tick if old is None else old.get("started_tick", tick),
        }
        if old is None:
            emit(tick, "fire_started", [source], source=source, stream_id=stream_id, started_tick=tick)
    for stream_id in sorted(previous.keys() - streams.keys()):
        source = previous[stream_id]["source"]
        emit(tick, "fire_ended", [source], source=source, stream_id=stream_id, ended_tick=tick)
    return streams


def publish_smoke(values, world, tick):
    """发布每源预测烟团，并保留持续活动的烟团编号。"""
    prior_by_source = {}
    for particle_id, particle in world.get("smoke", {}).items():
        source = particle["source_id"]
        rank = particle["density"], _smoke_start(particle_id, particle)
        if source not in prior_by_source or rank > prior_by_source[source][0]:
            prior_by_source[source] = (rank, particle_id)

    smoke = {}
    for source, row in _active_rows(values, SMOKE_ACTIVE, SMOKE_STATE_SIZE):
        position = row[:3].tolist()
        previous = prior_by_source.get(source)
        particle_id = previous[1] if previous else f"smoke:{source}:{tick}"
        smoke[particle_id] = {
            "id": particle_id, "source_id": source, "position": position,
            "density": min(1.0, max(0.0, float(row[3]))), "region_id": region_at(world, position),
        }
    return smoke
