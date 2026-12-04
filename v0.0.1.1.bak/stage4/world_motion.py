"""用离线转移拟合御剑惯性、灵兽巡航与阶段计时。"""

from collections import defaultdict
from math import ceil, hypot, isfinite

import numpy as np

from stage2.actions import BEAST_KINDS, CROW_KINDS, STEERING_AXES, ZERO, _bounds, _patrol_points
from stage2.encounters import _find_role
from stage2.layouts import generate_layout, height_at, region_at
from stage2.simulator import TICK_RATE

from .world_control import flight_target


_DEFAULT_MOTION = {
    "player.cruise_acceleration": 36.0,
    "player.boost_acceleration": 55.0,
    "player.brake_acceleration": 108.0,
    "player.cruise_speed": 24.0,
    "player.cruise_injury": 0.40,
    "player.boost_speed": 72.0,
    "player.boost_injury": 0.40,
    "fox.patrol_speed": 1.75,
    "fox.patrol_injury": 0.45,
    "fox.healing": 0.011,
    "fox.charging_ticks": 30.0,
    "fox.casting_ticks": 120.0,
    "fox.recovery_ticks": 34.0,
    "crow.patrol_speed": 3.8,
    "crow.patrol_injury": 0.45,
    "crow.healing": 0.017,
    "crow.charging_ticks": 18.0,
    "crow.casting_ticks": 76.0,
    "crow.recovery_ticks": 27.0,
}
MOTION_PARAMETER_NAMES = tuple(_DEFAULT_MOTION)
_SPEED_NAMES = tuple(name for name in MOTION_PARAMETER_NAMES if name.endswith("_speed"))
_TIMED_PHASES = {"charging": ("casting", "charging_ticks"),
                 "casting": ("recovering", "casting_ticks"),
                 "recovering": ("patrol", "recovery_ticks")}


def motion_calibration_cases(*, count=6):
    """为训练补足有伤巡航以及三种操纵档位的高空轨迹。"""
    family = "stage4-world-train-motion"
    for index in range(count):
        seed = (1 << 55) + index
        injury = 0.12 + 0.08 * (index % 6)
        entities = {
            "han-li": {"injury": injury if index % 2 else 0.0},
            "fox-1": {"injury": injury, "fire_effort": 0.0},
            "fox-2": {"injury": 0.0, "fire_effort": 0.0},
            "crow-1": {"injury": 0.0, "fire_effort": 0.0},
            "crow-2": {"injury": injury, "fire_effort": 0.0},
        }
        initial = generate_layout(family, seed, {"entities": entities})
        initial["entities"]["han-li"]["position"][1] = max(map(max, initial["terrain"]["heights"])) + 16
        actions = [
            {"tick": 1, "kind": "steer", "lift": 1.0},
            {"tick": 35, "kind": "steer", "boost": True},
            {"tick": 72, "kind": "steer", "brake": True},
            {"tick": 100, "kind": "steer", "brake": False, "boost": False, "velocity": [4.0, 0.0, -6.0]},
            {"tick": 140, "kind": "steer", "brake": True},
        ]
        yield {"id": f"{family}-{index:04d}", "group": "motion", "initial": initial,
               "branches": {"steering": actions}, "duration_ticks": 288,
               "marks": list(entities), "check_ticks": [0, 34, 71, 99, 144, 288]}


def _difference(end, start):
    return tuple(b - a for b, a in zip(end, start, strict=True))


def _translated(start, direction, scale):
    return tuple(a + b * scale for a, b in zip(start, direction, strict=True))


def _same_direction(first, second):
    length = hypot(*first) * hypot(*second)
    return length > 0 and sum(a * b for a, b in zip(first, second, strict=True)) >= length * (1.0 - 1e-7)


def _flight_mode(player):
    commands = player.get("flight_controls", {})
    if commands.get("brake"):
        return "brake"
    return "boost" if commands.get("boost") else "cruise"


def _flight_observations(before, after):
    orientation = ("flight_controls", "direction", "yaw", "pitch")
    actor = {**before, **{key: after[key] for key in orientation if key in after}}
    mode = _flight_mode(actor)
    commands = actor.get("flight_controls", {})
    injury = actor["injury"]
    target = flight_target(actor, cruise_speed=24.0 * (1 - 0.40 * injury), boost_speed=72.0 * (1 - 0.40 * injury))
    requested = _difference(target, before["velocity"])
    observed = _difference(after["velocity"], before["velocity"])
    change = hypot(*observed)
    if change > 0.10 and change < hypot(*requested) - 1e-5 and _same_direction(requested, observed):
        yield f"player.{mode}_acceleration", change * TICK_RATE
    if (change <= 0.10 and mode != "brake" and "velocity" not in commands
            and any(axis in commands for axis in STEERING_AXES)):
        unit = flight_target(actor, cruise_speed=1.0, boost_speed=1.0)
        if _same_direction(unit, after["velocity"]):
            yield f"player.{mode}_speed", (injury, hypot(*after["velocity"]) / hypot(*unit))


