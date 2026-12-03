"""为冻结考题在程序生成的地形上布置跨雨区狐火。"""

from math import dist, hypot, sqrt

from .actions import _ground_limit, _point_distance_squared
from .layouts import height_at, region_at


FIRE_RADIUS = 0.9
FIRE_REACH = 7.5
FOX_FOOT_CLEARANCE = 0.55
FOX_MOUTH_HEIGHT = 0.45
PINE_CONTACT_HEIGHT = 1.10
VALLEY = "pine_valley"


def _point(initial, x, z, clearance=0.0):
    return [x, height_at(initial, [x, 0.0, z]) + clearance, z]


def _plus(position, direction, distance):
    return [value + axis * distance for value, axis in zip(position, direction, strict=True)]


def _clear_positions(positions, others):
    return all(dist(position, other) >= 1.0 for position in positions for other in others)


def _boundary_candidates(initial):
    terrain = initial["terrain"]
    regions, surfaces = terrain["region_ids"], terrain["surfaces"]
    x0, z0 = terrain["origin_xz"]
    spacing = terrain["spacing"]
    for z, row in enumerate(regions):
        for x, region in enumerate(row):
            if region != VALLEY or surfaces[z][x] in {"water", "blocked"}:
                continue
            wet = _point(initial, x0 + x * spacing, z0 + z * spacing)
            for dry_x, dry_z in ((x - 1, z), (x + 1, z), (x, z - 1), (x, z + 1)):
                if not (0 <= dry_x < len(row) and 0 <= dry_z < len(regions)):
                    continue
                dry_region = regions[dry_z][dry_x]
                if dry_region == VALLEY or surfaces[dry_z][dry_x] in {"water", "blocked"}:
                    continue
                dry = _point(initial, x0 + dry_x * spacing, z0 + dry_z * spacing)
                along_x, along_z = x - dry_x, z - dry_z
                fox = _point(initial, dry[0] - 2.3 * along_x, dry[2] - 2.3 * along_z, FOX_FOOT_CLEARANCE)
                if region_at(initial, fox) != dry_region:
                    continue
                yield fox, dry, wet, along_x, along_z, spacing


def _fit_fire_axis(initial, fox, dry, wet, along_x, along_z, spacing):
    start = [fox[0], fox[1] + FOX_MOUTH_HEIGHT, fox[2]]
    dry_run, wet_run = 2.3, 2.3 + spacing
    dry_center = [dry[0], dry[1] + PINE_CONTACT_HEIGHT, dry[2]]
    wet_center = [wet[0], wet[1] + PINE_CONTACT_HEIGHT, wet[2]]
    gradient = (dry_run * (dry_center[1] - start[1]) + wet_run * (wet_center[1] - start[1])) / (dry_run ** 2 + wet_run ** 2)
    length = hypot(1.0, gradient)
    direction = [along_x / length, gradient / length, along_z / length]
    reach = _ground_limit(initial, start, direction, FIRE_REACH)
    end = _plus(start, direction, reach)
    if reach < wet_run * length + 0.25:
        return None
    miss = max(sqrt(_point_distance_squared(start, end, center)) for center in (dry_center, wet_center))
    if miss > 0.35:
        return None
    return miss, direction


def _place(initial, entity_id, position, **state):
    initial["entities"][entity_id].update(position=position, region=region_at(initial, position), **state)


def prepare_fire(initial, *, accept_positions=None):
    """保留生成的天气与湿度，在同一雨区边界两侧分别布置干松和湿松。"""
    entities = initial["entities"]
    relocated = {"fox-1", "pine-1", "pine-2"}
    others = [state["position"] for identifier, state in entities.items() if identifier not in relocated]
    player = entities["han-li"]["position"]
    candidates = []
    for fox, dry, wet, along_x, along_z, spacing in _boundary_candidates(initial):
        if accept_positions is not None and not accept_positions(fox, dry, wet):
            continue
        if not _clear_positions((fox, dry, wet), others):
            continue
        fitted = _fit_fire_axis(initial, fox, dry, wet, along_x, along_z, spacing)
        if fitted:
            miss, direction = fitted
            candidates.append((miss + 0.005 * dist(dry, player), fox, dry, wet, direction))
    if not candidates:
        raise ValueError("该地图没有可无遮挡扫过干湿双松的相邻雨区边界")
    _, fox, dry, wet, direction = min(candidates, key=lambda item: item[0])
    _place(initial, "fox-1", fox, fire_direction=direction, fire_radius=FIRE_RADIUS,
           fire_reach=FIRE_REACH, fire_duration_ticks=216, phase_tick=14)
    _place(initial, "pine-1", dry)
    _place(initial, "pine-2", wet)
    midpoint = [(first + second) / 2 for first, second in zip(dry, wet, strict=True)]
    for entity_id in ("fox-2", "crow-1", "crow-2"):
        actor = entities[entity_id]
        x, _, z = actor["position"]
        dx, dz = x - midpoint[0], z - midpoint[2]
        length = hypot(dx, dz)
        actor["fire_direction"] = [dx / length, 0.0, dz / length] if length else [0.0, 0.0, 1.0]


def fire_actions(initial, variant):
    """两支保持相同湿度和行程，只改变同一只灵狐的喷火方向。"""
    entities = initial["entities"]
    fox = entities["fox-1"]
    dry, wet = (entities[key] for key in ("pine-1", "pine-2"))
    raining = initial["weather"]
    if raining[dry["region"]]["rain"] > 0 or raining[wet["region"]]["rain"] <= 0:
        raise ValueError("跨雨区题要求干松和湿松分别位于无雨区和降雨区")
    direction = fox.get("fire_direction")
    if direction is None:
        start = _plus(fox["position"], (0, 1, 0), FOX_MOUTH_HEIGHT)
        centers = [_plus(tree["position"], (0, 1, 0), PINE_CONTACT_HEIGHT) for tree in (dry, wet)]
        offset = [(a + b) / 2 - origin for a, b, origin in zip(*centers, start, strict=True)]
        length = hypot(*offset)
        if not length:
            raise ValueError("狐火起点与目标中心重合，无法构造对照火流")
        direction = [axis / length for axis in offset]
        reach = _ground_limit(initial, start, direction, fox.get("fire_reach", 13.0))
        end = _plus(start, direction, reach)
        radius = fox.get("fire_radius", 0.72) + 0.48
        if any(_point_distance_squared(start, end, center) >= radius ** 2 for center in centers):
            raise ValueError("此初态的狐火受距离或地形遮挡，无法同时扫到两棵松")
    if variant == "fire_shifted":
        direction = [-direction[0], direction[1], -direction[2]]
    elif variant != "fire_across":
        raise ValueError(f"未知跨雨区狐火分支 {variant!r}")
    return [
        {"tick": 1, "kind": "steer", "velocity": [0.0, -1.6, 0.0]},
        {"tick": 1, "kind": "aim_fire", "source": "fox-1", "direction": list(direction)},
        {"tick": 49, "kind": "steer", "brake": True},
    ]
