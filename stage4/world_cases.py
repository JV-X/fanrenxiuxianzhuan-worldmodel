"""为动态模型 F 构造可独立重放的开发场景与动作分支。"""

from functools import partial
from math import ceil, cos, pi, sin
from random import Random

from stage2.layouts import REGION_NAMES, generate_layout, height_at, region_at, validate_layout
from stage2.scenarios import (
    _above, _cast, _free, _look, _navigate, _nearby, _place, _prepare_long, _prepare_pines,
    _quiet_encounter, _visit_actions, _weather,
)
from stage2.simulator import TICK_RATE, run


_SPLITS = {"train": 0, "dev": 1, "demo": 2}
_SEED_BLOCK = 1 << 48
_DRY = {"rain": 0.0, "recent_rain": False, "wet_pines": False}
_PLAYER = "han-li"
_FOX = "fox-1"
_PINES = ("pine-1", "pine-2")
_VISITOR = "nangong-wan"
_DRAGON = "mo-jiao"
_WITCH = "zi-ling"
_OFFSCREEN_SECONDS = (30, 120, 300)


def _case(initial, group, branches, seconds, *, marks=(), check_ticks=()):
    duration = seconds * TICK_RATE
    return {
        "group": group, "initial": initial, "branches": branches, "duration_ticks": duration,
        "marks": list(marks), "check_ticks": sorted({0, duration, *check_ticks}),
    }


def _fire_steering(tick, distance, speed, ax, az):
    horizontal = {"tick": tick, "kind": "steer", "strafe": -az * speed / 24, "throttle": -ax * speed / 24}
    over = {"tick": tick + 11, "kind": "steer", "lift": 0, "strafe": -az * 7 / 24, "throttle": -ax * 7 / 24}
    return {
        "stop": [dict(horizontal), {"tick": tick + ceil(distance * TICK_RATE / speed) + 1,
                                    "kind": "steer", "brake": True}],
        "through": [dict(horizontal), {"tick": tick + ceil(2 * distance * TICK_RATE / speed) + 3,
                                       "kind": "steer", "brake": True}],
        "avoid": [{"tick": tick, "kind": "steer", "lift": 1}, over,
                  {"tick": over["tick"] + ceil(2 * distance * TICK_RATE / 7) + 4, "kind": "steer", "brake": True}],
    }


def _fire_branches(initial, rng, steering):
    player = initial["entities"][_PLAYER]
    center = player["position"]
    angle = rng.uniform(0, 2 * pi)
    approach = rng.uniform(3.2, 3.7)
    radius = rng.uniform(1.52, 1.71)
    speed = rng.uniform(4.0, 4.5)
    start_tick = rng.randint(8, 12)
    phase_tick = rng.randint(8, 12)
    for direction in range(16):
        heading = angle + direction * pi / 8
        ax, az = cos(heading), sin(heading)
        x, _, z = center
        cross = [[x - az * offset, 0, z + ax * offset]
                 for offset in (-approach, -approach / 2, 0, approach / 2, approach)]
        beam = [[x + ax * offset, 0, z + az * offset] for offset in (-4.0, -2.0, 0.0, 2.0, 4.0)]
        if any(region_at(initial, point) != player["region"] for point in (*cross, *beam)):
            continue
        height = max(height_at(initial, point) for point in (*cross, *beam)) + 1.24
        start, stop, finish = ([cross[index][0], height, cross[index][2]] for index in (0, 2, 4))
        source = [beam[0][0], height - 0.45, beam[0][2]]
        if not _free(initial, _PLAYER, start, 1.15) or not _free(initial, _FOX, source, 1.15):
            continue
        _place(initial, _PLAYER, start)
        _place(initial, _FOX, source)
        x0, z0 = initial["terrain"]["origin_xz"]
        spacing = initial["terrain"]["spacing"]
        x1, z1 = x0 + spacing * (len(initial["terrain"]["heights"][0]) - 1), z0 + spacing * (len(initial["terrain"]["heights"]) - 1)
        retreat = max(([x, 0, z] for x in (x0, x1) for z in (z0, z1)),
                      key=lambda point: (source[0] - point[0]) ** 2 + (source[2] - point[2]) ** 2)
        retreat[1] = height_at(initial, retreat) + 0.55
        initial["entities"][_FOX].update(
            phase="charging", phase_tick=phase_tick, fire_direction=[ax, 0.0, az],
            fire_reach=8.3, fire_radius=radius, fire_effort=rng.uniform(0.57, 0.64),
            fire_duration_ticks=rng.randint(67, 75), patrol_points=[retreat],
        )
        if steering:
            return _fire_steering(start_tick, approach, speed, ax, az)
        return {
            "stop": [_navigate(start_tick, stop, speed)],
            "through": [_navigate(start_tick, finish, speed)],
            "avoid": [_navigate(start_tick, _above(start, 3.8), 12),
                      _navigate(start_tick + 10, _above(finish, 3.8), 7)],
        }
    raise ValueError("附近缺少可以横穿、停留或抬升绕开的狐火位置")


