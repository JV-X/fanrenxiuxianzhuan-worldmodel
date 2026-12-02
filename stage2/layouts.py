"""生成参考布局并从候选格网、实体和初态核对创世条件。"""

import hashlib
import math
from collections import deque
from copy import deepcopy
from itertools import combinations
from random import Random


REGION_NAMES = {"pine_valley": "松林山谷", "wetland": "溪潭湿地", "ridge": "裸岩山脊"}
DIRECTIONS = {"east": (1, 0), "west": (-1, 0), "north": (0, -1), "south": (0, 1)}
SURFACES = {"forest", "mud", "rock", "water", "blocked"}
WEATHER_FIELDS = {"rain", "recent_rain", "cloud", "wind", "light", "thunder"}
STORY_ROLES = {"han-li", "nangong-wan", "zi-ling", "mo-jiao"}
ENTITY_KINDS = {
    "han-li": "player", "nangong-wan": "nangong_wan", "zi-ling": "zi_ling", "mo-jiao": "mo_jiao",
    "fox-1": "fire_fox", "fox-2": "fire_fox", "crow-1": "fire_crow", "crow-2": "fire_crow",
    "pine-1": "pine", "pine-2": "pine",
}
MEETING_DISTANCE = 4.0
MEETING_HEIGHT = 2.0
SPAWN_CLEARANCE = 1.0
WET_PINE_MOISTURE = 0.6
MAX_PINE_HEAT = 3.0
RECENT_RAIN_MAX_AGE = 15 * 24
_ORIGIN = -42
_SPACING = 3
_COORDINATES = range(_ORIGIN, -_ORIGIN + 1, _SPACING)


def height_at(layout: dict, position) -> float:
    """对 [x, y, z] 的水平位置作双线性高度插值，越界坐标夹到边缘。"""
    terrain = layout["terrain"]
    grid = terrain["heights"]
    x, z = _grid_position(terrain, position)
    x = min(max(x, 0), len(grid[0]) - 1)
    z = min(max(z, 0), len(grid) - 1)
    i, j = math.floor(x), math.floor(z)
    next_i, next_j = min(i + 1, len(grid[0]) - 1), min(j + 1, len(grid) - 1)
    near = grid[j][i] + (x - i) * (grid[j][next_i] - grid[j][i])
    far = grid[next_j][i] + (x - i) * (grid[next_j][next_i] - grid[next_j][i])
    return near + (z - j) * (far - near)


def region_at(layout: dict, position) -> str:
    """返回最近格点的区域，地图外返回空字符串。"""
    terrain = layout["terrain"]
    x, z = _grid_position(terrain, position)
    grid = terrain["region_ids"]
    if 0 <= x <= len(grid[0]) - 1 and 0 <= z <= len(grid) - 1:
        return grid[math.floor(z + 0.5)][math.floor(x + 0.5)]
    return ""


def _grid_position(terrain, position):
    x0, z0 = terrain["origin_xz"]
    spacing = terrain["spacing"]
    return (position[0] - x0) / spacing, (position[2] - z0) / spacing


def _grid_point(terrain, x, z):
    x0, z0 = terrain["origin_xz"]
    spacing = terrain["spacing"]
    return [x0 + x * spacing, terrain["heights"][z][x], z0 + z * spacing]


def _stream_projection(stream, position):
    """返回水平最近中心线点与该线段切向，按游程优先解决并列。"""
    x, _, z = position
    closest = None
    distance = math.inf
    for start, end in zip(stream, stream[1:]):
        dx, dz = end[0] - start[0], end[2] - start[2]
        length_sq = dx * dx + dz * dz
        if not length_sq:
            continue
        fraction = ((x - start[0]) * dx + (z - start[2]) * dz) / length_sq
        fraction = min(1, max(0, fraction))
        px, pz = start[0] + fraction * dx, start[2] + fraction * dz
        distance_sq = (x - px) ** 2 + (z - pz) ** 2
        if distance_sq < distance:
            distance = distance_sq
            closest = (px, pz, dx, dz)
    return closest


def _ridge_peak(terrain):
    return max(_region_points(terrain, "ridge"), key=lambda point: point[1])


def _region_points(terrain, region):
    for z, row in enumerate(terrain["region_ids"]):
        for x, area in enumerate(row):
            if area == region:
                yield _grid_point(terrain, x, z)


