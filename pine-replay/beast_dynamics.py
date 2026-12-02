"""双灵兽的共享世界状态和离线参考轨迹。"""

from dataclasses import dataclass, replace
import json
from itertools import pairwise
from math import sqrt
from pathlib import Path
from random import Random

import combat_dynamics as combat
import flight_dynamics as flight
import pine_dynamics as pine

TICK_RATE = pine.TICK_RATE
FINAL_TICK = 44 * TICK_RATE
LEAVE_TICK = 10 * TICK_RATE
RETURN_TICK = 40 * TICK_RATE
BRANCHES = ("wait", "strike", "visit")
PHASES = ("patrol", "charging", "casting", "recovering")
SPECIES = ("fox", "crow")
HELD_PATH = Path(__file__).with_name("beast_cases.json")
VALLEY = (-2.12, 1.05, 3.16)
RIDGE = (22.0, 8.5, 3.16)
RIDGE_EDGE = (10.01, 7.5, 3.16)
VISIT_ROUTE = (
    (8 * TICK_RATE, VALLEY),
    (LEAVE_TICK, RIDGE_EDGE),
    (12 * TICK_RATE, RIDGE),
    (38 * TICK_RATE, RIDGE),
    (RETURN_TICK - 1, RIDGE_EDGE),
    (42 * TICK_RATE, VALLEY),
)
FOX_TARGET = (0.0, 1.05, 0.0)


@dataclass(frozen=True)
class Beast:
    entity_id: str
    position: flight.Vec3
    heading: int
    injury: float
    phase: str = "patrol"
    age: int = 0


@dataclass(frozen=True)
class World:
    player: flight.FlightState
    pine: pine.PineState
    fox: Beast
    crow: Beast


@dataclass(frozen=True)
class Action:
    velocity: flight.Vec3 = flight.ZERO
    rain: float = 0.0
    sword: combat.Sword | None = None
    away: bool = False


@dataclass(frozen=True)
class Frame:
    state: World
    action: Action
    ray: tuple[flight.Vec3, flight.Vec3] | None = None
    hit: bool = False
    interrupted: bool = False
    pine_event: str | None = None


@dataclass(frozen=True)
class BeastCase:
    case_id: str
    group: str
    fox_injury: float
    crow_injury: float
    fox_x: float
    crow_x: float
    strike_tick: int = 0
    visit: bool = False
    rain: float = 0.0

    def initial(self) -> World:
        return World(
            flight.FlightState(VALLEY), pine.PineState(0.08),
            Beast("fox-1", (self.fox_x, 0.92, -1.8), 1, self.fox_injury),
            Beast("crow-1", (self.crow_x, 3.5, -3.8), 1, self.crow_injury),
        )

    def action(self, tick: int) -> Action:
        velocity = flight.ZERO
        away = self.visit and LEAVE_TICK <= tick < RETURN_TICK
        if self.visit:
            for (start, origin), (end, destination) in pairwise(VISIT_ROUTE):
                if start < tick <= end:
                    velocity = flight.scale(flight.sub(destination, origin), TICK_RATE / (end - start))
                    break
        rain = self.rain if 12 * TICK_RATE <= tick < 17 * TICK_RATE else 0.0
        sword = combat.Sword(0.94, (-4.65, 0.92, -1.8), 12.0) if tick == self.strike_tick and tick else None
        return Action(velocity, rain, sword, away)

    def signature(self) -> tuple:
        return self.fox_injury, self.crow_injury, self.fox_x, self.crow_x, self.strike_tick, self.visit, self.rain

    def held_combination(self) -> bool:
        return self.fox_injury >= 0.12 and self.crow_injury >= 0.25 and self.fox_x <= -5.5


def patrol_goal(species: str, heading: int) -> float:
    ends = {"fox": (-6.5, -4.65), "crow": (1.4, 5.7)}
    return ends[species][int(heading == 1)]


def patrol_distance(species: str, animal: Beast) -> float:
    return max(0.0, (patrol_goal(species, animal.heading) - animal.position[0]) * animal.heading)


