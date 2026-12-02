"""御剑动作、共享扫掠几何与离线参考推演。单位为米和世界秒。"""

from dataclasses import dataclass, replace
from itertools import pairwise
import json
from math import cos, sin, sqrt
from pathlib import Path
from random import Random

from pine_dynamics import FINAL_TICK, TICK_RATE

Vec3 = tuple[float, float, float]
ZERO = (0.0, 0.0, 0.0)
DEFAULT_TRIO = {"direct": "show-direct", "graze": "show-graze", "avoid": "show-avoid"}
HELD_PATH = Path(__file__).with_name("flight_cases.json")


def add(a: Vec3, b: Vec3) -> Vec3:
    return tuple(x + y for x, y in zip(a, b))


def sub(a: Vec3, b: Vec3) -> Vec3:
    return tuple(x - y for x, y in zip(a, b))


def scale(vector: Vec3, multiplier: float) -> Vec3:
    return tuple(value * multiplier for value in vector)


def dot(a: Vec3, b: Vec3) -> float:
    return sum(x * y for x, y in zip(a, b))


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class FlightState:
    position: Vec3
    injury: float = 0.0


@dataclass(frozen=True)
class FlightAction:
    velocity: Vec3 = ZERO
    effort: float = 0.0
    fire_start: Vec3 = ZERO
    fire_end: Vec3 = ZERO
    radius: float = 1.0


@dataclass(frozen=True)
class FlightFrame:
    state: FlightState
    action: FlightAction
    exposure: float = 0.0


@dataclass(frozen=True)
class FlightCase:
    case_id: str
    group: str
    speed: float
    lift: float = 0.0
    effort: float = 1.5
    radius: float = 0.78
    yaw: float = 0.39
    lateral: float = 0.0
    initial_injury: float = 0.0
    depart_s: float = 2.0
    fire_on_s: float = 1.0
    fire_duration_s: float = 7.0
    center: Vec3 = (-2.12, 1.05, -0.84)

    def initial(self) -> FlightState:
        return FlightState(add(self.center, (self.lateral, 0.0, 4.0)), self.initial_injury)

    def action(self, tick: int) -> FlightAction:
        t = tick / TICK_RATE
        prev = (tick - 1) / TICK_RATE
        lift = self.lift * TICK_RATE * (
            clamp(t - self.depart_s + 1, 0, 1) - clamp(prev - self.depart_s + 1, 0, 1)
        )
        travel = TICK_RATE * (
            clamp(self.speed * (t - self.depart_s), 0, 8) - clamp(self.speed * (prev - self.depart_s), 0, 8)
        )
        velocity = (0.0, lift, -travel)
        if self.effort and self.fire_on_s <= t < self.fire_on_s + self.fire_duration_s:
            axis = (2.0 * cos(self.yaw), 0.0, 2.0 * sin(self.yaw))
            return FlightAction(velocity, self.effort, sub(self.center, axis), add(self.center, axis), self.radius)
        return FlightAction(velocity)

    def signature(self) -> tuple:
        return self.initial(), tuple(self.action(tick) for tick in range(1, FINAL_TICK + 1))

    def is_held_combination(self) -> bool:
        return (
            (self.radius <= 0.65 and self.effort >= 1.7)
            or (self.speed >= 40 and self.effort >= 1.6)
            or (abs(self.yaw) >= 0.55 and self.initial_injury >= 0.40)
        )


def _segment_point_squared(start: Vec3, end: Vec3, point: Vec3) -> float:
    axis = sub(end, start)
    offset = sub(point, start)
    length = dot(axis, axis)
    residual = sub(offset, scale(axis, clamp(dot(offset, axis) / length, 0, 1))) if length else offset
    return dot(residual, residual)


def swept_distance(start: Vec3, end: Vec3, action: FlightAction) -> float:
    """两条有限三维线段的最近距离，包含零位移与平行情形。"""
    a, b = action.fire_start, action.fire_end
    u, v, w = sub(end, start), sub(b, a), sub(start, a)
    uu, uv, vv, uw, vw = dot(u, u), dot(u, v), dot(v, v), dot(u, w), dot(v, w)
    nearest = min(
        _segment_point_squared(start, end, a),
        _segment_point_squared(start, end, b),
        _segment_point_squared(a, b, start),
        _segment_point_squared(a, b, end),
    )
    denominator = uu * vv - uv * uv
    if denominator > 1e-12:
        s = (uv * vw - vv * uw) / denominator
        t = (uu * vw - uv * uw) / denominator
        if 0 <= s <= 1 and 0 <= t <= 1:
            residual = sub(add(w, scale(u, s)), scale(v, t))
            nearest = min(nearest, dot(residual, residual))
    return sqrt(nearest)


def reference_step(state: FlightState, action: FlightAction) -> tuple[FlightState, float]:
    position = add(state.position, scale(action.velocity, 1 / TICK_RATE))
    exposure = max(0.0, 1.0 - swept_distance(state.position, position, action) / action.radius) if action.effort else 0.0
    rate = 0.46 * action.effort * exposure if exposure else -0.022
    return replace(state, position=position, injury=clamp(state.injury + rate / TICK_RATE, 0, 1)), exposure


def rollout(case: FlightCase, step, *, mask_flight: bool = False):
    state = case.initial()
    yield FlightFrame(state, FlightAction())
    for tick in range(1, FINAL_TICK + 1):
        action = case.action(tick)
        model_action = replace(action, velocity=ZERO) if mask_flight else action
        state, exposure = step(state, model_action)
        yield FlightFrame(state, action, exposure)


def contact_windows(track: list[FlightFrame]) -> list[tuple[int, int]]:
    contacts = [frame.exposure > 0 for frame in track]
    changes = [tick for tick, (last, current) in enumerate(pairwise([False, *contacts, False])) if last != current]
    return list(zip(changes[::2], (stop - 1 for stop in changes[1::2]), strict=True))


def held_cases() -> list[FlightCase]:
    return [FlightCase(**row) for row in json.loads(HELD_PATH.read_text(encoding="utf-8"))]


def training_cases(seed: int, count: int) -> list[FlightCase]:
    rng = Random(seed)
    used = {case.signature() for case in held_cases()}
    cases = []
    while len(cases) < count:
        case = FlightCase(
            f"flight-train-{len(cases):03}", "训练",
            speed=rng.choice([rng.randint(8, 38) / 4, rng.randint(160, 292) / 4]),
            lift=rng.randint(0, 30) / 20, effort=rng.choice([0, 0.85, 1.25, 1.55, 1.85, 2.2]),
            radius=rng.choice([0.64, 0.7, 0.76, 0.82, 0.9]), yaw=rng.randint(-14, 14) / 20,
            lateral=rng.randint(-11, 11) / 10, initial_injury=rng.randint(0, 70) / 100,
            depart_s=rng.randint(4, 12) / 4, fire_on_s=rng.randint(0, 16) / 4,
            fire_duration_s=rng.choice([3, 5, 7, 8]),
        )
        if case.is_held_combination():
            continue
        signature = case.signature()
        if signature not in used:
            cases.append(case)
            used.add(signature)
    return cases
