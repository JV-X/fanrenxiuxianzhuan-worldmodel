"""生成松林对照回放。两条轨迹只改变局部降雨动作。"""

import argparse
import json
from math import cos, exp, sin
from pathlib import Path
from random import Random


from pine_dynamics import FINAL_TICK, TICK_RATE, PineCase, PineFrame, reference_step, rollout


DEFAULT_SEED = 20261202
DEFAULT_OUTPUT = Path(__file__).resolve().parent / "godot" / "data" / "pine_replay.json"

REGIONS = {
    "wetland": {"name": "溪潭湿地", "x_range": [-32, -12]},
    "pine_valley": {"name": "松林山谷", "x_range": [-12, 10]},
    "ridge": {"name": "裸岩山脊", "x_range": [10, 32]},
}

CLEARING = (-5.5, 5.6, 10.5)
FLIGHT = (
    (0, CLEARING),
    (5.5, (14.0, 11.8, 8.0)),
    (7.25, (15.5, 12.0, 7.0)),
    (11.0, CLEARING),
    (16.5, CLEARING),
    (24.0, (16.0, 11.5, -6.0)),
    (28.0, (15.0, 11.5, -10.0)),
    (36.0, CLEARING),
    (40.0, CLEARING),
)

RAIN_START = 2 * TICK_RATE
RAIN_STOP = 8 * TICK_RATE
CAST_START = 12 * TICK_RATE
CAST_DURATION = 4 * TICK_RATE
FIRE_EFFORT = 1.0


def ground_height(x: float, z: float) -> float:
    ridge = 5.7 * exp(-((x - 14.0) / 4.2) ** 2) * (0.78 + 0.22 * cos(z * 0.14))
    lake = 1.75 * exp(-((x + 21.0) / 5.5) ** 2 - ((z + 7.0) / 9.0) ** 2)
    return round(0.24 * sin(x * 0.22) + 0.26 * cos(z * 0.23) + ridge - lake, 3)


def build_initial(seed: int) -> dict:
    rng = Random(seed)
    tree_position = [0.0, ground_height(0, 0), 0.0]
    fox_position = [-4.6, ground_height(-4.6, -1.8), -1.8]
    placed_trees = []
    while len(placed_trees) < 75:
        x = rng.uniform(-11.8, 9.7)
        z = rng.uniform(-22.0, 22.0)
        if -7.5 < x < 6.0 and -5.0 < z < 13.0:
            continue
        placed_trees.append(
            {
                "position": [round(x, 3), ground_height(x, z), round(z, 3)],
                "height": round(rng.uniform(3.8, 7.2), 2),
                "shade": round(rng.random(), 3),
            }
        )
    return {
        "terrain": {
            "origin_xz": [-32, -24],
            "spacing": 2,
            "heights": [
                [ground_height(x, z) for x in range(-32, 33, 2)]
                for z in range(-24, 25, 2)
            ],
            "lake": {"position": [-21.0, -0.5, -7.0], "size_xz": [9.0, 15.0]},
        },
        "regions": REGIONS,
        "entities": {
            "han-li": {"kind": "player", "position": list(CLEARING)},
            "fox-1": {"kind": "fire_fox", "position": fox_position},
            "pine-1": {"kind": "pine", "position": tree_position, "height": 6.4},
        },
        "forest": placed_trees,
    }


def flight_snapshot(tick: int, focus: list[float]) -> dict:
    time = tick / TICK_RATE
    for (start_at, start), (end_at, end) in zip(FLIGHT, FLIGHT[1:]):
        if time <= end_at:
            progress = (time - start_at) / (end_at - start_at)
            blend = progress * progress * (3.0 - 2.0 * progress)
            position = [round(a + (b - a) * blend, 4) for a, b in zip(start, end)]
            break
    x = position[0]
    region = "pine_valley"
    if x < REGIONS["pine_valley"]["x_range"][0]:
        region = "wetland"
    elif x >= REGIONS["ridge"]["x_range"][0]:
        region = "ridge"
    return {"position": position, "look_at": focus, "region_id": region}


def default_cases() -> dict[str, PineCase]:
    return {
        branch: PineCase(
            branch, "松林固定回放", 0.08, RAIN_START / TICK_RATE,
            (RAIN_STOP - RAIN_START) / TICK_RATE if branch == "wet" else 0,
            1.0 if branch == "wet" else 0.0, CAST_START / TICK_RATE,
            CAST_DURATION / TICK_RATE, FIRE_EFFORT,
        )
        for branch in ("wet", "dry")
    }