def _fire(initial, rng, *, steering=False):
    _quiet_encounter(initial)
    branches = _fire_branches(initial, rng, steering)
    case = _case(initial, "fire", branches, 10, marks=(_PLAYER, _FOX), check_ticks=(24, 48, 72, 96, 120, 240))
    injuries, contacts, lifetimes = [], [], []
    end_tick = 120
    for actions in branches.values():
        trace = run(initial, actions, end_tick, keep_ticks={end_tick})
        events = [event for event in trace["events"] if event["details"].get("source") == _FOX]
        begins = [event["tick"] for event in events if event["kind"] == "fire_contact"]
        ends = [event["tick"] for event in events if event["kind"] == "fire_contact_ended"]
        contacts.append(sum(end - begin for begin, end in zip(begins, ends, strict=True)))
        injuries.append(trace["snapshots"][-1]["entities"][_PLAYER]["injury"])
        lifetimes.append([(event["kind"], event["tick"]) for event in events
                          if event["kind"] in {"fire_started", "fire_ended"}])
    if (not (contacts[0] > contacts[1] > contacts[2] == 0 and injuries[0] > injuries[1] > injuries[2])
            or lifetimes[0] != lifetimes[1] or lifetimes[0] != lifetimes[2]
            or [kind for kind, _ in lifetimes[0]] != ["fire_started", "fire_ended"]):
        raise ValueError("参考推演未形成狐火接触步数、伤势和火流起止对照")
    return {**case, "control": "steer" if steering else "navigate"}


def _weather_case(initial, rng, *, expanded=False):
    _quiet_encounter(initial)
    region = initial["entities"][_PLAYER]["region"]
    first = rng.randint(3, 12)
    stop = rng.randint(84, 108)
    local = _weather(first, "rain", region)
    branches = {
        "stop": [], "local": [dict(local)], "global": [_weather(first, "rain")],
        "stop_rain": [dict(local), _weather(stop, "stop_rain", region)],
    }
    if expanded:
        branches.update(local_late=[dict(local)], local=[_weather(1, "rain", region)],
                        global_early=[_weather(1, "rain")],
                        stop_early=[_weather(1, "stop_rain", region)],
                        retarget=[_weather(1, "rain", region), _weather(12, "stop_rain", region),
                                  _weather(20, "storm", region)])
    return _case(initial, "weather", branches, 9, marks=_PINES,
                 check_ticks=({1, 24, 32, first, 48, stop - 1, stop, 144} if expanded
                              else (first, 48, stop - 1, stop, 144)))


def _trees(initial, _rng):
    _prepare_pines(initial)
    entities = initial["entities"]
    source = entities[_FOX]
    x, _, z = source["position"]
    aim_x, _, aim_z = source["fire_aim"]
    branches = {
        "heated": [],
        "away": [{"tick": 5, "kind": "aim_fire", "source": _FOX, "direction": [x - aim_x, 0, z - aim_z]}],
    }
    case = _case(initial, "trees", branches, 6, marks=(_FOX, *_PINES), check_ticks=(36, 72, 108))
    for branch, actions in branches.items():
        duration = case["duration_ticks"]
        trace = run(initial, actions, duration, keep_ticks={72})
        ignitions = [event["details"]["target"] for event in trace["events"] if event["kind"] == "pine_ignited"]
        if ignitions != (["pine-1"] if branch == "heated" else []):
            raise ValueError("参考推演未形成干松引燃、湿松未引燃的对照")
        if branch == "heated" and not all(
                trace["snapshots"][-1]["entities"][target]["fire_exposure"] > 0 for target in _PINES):
            raise ValueError("参考火流未同时接触干松和湿松")
    return case