def _horizontal(position, other):
    return math.hypot(position[0] - other[0], position[2] - other[2])


def _generate_terrain(rng, family_rng, ridge_side, stream_direction):
    ridge_x, ridge_z = DIRECTIONS[ridge_side]
    stream_x, stream_z = DIRECTIONS[stream_direction]
    offset_x, offset_z = rng.uniform(-4, 4), rng.uniform(-4, 4)
    reach = rng.uniform(11, 15)
    bend = rng.uniform(2, 5) * family_rng.choice((-1, 1))
    channel = family_rng.choice(("bend", "s_curve", "double_bend"))
    curve = rng.uniform(-1, 1)
    stream = []
    for step in range(-4, 5):
        t = step / 4
        shape = 1 - t * t
        if channel == "s_curve":
            shape *= 2 * t
        elif channel == "double_bend":
            shape *= math.cos(math.pi * t)
        across = bend * shape + curve * t
        stream.append([round(offset_x + reach * t * stream_x - across * stream_z, 3), 0,
                       round(offset_z + reach * t * stream_z + across * stream_x, 3)])

    distance = rng.uniform(22, 26)
    ridge = [offset_x + distance * ridge_x, 0, offset_z + distance * ridge_z]
    offset = rng.uniform(-5, 5)
    distance = rng.uniform(16, 20)
    valley = [offset_x - distance * ridge_x - offset * ridge_z, 0,
              offset_z - distance * ridge_z + offset * ridge_x]
    wetland = stream[4]
    centers = {"pine_valley": valley, "wetland": wetland, "ridge": ridge}
    relief = rng.uniform(7, 12)
    ridge_width = family_rng.uniform(7.5, 13.5) + rng.uniform(-0.5, 0.5)
    taper = family_rng.uniform(1.5, 2.8) + rng.uniform(-0.1, 0.1)
    noise_x, noise_z = rng.uniform(0.06, 0.2), rng.uniform(0.06, 0.2)
    heights, surfaces, region_ids = [], [], []
    for z in _COORDINATES:
        height_row, surface_row, region_row = [], [], []
        for x in _COORDINATES:
            position = [x, 0, z]
            parallel = (x - ridge[0]) * ridge_x + (z - ridge[2]) * ridge_z
            across = -(x - ridge[0]) * ridge_z + (z - ridge[2]) * ridge_x
            peak = relief * math.exp(-(parallel / ridge_width) ** 2 - (across / (ridge_width * taper)) ** 2)
            sx, sz, _, _ = _stream_projection(stream, position)
            river_distance = math.hypot(x - sx, z - sz)
            basin = 2.1 * math.exp(-(river_distance / 5) ** 2)
            rolling = 0.7 * math.sin(noise_x * (x - offset_x)) + 0.6 * math.cos(noise_z * (z - offset_z))
            region = min(centers, key=lambda item: _horizontal(position, centers[item]))
            if river_distance <= _SPACING:
                region = "wetland"
            surface = {"pine_valley": "forest", "wetland": "mud", "ridge": "rock"}[region]
            height_row.append(round(peak - basin + rolling, 3))
            surface_row.append("water" if river_distance <= 2 else surface)
            region_row.append(region)
        heights.append(height_row)
        surfaces.append(surface_row)
        region_ids.append(region_row)

    terrain = {"origin_xz": [_ORIGIN, _ORIGIN], "spacing": _SPACING, "heights": heights,
               "surfaces": surfaces, "region_ids": region_ids, "stream": stream}
    grid_layout = {"terrain": terrain}
    for point in stream:
        point[1] = round(height_at(grid_layout, point) + 0.2, 3)
    terrain["lake"] = {"position": list(wetland), "size_xz": [rng.randint(5, 8), rng.randint(6, 11)]}
    for region in ("pine_valley", "wetland"):
        centers[region] = min(_region_points(terrain, region), key=lambda point: _horizontal(point, centers[region]))
    centers["ridge"] = _ridge_peak(terrain)
    terrain["adjacency"] = _adjacency(terrain)
    return terrain, {region: {"name": REGION_NAMES[region], "center": center} for region, center in centers.items()}


def _available(terrain, x, z):
    cells = terrain["surfaces"]
    return 0 <= z < len(cells) and 0 <= x < len(cells[0]) and cells[z][x] != "blocked"


