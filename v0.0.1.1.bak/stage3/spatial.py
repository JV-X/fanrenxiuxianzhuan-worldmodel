"""从模型预测位置与速度解码明确的空间条件。"""

from itertools import chain
from math import cos, dist, hypot, pi, sin

from stage2.layouts import (
    MEETING_DISTANCE, MEETING_HEIGHT, _bank_side, _grid_position,
    height_at, region_at,
)


MEETING_ROLES = ("han-li", "nangong-wan", "mo-jiao")


def _close(left, right):
    return hypot(left[0] - right[0], left[2] - right[2]) <= MEETING_DISTANCE and abs(left[1] - right[1]) <= MEETING_HEIGHT


def _grid_points(terrain):
    x0, z0 = terrain["origin_xz"]
    spacing = terrain["spacing"]
    for row, columns in enumerate(terrain["heights"]):
        for column in range(len(columns)):
            yield x0 + column * spacing, z0 + row * spacing


def _local_points(origin):
    offsets = ((radius, index * pi / 8) for radius in (0.85, 1.4, 2.2, 3.2, 3.85) for index in range(16))
    return ((origin[0] + radius * cos(theta), origin[2] + radius * sin(theta)) for radius, theta in offsets)


def _player_can_spawn(world, position):
    x, z = _grid_position(world["terrain"], position)
    return world["terrain"]["surfaces"][int(z + 0.5)][int(x + 0.5)] != "blocked"


def _positions(world, key, proposal, placed, conditions):
    terrain = world["terrain"]
    stated = conditions.get("entities", {}).get(key, {})
    area = conditions.get("spawn_region", stated.get("region")) if key == "han-li" else stated.get("region")
    bank = stated.get("stream_bank")
    same_bank = bank == "same"
    ridge = stated.get("behind_ridge")
    player = placed.get("han-li")
    needs_bank = key == "han-li" and any("stream_bank" in fields for fields in conditions.get("entities", {}).values())
    entering = key == "han-li" and conditions.get("entering_valley") is True
    valley = world["regions"]["pine_valley"]["center"]
    # 地形解码已将山脊中心设为区域内的实际最高格点。
    peak = world["regions"]["ridge"]["center"]
    ridge_x, ridge_z = peak[0] - valley[0], peak[2] - valley[2]
    ridge_limit = hypot(ridge_x, ridge_z)
    together = conditions.get("together")
    meeting = key in MEETING_ROLES[1:] and together is True
    neighbors = [placed[role] for role in MEETING_ROLES if role in placed]
    separated = (key == "mo-jiao" and together is False and all(world["entities"][role]["alive"] for role in MEETING_ROLES)
                 and _close(*neighbors))
    clearance = max(0.0, proposal[1] - height_at(world, proposal))

    def candidate(x, z):
        point = [x, proposal[1], z]
        region = region_at(world, point)
        if not region or area is not None and region != area:
            return None
        if key == "han-li" and not _player_can_spawn(world, point):
            return None
        if entering and hypot(valley[0] - x, valley[2] - z) <= 1e-6:
            return None
        if needs_bank and not _bank_side(terrain, point):
            return None
        if bank and _bank_side(terrain, point) * _bank_side(terrain, player) != (1 if same_bank else -1):
            return None
        behind_ridge = (x - peak[0]) * ridge_x + (z - peak[2]) * ridge_z > ridge_limit
        if ridge is not None and behind_ridge != ridge:
            return None
        ground = height_at(world, point)
        height = proposal[1] if (x, z) == (proposal[0], proposal[2]) else ground + clearance
        point[1] = max(ground, min(height, player[1] + MEETING_HEIGHT), player[1] - MEETING_HEIGHT) if meeting else height
        if meeting and not all(_close(point, actor) for actor in neighbors):
            return None
        if separated and all(_close(point, actor) for actor in neighbors):
            return None
        if any(dist(point, old) < 0.5 for old in placed.values()):
            return None
        state = world["entities"][key]
        if (state["kind"] == "pine" and hypot(x - player[0], z - player[2]) < 0.75
                and point[1] <= player[1] <= point[1] + state["height"]):
            return None
        return point

    preferred = candidate(proposal[0], proposal[2])
    if preferred is not None:
        yield preferred
    alternatives = _grid_points(terrain)
    if meeting:
        alternatives = (point for point in chain(_local_points(player), alternatives)
                        if hypot(point[0] - player[0], point[1] - player[2]) <= MEETING_DISTANCE)
    ranked = sorted(alternatives, key=lambda p: (p[0] - proposal[0]) ** 2 + (p[1] - proposal[2]) ** 2)
    for x, z in ranked:
        point = candidate(x, z)
        if point is not None and point != preferred:
            yield point


def _meeting_positions(world, conditions):
    player, visitor, dragon = MEETING_ROLES
    proposals = {key: world["entities"][key]["position"] for key in MEETING_ROLES}
    for spawn in _positions(world, player, proposals[player], {}, conditions):
        placed = {player: spawn}
        for first in _positions(world, visitor, proposals[visitor], placed, conditions):
            pair = {**placed, visitor: first}
            last = next(_positions(world, dragon, proposals[dragon], pair, conditions), None)
            if last is not None:
                return {**pair, dragon: last}
    return {}


def _decode_velocity(world, conditions):
    player = world["entities"]["han-li"]
    x, y, z = player["velocity"]
    minimum = conditions.get("spawn_speed", 0.0)
    entering = conditions.get("entering_valley")
    if entering is not None:
        position = player["position"]
        valley = world["regions"]["pine_valley"]["center"]
        dx, dz = valley[0] - position[0], valley[2] - position[2]
        distance = hypot(dx, dz)
        if distance > 1e-6:
            ux, uz = dx / distance, dz / distance
            along = x * ux + z * uz
            face = 1 if entering else -1
            if along * face <= 0:
                change = face * max(abs(along), 1.0 if entering else 0.0) - along
                x, z = x + change * ux, z + change * uz
    speed = hypot(x, y, z)
    if speed < minimum:
        if speed > 0:
            x, y, z = x * minimum / speed, y * minimum / speed, z * minimum / speed
        else:
            x, y, z = (axis * minimum for axis in player["direction"])
            if entering is False and x * dx + z * dz > 0:
                x, y, z = -x, -y, -z
        speed = hypot(x, y, z)
    if entering is not None or minimum:
        player["velocity"] = [x, y, z]
        if speed > 1e-6:
            player["direction"] = [axis / speed for axis in player["velocity"]]


def place_entities(world, conditions):
    """保留可行预测。其余实体优先用离预测位置最近的可行地形点。"""
    if not all(region_at(world, data["center"]) == name for name, data in world["regions"].items()):
        return
    meeting = _meeting_positions(world, conditions) if conditions.get("together") is True else {}
    placed = dict(meeting)
    for key, state in world["entities"].items():
        position = meeting.get(key)
        if position is None:
            proposal = state["position"]
            position = next(_positions(world, key, proposal, placed, conditions), proposal)
        state.update(position=position, region=region_at(world, position))
        placed[key] = position
    _decode_velocity(world, conditions)
