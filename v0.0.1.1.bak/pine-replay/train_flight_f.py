"""用离线参考轨迹训练御剑 F，重载权重并评估留出题。"""

import argparse
from dataclasses import asdict, replace
from math import dist
from pathlib import Path
from time import perf_counter

import mlx.core as mx

import flight_dynamics as flight
from flight_f import FLIGHT_SHAPES, FlightF, injury_features
from flight_f_replay import build_flight_replay
from pine_dynamics import held_cases as pine_cases
from pine_dynamics import reference_step as pine_reference
from pine_dynamics import rollout as pine_rollout
from pine_f import PineF
from simulate_replay import DEFAULT_SEED
from train_pine_f import evaluate as evaluate_pines
from train_pine_f import fit_increment, write_json


HERE = Path(__file__).resolve().parent
POSITION_LIMIT = 0.03
INJURY_LIMIT = 0.025
CONTACT_TICK_LIMIT = 1


def fit(cases: list[flight.FlightCase], pine: PineF) -> tuple[FlightF, int]:
    motion_x, motion_y = [], []
    exposure_x, exposure_y = [], []
    injury_x, injury_y = [], []
    transitions = 0
    for case in cases:
        track = list(flight.rollout(case, flight.reference_step))
        transitions += len(track) - 1
        for previous, current in zip(track, track[1:]):
            old, new, action = previous.state, current.state, current.action
            movement = flight.sub(new.position, old.position)
            for speed, displacement in zip(action.velocity, movement):
                if speed:
                    motion_x.append((speed,))
                    motion_y.append(displacement)
            if current.exposure:
                ratio = flight.swept_distance(old.position, new.position, action) / action.radius
                exposure_x.append((1.0, ratio))
                exposure_y.append(current.exposure)
            if 0.0 < new.injury < 1.0:
                injury_x.append(injury_features(action.effort, current.exposure))
                injury_y.append(new.injury - old.injury)
    return FlightF({
        **pine.weights,
        "flight_motion": fit_increment(motion_x, motion_y),
        "flight_exposure": fit_increment(exposure_x, exposure_y),
        "flight_injury": fit_increment(injury_x, injury_y),
    }), transitions


def evaluate(
    cases: list[flight.FlightCase], references: dict, model: FlightF, *, mask_flight: bool = False,
) -> tuple[dict, dict]:
    rows = []
    predictions = {}
    for case in cases:
        track = list(flight.rollout(case, model.step, mask_flight=mask_flight))
        reference = references[case.case_id]
        predictions[case.case_id] = track
        paired = list(zip(track, reference, strict=True))
        position = max(dist(a.state.position, b.state.position) for a, b in paired)
        injury = max(abs(a.state.injury - b.state.injury) for a, b in paired)
        actual_windows, expected_windows = flight.contact_windows(track), flight.contact_windows(reference)
        aligned = len(actual_windows) == len(expected_windows)
        timing = max(
            (max(abs(a - b), abs(c - d)) for (a, c), (b, d) in zip(actual_windows, expected_windows)),
            default=0,
        ) if aligned else None
        rows.append({
            "case_id": case.case_id, "group": case.group,
            "passed": position <= POSITION_LIMIT and injury <= INJURY_LIMIT and aligned and timing <= CONTACT_TICK_LIMIT,
            "max_position_error_m": position, "max_injury_error": injury, "max_contact_error_ticks": timing,
            "reference_contact_ticks": expected_windows, "predicted_contact_ticks": actual_windows,
            "reference_peak_injury": max(frame.state.injury for frame in reference),
            "predicted_peak_injury": max(frame.state.injury for frame in track),
            "predicted_final_injury": track[-1].state.injury,
        })
    return {"case_count": len(rows), "passed_count": sum(row["passed"] for row in rows), "cases": rows}, predictions


def compare_routes(predictions: dict) -> dict:
    direct, graze, avoid = (
        predictions[flight.DEFAULT_TRIO[branch]] for branch in ("direct", "graze", "avoid")
    )
    peaks = [max(frame.state.injury for frame in track) for track in (direct, graze, avoid)]
    return {
        "direct": peaks[0], "graze": peaks[1], "avoid": peaks[2],
        "passed": peaks[0] > peaks[1] > peaks[2] == 0.0 and direct[-1].state.injury == 0.0,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=240)
    parser.add_argument("--pine-weights", type=Path, default=HERE / "pine_f_results/pine_f.safetensors")
    parser.add_argument("--output-dir", type=Path, default=HERE / "flight_f_results")
    parser.add_argument("--comparison", type=Path, default=HERE / "godot/data/flight_f_comparison.json")
    args = parser.parse_args()
    if args.count < 64:
        parser.error("--count 至少为 64，以覆盖受火和恢复样本")
    args.output_dir.mkdir(parents=True, exist_ok=True)

    cases, held = flight.training_cases(args.seed, args.count), flight.held_cases()
    started = perf_counter()
    fitted, transitions = fit(cases, PineF.load(args.pine_weights))
    weight_path = args.output_dir / "flight_f.safetensors"
    fitted.save(weight_path)
    model = FlightF.load(weight_path)
    fit_seconds = perf_counter() - started

    references = {case.case_id: list(flight.rollout(case, flight.reference_step)) for case in held}
    trained, predictions = evaluate(held, references, model)
    masked, masked_predictions = evaluate(held, references, model, mask_flight=True)
    baseline = FlightF({**model.pine.weights, **{name: mx.zeros(shape) for name, shape in FLIGHT_SHAPES.items()}})
    untrained, _ = evaluate(held, references, baseline)

    pine_held = pine_cases()
    pine_refs = {case.case_id: list(pine_rollout(case, pine_reference)) for case in pine_held}
    pine_regression, _ = evaluate_pines(pine_held, pine_refs, model.pine)
    report = {
        "seed": args.seed, "tick_rate": flight.TICK_RATE, "mlx_version": mx.__version__,
        "training_transition_count": transitions, "fit_and_reload_seconds": fit_seconds,
        "limits": {"position_m": POSITION_LIMIT, "injury": INJURY_LIMIT, "contact_ticks": CONTACT_TICK_LIMIT},
        "trained": trained, "masked_flight": masked, "untrained": untrained,
        "route_comparison": compare_routes(predictions),
        "masked_route_comparison": compare_routes(masked_predictions),
        "pine_regression": pine_regression,
    }
    write_json(args.output_dir / "evaluation.json", report)
    write_json(args.output_dir / "split.json", {
        "seed": args.seed, "train": [asdict(case) for case in cases], "held": [asdict(case) for case in held],
    })
    write_json(args.comparison, build_flight_replay(references, predictions), compact=True)
    print(f"训练轨迹 {len(cases)} 条，状态转移 {transitions} 步，拟合与重载 {fit_seconds:.2f} 秒")
    print(f"御剑留出：自训 F {trained['passed_count']}/{len(held)}，屏蔽飞行 {masked['passed_count']}/{len(held)}，"
          f"未训练 {untrained['passed_count']}/{len(held)}")
    print(f"松林回归：{pine_regression['passed_count']}/{len(pine_held)}")
    print(f"权重：{weight_path}")
    print(f"回放：{args.comparison}")


if __name__ == "__main__":
    main()