def _adjacency(terrain):
    adjacency = {region: set() for region in REGION_NAMES}
    for z, row in enumerate(terrain["region_ids"]):
        for x, region in enumerate(row):
            if not _available(terrain, x, z):
                continue
            for i, j in ((x + 1, z), (x, z + 1)):
                if _available(terrain, i, j):
                    neighbor = terrain["region_ids"][j][i]
                    if neighbor != region:
                        adjacency[region].add(neighbor)
                        adjacency[neighbor].add(region)
    return {region: sorted(other) for region, other in adjacency.items()}


def _condition_value(conditions, field, region, default):
    value = conditions.get(field, default)
    return value.get(region, default) if isinstance(value, dict) else value


def _weather(rng, conditions):
    result = {}
    for region in REGION_NAMES:
        rain = _condition_value(conditions, "rain", region, rng.choice((0.0, 0.0, rng.uniform(0.12, 0.7))))
        past_rain = rng.random() < 0.25
        recent = _condition_value(conditions, "recent_rain", region, rain > 0 or past_rain)
        result[region] = {
            "rain": rain,
            "recent_rain": recent,
            "rain_history": 14.0 if recent else 0.0,
            "last_rain_tick": -120 if recent else None,
            "cloud": _condition_value(conditions, "cloud", region, round(rng.uniform(0.55 if rain else 0.05, 0.95), 3)),
            "wind": list(_condition_value(conditions, "wind", region, [round(rng.uniform(-3, 3), 3), 0.0,
                                                                         round(rng.uniform(-3, 3), 3)])),
            "light": _condition_value(conditions, "light", region, round(rng.uniform(0.2, 0.9), 3)),
            "thunder": _condition_value(conditions, "thunder", region, 0.0),
        }
    return result


def _bank_side(terrain, position):
    px, pz, dx, dz = _stream_projection(terrain["stream"], position)
    signed_distance = (dx * (position[2] - pz) - dz * (position[0] - px)) / math.hypot(dx, dz)
    if abs(signed_distance) <= terrain["spacing"] / 4:
        return 0
    return 1 if signed_distance > 0 else -1


def _behind_ridge(layout, position):
    peak = _ridge_peak(layout["terrain"])
    valley = layout["regions"]["pine_valley"]["center"]
    dx, dz = peak[0] - valley[0], peak[2] - valley[2]
    return (position[0] - peak[0]) * dx + (position[2] - peak[2]) * dz > math.hypot(dx, dz)


def _entity_positions(layout, requested, conditions, rng):
    regions = layout["regions"]
    terrain = layout["terrain"]
    valley = regions["pine_valley"]["center"]
    spawn_region = conditions.get("spawn_region", "pine_valley")
    spawn_needs_bank = any("stream_bank" in fields for fields in requested.values())
    templates = {
        "han-li": (spawn_region, -2, 5, 4.0), "fox-1": ("pine_valley", -4, -2, 0.0),
        "fox-2": ("pine_valley", 5, -4, 0.0), "crow-1": ("ridge", 2, 0, 4.0),
        "crow-2": ("wetland", -3, -7, 5.0), "nangong-wan": ("ridge", 5, 6, 2.0),
        "zi-ling": ("wetland", 5, 1, 2.0), "mo-jiao": ("ridge", -5, -6, 2.0),
        "pine-1": ("pine_valley", 1, -3, 0.0), "pine-2": ("pine_valley", 3, 2, 0.0),
    }
    positions = {}
    for entity_id, (region, dx, dz, altitude) in templates.items():
        overrides = requested.get(entity_id, {})
        if "position" in overrides:
            positions[entity_id] = list(overrides["position"])
            continue
        if conditions.get("together") and entity_id in ("nangong-wan", "mo-jiao") and "region" not in overrides:
            player = positions["han-li"]
            direction = 1 if entity_id == "nangong-wan" else -1
            positions[entity_id] = [player[0] + direction * 1.3, player[1], player[2] + 0.7]
            continue
        region = overrides.get("region", region)
        center = regions[region]["center"]
        site = [center[0] + dx + rng.uniform(-0.65, 0.65), 0, center[2] + dz + rng.uniform(-0.65, 0.65)]
        if entity_id == "han-li" and region == "wetland":
            sx, sz, vx, vz = _stream_projection(terrain["stream"], center)
            length = math.hypot(vx, vz)
            site = [sx - 5 * vz / length, 0, sz + 5 * vx / length]
        if entity_id == "han-li" and conditions.get("entering_valley") and _horizontal(site, valley) < 2:
            site[2] += 3
        possible = [site]
        possible.extend(
            _grid_point(terrain, x, z)
            for z, row in enumerate(terrain["heights"])
            for x in range(len(row))
        )
        bank = overrides.get("stream_bank")
        behind = overrides.get("behind_ridge")
        must_match_region = not (bank or behind) or "region" in overrides
        for candidate in sorted(possible, key=lambda point: _horizontal(point, site)):
            actual_region = region_at(layout, candidate)
            if not actual_region or (must_match_region and actual_region != region):
                continue
            if any(_horizontal(candidate, placed) < 1.2 for placed in positions.values()):
                continue
            if entity_id == "han-li" and spawn_needs_bank and not _bank_side(terrain, candidate):
                continue
            if bank:
                relative_bank = _bank_side(terrain, positions["han-li"]) * _bank_side(terrain, candidate)
                if relative_bank != (1 if bank == "same" else -1):
                    continue
            if behind is not None and _behind_ridge(layout, candidate) != behind:
                continue
            site = candidate
            break
        positions[entity_id] = [round(site[0], 3), round(height_at(layout, site) + altitude, 3), round(site[2], 3)]
    return positions


