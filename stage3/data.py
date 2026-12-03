"""创世条件和静态世界的数值表示。"""

from collections.abc import Mapping
from dataclasses import dataclass
from itertools import product
from json import loads
from pathlib import Path
from random import Random

import numpy as np

from stage2.dataset import read_layout
from stage2.layouts import (
    DIRECTIONS, ENTITY_KINDS, MAX_PINE_HEAT, REGION_NAMES, STORY_ROLES,
    _adjacency, _region_points, _ridge_peak, generate_layout, height_at, region_at, validate_layout,
)
from stage2.simulator import fingerprint
from .spatial import MEETING_ROLES, place_entities

REGIONS = tuple(REGION_NAMES)
PHASES = ("idle", "patrol", "charging", "casting", "recovering", "dead")
WEATHER_RATIOS = ("rain", "cloud", "light", "thunder")
GRID = 29
ORIGIN = -42
SPACING = 3
STREAM_POINTS = 9
XZ_SCALE = 42
HEIGHT_SCALE = 12
ENTITY_OFFSET_SCALE = 18
VELOCITY_SCALE = 24
WIND_SCALE = 6


@dataclass(frozen=True)
class ConditionField:
    path: tuple
    categories: tuple = ()
    scale: float = 1


CONDITIONS = (
    ConditionField(("ridge_side",), tuple(DIRECTIONS)),
    ConditionField(("stream_direction",), tuple(DIRECTIONS)),
    ConditionField(("spawn_region",), REGIONS),
    ConditionField(("spawn_speed",), scale=VELOCITY_SCALE),
    ConditionField(("entering_valley",), (False, True)),
    ConditionField(("together",), (False, True)),
    ConditionField(("wet_pines",), (False, True)),
    *(ConditionField((key, region)) for key, region in product(WEATHER_RATIOS, REGIONS)),
    *(ConditionField(("recent_rain", region), (False, True)) for region in REGIONS),
    *(ConditionField(("wind", region, axis), scale=WIND_SCALE) for region, axis in product(REGIONS, range(3))),
    *(ConditionField(("entities", key, "region"), REGIONS) for key in ENTITY_KINDS),
    *(ConditionField(("entities", key, "injury")) for key in ENTITY_KINDS),
    *(ConditionField(("entities", key, "alive"), (False, True)) for key in ENTITY_KINDS if key != "han-li"),
    *(ConditionField(("entities", key, "phase"), PHASES) for key in ENTITY_KINDS),
    *(ConditionField(("entities", key, field), categories)
      for key, (field, categories) in product(("nangong-wan", "zi-ling", "mo-jiao"),
                                               (("stream_bank", ("same", "opposite")), ("behind_ridge", (False, True))))),
    ConditionField(("entities", "zi-ling", "veiled"), (False, True)),
    *(ConditionField(("entities", key, "moisture")) for key in ("pine-1", "pine-2")),
    *(ConditionField(("entities", key, field), (False, True))
      for key, field in product(("pine-1", "pine-2"), ("scorched", "burning"))),
)
CONDITION_SIZE = sum(max(1, len(field.categories)) + 1 for field in CONDITIONS)
ENTITY_BASE_SIZE = 3 + 3 + 3 + 2 + len(PHASES)
FIRE_FIELDS = (
    ("fire_effort", 2), ("fire_radius", 2), ("fire_reach", 24), ("fire_duration_ticks", 240),
)
FIRE_VECTORS = ("fire_aim", "fire_direction")
FIRE_SIZE = 2 * len(FIRE_FIELDS) + 4 * len(FIRE_VECTORS)
ENTITY_SIZES = {
    key: ENTITY_BASE_SIZE + 1 + (6 if kind == "pine" else int(key == "zi-ling"))
    + (FIRE_SIZE if kind in ("fire_crow", "fire_fox") else 0)
    for key, kind in ENTITY_KINDS.items()
}
SHAPES = {
    "height": (GRID, GRID), "stream": (STREAM_POINTS, 2), "anchors": (2, 2), "lake": (2,),
    "weather": (len(REGIONS), 8), "entities": (sum(ENTITY_SIZES.values()),),
}


