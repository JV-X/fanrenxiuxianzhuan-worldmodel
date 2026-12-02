"""冻结考题与训练轨迹使用的显式初态和动作安排。"""

from copy import deepcopy
from math import cos, dist, hypot, pi, sin

from .layouts import generate_layout, height_at, region_at, validate_layout
from .simulator import TICK_RATE, run


def _raised(initial, point, clearance):
    x, _, z = point
    return [x, height_at(initial, point) + clearance, z]


def _above(point, delta):
    return [point[0], point[1] + delta, point[2]]


def _around(point, radius):
    for index in range(16):
        angle = index * pi / 8
        yield [point[0] + radius * cos(angle), point[1], point[2] + radius * sin(angle)]


def _place(initial, entity_id, position):
    initial["entities"][entity_id].update(position=position, region=region_at(initial, position))


def _free(initial, entity_id, location, separation=2.0):
    return all(dist(location, item["position"]) >= separation
               for key, item in initial["entities"].items() if key != entity_id)


def _nearby_candidates(initial, entity_id, center, radius, *, region=None, clearance=None, separation=2.0):
    for point in _around(center, radius):
        if not region_at(initial, point) or (region is not None and region_at(initial, point) != region):
            continue
        if clearance is not None:
            point = _raised(initial, point, clearance)
        if _free(initial, entity_id, point, separation):
            yield point


def _nearby(initial, entity_id, center, radius, **constraints):
    point = next(_nearby_candidates(initial, entity_id, center, radius, **constraints), None)
    if point is None:
        raise ValueError(f"无法安排 {entity_id} 的位置")
    return point


def _navigate(tick, destination, speed, *, entity="han-li", clearance=0.55):
    return {"tick": tick, "kind": "navigate", "entity": entity, "destination": list(destination),
            "speed": speed, "terrain_clearance": clearance}


def _look(tick, direction, fov, reach=21):
    return {"tick": tick, "kind": "look", "direction": list(direction), "fov": fov, "range": reach}


def _weather(tick, goal, region=None):
    action = {"tick": tick, "kind": "set_weather", "scope": "global" if region is None else "region", "goal": goal}
    if region is not None:
        action["region_id"] = region
    return action


def _cast(tick, target, effort, *, spell="sword_qi", direction=None):
    action = {"tick": tick, "kind": "cast", "target": target, "effort": effort, "spell": spell}
    if direction is not None:
        action["direction"] = direction
    return action


def _prepare_spell(initial, *, verify_target=False):
    player = initial["entities"]["han-li"]
    initial["entities"]["fox-1"].update(phase="charging", phase_tick=0)
    for point in _nearby_candidates(initial, "fox-1", player["position"], 5, region=player["region"], clearance=0.55):
        _place(initial, "fox-1", point)
        if not verify_target:
            return
        probe = run(initial, [_cast(1, "fox-1", "light")], 1, keep_ticks={0})
        if any(event["kind"] == "spell_hit" and event["details"]["target"] == "fox-1" for event in probe["events"]):
            return
    raise ValueError("找不到视线无阻的出剑对照位置")


def _prepare_trio(initial):
    entities = initial["entities"]
    player = entities["han-li"]["position"]
    visitor = _nearby(initial, "nangong-wan", player, 9, region="wetland", clearance=3.0)
    _place(initial, "nangong-wan", visitor)
    dragon = _nearby(initial, "mo-jiao", visitor, 2.4, region="wetland")
    _place(initial, "mo-jiao", dragon)
    witch = _nearby(initial, "zi-ling", initial["regions"]["ridge"]["center"], 8, region="ridge", clearance=2)
    _place(initial, "zi-ling", witch)


def _quiet_encounter(initial):
    for entity in initial["entities"].values():
        if entity["kind"] in {"fire_fox", "fire_crow"}:
            entity["fire_effort"] = 0.0


