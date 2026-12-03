"""用离线轨迹拟合天气、雨史、雷闪与烟团运动。"""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import blake2b
from math import gcd
from statistics import mean, median

from stage2.layouts import generate_layout, region_at
from stage2.weather import TICK_RATE


_FIELDS = ("rain", "cloud", "light", "thunder")
_EPS = 1e-10


@dataclass(frozen=True, slots=True)
class _WeatherRow:
    rates: tuple
    rain_history: tuple | None
    lightning: tuple | None


@dataclass(frozen=True, slots=True)
class _SmokeDrift:
    wind: tuple
    rain: float
    velocity: tuple
    loss: float


@dataclass(frozen=True, slots=True)
class _SmokeRelease:
    tick: int
    wind_y: float
    rain: float
    height: float
    density: float
    fire: float


def atmosphere_calibration_cases():
    """为训练补足逐渐起风、雷雨、停雨和风雨中仍在漂移的烟团。"""
    family = "stage4-world-train-atmosphere"
    conditions = {"rain": 0.0, "recent_rain": False, "wet_pines": False}
    for index in range(12):
        initial = generate_layout(family, (1 << 54) + index, conditions)
        initial["entities"]["pine-1"].update(fire=1.0, burning=True, scorched=True)
        actions = [
            {"tick": 1, "kind": "set_weather", "scope": "global", "wind": [2.4, 0.3, -1.2]},
            {"tick": 42, "kind": "set_weather", "scope": "global", "goal": "storm"},
            {"tick": 118, "kind": "set_weather", "scope": "global", "goal": "stop_rain"},
        ]
        yield {"id": f"{family}-{index:04d}", "group": "atmosphere", "initial": initial,
               "branches": {"storm_stop": actions}, "duration_ticks": 156,
               "marks": ["pine-1"], "check_ticks": [0, 42, 118, 156]}


def _draw(seed, tick, region_id):
    index = f"{seed}:weather_lightning:{region_id}:{tick}".encode()
    return int.from_bytes(blake2b(index, digest_size=8).digest(), "big") / (1 << 64)


def _seed_from_frame(frame):
    if "seed" in frame:
        return frame["seed"]
    _, separator, suffix = frame.get("world_id", "").rpartition(":")
    return int(suffix) if separator and suffix.removeprefix("-").isdecimal() else None


def _rate_rows(previous, current):
    target = current["target"]
    transitions = [(field, previous[field], current[field], target[field]) for field in _FIELDS]
    transitions.extend(("wind", old, new, goal) for old, new, goal in
                       zip(previous["wind"], current["wind"], target["wind"], strict=True))
    return tuple((field, abs(new - old) * TICK_RATE, abs(goal - new) <= _EPS)
                 for field, old, new, goal in transitions if abs(goal - old) > _EPS)


def atmosphere_rows(before_frame, after_frame, events, tick, *, seed=None):
    """提取相邻离线快照的监督样本，雷闪以当前步事件为标签。"""
    rows = []
    current_weather = after_frame["weather"]
    check_lightning = tick > 0 and tick % TICK_RATE == 0
    flashes = {event["details"]["region_id"] for event in events
               if event["kind"] == "weather_lightning" and event["tick"] == tick} if check_lightning else set()
    if check_lightning and seed is None:
        seed = _seed_from_frame(after_frame)

    for region_id, previous in before_frame["weather"].items():
        current = current_weather[region_id]
        rates = _rate_rows(previous, current)
        rain = current["rain"]
        history = ((rain, (current["rain_history"] - previous["rain_history"]) * TICK_RATE)
                   if rain > 0.0 else None)
        intensity = rain * current["thunder"]
        lightning = None
        if check_lightning and intensity > 0.0:
            draw = _draw(seed, tick, region_id) if seed is not None else None
            lightning = (intensity, draw, region_id in flashes)
        if rates or history is not None or lightning is not None:
            rows.append(_WeatherRow(rates, history, lightning))

    before_smoke = before_frame.get("smoke", {})
    for particle_id, particle in after_frame.get("smoke", {}).items():
        old = before_smoke.get(particle_id)
        if old is not None:
            state = current_weather[old["region_id"]]
            velocity = tuple((new - previous) * TICK_RATE for new, previous in
                             zip(particle["position"], old["position"], strict=True))
            loss = (old["density"] - particle["density"]) * TICK_RATE
            rows.append(_SmokeDrift(tuple(state["wind"]), state["rain"], velocity, loss))
            continue
        tree = before_frame.get("entities", {}).get(particle["source_id"], {})
        region = tree.get("region_id") or tree.get("region")
        if tree.get("burning") and "position" in tree and region in current_weather:
            state = current_weather[region]
            height = particle["position"][1] - tree["position"][1]
            rows.append(_SmokeRelease(tick, state["wind"][1], state["rain"], height,
                                      particle["density"], tree.get("fire", 1.0)))
    return rows


