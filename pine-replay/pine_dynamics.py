"""松树状态、外部动作与离线参考模拟器。"""

from dataclasses import dataclass, replace
import json
from math import ceil
from pathlib import Path
from random import Random


TICK_RATE = 24
FINAL_TICK = 40 * TICK_RATE
HELD_PATH = Path(__file__).with_name("pine_f_cases.json")


@dataclass(frozen=True)
class PineState:
    moisture: float
    heat: float = 0.0
    burn_age: int = -1
    finished: bool = False
    scorched: bool = False

    @property
    def burning(self) -> bool:
        return self.burn_age >= 0 and not self.finished


@dataclass(frozen=True)
class PineAction:
    rain: float = 0.0
    fire: float = 0.0


@dataclass(frozen=True)
class PineCase:
    case_id: str
    group: str
    initial_moisture: float
    rain_start_s: float
    rain_duration_s: float
    rain_intensity: float
    fire_start_s: float
    fire_duration_s: float
    fire_effort: float

    @property
    def rain_end_s(self) -> float:
        return self.rain_start_s + self.rain_duration_s

    def input_signature(self) -> tuple:
        return (
            self.initial_moisture,
            _effective_span(self.rain_start_s, self.rain_end_s, self.rain_intensity),
            _effective_span(self.fire_start_s, self.fire_start_s + self.fire_duration_s, self.fire_effort),
        )

    def action(self, tick: int) -> PineAction:
        rain = self.rain_intensity if self.rain_start_s * TICK_RATE <= tick < self.rain_end_s * TICK_RATE else 0.0
        fire_end = self.fire_start_s + self.fire_duration_s
        fire = self.fire_effort if self.fire_start_s * TICK_RATE <= tick < fire_end * TICK_RATE else 0.0
        return PineAction(rain, fire)


def _effective_span(start_s: float, end_s: float, intensity: float) -> tuple | None:
    first_tick = max(1, ceil(start_s * TICK_RATE))
    stop_tick = min(FINAL_TICK + 1, ceil(end_s * TICK_RATE))
    return (first_tick, stop_tick, intensity) if first_tick < stop_tick and intensity else None


@dataclass(frozen=True)
class PineFrame:
    state: PineState
    action: PineAction
    event: str | None = None


def reference_step(state: PineState, action: PineAction) -> tuple[PineState, str | None]:
    moisture_rate = 0.18 * action.rain if action.rain else -0.006
    moisture = min(1.0, max(0.0, state.moisture + moisture_rate / TICK_RATE))
    heat_rate = action.fire * (1.0 - moisture) if action.fire else -0.5
    heat = max(0.0, state.heat + heat_rate / TICK_RATE)
    updated = replace(state, moisture=moisture, heat=heat)
    if state.burning:
        updated = replace(updated, burn_age=state.burn_age + 1)
        if updated.burn_age == 30:
            return replace(updated, scorched=True), "scorched"
        if updated.burn_age == 96:
            return replace(updated, finished=True), "fire_ended"
    elif not state.finished and heat >= 1.4:
        return replace(updated, burn_age=0), "ignited"
    return updated, None


def rollout(case: PineCase, step, *, mask_actions: bool = False):
    state = PineState(case.initial_moisture)
    yield PineFrame(state, PineAction())
    for tick in range(1, FINAL_TICK + 1):
        action = case.action(tick)
        state, event = step(state, PineAction() if mask_actions else action)
        yield PineFrame(state, action, event)


def held_cases() -> list[PineCase]:
    return [PineCase(**row) for row in json.loads(HELD_PATH.read_text(encoding="utf-8"))]


def held_combination(case: PineCase) -> bool:
    recently_stopped = 0 <= case.fire_start_s - case.rain_end_s <= 1.0
    strong_after_rain = case.rain_duration_s > 0 and recently_stopped and case.fire_effort >= 1.5
    wet_long_exposure = case.initial_moisture >= 0.7 and case.fire_duration_s >= 6
    return strong_after_rain or wet_long_exposure


def training_cases(seed: int, count: int) -> list[PineCase]:
    rng = Random(seed)
    excluded = {case.input_signature() for case in held_cases()}
    cases = []
    while len(cases) < count:
        rain_start = rng.choice([1, 2, 3, 4])
        rain_duration = rng.choice([0.0, rng.randint(4, 36) / 4])
        rain = rng.randint(5, 20) / 20 if rain_duration else 0.0
        fire_start = rain_start + rain_duration + rng.randint(-4, 20) / 4
        fire_duration = rng.choice([0.0, rng.randint(4, 30) / 4, rng.randint(4, 30) / 4])
        effort = rng.randint(7, 44) / 20 if fire_duration else 0.0
        case = PineCase(
            f"train-{len(cases):03}", "训练", rng.randint(0, 100) / 100,
            rain_start, rain_duration, rain, fire_start, fire_duration, effort,
        )
        if case.input_signature() not in excluded and not held_combination(case):
            cases.append(case)
            excluded.add(case.input_signature())
    return cases