def build_branch(branch: str, case: PineCase, frames: list[PineFrame], flight: list[dict]) -> dict:
    rain_start = int(case.rain_start_s * TICK_RATE)
    rain_stop = int(case.rain_end_s * TICK_RATE)
    cast_start = int(case.fire_start_s * TICK_RATE)
    cast_duration = int(case.fire_duration_s * TICK_RATE)
    actions = []
    if case.rain_intensity:
        actions.append({"tick": rain_start, "kind": "set_rain", "region_id": "pine_valley", "intensity": case.rain_intensity})
    # 干湿对照共用收雨操作。原干燥组在第 8 秒收雨时，现场本来无雨。
    if not case.rain_intensity and case.group == "松林固定回放":
        rain_stop = RAIN_STOP
    actions.append({"tick": rain_stop, "kind": "set_rain", "region_id": "pine_valley", "intensity": 0.0})
    if case.fire_effort:
        actions.append({
            "tick": cast_start, "kind": "cast_fire", "entity_id": "fox-1", "target_id": "pine-1",
            "effort": case.fire_effort, "duration_ticks": cast_duration,
        })
    actions.sort(key=lambda action: action["tick"])
    events = []
    snapshots = []

    def emit(tick: int, kind: str, **fields: object) -> None:
        events.append({"event_id": f"{branch}-{len(events) + 1}", "tick": tick, "kind": kind, **fields})

    previous_rain = 0.0
    for tick, (player, frame) in enumerate(zip(flight, frames, strict=True)):
        rain = frame.action.rain
        if rain != previous_rain:
            emit(tick, "rain_started" if rain else "rain_stopped", region_id="pine_valley")
        previous_rain = rain
        if case.fire_effort and tick == cast_start:
            emit(tick, "fire_cast", entity_id="fox-1", target_id="pine-1")
        if frame.event:
            emit(tick, frame.event, entity_id="pine-1")

        receiving_fire = frame.action.fire > 0
        phase = "idle"
        if case.fire_effort and cast_start - 2 * TICK_RATE <= tick < cast_start:
            phase = "charging"
        elif receiving_fire:
            phase = "casting"
        elif case.fire_effort and cast_start <= tick < cast_start + cast_duration + TICK_RATE:
            phase = "recovering"

        snapshots.append({
            "tick": tick,
            "weather": {"wetland": 0.0, "pine_valley": rain, "ridge": 0.0},
            "entities": {
                "han-li": player,
                "fox-1": {"phase": phase, "fire_target_id": "pine-1" if receiving_fire else None},
                "pine-1": {
                    "moisture": round(frame.state.moisture, 4),
                    "receiving_fire": receiving_fire,
                    "burning": frame.state.burning,
                    "scorched": frame.state.scorched,
                },
            },
        })
        if case.group != "松林固定回放":
            snapshots[-1]["entities"]["pine-1"]["heat"] = round(frame.state.heat, 5)
    return {"actions": actions, "snapshots": snapshots, "events": events}


def build_replay(
    seed: int,
    cases: dict[str, PineCase] | None = None,
    predicted: dict[str, list[PineFrame]] | None = None,
) -> dict:
    initial = build_initial(seed)
    x, y, z = initial["entities"]["pine-1"]["position"]
    flight = [flight_snapshot(tick, [x, round(y + 2.3, 3), z]) for tick in range(FINAL_TICK + 1)]
    cases = default_cases() if cases is None else cases
    replay = {
        "schema_version": 1,
        "rules_version": "pine-replay-1",
        "world_id": f"pine-mountain-{seed}",
        "seed": seed,
        "tick_rate": TICK_RATE,
        "initial": initial,
        "branches": {
            name: build_branch(name, case, list(rollout(case, reference_step)), flight)
            for name, case in cases.items()
        },
    }
    if predicted is not None:
        replay["model_branches"] = {
            name: build_branch(f"model-{name}", case, predicted[name], flight)
            for name, case in cases.items()
        }
    return replay


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    options = parser.parse_args()
    replay = build_replay(options.seed)
    options.output.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(replay, ensure_ascii=False, separators=(",", ":"))
    options.output.write_text(encoded + "\n", encoding="utf-8")
    print(f"已生成 {options.output}（每组 {FINAL_TICK + 1} 个快照）")


if __name__ == "__main__":
    main()
