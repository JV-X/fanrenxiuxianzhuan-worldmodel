"""在 G 生成的地形上解码可选的动态场景约束。"""

from collections.abc import Mapping
from copy import deepcopy
from math import ceil, dist, floor, hypot

from stage2.actions import EFFORTS, _ground_limit, _ray_entry, _target_body
from stage2.fire_scenario import prepare_fire
from stage2.layouts import WET_PINE_MOISTURE, _bank_side, _behind_ridge, _grid_position, _region_points, region_at, validate_layout
from stage2.scenarios import _above, _crow_actions, _free, _nearby_candidates, _place, _quiet_encounter, _ziling_actions
from stage2.simulator import TICK_RATE, fingerprint

from .data import normalize_conditions


_DEFAULTS = {
    "sword_qi": {"entities": {"fox-1": {"alive": True, "phase": "charging"}}},
    "crow_fire_lane": {"spawn_region": "pine_valley", "rain": 0.0, "recent_rain": True, "entities": {
        "han-li": {"injury": 0.25}, "crow-1": {"region": "ridge", "alive": True, "phase": "charging"},
    }},
    "fox_fire_boundary": {"spawn_region": "ridge", "rain": {"pine_valley": 0.65, "wetland": 0.0, "ridge": 0.0},
                          "entities": {"fox-1": {"alive": True, "phase": "charging"},
                                       "pine-1": {"alive": True, "moisture": 0.12, "burning": False},
                                       "pine-2": {"alive": True, "moisture": 0.75, "burning": False}}},
    "mo_jiao_encounter": {"spawn_region": "wetland", "rain": {"wetland": 0.5}, "entities": {
        "nangong-wan": {"alive": True, "region": "wetland"}, "mo-jiao": {"alive": True, "region": "wetland"},
    }},
    "zi_ling_encounter": {"spawn_region": "pine_valley", "rain": {"pine_valley": 0.0},
                          "recent_rain": {"pine_valley": True}, "entities": {
        "zi-ling": {"alive": True, "region": "ridge", "veiled": True},
        "pine-1": {"alive": True, "region": "pine_valley", "moisture": 0.75, "burning": False},
    }},
}


class SceneUnavailable(ValueError):
    """当前生成候选无法满足场景空间约束。"""


def split_scene_conditions(conditions):
    """从静态模型输入中取出场景名，并保留用户明示的静态字段。"""
    explicit = normalize_conditions(conditions)
    scene = explicit.pop("scene", None)
    if scene is None:
        return None, explicit
    if not isinstance(scene, str) or scene not in _DEFAULTS:
        raise ValueError(f"未知的创世场景：{scene!r}")
    result = deepcopy(_DEFAULTS[scene])
    entities = explicit.pop("entities", {})
    if not isinstance(entities, Mapping) or any(not isinstance(fields, Mapping) for fields in entities.values()):
        raise ValueError("场景的 entities 及实体条件须为 JSON 对象")
    for entity, fields in entities.items():
        defaults = result["entities"].setdefault(entity, {})
        if defaults.get("alive") and (fields.get("alive") is False or fields.get("phase") == "dead"):
            raise ValueError(f"场景 {scene} 要求 {entity} 存活")
        defaults.update(fields)
    for name, value in explicit.items():
        if isinstance(value, Mapping) and isinstance(result.get(name), dict):
            result[name].update(value)
        else:
            result[name] = value
    return scene, result


def _can_hit_fox(world):
    entities = world["entities"]
    origin = _above(entities["han-li"]["position"], 0.42)
    target = _target_body(entities["fox-1"])[0]
    direction = tuple(right - left for left, right in zip(origin, target, strict=True))
    distance = hypot(*direction)
    if not distance:
        return False
    heading = tuple(axis / distance for axis in direction)
    entries = [(entry, key) for key, actor in entities.items()
               if key != "han-li" and actor["alive"] and actor.get("present", True)
               and (entry := _ray_entry(origin, heading, actor, 0.0)) is not None]
    if not entries:
        return False
    entry, first = min(entries)
    reach = 12.0 + EFFORTS["light"] * 8.0
    return first == "fox-1" and entry <= reach and _ground_limit(world, origin, heading, entry) >= entry