def generate_layout(family: str, seed: int, conditions: dict | None = None) -> dict:
    """根据布局族、种子和显式条件生成一份可 JSON 序列化的参考初态。"""
    conditions = {} if conditions is None else conditions
    entropy = hashlib.sha256(f"{family}\0{seed}".encode()).digest()
    rng = Random(int.from_bytes(entropy, "big"))
    family_rng = Random(int.from_bytes(hashlib.sha256(family.encode()).digest(), "big"))
    axis = tuple(DIRECTIONS)
    ridge_side = conditions.get("ridge_side", rng.choice(axis))
    stream_direction = conditions.get("stream_direction", rng.choice(axis))
    terrain, regions = _generate_terrain(rng, family_rng, ridge_side, stream_direction)
    layout = {"layout_family": family, "seed": seed, "terrain": terrain, "regions": regions,
              "weather": _weather(rng, conditions), "entities": {}}
    requested = deepcopy(conditions.get("entities", {}))
    positions = _entity_positions(layout, requested, conditions, rng)
    valley = regions["pine_valley"]["center"]
    for entity_id, kind in ENTITY_KINDS.items():
        position = positions[entity_id]
        region = region_at(layout, position)
        velocity = [0.0, 0.0, 0.0]
        if entity_id == "han-li" and ("spawn_speed" in conditions or conditions.get("entering_valley")):
            speed = conditions.get("spawn_speed", 12.0)
            dx, dz = valley[0] - position[0], valley[2] - position[2]
            if not conditions.get("entering_valley"):
                dx, dz = 1.0, 0.0
            length = math.hypot(dx, dz)
            if length:
                velocity = [speed * dx / length, 0.0, speed * dz / length]
        overrides = requested.get(entity_id, {})
        velocity = list(overrides.get("velocity", velocity))
        speed = math.hypot(*velocity)
        facing = [component / speed for component in velocity] if speed else [0.0, 0.0, -1.0]
        entity = {"kind": kind, "position": position, "region": region, "alive": True,
                  "injury": 0.0, "phase": "idle", "phase_tick": 0, "velocity": velocity, "direction": facing}
        if entity_id in STORY_ROLES:
            entity["role"] = entity_id
        if kind == "pine":
            weather = layout["weather"].get(region, {})
            wet = conditions.get("wet_pines", weather.get("recent_rain") or weather.get("rain"))
            moisture = rng.uniform(0.63, 0.92) if wet else rng.uniform(0.04, 0.27)
            entity.update(moisture=round(moisture, 3), heat=0.0, burning=False, scorched=False,
                          fire=0.45 if overrides.get("burning") else 0.0,
                          height=round(rng.uniform(3.8, 7.2), 2))
        if entity_id == "zi-ling":
            entity["veiled"] = True
        entity.update({field: value for field, value in overrides.items()
                       if field not in {"position", "region", "velocity", "stream_bank", "behind_ridge"}})
        layout["entities"][entity_id] = entity
    return layout