def _summon(tick, actor):
    return {"tick": tick, "kind": "summon", "target": actor}


def _summon_case(initial, rng):
    _quiet_encounter(initial)
    entities = initial["entities"]
    home = entities[_PLAYER]["position"]
    entities[_VISITOR]["injury"] = rng.uniform(0.09, 0.29)
    entities[_DRAGON]["injury"] = rng.uniform(0.75, 0.92)
    first, second = rng.randint(2, 8), rng.randint(42, 50)
    lift = _navigate(16, _above(home, 8), 16)
    branches = {
        "forward": [_summon(first, _VISITOR), dict(lift), _summon(second, _DRAGON)],
        "reverse": [_summon(first, _DRAGON), dict(lift), _summon(second, _VISITOR)],
        "reject": [_summon(first, _DRAGON), _cast(13, _DRAGON, 1, spell="lightning"), _summon(second, _DRAGON)],
        "stop": [],
    }
    case = _case(initial, "summon", branches, 4, marks=(_PLAYER, _VISITOR, _DRAGON),
                 check_ticks=(first, 13, second, 72))
    expected = {
        "forward": [("summon_arrival", _VISITOR, None), ("summon_arrival", _DRAGON, None)],
        "reverse": [("summon_arrival", _DRAGON, None), ("summon_arrival", _VISITOR, None)],
        "reject": [("summon_arrival", _DRAGON, None), ("entity_death", _DRAGON, "ordinary"),
                   ("summon_rejected", _DRAGON, "dead")],
        "stop": [],
    }
    for branch, actions in branches.items():
        trace = run(initial, actions, case["duration_ticks"], keep_ticks={0})
        signature = [(event["kind"], event["details"].get("target_id"),
                      event["details"].get("reason", event["details"].get("death_cause")))
                     for event in trace["events"] if event["kind"] in {"summon_arrival", "summon_rejected", "entity_death"}]
        if signature != expected[branch]:
            raise ValueError(f"召唤分支 {branch} 的到场或拒召不符合参考预期")
    return case


def _approach(home, meeting, *, near):
    destination = meeting if near else _above(meeting, 7)
    return [
        _navigate(2, _above(home, 7), 15),
        _navigate(23, destination, 12),
        _navigate(68, _above(meeting, 13), 16),
        _look(69, (0, 1, 0), 55),
        _navigate(108, destination, 16),
        _look(135, (0, -1, 0), 360),
    ]


def _encounter(initial, rng):
    _quiet_encounter(initial)
    player = initial["entities"][_PLAYER]
    home = player["position"]
    region = player["region"]
    visitor = _nearby(initial, _VISITOR, home, rng.uniform(7.2, 9.2), region=region, clearance=2.5)
    _place(initial, _VISITOR, visitor)
    dragon = _nearby(initial, _DRAGON, visitor, rng.uniform(2.0, 3.4), region=region, clearance=2.5)
    meeting = [(first + second) / 2 for first, second in zip(visitor, dragon, strict=True)]
    height = max(height_at(initial, point) for point in (visitor, dragon, meeting)) + 1.15
    for point in (visitor, dragon, meeting):
        point[1] = height
    _place(initial, _DRAGON, dragon)
    branches = {branch: [*_approach(home, meeting, near=branch == "near"), _summon(150, _DRAGON)]
                for branch in ("near", "far")}
    case = _case(initial, "encounter", branches, 7, marks=(_PLAYER, _VISITOR, _DRAGON),
                 check_ticks=(22, 60, 90, 136, 150))
    for branch, actions in branches.items():
        trace = run(initial, actions, case["duration_ticks"], keep_ticks={case["duration_ticks"]})
        special = [event["tick"] for event in trace["events"] if event["kind"] == "mo_jiao_encounter"]
        dragon_state = trace["snapshots"][-1]["entities"][_DRAGON]
        if branch == "near":
            if len(special) != 1 or not 23 <= special[0] < 68 or dragon_state.get("death_tick") != special[0]:
                raise ValueError("靠近分支未在回访前完成唯一一次相遇")
        elif special or not dragon_state["alive"]:
            raise ValueError("高空对照分支出现了意外的墨蛟死亡")
    return case