def _condition(conditions, path):
    value = conditions.get(path[0])
    if path[0] in (*WEATHER_RATIOS, "recent_rain", "wind"):
        if isinstance(value, Mapping):
            value = value.get(path[1])
        return value[path[2]] if value is not None and len(path) == 3 else value
    for key in path[1:]:
        value = value.get(key) if isinstance(value, Mapping) else None
    return value


def _one_hot(value, categories):
    return [float(category == value) for category in categories]


def encode_conditions(conditions):
    if not isinstance(conditions, Mapping):
        raise ValueError("创世条件须为 JSON 对象")
    paths = {field.path for field in CONDITIONS}
    unknown = set(conditions) - {path[0] for path in paths}
    entities = conditions.get("entities", {})
    if not isinstance(entities, Mapping):
        raise ValueError("entities 须为 JSON 对象")
    for entity, fields in entities.items():
        if not isinstance(fields, Mapping):
            raise ValueError(f"entities.{entity} 须为 JSON 对象")
        unknown.update(f"entities.{entity}.{field}" for field in fields if ("entities", entity, field) not in paths)
        alive, phase = fields.get("alive"), fields.get("phase")
        if ((alive is True or entity == "han-li") and phase == "dead"
                or alive is False and phase not in (None, "dead")):
            raise ValueError(f"entities.{entity} 的生死与动作阶段冲突")
        if conditions.get("together") is True and entity in MEETING_ROLES and (alive is False or phase == "dead"):
            raise ValueError(f"entities.{entity} 的生死与三人开局相聚冲突")
        if entity == "han-li" and conditions.get("spawn_region") and fields.get("region") not in (None, conditions["spawn_region"]):
            raise ValueError("韩立出生区域的两项条件冲突")
    for field in (*WEATHER_RATIOS, "recent_rain", "wind"):
        if isinstance(conditions.get(field), Mapping):
            unknown.update(f"{field}.{region}" for region in conditions[field].keys() - set(REGIONS))
    wind = conditions.get("wind")
    for direction in wind.values() if isinstance(wind, Mapping) else (wind,):
        if direction is not None and (not isinstance(direction, (list, tuple)) or len(direction) != 3):
            raise ValueError("wind 须包含三个方向分量")
    if unknown:
        raise ValueError("G 首轮不支持这些条件：" + "、".join(sorted(unknown)))

    values = []
    for field in CONDITIONS:
        value = _condition(conditions, field.path)
        if value is None:
            values.extend([0] * (max(1, len(field.categories)) + 1))
            continue
        if field.categories:
            if value not in field.categories or isinstance(field.categories[0], bool) and type(value) is not bool:
                raise ValueError(f"{'.'.join(map(str, field.path))} 的取值无效：{value!r}")
            values.extend(_one_hot(value, field.categories))
        else:
            if type(value) not in (float, int) or not np.isfinite(value):
                raise ValueError(f"{'.'.join(map(str, field.path))} 需要有限数值")
            is_ratio = field.path[0] not in ("wind", "spawn_speed")
            if (is_ratio and not 0 <= value <= 1) or (field.path[0] == "spawn_speed" and not 0 <= value <= 96):
                raise ValueError(f"{'.'.join(map(str, field.path))} 超出范围")
            values.append(value / field.scale)
        values.append(1)
    return np.asarray(values, dtype=np.float32)


def normalize_conditions(value):
    if not isinstance(value, Mapping):
        raise ValueError("创世条件须为 JSON 对象")
    return {key: normalize_conditions(item) if isinstance(item, Mapping) else item
            for key, item in value.items() if item is not None}


def _xz(position):
    return np.asarray([position[0], position[2]], dtype=np.float32)