def _prepare_crow(initial):
    initial["entities"]["crow-1"].update(fire_duration_ticks=108, fire_effort=0.65, fire_radius=1.2,
                                         fire_reach=22.0)


def _prepare_pines(initial):
    entities = initial["entities"]
    center = initial["regions"]["pine_valley"]["center"]
    first, second, source = "pine-1", "pine-2", "fox-1"
    for point in _around(center, 5):
        sites = [_raised(initial, [point[0] + offset, 0, point[2]], 0) for offset in (0, 5, -5)]
        if any(region_at(initial, site) != "pine_valley" for site in sites):
            continue
        if any(not _free(initial, key, site, 1.3) for key, site in zip((first, second, source), sites)):
            continue
        if max(site[1] for site in sites) - min(site[1] for site in sites) > 1.3:
            continue
        for key, site in zip((first, second, source), sites):
            _place(initial, key, site)
        _place(initial, source, _above(sites[2], 0.55))
        _quiet_encounter(initial)
        entities[first]["moisture"] = 0.12
        entities[second]["moisture"] = 0.86
        entities[source].update(phase="charging", phase_tick=0, fire_duration_ticks=84,
                                fire_effort=2.0, fire_radius=1.8, fire_aim=_above(sites[1], 1.1))
        return
    raise ValueError("松谷缺少可安排两棵对照松木的连通地段")


def _prepare_company(initial, four_together):
    player = initial["entities"]["han-li"]["position"]
    for entity in ("mo-jiao", "nangong-wan", "zi-ling") if four_together else ("mo-jiao", "nangong-wan"):
        position = _nearby(initial, entity, player, 1.65, separation=1.0)
        _place(initial, entity, [position[0], max(player[1], height_at(initial, position) + 0.55), position[2]])
    _quiet_encounter(initial)


def _prepare_long(initial):
    fox = initial["entities"]["fox-1"]
    home = fox["position"]
    for center in (home, *_around(home, 4), initial["regions"]["pine_valley"]["center"]):
        if (not _free(initial, "fox-1", center) or
                any(region_at(initial, point) != "pine_valley" for point in (center, *_around(center, 3.2)))):
            continue
        center = _raised(initial, center, 0.55)
        points = []
        for point in list(_around(center, 2.0))[::4]:
            points.extend((_raised(initial, point, 0.55), center))
        _place(initial, "fox-1", center)
        fox.update(patrol_points=points, fire_reach=0.0)
        return
    raise ValueError("松谷缺少可供带伤灵兽连续巡航的位置")


def formal_initial(case, seed=None):
    initial = generate_layout(case["layout_family"], case["seed"] if seed is None else seed, case["genesis"])
    prepare = {"trio": _prepare_trio, "crow": _prepare_crow, "long": _prepare_long}
    profile = case["profile"]
    if profile in prepare:
        prepare[profile](initial)
    if profile == "spell":
        _prepare_spell(initial, verify_target=True)
    if profile in {"trio", "ziling"}:
        _quiet_encounter(initial)
    if profile == "ziling":
        initial["weather"]["pine_valley"].update(cloud=0.8, light=0.2)
    if profile == "fire":
        from .fire_scenario import prepare_fire
        prepare_fire(initial)
    errors = validate_layout(initial, case["genesis"])
    if errors:
        raise ValueError(f"{case['id']} 参考初态非法：{'、'.join(errors)}")
    return initial


def _crow_actions(initial, variant):
    player = initial["entities"]["han-li"]["position"]
    lane = _raised(initial, _nearby(initial, "han-li", player, 5, region="pine_valley"), 4)
    perch = _above(_nearby(initial, "crow-1", lane, 5, region="pine_valley"), 3.3)
    exit_point = _above(lane, 8)
    approach = lane if variant == "crow_cross" else exit_point
    return [
        _navigate(1, perch, 26, entity="crow-1", clearance=2.5),
        {"tick": 1, "kind": "aim_fire", "source": "crow-1", "aim": lane},
        _navigate(1, approach, 12),
        _navigate(96, exit_point, 22),
    ]


