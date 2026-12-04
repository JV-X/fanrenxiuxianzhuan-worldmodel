"""以固定步长推进各区天气、松木湿度和烟。"""

from hashlib import blake2b
from math import dist, isfinite

from .layouts import region_at


TICK_RATE = 24
CLEAR = {"rain": 0.0, "cloud": 0.12, "light": 1.0, "thunder": 0.0}
PROFILES = {
    "clear": CLEAR,
    "stop_rain": {"rain": 0.0, "thunder": 0.0},
    "rain": {"rain": 0.6, "cloud": 0.65, "light": 0.55, "thunder": 0.0},
    "heavy_rain": {"rain": 0.95, "cloud": 0.88, "light": 0.32, "thunder": 0.0},
    "storm": {"rain": 1.0, "cloud": 1.0, "light": 0.2, "thunder": 1.0},
}
RATE_PER_SECOND = {
    "rain": 0.45,
    "cloud": 0.5,
    "light": 0.5,
    "thunder": 0.5,
}
ZERO_WIND = (0.0, 0.0, 0.0)
WIND_CHANGE_PER_SECOND = 4.0


def initialize_weather(world):
    weather = world.setdefault("weather", {})
    for region_id in world["regions"]:
        state = weather.setdefault(region_id, {})
        for field, value in CLEAR.items():
            state.setdefault(field, value)
        state["wind"] = list(state.get("wind", ZERO_WIND))
        defaults = {field: state[field] for field in RATE_PER_SECOND}
        state["target"] = {
            **defaults,
            "wind": list(state["wind"]),
            **state.get("target", {}),
        }
        state.setdefault("rain_history", 0.0)
        state.setdefault("last_rain_tick", world["tick"] if state["rain"] > 0.0 else None)
    world.setdefault("smoke", {})


def apply_weather(world, action, emit):
    """应用已绑定的天气目标，实际值在后续步渐变。"""
    if action.get("kind") != "set_weather":
        return

    region_ids = _scope_ids(world, action)
    if not region_ids or any(region_id not in world["regions"] for region_id in region_ids):
        emit("weather_rejected", [], reason="invalid_scope")
        return

    goal = action.get("goal")
    if goal is not None and (not isinstance(goal, str) or goal not in PROFILES):
        emit("weather_rejected", [], reason="invalid_goal")
        return

    target = dict(PROFILES.get(goal, {}))
    for field in RATE_PER_SECOND:
        if field in action:
            value = action[field]
            if not _finite_number(value) or not 0.0 <= value <= 1.0:
                emit("weather_rejected", [], reason="invalid_value", field=field)
                return
            target[field] = float(value)
    if "wind" in action:
        wind = action["wind"]
        if not isinstance(wind, (list, tuple)) or len(wind) != 3 or not all(map(_finite_number, wind)):
            emit("weather_rejected", [], reason="invalid_value", field="wind")
            return
        target["wind"] = [float(value) for value in wind]
    if not target:
        emit("weather_rejected", [], reason="missing_goal")
        return

    for region_id in region_ids:
        world["weather"][region_id]["target"].update(target)
    emit("weather_set", [], region_ids=region_ids, goal=goal, target=target)


def _scope_ids(world, action):
    if "scope_ids" in action:
        region_ids = action["scope_ids"]
        if isinstance(region_ids, (list, tuple)) and all(isinstance(item, str) for item in region_ids):
            return list(dict.fromkeys(region_ids))
        return []

    scope = action.get("scope", "current")
    if scope == "global":
        return list(world["regions"])

    region_id = action.get("region_id")
    if scope == "current" and region_id is None:
        player = world["entities"].get("han-li", {})
        region_id = world.get("player_region") or _entity_region(player)
    if scope in ("current", "region") and isinstance(region_id, str):
        return [region_id]
    return []


def _entity_region(entity):
    return entity.get("region_id") or entity.get("region")


def _finite_number(value):
    return isinstance(value, (float, int)) and not isinstance(value, bool) and isfinite(value)


def _approach(value, goal, step):
    delta = goal - value
    if abs(delta) <= step:
        return goal
    return value + max(-step, min(step, delta))


def update_weather(world, emit):
    """每步推进实际天气，然后用各区实际天气更新树木和烟。"""
    tick = world["tick"]
    for region_id, state in world["weather"].items():
        target = state["target"]
        for field, rate in RATE_PER_SECOND.items():
            state[field] = _approach(state[field], target[field], rate / TICK_RATE)
        state["wind"] = [
            _approach(value, goal, WIND_CHANGE_PER_SECOND / TICK_RATE)
            for value, goal in zip(state["wind"], target["wind"])
        ]
        if state["rain"] > 0.0:
            state["rain_history"] += state["rain"] / TICK_RATE
            state["last_rain_tick"] = tick
        if tick > 0 and tick % TICK_RATE == 0 and state["rain"] > 0.0 and state["thunder"] > 0.0:
            intensity = state["rain"] * state["thunder"]
            if _lightning_draw(world["seed"], tick, region_id) < 0.38 * intensity:
                emit("weather_lightning", [], region_id=region_id, source="weather", intensity=intensity)

    for entity_id, entity in world["entities"].items():
        if entity["kind"] != "pine":
            continue
        region_id = _entity_region(entity)
        state = world["weather"].get(region_id)
        if state is None:
            continue

        _update_moisture(entity, state)
        if entity.get("burning") and "position" in entity and tick % (TICK_RATE // 2) == 0:
            _emit_smoke(world, entity_id, entity, region_id)

    _update_smoke(world)


def _lightning_draw(seed, tick, region_id):
    key = f"{seed}:weather_lightning:{region_id}:{tick}".encode()
    digest = blake2b(key, digest_size=8).digest()
    return int.from_bytes(digest, "big") / (1 << 64)


def _update_moisture(tree, weather):
    if weather["rain"] > 0.0:
        rate = 0.18 * weather["rain"]
    else:
        wind_speed = dist(weather["wind"], ZERO_WIND)
        rate = -(0.002 + 0.006 * weather["light"] + 0.002 * wind_speed)
    tree["moisture"] = min(1.0, max(0.0, tree.get("moisture", 0.0) + rate / TICK_RATE))


def _emit_smoke(world, entity_id, entity, region_id):
    smoke_id = f"smoke:{entity_id}:{world['tick']}"
    x, y, z = entity["position"]
    world["smoke"][smoke_id] = {
        "id": smoke_id,
        "source_id": entity_id,
        "region_id": region_id,
        "position": [x, y + 1.0, z],
        "density": min(1.0, max(0.2, entity.get("fire", 1.0))),
    }


def _update_smoke(world):
    expired_ids = []
    for smoke_id, smoke in world["smoke"].items():
        weather = world["weather"].get(smoke["region_id"])
        if weather is None:
            expired_ids.append(smoke_id)
            continue
        wind_x, wind_y, wind_z = weather["wind"]
        x, y, z = smoke["position"]
        smoke["position"] = [
            x + wind_x / TICK_RATE,
            y + (wind_y + 0.5) / TICK_RATE,
            z + wind_z / TICK_RATE,
        ]
        if "terrain" in world:
            smoke["region_id"] = region_at(world, smoke["position"])
        smoke["density"] -= (0.06 + weather["rain"] * 0.10) / TICK_RATE
        if smoke["density"] <= 0.0 or not smoke["region_id"]:
            expired_ids.append(smoke_id)
    for smoke_id in expired_ids:
        del world["smoke"][smoke_id]