def _number(value):
    return type(value) in (float, int) and math.isfinite(value)


def _ratio(value):
    return _number(value) and 0 <= value <= 1


def _vector(value, size=3):
    return isinstance(value, (tuple, list)) and len(value) == size and all(map(_number, value))


def _grid(grids, rows, columns, cell_valid):
    return isinstance(grids, list) and len(grids) == rows and all(
        isinstance(row, list) and len(row) == columns and all(map(cell_valid, row)) for row in grids
    )


def _valid_terrain(terrain, regions):
    if not isinstance(terrain, dict) or not isinstance(regions, dict) or set(regions) != set(REGION_NAMES):
        return False
    origin, spacing, heights = (terrain.get(field) for field in ("origin_xz", "spacing", "heights"))
    if not _vector(origin, 2) or not _number(spacing) or spacing <= 0:
        return False
    if not isinstance(heights, list) or len(heights) < 2 or not isinstance(heights[0], list) or len(heights[0]) < 2:
        return False
    rows, columns = len(heights), len(heights[0])
    valid_surface = lambda value: isinstance(value, str) and value in SURFACES
    valid_region = lambda value: isinstance(value, str) and value in regions
    if not all((
        _grid(heights, rows, columns, _number),
        _grid(terrain.get("surfaces"), rows, columns, valid_surface),
        _grid(terrain.get("region_ids"), rows, columns, valid_region),
    )):
        return False

    stream = terrain.get("stream")
    if not isinstance(stream, list) or len(stream) < 2:
        return False
    if any(not _vector(point) or region_at({"terrain": terrain}, point) != "wetland" for point in stream):
        return False
    if any(_horizontal(start, end) <= 0 for start, end in zip(stream, stream[1:])):
        return False
    return all(isinstance(region, dict) and _vector(region.get("center")) for region in regions.values())


def _center_cells(layout):
    terrain = layout["terrain"]
    cells = []
    for region, data in layout["regions"].items():
        position = data["center"]
        if region_at(layout, position) != region or abs(position[1] - height_at(layout, position)) > 0.01:
            return []
        x, z = _grid_position(terrain, position)
        cells.append((math.floor(x + 0.5), math.floor(z + 0.5)))
    return cells


def _connected(layout):
    terrain = layout["terrain"]
    centers = _center_cells(layout)
    if not centers or not all(_available(terrain, *center) for center in centers):
        return False
    pending = deque([centers[0]])
    visited = {centers[0]}
    while pending:
        x, z = pending.popleft()
        for cell in ((x - 1, z), (x + 1, z), (x, z - 1), (x, z + 1)):
            if cell not in visited and _available(terrain, *cell):
                visited.add(cell)
                pending.append(cell)
    return set(centers).issubset(visited)


def _mismatch(errors, field, expected, actual):
    if isinstance(expected, (list, tuple)) and isinstance(actual, (list, tuple)):
        matches = list(expected) == list(actual)
    else:
        matches = expected == actual and (type(expected) is not bool or type(actual) is bool)
    if not matches:
        errors.append(f"{field} 预期 {expected!r}，实测 {actual!r}")


def _validate_weather(layout, conditions, errors):
    weather = layout.get("weather", {})
    for region in REGION_NAMES:
        current = weather.get(region) if isinstance(weather, dict) else None
        if not isinstance(current, dict):
            errors.append(f"{region} 缺少初始天气")
            continue
        for field in sorted(WEATHER_FIELDS):
            value = current.get(field)
            valid = {"recent_rain": lambda value: type(value) is bool, "wind": _vector}.get(field, _ratio)
            if not valid(value):
                errors.append(f"{region}.{field} 格式或范围无效，实测 {value!r}")
            if field == "recent_rain":
                history, last_tick = current.get("rain_history"), current.get("last_rain_tick")
                if not _number(history) or history < 0 or (last_tick is not None and (type(last_tick) is not int or last_tick > 0)):
                    errors.append(f"{region}.recent_rain 缺少有效的雨史，实测 {history!r}、{last_tick!r}")
                    continue
                recent = history > 0 and last_tick is not None and last_tick >= -RECENT_RAIN_MAX_AGE
                _mismatch(errors, f"{region}.recent_rain（按雨史核对）", value, recent)
                value = recent
            _mismatch(errors, f"{region}.{field}", _condition_value(conditions, field, region, value), value)