def _trio_actions(initial, variant):
    entities = initial["entities"]
    player = entities["han-li"]["position"]
    visitor = entities["nangong-wan"]["position"]
    dragon = entities["mo-jiao"]["position"]
    witch = entities["zi-ling"]["position"]
    prepared = (hypot(visitor[0] - dragon[0], visitor[2] - dragon[2]) <= 4 and abs(visitor[1] - dragon[1]) <= 2
                and dist(player, visitor) >= 6 and dist(player, witch) >= 6)
    actions = []
    if not prepared:
        visitor = _nearby(initial, "nangong-wan", player, 9, region="wetland", clearance=4.0)
        dragon = _nearby(initial, "mo-jiao", visitor, 2.4, region="wetland")
        actions = [
            _navigate(1, _above(player, 12), 40),
            _navigate(1, _above(visitor, 9), 30, entity="nangong-wan"),
            _navigate(1, _above(dragon, 9), 30, entity="mo-jiao"),
            _navigate(70, visitor, 15, entity="nangong-wan"),
            _navigate(70, dragon, 15, entity="mo-jiao"),
        ]
    if variant == "trio_far":
        return actions
    center = [(a + b) / 2 for a, b in zip(visitor, dragon, strict=True)]
    return [*actions, _navigate(25 if prepared else 100, center, 10)]


def _ziling_actions(initial, variant):
    player = initial["entities"]["han-li"]["position"]
    pine = initial["entities"]["pine-1"]["position"]
    landing = _nearby(initial, "zi-ling", pine, 2.6, region="pine_valley", clearance=1.3)
    destination = landing if variant == "ziling_near" else _above(player, 10)
    return [
        _navigate(1, landing, 55, entity="zi-ling"),
        _navigate(1, _above(player, 10), 25),
        _navigate(31, destination, 30),
    ]


def _visit_actions(initial, change, start, returned):
    home = initial["entities"]["han-li"]["position"]
    ridge = initial["regions"]["ridge"]["center"]
    high = max(max(row) for row in initial["terrain"]["heights"]) + 8
    ridge_station = [ridge[0], high, ridge[2]]
    return [
        _look(1, (0, 1, 0), 360, 120),
        _navigate(1, _above(home, 17), 42),
        _navigate(16, ridge_station, 46),
        _look(start, (0, 1, 0), 60),
        _weather(start + 1, change, "pine_valley"),
        _navigate(returned - 90, [home[0], high, home[2]], 46),
        _navigate(returned - 40, home, 38),
        _look(returned, (0, -1, 0), 360),
    ]


def formal_actions(case, initial, variant):
    if variant not in {branch["variant"] for branch in case["branches"]}:
        raise ValueError(f"未知考题分支：{variant}")
    if variant == "visit":
        return _visit_actions(initial, case["weather_change"], case["offscreen_start_tick"], case["return_tick"])
    if variant.startswith("crow_"):
        return _crow_actions(initial, variant)
    if variant.startswith("trio_"):
        return _trio_actions(initial, variant)
    if variant.startswith("ziling_"):
        return _ziling_actions(initial, variant)
    if variant.startswith("fire_"):
        from .fire_scenario import fire_actions
        return fire_actions(initial, variant)
    return training_actions(initial, variant, case["duration_ticks"])


def reference_case(case, initial=None):
    initial = formal_initial(case) if initial is None else initial
    keep_ticks = None
    if case["profile"] == "long":
        keep_ticks = set(case["check_ticks"]) | {95} | set(range(24, case["duration_ticks"], 24))
    return {
        branch["id"]: run(initial, formal_actions(case, initial, branch["variant"]), case["duration_ticks"],
                          keep_ticks=keep_ticks)
        for branch in case["branches"]
    }