def _fit_lightning(observed):
    if not any(flashes for _, _, flashes in observed):
        return 0.0
    ranked = [(draw / intensity, flashes) for intensity, draw, flashes in observed if draw is not None]
    lower = max((ratio for ratio, flashes in ranked if flashes), default=0.0)
    upper = min((ratio for ratio, flashes in ranked if not flashes), default=1.0)
    upper = min(1.0, upper)
    if len(ranked) == len(observed) and lower < upper:
        return (lower + upper) / 2

    # 缺少可对齐的随机索引时，按强度拟合伯努利概率的比例系数。
    positives = sum(flashes for _, _, flashes in observed)
    negatives = [intensity for intensity, _, flashes in observed if not flashes]
    lower, upper = 0.0, 1.0
    for _ in range(40):
        scale = (lower + upper) / 2
        gradient = positives / scale - sum(intensity / (1 - scale * intensity) for intensity in negatives)
        if gradient > 0:
            lower = scale
        else:
            upper = scale
    return (lower + upper) / 2


def _fit_line(inputs, outputs, default_slope=0.0):
    if not inputs:
        return 0.0, default_slope
    center_x, center_y = mean(inputs), mean(outputs)
    spread = sum((x - center_x) ** 2 for x in inputs)
    if spread <= _EPS:
        return center_y - center_x * default_slope, default_slope
    slope = sum((x - center_x) * (y - center_y) for x, y in zip(inputs, outputs, strict=True)) / spread
    slope = max(0.0, slope)
    return center_y - center_x * slope, slope


def _fit_smoke(drift, releases):
    horizontal_power = sum(row.wind[0] ** 2 + row.wind[2] ** 2 for row in drift)
    wind_y = [row.wind[1] for row in drift]
    velocity_y = [row.velocity[1] for row in drift]
    if horizontal_power > _EPS:
        wind_gain = sum(row.wind[0] * row.velocity[0] + row.wind[2] * row.velocity[2]
                        for row in drift) / horizontal_power
        rise = mean(speed - wind_gain * wind for speed, wind in zip(velocity_y, wind_y, strict=True))
    else:
        rise, wind_gain = _fit_line(wind_y, velocity_y, default_slope=1.0)
    decay, rain_decay = _fit_line([row.rain for row in drift], [row.loss for row in drift])
    decay = max(0.0, decay)

    heights = [row.height - (wind_gain * row.wind_y + rise) / TICK_RATE for row in releases]
    initial = [(row.density + (decay + rain_decay * row.rain) / TICK_RATE, row.fire) for row in releases]
    floors = [density for density, fire in initial if density > fire + _EPS]
    return {
        "wind_gain": round(wind_gain, 12), "rise": round(rise, 12),
        "decay": round(decay, 12), "rain_decay": round(rain_decay, 12),
        "release_ticks": gcd(*(row.tick for row in releases)),
        "release_height": round(median(heights), 12) if heights else 0.0,
        "density_floor": round(median(floors), 12) if floors else 0.0,
    }


def fit_atmosphere(rows):
    """从天气状态和事件标签拟合参数，样本量随权重一同保存。"""
    rates, clipped_rates = defaultdict(list), defaultdict(list)
    histories, lightning, drift, releases = [], [], [], []
    for row in rows:
        if isinstance(row, _WeatherRow):
            for field, rate, clipped in row.rates:
                (clipped_rates if clipped else rates)[field].append(rate)
            if row.rain_history is not None:
                histories.append(row.rain_history)
            if row.lightning is not None:
                lightning.append(row.lightning)
        elif isinstance(row, _SmokeDrift):
            drift.append(row)
        elif isinstance(row, _SmokeRelease):
            releases.append(row)

    fields = (*_FIELDS, "wind")
    fitted_rates = {field: round(median(rates[field]) if rates[field] else max(clipped_rates[field], default=0.0),
                                 12) for field in fields}
    rain_gain = (sum(rain * delta for rain, delta in histories) / sum(rain * rain for rain, _ in histories)
                 if histories else 1.0)
    return {
        "rates": fitted_rates, "rain_gain": round(rain_gain, 12), "lightning_gain": _fit_lightning(lightning),
        "smoke": _fit_smoke(drift, releases),
        "samples": {
            "rates": {field: len(rates[field]) for field in fields},
            "clipped_rates": {field: len(clipped_rates[field]) for field in fields},
            "rain_history": len(histories), "lightning": len(lightning),
            "lightning_positive": sum(flashed for _, _, flashed in lightning),
            "lightning_ranked": sum(draw is not None for _, draw, _ in lightning),
            "smoke_emission": len(releases), "smoke_drift": len(drift),
            "smoke_wind": sum(any(row.wind) for row in drift),
            "smoke_rain_range": [min((row.rain for row in drift), default=0.0),
                                 max((row.rain for row in drift), default=0.0)],
        },
    }