def _valid_entity(entity):
    return isinstance(entity, dict) and all((
        isinstance(entity.get("kind"), str),
        _vector(entity.get("position")), _vector(entity.get("velocity")),
        isinstance(entity.get("region"), str), type(entity.get("alive")) is bool,
        _ratio(entity.get("injury")), isinstance(entity.get("phase"), str) and bool(entity["phase"]),
    ))


def _validate_entities(layout, errors):
    entities = layout.get("entities")
    if not isinstance(entities, dict):
        errors.append("缺少初始实体表")
        return {}
    identities = {}
    occupied = []
    for entity_id, entity in entities.items():
        if not _valid_entity(entity):
            errors.append(f"{entity_id} 缺少初始实体字段或字段无效")
            continue
        kind = entity["kind"]
        role = entity.get("role", entity_id)
        if not isinstance(role, str):
            errors.append(f"{entity_id} 的角色身份无效")
            continue
        identity = role if role in STORY_ROLES else entity_id
        if identity in STORY_ROLES and (role != identity or kind != ENTITY_KINDS[identity]):
            errors.append(f"{entity_id} 的角色身份或类型不符")
        if identity in identities:
            errors.append(f"{identity} 对应多个实体")
        identities[identity] = entity
        region, position = entity["region"], entity["position"]
        actual_region = region_at(layout, position)
        if not actual_region or actual_region != region:
            errors.append(f"{entity_id} 的区域或边界无效，记录 {region!r}，实测 {actual_region!r}")
        clearance = position[1] - height_at(layout, position)
        if clearance < -0.01:
            errors.append(f"{entity_id} 位于地表以下")
        if identity == "han-li" and (clearance < SPAWN_CLEARANCE or not entity["alive"]):
            errors.append(f"出生点净空或玩家初态不合规，离地 {clearance:.3f} 米")
        if kind == "pine":
            heat = entity.get("heat")
            if (not _ratio(entity.get("moisture")) or not _number(heat) or not 0 <= heat <= MAX_PINE_HEAT
                    or not all(type(entity.get(field)) is bool for field in ("burning", "scorched"))):
                errors.append(f"{entity_id} 缺少可核验的松木状态")
        if identity == "zi-ling" and type(entity.get("veiled")) is not bool:
            errors.append(f"{entity_id} 缺少可核验的面纱状态")
        occupied.append((entity_id, entity))
    for entity_id, kind in ENTITY_KINDS.items():
        if entity_id not in identities and entity_id not in entities:
            errors.append(f"缺少实体 {entity_id}")
        elif entity_id in identities and identities[entity_id]["kind"] != kind:
            errors.append(f"{entity_id} 的初始类型不符")
    for (first_id, first), (second_id, second) in combinations(occupied, 2):
        if math.dist(first["position"], second["position"]) < 0.5:
            errors.append(f"{first_id} 与 {second_id} 初始位置冲突")
    spawn = identities.get("han-li")
    if spawn:
        position = spawn["position"]
        terrain = layout["terrain"]
        x, z = _grid_position(terrain, position)
        cell = (math.floor(x + 0.5), math.floor(z + 0.5))
        if not _available(terrain, *cell) or any(
            other["kind"] == "pine" and _horizontal(other["position"], position) < 0.75
            and other["position"][1] <= position[1] <= other["position"][1] + _tree_height(other)
            for _, other in occupied
        ):
            errors.append("出生点净空不足，地形或松木阻挡")
    return identities | {entity_id: entity for entity_id, entity in occupied if entity_id not in identities}


def _tree_height(entity):
    height = entity.get("height", 6.0)
    return height if _number(height) and height > 0 else 6.0


def _together(entities):
    ids = ("han-li", "nangong-wan", "mo-jiao")
    if any(entity_id not in entities or not entities[entity_id]["alive"] for entity_id in ids):
        return False
    return all(
        _horizontal(first, second) <= MEETING_DISTANCE and abs(first[1] - second[1]) <= MEETING_HEIGHT
        for first, second in combinations((entities[entity_id]["position"] for entity_id in ids), 2)
    )