def _patrol_observation(before, after, airborne):
    points = before.get("patrol_points") or after.get("patrol_points")
    if not points:
        return None
    displacement = _difference(after["position"], before["position"])
    goal = points[before.get("patrol_index", 0) % len(points)]
    remaining = _difference(goal, before["position"])
    horizontal = (displacement[0], displacement[2])
    target = (remaining[0], remaining[2])
    fraction = hypot(*horizontal) / hypot(*target) if any(target) else 0
    if not 0 < fraction < 1 - 1e-7 or not _same_direction(target, horizontal):
        return None
    if airborne and abs(displacement[1] - fraction * remaining[1]) > 1e-6:
        return None
    return hypot(*(displacement if airborne else horizontal)) * TICK_RATE


def motion_rows(before, after, control, events, tick):
    """从一对相邻参考帧提取未被路线、碰撞或术法截断的局部观测。"""
    hits = {event["details"].get("target") for event in events if event["kind"] == "spell_hit"}
    phases = {event["details"].get("target"): event["details"]["phase"] for event in events
              if event["kind"] == "beast_phase" and event.get("tick", tick) == tick}
    previous, current = before["entities"], after["entities"]
    player_id, player = _find_role(previous, "han-li")
    next_player = current.get(player_id)
    if (player and next_player and player["alive"] and next_player["alive"]
            and player_id not in control.routes and player_id not in hits):
        yield from _flight_observations(player, next_player)

    for entity_id, animal in previous.items():
        next_animal = current.get(entity_id)
        if (animal["kind"] not in BEAST_KINDS or not _active(animal)
                or not next_animal or not _active(next_animal) or entity_id in hits):
            continue
        airborne = animal["kind"] in CROW_KINDS
        kind = "crow" if airborne else "fox"
        injury = next_animal["injury"]
        if 0 < injury < animal["injury"]:
            yield f"{kind}.healing", (animal["injury"] - injury) * TICK_RATE
        phase = animal["phase"]
        if phase == next_animal["phase"] == "patrol" and entity_id not in control.routes:
            speed = _patrol_observation(animal, next_animal, airborne)
            if speed is not None:
                yield f"{kind}.patrol_speed", (injury, speed)
        if phase in _TIMED_PHASES:
            next_phase, name = _TIMED_PHASES[phase]
            if phases.get(entity_id) == next_phase and not (phase == "casting" and "fire_duration_ticks" in animal):
                yield f"{kind}.{name}", animal.get("phase_tick", 0) + 1


def _fit_speed(observations, default_speed, default_injury):
    if not observations:
        return default_speed, default_injury
    injury, speed = np.asarray(observations, dtype=np.float64).T
    if np.ptp(injury) < 0.02:
        return float(np.median(speed / (1 - default_injury * injury))), default_injury
    intercept, slope = np.polynomial.polynomial.polyfit(injury, speed, 1)
    if not isfinite(intercept) or intercept <= 0:
        return default_speed, default_injury
    injury_factor = min(0.98, max(0.0, -slope / intercept))
    return float(intercept), float(injury_factor)


def fit_motion(rows):
    """用有界速度响应、伤势恢复和阶段时长拟合可序列化参数向量。"""
    grouped = defaultdict(list)
    for name, value in rows:
        if name in _DEFAULT_MOTION:
            grouped[name].append(value)

    values = dict(_DEFAULT_MOTION)
    for name in _SPEED_NAMES:
        injury_name = name.removesuffix("_speed") + "_injury"
        values[name], values[injury_name] = _fit_speed(grouped.pop(name, []), values[name], values[injury_name])
    for name, observations in grouped.items():
        values[name] = float(np.median(observations))
    return np.asarray([round(values[name], 6) for name in MOTION_PARAMETER_NAMES], dtype=np.float32)


def _active(entity):
    return entity.get("alive", True) and entity.get("present", True)


def _publish_position(world, entity, end, *, auto_face=False):
    displacement = _difference(end, entity["position"])
    entity.update(position=list(end), velocity=[axis * TICK_RATE for axis in displacement],
                  region=region_at(world, end))
    length = hypot(*displacement)
    if auto_face and length > 1e-9:
        entity["direction"] = [axis / length for axis in displacement]


def _advance_route(world, entity, route):
    start, destination = entity["position"], route["destination"]
    remaining = _difference(destination, start)
    distance = hypot(*remaining)
    if not distance:
        entity["velocity"] = list(ZERO)
        return
    x, y, z = _translated(start, remaining, min(1.0, route["speed"] / (TICK_RATE * distance)))
    floor = height_at(world, (x, y, z)) + route.get("terrain_clearance", 0.55)
    _publish_position(world, entity, (x, max(y, floor), z), auto_face=route.get("auto_face", False))


def _bounded_horizontal(x, z, bounds):
    west, east, north, south = bounds
    return min(east, max(west, x)), min(south, max(north, z))