def _substeps(tick, dt_ticks):
    if type(dt_ticks) is not int or type(tick) is not int or not 1 <= dt_ticks <= tick:
        raise ValueError("天气推进须使用有效的结束步与正整数步数")
    return range(tick - dt_ticks + 1, tick + 1)


def _advance_value(value, goal, step):
    delta = goal - value
    if abs(delta) <= step:
        return goal
    return value + max(-step, min(step, delta))


def advance_atmosphere(weights, world, tick, emit, *, dt_ticks=1):
    """逐步推进当前天气，跨多步时返回每个子步的烟团驱动场。"""
    steps = _substeps(tick, dt_ticks)
    speed = {name: rate / TICK_RATE for name, rate in weights["rates"].items()}
    weather_steps = [] if dt_ticks > 1 else None
    for substep in steps:
        for region_id, state in world["weather"].items():
            target = state["target"]
            for field in _FIELDS:
                state[field] = _advance_value(state[field], target[field], speed[field])
            state["wind"] = [_advance_value(value, goal, speed["wind"]) for value, goal in
                             zip(state["wind"], target["wind"], strict=True)]
            rain = state["rain"]
            if rain > 0.0:
                state["rain_history"] += rain * weights["rain_gain"] / TICK_RATE
                state["last_rain_tick"] = substep
            if substep % TICK_RATE == 0:
                intensity = rain * state["thunder"]
                threshold = weights["lightning_gain"] * intensity
                if threshold > 0 and _draw(world["seed"], substep, region_id) < threshold:
                    emit(substep, "weather_lightning", [], region_id=region_id, source="weather", intensity=intensity)
        if weather_steps is not None:
            weather_steps.append({region: {"rain": state["rain"], "wind": tuple(state["wind"])}
                                  for region, state in world["weather"].items()})
    return weather_steps


def advance_smoke(weights, world, tick, *, dt_ticks=1, weather_steps=None):
    """使用松木上一步的燃烧状态释放烟团，并按当前实际风雨推进。"""
    steps = _substeps(tick, dt_ticks)
    if weather_steps is None:
        weather_steps = [world["weather"]] * dt_ticks
    elif len(weather_steps) != dt_ticks:
        raise ValueError("天气切片数量须与烟团推进步数一致")
    smoke = world.setdefault("smoke", {})
    fitted = weights["smoke"]
    release_ticks = fitted["release_ticks"]
    for substep, weather in zip(steps, weather_steps, strict=True):
        if release_ticks and substep % release_ticks == 0:
            for source, tree in world["entities"].items():
                region = tree.get("region_id") or tree.get("region")
                if tree["kind"] == "pine" and tree.get("burning") and "position" in tree and region in weather:
                    particle_id = f"smoke:{source}:{substep}"
                    x, y, z = tree["position"]
                    smoke[particle_id] = {
                        "id": particle_id, "source_id": source, "region_id": region,
                        "position": [x, y + fitted["release_height"], z],
                        "density": min(1.0, max(fitted["density_floor"], tree.get("fire", 1.0))),
                    }
        for particle_id, particle in list(smoke.items()):
            state = weather.get(particle["region_id"])
            if state is None:
                del smoke[particle_id]
                continue
            x, y, z = particle["position"]
            wx, wy, wz = state["wind"]
            gain = fitted["wind_gain"]
            particle["position"] = [x + wx * gain / TICK_RATE, y + (wy * gain + fitted["rise"]) / TICK_RATE,
                                    z + wz * gain / TICK_RATE]
            if "terrain" in world:
                particle["region_id"] = region_at(world, particle["position"])
            particle["density"] -= (fitted["decay"] + state["rain"] * fitted["rain_decay"]) / TICK_RATE
            if particle["density"] <= 0.0 or not particle["region_id"]:
                del smoke[particle_id]