def encode_world(world):
    terrain = world["terrain"]
    height = np.asarray(terrain["heights"], dtype=np.float32) / HEIGHT_SCALE
    stream = np.stack([_xz(point) for point in terrain["stream"]]) / XZ_SCALE
    anchors = np.stack([_xz(world["regions"][region]["center"]) for region in ("pine_valley", "ridge")]) / XZ_SCALE
    lake = np.asarray(terrain["lake"]["size_xz"], dtype=np.float32) / 12
    weather = []
    for region in REGIONS:
        state = world["weather"][region]
        weather.append([*(state[key] for key in WEATHER_RATIOS),
                        *(component / WIND_SCALE for component in state["wind"]), float(state["recent_rain"])])
    entities = []
    for key, kind in ENTITY_KINDS.items():
        state = world["entities"][key]
        position = state["position"]
        region = state["region"]
        x, z = (_xz(position) - _xz(world["regions"][region]["center"])) / ENTITY_OFFSET_SCALE
        clearance = (position[1] - height_at(world, position)) / 8
        entities.extend((x, clearance, z, *(component / VELOCITY_SCALE for component in state["velocity"]),
                         *_one_hot(region, REGIONS), state["injury"], float(state["alive"]),
                         *_one_hot(state["phase"], PHASES)))
        entities.append(state.get("phase_tick", 0) / 240)
        if kind == "pine":
            entities.extend((state["height"] / 8, state["moisture"], state["heat"] / MAX_PINE_HEAT,
                             state["fire"], float(state["burning"]), float(state["scorched"])))
        elif key == "zi-ling":
            entities.append(float(state["veiled"]))
        elif kind in ("fire_crow", "fire_fox"):
            for name, scale in FIRE_FIELDS:
                entities.extend((state.get(name, 0) / scale, float(name in state)))
            for name in FIRE_VECTORS:
                scale = XZ_SCALE if name == "fire_aim" else 1
                entities.extend((*[axis / scale for axis in state.get(name, (0, 0, 0))], float(name in state)))
    result = dict(height=height, stream=stream, anchors=anchors, lake=lake, weather=np.asarray(weather, dtype=np.float32),
                  entities=np.asarray(entities, dtype=np.float32))
    if any(result[key].shape != shape for key, shape in SHAPES.items()):
        raise ValueError("布局的高程格网、溪流采样或实体与 G 数值协议不匹配")
    return result