def _validate_conditions(layout, conditions, entities, errors):
    terrain = layout["terrain"]
    stream = terrain["stream"]
    spacing = terrain["spacing"]
    if "stream_direction" in conditions:
        dx, dz = stream[-1][0] - stream[0][0], stream[-1][2] - stream[0][2]
        direction = max(DIRECTIONS, key=lambda key: dx * DIRECTIONS[key][0] + dz * DIRECTIONS[key][1])
        _mismatch(errors, "stream_direction", conditions["stream_direction"], direction if math.hypot(dx, dz) > spacing else None)
    if "ridge_side" in conditions:
        peak = _ridge_peak(terrain)
        x, z, _, _ = _stream_projection(stream, peak)
        side = conditions["ridge_side"]
        actual = [direction for direction, (dx, dz) in DIRECTIONS.items() if (peak[0] - x) * dx + (peak[2] - z) * dz > spacing]
        if side not in actual:
            errors.append(f"ridge_side 预期 {side!r}，实测主峰 {peak!r} 与最近溪段中心 [{x:.3f}, {z:.3f}]，方位 {actual!r}")
    if "together" in conditions:
        _mismatch(errors, "together", conditions["together"], _together(entities))
    if "wet_pines" in conditions:
        moistures = [entity.get("moisture") for entity in entities.values() if entity["kind"] == "pine"]
        wet = bool(moistures) and all(_ratio(value) and value >= WET_PINE_MOISTURE for value in moistures)
        _mismatch(errors, "wet_pines", conditions["wet_pines"], wet)
    player = entities.get("han-li")
    if player:
        position, velocity = player["position"], player["velocity"]
        region = region_at(layout, position)
        if "spawn_region" in conditions:
            _mismatch(errors, "spawn_region", conditions["spawn_region"], region)
        if "spawn_speed" in conditions and math.hypot(*velocity) + 1e-8 < conditions["spawn_speed"]:
            errors.append(f"spawn_speed 预期至少 {conditions['spawn_speed']} 米/秒，实测 {math.hypot(*velocity):.3f}")
        if "entering_valley" in conditions:
            valley = layout["regions"]["pine_valley"]["center"]
            toward = (valley[0] - position[0]) * velocity[0] + (valley[2] - position[2]) * velocity[2]
            _mismatch(errors, "entering_valley", conditions["entering_valley"], toward > 0)
    for entity_id, fields in conditions.get("entities", {}).items():
        entity = entities.get(entity_id)
        if not entity:
            errors.append(f"{entity_id} 缺少指定实体")
            continue
        for field, expected in fields.items():
            if field == "stream_bank":
                bank = _bank_side(terrain, entity["position"]) * _bank_side(terrain, player["position"]) if player else 0
                actual = {-1: "opposite", 1: "same"}.get(bank)
            elif field == "behind_ridge":
                actual = _behind_ridge(layout, entity["position"])
            elif field == "region":
                actual = region_at(layout, entity["position"])
            else:
                actual = entity.get(field)
            _mismatch(errors, f"{entity_id}.{field}", expected, actual)
    supported = WEATHER_FIELDS | {"stream_direction", "ridge_side", "spawn_region", "spawn_speed", "entering_valley",
                                  "together", "wet_pines", "entities"}
    for field in sorted(conditions.keys() - supported):
        errors.append(f"{field} 暂无可核验字段")


def validate_layout(layout: dict, conditions: dict | None = None) -> list[str]:
    """返回候选拒收原因。地形、位置和初始状态均直接读取候选。"""
    conditions = {} if conditions is None else conditions
    if not isinstance(layout, dict) or not _valid_terrain(layout.get("terrain"), layout.get("regions")):
        return ["地形格网、溪流或区域定义无效"]
    errors = []
    if not isinstance(layout.get("layout_family"), str) or type(layout.get("seed")) is not int:
        errors.append("缺少布局族或种子")
    if not _connected(layout):
        errors.append("松谷、湿地和山脊的地形中心无法连续到达，区域不连通")
    elif layout["terrain"].get("adjacency") != _adjacency(layout["terrain"]):
        errors.append("区域邻接记录与格网不一致")
    _validate_weather(layout, conditions, errors)
    entities = _validate_entities(layout, errors)
    if _center_cells(layout):
        _validate_conditions(layout, conditions, entities, errors)
    return errors
