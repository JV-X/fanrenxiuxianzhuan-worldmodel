"""剑气输入、松林共同状态与离线参考推演。"""

from dataclasses import dataclass, replace
import json
from math import sqrt
from pathlib import Path
from random import Random

import flight_dynamics as flight
import pine_dynamics as pine

TICK_RATE = pine.TICK_RATE
FINAL_TICK = 10 * TICK_RATE
BRANCHES = ("wait", "miss", "light", "heavy")
PHASES = ("charge", "cast")
FOX_TARGET = (-4.6, 0.92, -1.8)
FIRE_START = (-4.10, 1.05, -1.60)
FIRE_END = (0.0, 1.05, 0.0)
PATH = flight.FlightCase("combat-flight", "剑气回放", speed=1.6, depart_s=3.25, lift=0.0)
HELD_PATH = Path(__file__).with_name("combat_cases.json")


@dataclass(frozen=True)
class Sword:
    effort: float
    aim: flight.Vec3
    reach: float


@dataclass(frozen=True)
class CombatAction:
    spell: str = "idle"
    fire_effort: float = 0.0
    velocity: flight.Vec3 = flight.ZERO
    rain: float = 0.0
    sword: Sword | None = None


@dataclass(frozen=True)
class CombatState:
    player: flight.FlightState
    pine: pine.PineState
    fox_injury: float = 0.0
    phase: str = "idle"
    interrupted: bool = False


@dataclass(frozen=True)
class CombatFrame:
    state: CombatState
    action: CombatAction
    ray: tuple[flight.Vec3, flight.Vec3] | None = None
    hit: bool = False
    interrupt: bool = False
    exposure: float = 0.0
    pine_event: str | None = None


@dataclass(frozen=True)
class CombatCase:
    case_id: str
    group: str
    strike_s: float
    effort: float = 0.0
    offset: float = 0.0
    reach: float = 12.0
    fox_injury: float = 0.0
    rain: float = 0.0
    fire_effort: float = 1.75

    def initial(self) -> CombatState:
        return CombatState(PATH.initial(), pine.PineState(0.08), self.fox_injury)

    def action(self, tick: int) -> CombatAction:
        phase = "idle"
        if TICK_RATE <= tick < 3 * TICK_RATE:
            phase = "charging"
        elif 3 * TICK_RATE <= tick < 8 * TICK_RATE:
            phase = "casting"
        elif 8 * TICK_RATE <= tick < 9 * TICK_RATE:
            phase = "recovering"
        sword = None
        if self.effort and tick == round(self.strike_s * TICK_RATE):
            sword = Sword(self.effort, flight.add(FOX_TARGET, (0.0, self.offset, 0.0)), self.reach)
        return CombatAction(
            phase, self.fire_effort if phase == "casting" else 0.0, PATH.action(tick).velocity,
            self.rain if tick < 4 * TICK_RATE else 0.0, sword,
        )

    def sample_key(self) -> tuple:
        shot = (round(self.strike_s * TICK_RATE), self.effort, self.offset, self.reach) if self.effort else None
        return self.fox_injury, self.rain, self.fire_effort, shot

    def held_combination(self) -> bool:
        return bool(self.effort and (
            0.10 <= abs(self.offset) <= 0.24
            or (round(self.strike_s * TICK_RATE) in (48, 84) and self.fox_injury == 0.0)
        ))


def sword_line(position: flight.Vec3, sword: Sword) -> tuple[flight.Vec3, flight.Vec3]:
    start = flight.add(position, (0.0, 0.42, 0.0))
    direction = flight.sub(sword.aim, start)
    length = sqrt(flight.dot(direction, direction))
    end = flight.add(start, flight.scale(direction, sword.reach / length)) if length else start
    return start, end


def hit_candidate(ray: tuple[flight.Vec3, flight.Vec3]) -> float:
    return sqrt(flight.segment_point_squared(*ray, FOX_TARGET))


def advance(
    state: CombatState, action: CombatAction, judge, flight_step, pine_step,
) -> CombatFrame:
    phase = "interrupted" if state.interrupted and action.spell in ("charging", "casting") else action.spell
    ray, hit, interrupt, injury = None, False, False, state.fox_injury
    if action.sword:
        ray = sword_line(state.player.position, action.sword)
        hit, injury, interrupt = judge(hit_candidate(ray), action.sword.effort, state.fox_injury, phase)
    if interrupt:
        phase = "interrupted"

    fire = action.fire_effort if phase == "casting" else 0.0
    fire_action = flight.FlightAction(action.velocity, fire, FIRE_START, FIRE_END, 0.66)
    player, exposure = flight_step(state.player, fire_action)
    tree, event = pine_step(state.pine, pine.PineAction(action.rain, fire))
    next_state = replace(
        state, player=player, pine=tree, fox_injury=injury,
        phase=phase, interrupted=state.interrupted or interrupt,
    )
    return CombatFrame(next_state, action, ray, hit, interrupt, exposure, event)


def reference_judge(distance: float, effort: float, injury: float, phase: str) -> tuple[bool, float, bool]:
    if distance > 0.46:
        return False, injury, False
    damage = 0.32 * effort * (1.0 - 0.25 * injury)
    limit = {"charging": 0.105, "casting": 0.235}.get(phase, float("inf"))
    broke = damage + 0.14 * injury >= limit
    return True, min(1.0, injury + damage), broke


def reference_step(state: CombatState, action: CombatAction) -> CombatFrame:
    return advance(state, action, reference_judge, flight.reference_step, pine.reference_step)


def rollout(case: CombatCase, step, *, mask_sword: bool = False):
    state = case.initial()
    yield CombatFrame(state, CombatAction())
    for tick in range(1, FINAL_TICK + 1):
        action = case.action(tick)
        result = step(state, replace(action, sword=None) if mask_sword else action)
        state = result.state
        yield replace(result, action=action) if mask_sword else result


def held_cases() -> list[CombatCase]:
    return [CombatCase(**row) for row in json.loads(HELD_PATH.read_text(encoding="utf-8"))]


def training_cases(seed: int, count: int) -> list[CombatCase]:
    rng = Random(seed)
    used = {case.sample_key() for case in held_cases()}
    cases = []
    while len(cases) < count:
        case = CombatCase(
            f"combat-train-{len(cases):03}", "训练",
            strike_s=rng.randint(25, 223) / TICK_RATE,
            effort=rng.choice([0.0, rng.randint(12, 99) / 100, rng.randint(12, 99) / 100]),
            offset=rng.randint(-105, 105) / 100,
            reach=rng.choice([3.5, 5.5, 7.0, 10.0, 12.0]),
            fox_injury=rng.choice([0, 0, rng.randint(0, 78) / 100]),
            rain=rng.choice([0, 0.25, 0.55, 0.9]),
            fire_effort=rng.choice([1.25, 1.5, 1.75, 2.0]),
        )
        key = case.sample_key()
        if key not in used and not case.held_combination():
            used.add(key)
            cases.append(case)
    return cases