def _surface_grid(stream, anchors):
    axis = ORIGIN + SPACING * np.arange(GRID)
    coordinates = np.stack(np.meshgrid(axis, axis), axis=-1)
    position = coordinates[..., None, :]
    line = stream[1:] - stream[:-1]
    length_sq = np.sum(line ** 2, axis=-1)
    ratio = np.sum((position - stream[:-1]) * line, axis=-1) / np.maximum(length_sq, 0.0001)
    nearest = stream[:-1] + np.clip(ratio[..., None], 0, 1) * line
    channel = np.min(np.sum((position - nearest) ** 2, axis=-1), axis=-1)
    centers = np.stack((anchors[0], stream[STREAM_POINTS // 2], anchors[1]))
    areas = np.argmin(np.sum((position - centers) ** 2, axis=-1), axis=-1)
    areas[channel <= SPACING ** 2] = REGIONS.index("wetland")
    surfaces = np.asarray(("forest", "mud", "rock"))[areas]
    surfaces[channel <= 4] = "water"
    return np.asarray(REGIONS)[areas].tolist(), surfaces.tolist()


def _make_terrain(prediction):
    stream = np.clip(prediction["stream"] * XZ_SCALE, ORIGIN, -ORIGIN)
    anchors = np.clip(prediction["anchors"] * XZ_SCALE, ORIGIN, -ORIGIN)
    ids, surfaces = _surface_grid(stream, anchors)
    terrain = {
        "origin_xz": [ORIGIN, ORIGIN], "spacing": SPACING, "heights": (prediction["height"] * HEIGHT_SCALE).tolist(),
        "region_ids": ids, "surfaces": surfaces, "stream": [],
    }
    partial = {"terrain": terrain}
    for x, z in stream.tolist():
        terrain["stream"].append([x, height_at(partial, (x, 0, z)) + 0.2, z])
    points = (anchors[0], stream[STREAM_POINTS // 2], anchors[1])
    regions = {}
    for region, (x, z) in zip(REGIONS, points, strict=True):
        cells = _region_points(terrain, region)
        center = min(cells, key=lambda cell: (cell[0] - x) ** 2 + (cell[2] - z) ** 2, default=None)
        regions[region] = {"name": REGION_NAMES[region], "center": center or [float(x), 0.0, float(z)]}
    if any("ridge" in row for row in ids):
        regions["ridge"]["center"] = _ridge_peak(terrain)
    terrain["adjacency"] = _adjacency(terrain)
    terrain["lake"] = {"position": terrain["stream"][STREAM_POINTS // 2],
                       "size_xz": np.maximum(1, prediction["lake"] * 12).tolist()}
    return terrain, regions


def _ratio(value):
    return float(np.clip(value, 0, 1))


def _decode_weather(prediction, conditions):
    weather = {}
    for region, row in zip(REGIONS, prediction, strict=True):
        state = {key: _ratio(value) for key, value in zip(WEATHER_RATIOS, row[:4], strict=True)}
        state["wind"] = (row[4:7] * WIND_SCALE).tolist()
        state["recent_rain"] = bool(row[7] >= 0.5)
        for key in (*WEATHER_RATIOS, "recent_rain", "wind"):
            explicit = conditions.get(key)
            if isinstance(explicit, Mapping):
                explicit = explicit.get(region)
            if explicit is not None:
                state[key] = explicit
        state["wind"] = list(state["wind"])
        recent = state["recent_rain"]
        state.update(rain_history=14.0 if recent else 0.0, last_rain_tick=-120 if recent else None)
        weather[region] = state
    return weather


def _decode_entity(world, key, kind, row, conditions, *, explicit_anchor):
    stated = conditions.get("entities", {}).get(key, {})
    area = REGIONS[int(np.argmax(row[6:9]))]
    if explicit_anchor:
        area = stated.get("region", area)
        if key == "han-li":
            area = conditions.get("spawn_region", area)
    center = world["regions"][area]["center"]
    x = float(np.clip(center[0] + row[0] * ENTITY_OFFSET_SCALE, ORIGIN, -ORIGIN))
    z = float(np.clip(center[2] + row[2] * ENTITY_OFFSET_SCALE, ORIGIN, -ORIGIN))
    clearance = 0 if kind == "pine" else float(max(1.05 if key == "han-li" else 0, row[1] * 8))
    position = [x, height_at(world, [x, 0, z]) + clearance, z]
    velocity = row[3:6] * VELOCITY_SCALE
    speed = float(np.linalg.norm(velocity))
    phase = stated.get("phase", PHASES[int(np.argmax(row[11:ENTITY_BASE_SIZE]))])
    alive = stated.get("alive", bool(row[10] >= 0.5))
    if "phase" in stated:
        alive = phase != "dead"
    if key == "han-li":
        alive = True
    if not alive:
        phase = "dead"
    elif phase == "dead":
        phase = "idle"
    entity = {
        "kind": kind, "position": position, "region": region_at(world, position), "velocity": velocity.tolist(),
        "direction": (velocity / speed).tolist() if speed > 0.25 else [0.0, 0.0, -1.0],
        "injury": stated.get("injury", _ratio(row[9])),
        "alive": alive, "phase": phase,
        "phase_tick": max(0, round(float(row[ENTITY_BASE_SIZE] * 240))),
    }
    tail = row[ENTITY_BASE_SIZE + 1:]
    if key in STORY_ROLES:
        entity["role"] = key
    if kind == "pine":
        moisture = _ratio(tail[1])
        if conditions.get("wet_pines") is True:
            moisture = max(0.6, moisture)
        entity.update(height=float(max(1, tail[0] * 8)), moisture=stated.get("moisture", moisture),
                      heat=_ratio(tail[2]) * MAX_PINE_HEAT, fire=_ratio(tail[3]),
                      burning=stated.get("burning", bool(tail[4] >= 0.5)),
                      scorched=stated.get("scorched", bool(tail[5] >= 0.5)))
    elif key == "zi-ling":
        entity["veiled"] = stated.get("veiled", bool(tail[0] >= 0.5))
    elif kind in ("fire_crow", "fire_fox"):
        for index, (name, scale) in enumerate(FIRE_FIELDS):
            value, present = tail[2 * index:2 * index + 2]
            if present >= 0.5:
                amount = max(0.0, float(value * scale))
                entity[name] = round(amount) if name == "fire_duration_ticks" else amount
        for index, name in enumerate(FIRE_VECTORS):
            start = len(FIRE_FIELDS) * 2 + 4 * index
            if tail[start + 3] >= 0.5:
                scale = XZ_SCALE if name == "fire_aim" else 1
                entity[name] = (tail[start:start + 3] * scale).tolist()
    return entity


def decode_world(prediction, conditions, *, seed, spatial_constraints=True):
    terrain, regions = _make_terrain(prediction)
    world = {"schema_version": 1, "tick": 0, "layout_family": f"g-{seed}", "seed": seed,
             "terrain": terrain, "regions": regions, "weather": _decode_weather(prediction["weather"], conditions),
             "entities": {}}
    index = 0
    for key, kind in ENTITY_KINDS.items():
        end = index + ENTITY_SIZES[key]
        world["entities"][key] = _decode_entity(world, key, kind, prediction["entities"][index:end], conditions,
                                                 explicit_anchor=not spatial_constraints)
        index = end
    if spatial_constraints:
        if conditions.get("together") is True:
            for role in MEETING_ROLES:
                actor = world["entities"][role]
                if not actor["alive"]:
                    actor.update(alive=True, phase="idle")
        place_entities(world, conditions)
    world["world_id"] = f"g:{fingerprint(world)}"
    return world


@dataclass(frozen=True)
class Sample:
    world: dict
    conditions: dict


def stage2_samples(dataset, *, limit=None):
    manifest = loads((Path(dataset) / "manifest.json").read_text(encoding="utf-8"))
    samples = {"train": [], "dev": []}
    for row in manifest["layouts"]:
        split = samples[row["split"]]
        if limit is None or len(split) < limit:
            split.append(Sample(read_layout(dataset, row["id"])["initial"], row["conditions"]))
    return samples


def _sample_conditions(rng):
    conditions = {
        "ridge_side": rng.choice(tuple(DIRECTIONS)),
        "stream_direction": rng.choice(tuple(DIRECTIONS)),
        "spawn_region": rng.choice(REGIONS),
        "rain": {region: rng.choice((0.0, 0.0, 0.25, 0.55, 0.8)) for region in REGIONS},
    }
    conditions["recent_rain"] = {region: rain > 0 or rng.random() < 0.55 for region, rain in conditions["rain"].items()}
    mode = rng.randrange(10)
    if mode == 1:
        conditions["entities"] = {"zi-ling": {"region": rng.choice(REGIONS), "veiled": rng.choice((False, True))}}
    elif mode == 2:
        conditions["entities"] = {"fox-1": {"phase": rng.choice(("patrol", "charging", "casting")), "injury": rng.choice((0.0, 0.2, 0.4))}}
    elif mode == 3:
        conditions["entities"] = {"nangong-wan": {"region": rng.choice(REGIONS)}, "mo-jiao": {"alive": True}}
    elif mode == 4:
        conditions["entities"] = {"pine-1": {"scorched": rng.choice((False, True)), "moisture": rng.choice((0.15, 0.4, 0.8))}}
    elif mode == 5:
        conditions.update(together=True, entities={"mo-jiao": {"alive": True}})
    elif mode == 6:
        conditions.update(spawn_region="pine_valley", entering_valley=True, spawn_speed=rng.choice((8, 12, 18)))
    elif mode == 7:
        conditions["entities"] = {"zi-ling": {"stream_bank": rng.choice(("same", "opposite")), "veiled": True}}
    elif mode == 8:
        conditions["entities"] = {"nangong-wan": {"behind_ridge": True}, "mo-jiao": {"behind_ridge": True}}
    return conditions


def supplemental_samples(count, seed, *, split="train"):
    if split not in {"train", "dev"}:
        raise ValueError("补采集合只能是 train 或 dev")
    rng = Random(seed)
    start = 1 << (60 if split == "train" else 61)
    for index in range(count):
        family = f"genesis-{split}-{seed}-{index}"
        for attempt in range(50):
            conditions = _sample_conditions(rng)
            world = generate_layout(family, start + index * 50 + attempt, conditions)
            if not validate_layout(world, conditions):
                yield Sample(world, conditions)
                break
        else:
            raise ValueError(f"布局族 {family} 在 50 次内没有生成合法补采初态")