def _sword(world, conditions):
    player, fox = (world["entities"][key] for key in ("han-li", "fox-1"))
    injury = fox["injury"]
    heavy_damage = 0.32 * EFFORTS["heavy"] * (1.0 - 0.25 * injury)
    if fox["phase"] != "charging" or injury + heavy_damage >= 1.0:
        raise SceneUnavailable("剑气场景需要可承受轻重两次对照攻击的蓄火灵狐")
    fox["phase_tick"] = 0
    if _can_hit_fox(world):
        return
    region = conditions["entities"]["fox-1"].get("region")
    for radius in (5, 4, 7, 9, 3):
        for point in _nearby_candidates(world, "fox-1", player["position"], radius, region=region, clearance=0.55):
            _place(world, "fox-1", point)
            if _can_hit_fox(world):
                return
    raise SceneUnavailable("当前地形上找不到能直视且没有实体遮挡的灵狐位置")


def _crow(world, _conditions):
    crow = world["entities"]["crow-1"]
    if world["entities"]["han-li"]["region"] != "pine_valley":
        raise SceneUnavailable("离火鸦穿火场景需要韩立从松谷进入火道")
    if crow["phase"] != "charging" or crow["region"] != "ridge":
        raise SceneUnavailable("离火鸦穿火场景需要山脊上的蓄火离火鸦")
    try:
        _crow_actions(world, "crow_cross")
    except ValueError as error:
        raise SceneUnavailable(f"无法布置离火鸦的越岭火道：{error}") from error
    crow.update(phase_tick=0, fire_duration_ticks=108, fire_effort=0.65,
                fire_radius=1.2, fire_reach=22.0)
    for key in ("fire_direction", "fire_aim"):
        crow.pop(key, None)


def _fox_boundary(world, conditions):
    ids = ("fox-1", "pine-1", "pine-2")
    source, dry, wet = (world["entities"][key] for key in ids)
    rain = world["weather"]
    if (rain["pine_valley"]["rain"] < 0.1 or all(rain[region]["rain"] > 0 for region in ("ridge", "wetland"))
            or source["phase"] != "charging" or dry["moisture"] > 0.3 or wet["moisture"] < WET_PINE_MOISTURE
            or any(tree["burning"] for tree in (dry, wet))):
        raise SceneUnavailable("狐火跨雨区需要无雨边界、蓄火灵狐和两棵未起火的干湿松木")
    required = [conditions["entities"][key].get("region") for key in ids]

    def accept_positions(fox, dry, wet):
        regions = [region_at(world, point) for point in (fox, dry, wet)]
        return rain[regions[1]]["rain"] == 0 and all(
            expected is None or actual == expected for expected, actual in zip(required, regions, strict=True))

    try:
        prepare_fire(world, accept_positions=accept_positions)
    except ValueError as error:
        raise SceneUnavailable(str(error)) from error
    source["fire_effort"] = 1.75
    for tree in (dry, wet):
        tree.update(heat=0.0, fire=0.0)


def _player_at_rest(world, conditions):
    if not conditions.get("spawn_speed") and conditions.get("entering_valley") is None:
        world["entities"]["han-li"]["velocity"] = [0.0, 0.0, 0.0]


def _role_constraints(world, key, point, conditions):
    fields = conditions["entities"].get(key, {})
    if "stream_bank" in fields:
        terrain, player = world["terrain"], world["entities"]["han-li"]["position"]
        relation = _bank_side(terrain, player) * _bank_side(terrain, point)
        if relation != (1 if fields["stream_bank"] == "same" else -1):
            return False
    return "behind_ridge" not in fields or _behind_ridge(world, point) == fields["behind_ridge"]


def _isolated(world, key, default_region, anchors, conditions):
    region = conditions["entities"].get(key, {}).get("region", default_region)
    candidates = (_above(point, 1.0) for point in _region_points(world["terrain"], region))
    point = max((point for point in candidates if _free(world, key, point) and _role_constraints(world, key, point, conditions)),
                default=None,
                key=lambda point: min(dist(point, anchor) for anchor in anchors))
    if point is None or min(dist(point, anchor) for anchor in anchors) < 8:
        raise SceneUnavailable(f"场景没有可隔开非目标角色 {key} 的空间")
    _place(world, key, point)