def training_initial(initial, variants, duration_ticks):
    initial = deepcopy(initial)
    entities = initial["entities"]
    player = entities["han-li"]
    if "light" in variants or "heavy" in variants:
        _prepare_spell(initial)
    if "ordinary_death" in variants or "resummon" in variants:
        position = _nearby(initial, "mo-jiao", player["position"], 7, region=player["region"])
        _place(initial, "mo-jiao", position)
        entities["mo-jiao"]["injury"] = 0.92
    if "fire_cross" in variants or "fire_avoid" in variants:
        fox = entities["fox-1"]
        fox.update(phase="charging", phase_tick=0, fire_aim=list(player["position"]), fire_radius=1.1,
                   fire_duration_ticks=72, fire_effort=0.52)
        _place(initial, "fox-1", _nearby(initial, "fox-1", player["position"], 6,
                                       region=player["region"], clearance=0.55))
    if "long_rain" in variants or "long_dry" in variants:
        _prepare_long(initial)
    if "paired_pines" in variants or "no_tree_contact" in variants:
        _prepare_pines(initial)
    if "initial_together" in variants or "four_together" in variants:
        _prepare_company(initial, "four_together" in variants)
    return initial


def training_actions(initial, variant, duration_ticks):
    entities = initial["entities"]
    player = entities["han-li"]
    region = player["region"]
    if variant in {"wait", "paired_pines", "initial_together", "four_together"}:
        actions = []
    elif variant in {"light", "heavy"}:
        actions = [_cast(1, "fox-1", variant)]
    elif variant == "miss":
        actions = [_cast(1, "fox-1", "heavy", direction=[0, 1, 0])]
    elif variant == "active_lightning":
        target = min((key for key in entities if entities[key]["kind"] == "pine"),
                     key=lambda key: dist(player["position"], entities[key]["position"]))
        actions = [_cast(1, target, 0.9, spell="lightning")]
    elif variant in {"weather_local", "weather_global", "weather_storm"}:
        actions = [_weather(1, "storm" if variant.endswith("storm") else "rain",
                            None if variant.endswith("global") else region)]
    elif variant == "weather_clear":
        actions = [_weather(2, "clear", region)]
    elif variant in {"summon", "summon_reverse"}:
        roles = ["nangong-wan", "mo-jiao"]
        if variant == "summon_reverse":
            roles.reverse()
        actions = [{"tick": tick, "kind": "summon", "target": role} for tick, role in zip((2, 32), roles)]
    elif variant == "veil":
        witch = entities["zi-ling"]["position"]
        actions = [_navigate(1, _above(witch, 12), 20), _navigate(90, witch, 12)]
    elif variant in {"ordinary_death", "resummon"}:
        actions = [_cast(1, "mo-jiao", 1.0, spell="lightning")]
        if variant == "resummon":
            actions.append({"tick": 25, "kind": "summon", "target": "mo-jiao"})
    elif variant in {"fire_cross", "fire_avoid"}:
        position = player["position"]
        if variant == "fire_avoid":
            actions = [_navigate(1, _above(position, 9), 15)]
        else:
            actions = [_navigate(94, _above(position, 9), 15)]
    elif variant == "no_tree_contact":
        actions = [{"tick": 1, "kind": "aim_fire", "source": "fox-1", "direction": [-1, 0, 0]}]
    elif variant == "encounter_return":
        position = player["position"]
        actions = [
            _navigate(2, _above(position, 27), 18), _navigate(80, position, 18),
            {"tick": 134, "kind": "summon", "target": "mo-jiao"},
        ]
    elif variant in {"long_rain", "long_dry"}:
        actions = _visit_actions(initial, "rain" if variant.endswith("rain") else "clear", 96, duration_ticks - 95)
    else:
        raise ValueError(f"未知训练分支：{variant}")
    return [action for action in actions if 1 <= action["tick"] <= duration_ticks]
