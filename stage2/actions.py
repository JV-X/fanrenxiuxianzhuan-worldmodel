"""御剑、灵兽火流和术法的参考推演，坐标为米，步频为 24 Hz。"""

from math import atan2, ceil, cos, dist, hypot, isfinite, pi, sin, sqrt
from random import Random

from .encounters import _find_role, commit_mo_jiao_death
from .layouts import height_at, region_at


TICK_RATE = 24
MAX_PINE_HEAT = 3.0
ZERO = (0.0, 0.0, 0.0)
FOX_KINDS = ("fox", "fire_fox")
CROW_KINDS = ("crow", "fire_crow")
BEAST_KINDS = FOX_KINDS + CROW_KINDS
STEERING_AXES = ("throttle", "strafe", "lift")
EFFORTS = {"light": 0.40, "medium": 0.65, "heavy": 0.95}


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


def _vector(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    if not all(isinstance(item, (int, float)) and isfinite(item) for item in value):
        return None
    return tuple(value)


def _delta(end, start):
    return end[0] - start[0], end[1] - start[1], end[2] - start[2]


def _along(origin, direction, distance):
    return (
        origin[0] + direction[0] * distance,
        origin[1] + direction[1] * distance,
        origin[2] + direction[2] * distance,
    )


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _unit(vector):
    length = hypot(*vector)
    return _along(ZERO, vector, 1.0 / length) if length > 1e-9 else None


def _point_distance_squared(start, end, point):
    axis = _delta(end, start)
    offset = _delta(point, start)
    length_squared = _dot(axis, axis)
    fraction = _clamp(_dot(offset, axis) / length_squared) if length_squared else 0.0
    residual = _along(offset, axis, -fraction)
    return _dot(residual, residual)


def _segment_distance_squared(start, end, other_start, other_end):
    """比较两个有限线段，包含静止、平行和中段相交。"""
    closest = min(
        _point_distance_squared(start, end, other_start),
        _point_distance_squared(start, end, other_end),
        _point_distance_squared(other_start, other_end, start),
        _point_distance_squared(other_start, other_end, end),
    )
    first = _delta(end, start)
    second = _delta(other_end, other_start)
    separation = _delta(start, other_start)
    first_sq, second_sq = _dot(first, first), _dot(second, second)
    cross = _dot(first, second)
    denominator = first_sq * second_sq - cross * cross
    if denominator > 1e-12:
        along_first = _dot(first, separation)
        along_second = _dot(second, separation)
        first_fraction = (cross * along_second - second_sq * along_first) / denominator
        second_fraction = (first_sq * along_second - cross * along_first) / denominator
        if 0 <= first_fraction <= 1 and 0 <= second_fraction <= 1:
            residual = _delta(_along(separation, first, first_fraction), _along(ZERO, second, second_fraction))
            closest = min(closest, _dot(residual, residual))
    return closest


def _ground_limit(world, start, direction, length):
    """求射线首次触及地形的距离。"""
    steps = max(1, ceil(length / 0.75))
    for step in range(1, steps + 1):
        at = length * step / steps
        point = _along(start, direction, at)
        if point[1] <= height_at(world, point):
            lower = length * (step - 1) / steps
            upper = at
            for _ in range(5):
                middle = (lower + upper) / 2
                point = _along(start, direction, middle)
                if point[1] <= height_at(world, point):
                    upper = middle
                else:
                    lower = middle
            return upper
    return length


def _target_body(entity):
    x, y, z = entity["position"]
    kind = entity["kind"]
    if kind == "pine":
        return (x, y + 1.2, z), 1.1
    if kind in FOX_KINDS:
        return (x, y + 0.15, z), 0.58
    if kind in CROW_KINDS:
        return (x, y, z), 0.75
    return (x, y + 0.20, z), 0.72


def _ray_entry(origin, heading, entity, radius_bonus):
    center, radius = _target_body(entity)
    offset = _delta(center, origin)
    projection = _dot(offset, heading)
    radius_sq = (radius + radius_bonus) ** 2
    chord_sq = radius_sq - max(0.0, _dot(offset, offset) - projection ** 2)
    if projection <= 0 or chord_sq < 0:
        return None
    return max(0.0, projection - sqrt(chord_sq))


def _phase(entity_id, animal, phase, world, emit):
    animal.update(phase=phase, phase_tick=0, phase_started_tick=world["tick"], velocity=list(ZERO))
    emit("beast_phase", [entity_id], target=entity_id, phase=phase, started_tick=world["tick"])


def _kill(world, entity_id, entity, emit):
    if entity.get("role", entity_id) == "mo-jiao" or entity["kind"] == "mo_jiao":
        commit_mo_jiao_death(world, entity_id, "ordinary", emit)
        return
    entity.update(alive=False, phase="dead", velocity=list(ZERO), death_cause="ordinary", death_tick=world["tick"])
    emit("entity_death", [entity_id], target_id=entity_id, death_cause="ordinary", death_tick=world["tick"])


def _ignite(world, entity_id, tree, emit):
    tree.update(burning=True, fire=max(0.25, tree.get("fire", 0.0)), scorched=True)
    emit("pine_ignited", [entity_id], target=entity_id, at_tick=world["tick"])


def _cast(world, action, emit):
    caster_id = action.get("caster", "han-li")
    spell = action["spell"]
    entities = world["entities"]
    if caster_id == "han-li":
        caster_id, caster = _find_role(entities, caster_id)
    else:
        caster = entities.get(caster_id)
    requested = action.get("target", action.get("aim_id"))
    target = entities.get(requested) if requested is not None else None
    magnitude = action.get("effort", 0.65)
    effort = EFFORTS.get(magnitude, 0.0) if isinstance(magnitude, str) else float(magnitude)
    effort = _clamp(effort) if isfinite(effort) else 0.0
    details = {"action_id": action.get("action_id"), "spell": spell, "requested_target": requested, "effort": effort}
    emit("spell_cast", [caster_id], **details)
    reason = None
    if caster is None or not caster["alive"]:
        reason = "caster_invalid"
    elif requested is not None and (target is None or not target["alive"] or target.get("present") is False):
        reason = "target_invalid"
    elif spell not in ("sword_qi", "lightning") or not effort:
        reason = "invalid_spell" if spell not in ("sword_qi", "lightning") else "no_effort"
    if reason:
        emit("spell_miss", [caster_id], **details, target=None, reason=reason)
        return

    origin = _along(caster["position"], (0.0, 1.0, 0.0), 0.42)
    direction = _vector(action.get("direction", action.get("aim_ray")))
    aim = _vector(action.get("aim"))
    if direction is None and aim is None and target is not None:
        aim = _target_body(target)[0]
    if direction is None and aim is not None:
        direction = _delta(aim, origin)
    heading = _unit(direction) if direction is not None else None
    if heading is None:
        emit("spell_miss", [caster_id], **details, target=None, reason="empty_aim")
        return

    reach = (22.0 + effort * 12.0) if spell == "lightning" else (12.0 + effort * 8.0)
    if "reach" in action:
        reach = _clamp(float(action["reach"]), 0.0, reach)
    radius_bonus = 0.38 if spell == "lightning" else 0.0
    candidates = []
    for entity_id, entity in entities.items():
        if entity_id == caster_id or not entity["alive"] or entity.get("present") is False:
            continue
        entry = _ray_entry(origin, heading, entity, radius_bonus)
        if entry is not None and entry <= reach:
            candidates.append((entry, entity_id))
    if not candidates:
        reason = "out_of_range" if target is not None and dist(origin, _target_body(target)[0]) > reach else "no_contact"
        emit("spell_miss", [caster_id], **details, target=None, reason=reason)
        return

    entry, actual_id = min(candidates)
    if _ground_limit(world, origin, heading, entry) < entry:
        emit("spell_miss", [caster_id], **details, target=None, reason="occluded")
        return

    actual = entities[actual_id]
    injury = actual["injury"]
    damage = (0.48 if spell == "lightning" else 0.32) * effort * (1.0 - 0.25 * injury)
    threshold = {"charging": 0.105, "casting": 0.235}.get(actual["phase"], float("inf"))
    interrupted = actual["kind"] in BEAST_KINDS and damage + 0.14 * injury >= threshold
    if actual["kind"] == "pine":
        damage = 0.0
    actual["injury"] = _clamp(injury + damage)
    emit(
        "spell_hit", [caster_id, actual_id], **details, target=actual_id, damage=actual["injury"] - injury,
        interrupted=interrupted, position=list(_along(origin, heading, entry)),
    )
    if actual["injury"] >= 1.0 and actual["kind"] != "pine":
        _kill(world, actual_id, actual, emit)
    elif interrupted:
        _phase(actual_id, actual, "recovering", world, emit)
    if spell == "lightning" and actual["kind"] == "pine":
        moisture = actual["moisture"]
        actual["heat"] = min(MAX_PINE_HEAT, actual["heat"] + 2.0 * effort * (1.0 - moisture))
        if not actual["burning"] and actual["heat"] >= 0.95 + moisture:
            _ignite(world, actual_id, actual, emit)


def _steer(world, action):
    _, player = _find_role(world["entities"], "han-li")
    if player is None or not player["alive"]:
        return
    controls = player.setdefault("flight_controls", {})
    for axis in STEERING_AXES:
        if axis in action:
            controls[axis] = _clamp(float(action[axis]), -1.0, 1.0)
            controls.pop("velocity", None)
    for name in ("boost", "brake"):
        if name in action:
            controls[name] = bool(action[name])
    velocity = _vector(action.get("velocity"))
    if velocity is not None:
        speed = hypot(*velocity)
        controls["velocity"] = list(_along(ZERO, velocity, min(1.0, 96.0 / speed))) if speed else list(ZERO)
    if "yaw" in action or "pitch" in action:
        yaw, pitch = _view_angles(player)
        yaw = (yaw + float(action.get("yaw", 0.0)) + pi) % (2 * pi) - pi
        pitch = _clamp(pitch + float(action.get("pitch", 0.0)), -1.5, 1.5)
        player.update(yaw=yaw, pitch=pitch, direction=[sin(yaw) * cos(pitch), sin(pitch), -cos(yaw) * cos(pitch)])


def _view_angles(player):
    if "yaw" in player and "pitch" in player:
        return player["yaw"], player["pitch"]
    x, y, z = player.get("direction", (0.0, 0.0, -1.0))
    return atan2(x, -z), atan2(y, hypot(x, z))


def apply_action(world, action, emit):
    if action["kind"] == "steer":
        _steer(world, action)
    elif action["kind"] == "cast":
        _cast(world, action, emit)


def _flight_velocity(player):
    controls = player.get("flight_controls", {})
    velocity = player["velocity"]
    if controls.get("brake"):
        target = ZERO
    elif "velocity" in controls:
        target = controls["velocity"]
    elif any(axis in controls for axis in STEERING_AXES):
        throttle = controls.get("throttle", 0.0)
        strafe = controls.get("strafe", 0.0)
        lift = controls.get("lift", 0.0)
        yaw, pitch = _view_angles(player)
        speed = (72.0 if controls.get("boost") else 24.0) * (1.0 - 0.40 * player["injury"])
        horizontal = throttle * cos(pitch)
        movement = (
            horizontal * sin(yaw) + strafe * cos(yaw),
            throttle * sin(pitch) + lift * 0.65,
            -horizontal * cos(yaw) + strafe * sin(yaw),
        )
        target = _along(ZERO, movement, speed / max(1.0, hypot(*movement)))
    else:
        return velocity

    change = _delta(target, velocity)
    rate = 108.0 if controls.get("brake") else 55.0 if controls.get("boost") else 36.0
    distance = hypot(*change)
    allowance = rate / TICK_RATE
    return target if distance <= allowance else _along(velocity, change, allowance / distance)


def _bounds(world):
    terrain = world["terrain"]
    west, north = terrain["origin_xz"]
    spacing = terrain["spacing"]
    height_grid = terrain["heights"]
    return west, west + (len(height_grid[0]) - 1) * spacing, north, north + (len(height_grid) - 1) * spacing


def _move_player(world, player):
    start = player["position"]
    if not player["alive"]:
        return start, start
    velocity = _flight_velocity(player)
    if not any(velocity):
        player["velocity"] = list(ZERO)
        return start, start
    proposed = _along(start, velocity, 1.0 / TICK_RATE)
    west, east, north, south = _bounds(world)
    x = _clamp(proposed[0], west, east)
    z = _clamp(proposed[2], north, south)
    end = (x, proposed[1], z)
    displacement = _delta(end, start)
    steps = max(1, ceil(hypot(displacement[0], displacement[2])))
    clearance = 0.55
    for step in range(1, steps + 1):
        fraction = step / steps
        point = _along(start, displacement, fraction)
        floor = height_at(world, point) + clearance
        if point[1] < floor:
            end = (point[0], floor, point[2])
            displacement = _delta(end, start)
            break
    player["position"] = list(end)
    player["velocity"] = list(_along(ZERO, displacement, TICK_RATE))
    player["region"] = region_at(world, end)
    return start, end


def _follow_route(world, entity, route):
    start = entity["position"]
    goal = route["destination"]
    delta = _delta(goal, start)
    remaining = hypot(*delta)
    if remaining == 0.0:
        entity["velocity"] = list(ZERO)
        return start, start
    x, y, z = _along(start, delta, min(1.0, route["speed"] / (TICK_RATE * remaining)))
    end = [x, max(y, height_at(world, (x, y, z)) + route.get("terrain_clearance", 0.55)), z]
    displacement = _delta(end, start)
    entity["position"] = end
    entity["velocity"] = list(_along(ZERO, displacement, TICK_RATE))
    entity["region"] = region_at(world, end)
    if route.get("auto_face") and (direction := _unit(displacement)) is not None:
        entity["direction"] = list(direction)
    return start, end


def _patrol_points(world, entity_id, animal):
    seed = f"{world['seed']}:{entity_id}:patrol"
    rng = Random(seed)
    airborne = animal["kind"] in CROW_KINDS
    home = animal["position"]
    radius = rng.uniform(6.0, 10.0) if airborne else rng.uniform(1.2, 3.0)
    start_angle = rng.uniform(0.0, 2 * pi)
    west, east, north, south = _bounds(world)
    points = []
    for angle in (start_angle, start_angle + pi / 2, start_angle + pi, start_angle + 3 * pi / 2):
        x = _clamp(home[0] + radius * cos(angle), west, east)
        z = _clamp(home[2] + radius * sin(angle), north, south)
        floor = height_at(world, (x, 0.0, z))
        points.append([x, max(home[1], floor + 3.0) if airborne else floor + 0.55, z])
    return points


def _move_beast(world, entity_id, animal, emit, route=None):
    airborne = animal["kind"] in CROW_KINDS
    phase = animal["phase"]
    age = animal.setdefault("phase_tick", 0)
    animal.setdefault("phase_started_tick", max(0, world["tick"] - age - 1))
    if animal["phase_started_tick"] < world["tick"]:
        animal["phase_tick"] = animal.get("phase_tick", 0) + 1
    animal["injury"] = max(0.0, animal["injury"] - (0.017 if airborne else 0.011) / TICK_RATE)
    if phase == "patrol":
        if route is not None:
            _follow_route(world, animal, route)
            return
        if not animal.get("patrol_points"):
            animal["patrol_points"] = _patrol_points(world, entity_id, animal)
        points = animal["patrol_points"]
        index = animal.get("patrol_index", 0) % len(points)
        position = animal["position"]
        goal = points[index]
        if airborne:
            goal = (goal[0], max(goal[1], height_at(world, goal) + 2.5), goal[2])
        delta = _delta(goal, position) if airborne else (goal[0] - position[0], 0.0, goal[2] - position[2])
        remaining = hypot(*delta)
        if remaining <= 0.17:
            animal["patrol_index"] = (index + 1) % len(points)
            _phase(entity_id, animal, "charging", world, emit)
            return
        speed = (3.8 if airborne else 1.75) * (1.0 - 0.45 * animal["injury"])
        x, y, z = _along(position, delta, min(1.0, speed / (TICK_RATE * remaining)))
        west, east, north, south = _bounds(world)
        x, z = _clamp(x, west, east), _clamp(z, north, south)
        ground = height_at(world, (x, y, z))
        end = (x, max(y, ground + 2.5) if airborne else ground + 0.55, z)
        displacement = _delta(end, position)
        animal["position"] = list(end)
        animal["velocity"] = list(_along(ZERO, displacement, TICK_RATE))
        heading = _unit(displacement)
        if heading is not None:
            animal["direction"] = list(heading)
        animal["region"] = region_at(world, end)
        return

    phases = {
        "charging": ("casting", 18 if airborne else 30),
        "casting": ("recovering", animal.get("fire_duration_ticks", 76 if airborne else 120)),
        "recovering": ("patrol", 27 if airborne else 34),
    }
    next_phase, duration = phases.get(phase, ("patrol", 1))
    animal["velocity"] = list(ZERO)
    if animal["phase_tick"] >= duration:
        _phase(entity_id, animal, next_phase, world, emit)
    if route is not None:
        _follow_route(world, animal, route)


def _fire_axis(world, animal):
    airborne = animal["kind"] in CROW_KINDS
    start = _along(animal["position"], (0.0, 1.0, 0.0), 0.18 if airborne else 0.45)
    direction = _vector(animal.get("fire_direction"))
    if direction is None:
        aim = _vector(animal.get("fire_aim"))
        if aim is None:
            target = world["entities"].get(animal.get("fire_target"))
            if target is not None and target["alive"]:
                aim = _target_body(target)[0]
        if aim is None:
            pines = [item for item in world["entities"].values() if item["kind"] == "pine" and item["alive"]]
            nearest = min(pines, key=lambda item: (dist(start, item["position"]), tuple(item["position"])), default=None)
            aim = _target_body(nearest)[0] if nearest is not None else _along(start, (1.0, 0.0, 0.0), 1.0)
        direction = _delta(aim, start)
    return start, _unit(direction) or (1.0, 0.0, 0.0)


def _update_streams(world, beasts, emit):
    previous = world.get("fire_streams", {})
    streams = {}
    for entity_id, animal in beasts:
        if animal["phase"] != "casting":
            continue
        airborne = animal["kind"] in CROW_KINDS
        stream_id = f"fire-{entity_id}"
        old = previous.get(stream_id)
        start, heading = _fire_axis(world, animal)
        reach = max(0.0, animal.get("fire_reach", 20.0 if airborne else 13.0))
        intended_end = list(_along(start, heading, reach))
        if old is not None and old["start"] == list(start) and old["intended_end"] == intended_end:
            end = old["end"]
        else:
            end = list(_along(start, heading, _ground_limit(world, start, heading, reach)))
        streams[stream_id] = {
            "source": entity_id, "start": list(start), "end": end, "intended_end": intended_end,
            "radius": animal.get("fire_radius", 0.90 if airborne else 0.72),
            "effort": animal.get("fire_effort", 1.45 if airborne else 1.75),
            "started_tick": world["tick"] if old is None else old["started_tick"],
        }
        if old is None:
            emit("fire_started", [entity_id], source=entity_id, stream_id=stream_id, started_tick=world["tick"])
    for stream_id in sorted(previous.keys() - streams.keys()):
        entity_id = previous[stream_id]["source"]
        emit("fire_ended", [entity_id], source=entity_id, stream_id=stream_id, ended_tick=world["tick"])
    world["fire_streams"] = streams
    return streams


def _player_fire(world, player_id, player, start, end, streams, emit):
    if not player["alive"]:
        return
    contacts = {}
    for stream_id, stream in streams.items():
        radius = stream["radius"]
        if start is end:
            separation_sq = _point_distance_squared(stream["start"], stream["end"], start)
        else:
            separation_sq = _segment_distance_squared(start, end, stream["start"], stream["end"])
        if radius > 0 and separation_sq < radius * radius and stream["effort"] > 0:
            contacts[stream_id] = stream["effort"] * (1.0 - sqrt(separation_sq) / radius)

    previous = set(player.get("active_fire_streams", ()))
    for stream_id in sorted(contacts.keys() - previous):
        source = streams[stream_id]["source"]
        emit("fire_contact", [player_id, source], source=source, target=player_id, stream_id=stream_id, exposure=contacts[stream_id])
    for stream_id in sorted(previous - contacts.keys()):
        source = stream_id.removeprefix("fire-")
        emit("fire_contact_ended", [player_id, source], source=source, target=player_id, stream_id=stream_id)

    exposure = sum(contacts.values())
    player["fire_exposure"] = exposure
    player["active_fire_streams"] = sorted(contacts)
    injury_rate = 0.46 * exposure if exposure else -0.022
    player["injury"] = _clamp(player["injury"] + injury_rate / TICK_RATE)
    if player["injury"] >= 1.0:
        _kill(world, player_id, player, emit)


def _tree_fire(world, entity_id, tree, streams, emit):
    center = _along(tree["position"], (0.0, 1.0, 0.0), 1.10)
    exposure = 0.0
    for stream in streams.values():
        radius = stream["radius"] + 0.48
        separation_sq = _point_distance_squared(stream["start"], stream["end"], center)
        if separation_sq < radius * radius:
            exposure += stream["effort"] * (1.0 - sqrt(separation_sq) / radius)

    moisture = tree["moisture"]
    cooling = (0.10 if exposure else 0.42) + 0.47 * moisture
    heating = exposure * (1.0 - moisture)
    tree["heat"] = _clamp(tree["heat"] + (heating - cooling) / TICK_RATE, 0.0, MAX_PINE_HEAT)
    tree["fire_exposure"] = exposure
    if tree["burning"]:
        strength = tree.get("fire", 0.45)
        rate = 0.22 * (heating - moisture) - 0.075
        strength = _clamp(strength + rate / TICK_RATE)
        tree["fire"] = strength
        if strength <= 0.0:
            tree["burning"] = False
            emit("pine_extinguished", [entity_id], target=entity_id, at_tick=world["tick"])
    else:
        tree["fire"] = 0.0
        if tree["heat"] >= 0.95 + moisture:
            _ignite(world, entity_id, tree, emit)


def update_motion(world, emit, routes=None):
    """推进一世界步。先计算轨迹与火流，再按三维接触更新伤势和树。"""
    entities = world["entities"]
    routes = routes or {}
    player_id, player = _find_role(entities, "han-li")
    if player is not None:
        route = routes.get(player_id) if player["alive"] else None
        start, end = _follow_route(world, player, route) if route is not None else _move_player(world, player)
    beasts = [
        (entity_id, entity) for entity_id, entity in sorted(entities.items())
        if entity["kind"] in BEAST_KINDS and entity["alive"] and entity.get("present") is not False
    ]
    for entity_id, animal in beasts:
        _move_beast(world, entity_id, animal, emit, routes.get(entity_id))
    for entity_id, route in routes.items():
        entity = entities[entity_id]
        if entity_id != player_id and entity["kind"] not in BEAST_KINDS and entity["alive"] and entity.get("present", True):
            _follow_route(world, entity, route)
    streams = _update_streams(world, beasts, emit)
    if player is not None:
        _player_fire(world, player_id, player, start, end, streams, emit)
    for entity_id, tree in sorted(entities.items()):
        if tree["kind"] == "pine" and tree["alive"]:
            _tree_fire(world, entity_id, tree, streams, emit)