def _approach_in_wetland(world, player, visitor, dragon):
    destination = [(a + b) / 2 for a, b in zip(visitor, dragon, strict=True)]
    start, end = (_grid_position(world["terrain"], point) for point in (player, destination))
    cuts = {0., 1.}
    for a, b in zip(start, end, strict=True):
        if a != b:
            lo, hi = sorted((a, b))
            cuts.update((cell + .5 - a) / (b - a) for cell in range(floor(lo + .5), floor(hi + .5)))
    edges = sorted(cuts)
    samples = (*edges, *((a + b) / 2 for a, b in zip(edges, edges[1:])))
    return all(region_at(world, [(1 - t) * a + t * b for a, b in zip(player, destination, strict=True)]) == "wetland"
               for t in samples)


def _trio(world, conditions):
    entities = world["entities"]
    if world["weather"]["wetland"]["rain"] <= 0 or any(
            entities[key]["region"] != "wetland" for key in ("han-li", "nangong-wan", "mo-jiao")):
        raise SceneUnavailable("墨蛟相遇场景需要韩立、南宫婉和墨蛟均在下雨的溪潭")
    if entities["mo-jiao"]["injury"] >= 1.0:
        raise SceneUnavailable("墨蛟的初始伤势会使其在相遇前死亡")
    player = entities["han-li"]["position"]
    for radius in (9, 8, 7, 10):
        for visitor in _nearby_candidates(world, "nangong-wan", player, radius, region="wetland", clearance=3):
            if not _role_constraints(world, "nangong-wan", visitor, conditions):
                continue
            _place(world, "nangong-wan", visitor)
            dragon = next((point for point in _nearby_candidates(world, "mo-jiao", visitor, 2.4, region="wetland")
                           if _role_constraints(world, "mo-jiao", point, conditions)
                           and _approach_in_wetland(world, player, visitor, point)), None)
            if dragon is not None:
                _place(world, "mo-jiao", dragon)
                _isolated(world, "zi-ling", "ridge", (player, visitor, dragon), conditions)
                _player_at_rest(world, conditions)
                _quiet_encounter(world)
                return
    raise SceneUnavailable("溪潭缺少与韩立出生点分开的双角色相遇位置")


def _ziling(world, conditions):
    entities = world["entities"]
    pine = entities["pine-1"]
    if (pine["moisture"] < WET_PINE_MOISTURE or pine["burning"]
            or entities["zi-ling"]["region"] != "ridge" or not entities["zi-ling"]["veiled"]):
        raise SceneUnavailable("紫灵相遇场景需要山脊上仍戴面纱的紫灵和未起火的湿松")
    if entities["mo-jiao"]["alive"] and entities["mo-jiao"]["injury"] >= 1.0:
        raise SceneUnavailable("墨蛟的初始伤势会在紫灵场景中触发额外死亡")
    _isolated(world, "mo-jiao", "wetland", (entities["nangong-wan"]["position"], pine["position"]), conditions)
    try:
        visitor, rise, meeting = _ziling_actions(world, "ziling_near")
    except ValueError as error:
        raise SceneUnavailable(f"湿松旁没有紫灵的可用相遇位置：{error}") from error
    weather = world["weather"][pine["region"]]
    if weather["rain"] <= 0:
        arrival_tick = max(route["tick"] + ceil(TICK_RATE * dist(start, route["destination"]) / route["speed"])
                           for start, route in ((entities["zi-ling"]["position"], visitor),
                                                (rise["destination"], meeting)))
        # 按已排定的路程估计到场时间，用静态天气计算需要保留的湿度余量。
        drying_rate = 0.002 + 0.006 * weather["light"] + 0.002 * hypot(*weather["wind"])
        if pine["moisture"] - drying_rate * (arrival_tick / TICK_RATE) < WET_PINE_MOISTURE:
            raise SceneUnavailable("紫灵到场前松木会失去所需湿度，请提高初始湿度")
    pine.update(heat=0.0, fire=0.0)
    _quiet_encounter(world)


_BUILDERS = {"sword_qi": _sword, "crow_fire_lane": _crow, "fox_fire_boundary": _fox_boundary,
             "mo_jiao_encounter": _trio, "zi_ling_encounter": _ziling}


def apply_scene(world, scene, conditions):
    _BUILDERS[scene](world, conditions)
    errors = validate_layout(world, conditions)
    if errors:
        raise SceneUnavailable(f"场景 {scene} 的初态冲突：{'、'.join(errors)}")
    world.pop("world_id", None)
    world["world_id"] = f"g:{fingerprint(world)}"
    return world