def update_beast(
    species: str, animal: Beast, speed: float, drag: float, healing: float,
    trigger: float, durations: tuple,
) -> Beast:
    injury = max(0.0, animal.injury - healing)
    if animal.phase == "patrol":
        distance = patrol_distance(species, animal)
        if distance > trigger:
            dx = min(distance, max(0.0, speed - drag * animal.injury)) * animal.heading
            return replace(animal, position=flight.add(animal.position, (dx, 0.0, 0.0)), injury=injury, age=animal.age + 1)
        return replace(animal, phase="charging", age=0, injury=injury)
    phase_index = PHASES.index(animal.phase)
    if animal.age + 1 < durations[phase_index - 1]:
        return replace(animal, injury=injury, age=animal.age + 1)
    if animal.phase == "recovering":
        return replace(animal, phase="patrol", age=0, heading=-animal.heading, injury=injury)
    return replace(animal, phase=PHASES[phase_index + 1], age=0, injury=injury)


def reference_beast(species: str, animal: Beast) -> Beast:
    if species == "fox":
        return update_beast(species, animal, 0.95 / TICK_RATE, 0.38 / TICK_RATE, 0.011 / TICK_RATE, 0.12, (30, 120, 34))
    return update_beast(species, animal, 1.85 / TICK_RATE, 0.62 / TICK_RATE, 0.017 / TICK_RATE, 0.17, (18, 44, 27))


def fox_fire_axis(fox: Beast) -> tuple[flight.Vec3, flight.Vec3]:
    return flight.add(fox.position, (0.5, 0.13, 0.20)), FOX_TARGET


def advance(state: World, action: Action, predict_beast, judge, fly, update_pine) -> Frame:
    fox = predict_beast("fox", state.fox)
    crow = predict_beast("crow", state.crow)
    ray, hit, interrupted = None, False, False
    if action.sword:
        ray = combat.sword_line(state.player.position, action.sword)
        distance = sqrt(flight.segment_point_squared(*ray, fox.position))
        hit, injury, interrupted = judge(distance, action.sword.effort, fox.injury, fox.phase)
        fox = replace(fox, injury=injury)
        if interrupted:
            fox = replace(fox, phase="recovering", age=0)

    fire = 1.75 if fox.phase == "casting" else 0.0
    start, end = fox_fire_axis(fox)
    player, _ = fly(state.player, flight.FlightAction(action.velocity, fire, start, end, 0.66))
    tree, event = update_pine(state.pine, pine.PineAction(action.rain, fire))
    return Frame(World(player, tree, fox, crow), action, ray, hit, interrupted, event)


def reference_step(state: World, action: Action) -> Frame:
    return advance(state, action, reference_beast, combat.reference_judge, flight.reference_step, pine.reference_step)


def rollout(case: BeastCase, step, *, mask_sword: bool = False):
    state = case.initial()
    yield Frame(state, Action())
    for tick in range(1, FINAL_TICK + 1):
        action = case.action(tick)
        frame = step(state, replace(action, sword=None) if mask_sword else action)
        state = frame.state
        yield frame


def held_cases() -> list[BeastCase]:
    return [BeastCase(**row) for row in json.loads(HELD_PATH.read_text(encoding="utf-8"))]


def training_cases(seed: int, count: int) -> list[BeastCase]:
    rng = Random(seed)
    used = {case.signature() for case in held_cases()}
    cases = []
    while len(cases) < count:
        case = BeastCase(
            f"beast-train-{len(cases):03}", "训练",
            rng.randint(0, 75) / 100, rng.randint(0, 75) / 100,
            rng.randint(-648, -476) / 100, rng.randint(142, 553) / 100,
            rng.choice([0, rng.randint(90, 165)]), rng.choice([True, False]), rng.choice([0, 0.2, 0.5, 0.65]),
        )
        key = case.signature()
        if key not in used and not case.held_combination():
            used.add(key)
            cases.append(case)
    return cases