def _advance_player(world, player, weights, bounds):
    velocity = player["velocity"]
    injury = player["injury"]
    target = flight_target(
        player, cruise_speed=weights["player.cruise_speed"] * (1 - weights["player.cruise_injury"] * injury),
        boost_speed=weights["player.boost_speed"] * (1 - weights["player.boost_injury"] * injury),
    )
    change = _difference(target, velocity)
    limit = weights[f"player.{_flight_mode(player)}_acceleration"] / TICK_RATE
    remaining = hypot(*change)
    velocity = _translated(velocity, change, limit / remaining) if remaining > limit else target
    if not any(velocity):
        player["velocity"] = list(ZERO)
        return
    start = player["position"]
    x, y, z = _translated(start, velocity, 1.0 / TICK_RATE)
    x, z = _bounded_horizontal(x, z, bounds)
    end = (x, y, z)
    displacement = _difference(end, start)
    steps = max(1, ceil(hypot(displacement[0], displacement[2])))
    for index in range(1, steps + 1):
        point = _translated(start, displacement, index / steps)
        floor = height_at(world, point) + 0.55
        if point[1] < floor:
            end = (point[0], floor, point[2])
            break
    _publish_position(world, player, end)


def _set_phase(animal, entity_id, phase, tick, emit):
    animal.update(phase=phase, phase_tick=0, phase_started_tick=tick, velocity=list(ZERO))
    emit(tick, "beast_phase", [entity_id], target=entity_id, phase=phase, started_tick=tick)


def _advance_patrol(world, animal, entity_id, speed, airborne, bounds, tick, emit):
    points = animal.get("patrol_points")
    if not points:
        points = animal["patrol_points"] = _patrol_points(world, entity_id, animal)
    index = animal.get("patrol_index", 0) % len(points)
    x, y, z = points[index]
    start = animal["position"]
    y = max(y, height_at(world, (x, y, z)) + 2.5) if airborne else start[1]
    travel = _difference((x, y, z), start)
    remaining = hypot(*travel)
    if remaining <= 0.17:
        animal["patrol_index"] = (index + 1) % len(points)
        _set_phase(animal, entity_id, "charging", tick, emit)
        return
    x, y, z = _translated(start, travel, min(1.0, speed / (TICK_RATE * remaining)))
    x, z = _bounded_horizontal(x, z, bounds)
    floor = height_at(world, (x, y, z))
    end = (x, max(y, floor + 2.5) if airborne else floor + 0.55, z)
    _publish_position(world, animal, end, auto_face=True)


def _advance_beast(world, animal, entity_id, route, weights, bounds, tick, emit, interrupted):
    airborne = animal["kind"] in CROW_KINDS
    kind = "crow" if airborne else "fox"
    phase = animal["phase"]
    age = animal.setdefault("phase_tick", 0)
    started = animal.setdefault("phase_started_tick", max(0, tick - age - 1))
    if interrupted:
        animal.update(phase_tick=0, phase_started_tick=tick)
    elif started < tick:
        animal["phase_tick"] = age + 1
    animal["injury"] = max(0.0, animal["injury"] - weights[f"{kind}.healing"] / TICK_RATE)
    if phase == "patrol" and route is None:
        speed = weights[f"{kind}.patrol_speed"] * (1 - weights[f"{kind}.patrol_injury"] * animal["injury"])
        _advance_patrol(world, animal, entity_id, speed, airborne, bounds, tick, emit)
        return
    if phase != "patrol":
        animal["velocity"] = list(ZERO)
        next_phase, duration_name = _TIMED_PHASES.get(phase, ("patrol", None))
        duration = int(round(weights[f"{kind}.{duration_name}"])) if duration_name is not None else 1
        if phase == "casting":
            duration = animal.get("fire_duration_ticks", duration)
        if animal["phase_tick"] >= duration:
            _set_phase(animal, entity_id, next_phase, tick, emit)
    if route is not None:
        _advance_route(world, animal, route)


def advance_motion(weights, world, control, tick, emit, *, dt_ticks=1, interrupted_ids=()):
    """使用本步输入推进连续位置、速度、伤势及各灵兽的阶段。"""
    if type(dt_ticks) is not int or not 1 <= dt_ticks <= tick:
        raise ValueError("运动步长须为截至当前步的正整数")
    parameters = dict(zip(MOTION_PARAMETER_NAMES, map(float, weights), strict=True))
    entities, routes = world["entities"], control.routes
    player_id, player = _find_role(entities, "han-li")
    start = player["position"] if player is not None else None
    bounds = _bounds(world)
    beasts = [(entity_id, entity) for entity_id, entity in sorted(entities.items())
              if entity["kind"] in BEAST_KINDS and _active(entity)]
    for step in range(tick - dt_ticks + 1, tick + 1):
        if player is not None and _active(player):
            if player_id in routes:
                _advance_route(world, player, routes[player_id])
            else:
                _advance_player(world, player, parameters, bounds)
        for entity_id, animal in beasts:
            _advance_beast(world, animal, entity_id, routes.get(entity_id), parameters, bounds, step, emit,
                           step == tick and entity_id in interrupted_ids)
        for entity_id, route in routes.items():
            entity = entities.get(entity_id)
            if entity is not None and entity_id != player_id and entity["kind"] not in BEAST_KINDS and _active(entity):
                _advance_route(world, entity, route)
    return start, player["position"] if player is not None else None