def _veil(initial, rng):
    _quiet_encounter(initial)
    player = initial["entities"][_PLAYER]
    home = player["position"]
    site = _nearby(initial, _WITCH, home, rng.uniform(7.0, 9.0), region=player["region"], clearance=2)
    _place(initial, _WITCH, site)
    branches = {branch: _approach(home, site, near=branch == "near") for branch in ("near", "far")}
    case = _case(initial, "veil", branches, 7, marks=(_PLAYER, _WITCH), check_ticks=(22, 60, 90, 136))
    for branch, actions in branches.items():
        trace = run(initial, actions, case["duration_ticks"], keep_ticks={0})
        unveil = [event["tick"] for event in trace["events"] if event["kind"] == "veil_removed"]
        if (branch == "near" and (len(unveil) != 1 or not 23 <= unveil[0] < 68)) or (branch == "far" and unveil):
            raise ValueError(f"紫灵分支 {branch} 缺少预期的面纱变化")
    return case


def _long(initial, rng, seconds):
    _quiet_encounter(initial)
    _prepare_long(initial)
    initial["entities"][_FOX]["injury"] = rng.uniform(0.45, 0.63)
    initial["entities"]["pine-1"].update(scorched=True, moisture=rng.uniform(0.68, 0.82))
    start = 4 * TICK_RATE
    returned = start + seconds * TICK_RATE
    branches = {branch: _visit_actions(initial, goal, start, returned)
                for branch, goal in (("rain", "rain"), ("dry", "clear"))}
    case = _case(initial, "long", branches, seconds + 8, marks=("pine-1", _FOX),
                 check_ticks=(1, start, start + TICK_RATE, start + seconds // 2 * TICK_RATE,
                              returned - TICK_RATE, returned))
    marks = set(case["marks"])
    trace = run(initial, branches["rain"], case["duration_ticks"], keep_ticks={0})
    visible = trace["visibility"]
    if (not all(marks.issubset(visible[tick]["visible_ids"]) for tick in (1, start - 1, returned))
            or any(marks.intersection(frame["visible_ids"]) for frame in visible[start:returned])):
        raise ValueError("未满足标记实体持续离屏与同时回到视野的要求")
    return {**case, "offscreen_seconds": seconds, "offscreen_start_tick": start, "return_tick": returned}


def world_cases(split, count, seed, *, include_long=False, expanded=False):
    """每种场景独立生成 count 个初态，训练、调参与展示使用不同布局族。"""
    if split not in _SPLITS:
        raise ValueError(f"未知世界案例用途：{split!r}")
    if type(count) is not int or count < 0:
        raise ValueError("每组世界案例数量须为非负整数")

    groups = [("fire", _fire), ("weather", _weather_case), ("trees", _trees),
              ("summon", _summon_case), ("encounter", _encounter), ("veil", _veil)]
    if include_long:
        groups.extend((f"long-{seconds}", partial(_long, seconds=seconds)) for seconds in _OFFSCREEN_SECONDS)
    for family_group, build in groups:
        family = f"stage4-world-{split}-{family_group}"
        for index in range(count):
            case_id = f"{family}-{seed}-{index:04d}"
            rng = Random(case_id)
            reason = ""
            for _ in range(24):
                layout_seed = -1 - _SPLITS[split] * _SEED_BLOCK - rng.randrange(_SEED_BLOCK)
                conditions = (_DRY | {"spawn_region": rng.choice(tuple(REGION_NAMES))}
                              if family_group == "weather" else _DRY)
                if family_group == "weather" and expanded:
                    region = tuple(REGION_NAMES)[index % len(REGION_NAMES)]
                    profile = index // len(REGION_NAMES) % 4
                    conditions = _DRY | {"spawn_region": region, "rain": (0., 0., .23, .72)[profile],
                                         "recent_rain": profile > 0, "wet_pines": profile > 0}
                initial = generate_layout(family, layout_seed, conditions)
                try:
                    if family_group == "fire":
                        case = _fire(initial, rng, steering=bool(index % 2))
                    elif family_group == "weather":
                        case = build(initial, rng, expanded=expanded)
                    else:
                        case = build(initial, rng)
                except ValueError as error:
                    reason = str(error)
                    continue
                errors = validate_layout(initial)
                if errors:
                    reason = "、".join(errors)
                    continue
                yield {"id": case_id, **case}
                break
            else:
                raise ValueError(f"无法生成可重放的世界案例 {case_id}：{reason}")
