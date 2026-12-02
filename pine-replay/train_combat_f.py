"""训练剑气 F，重载权重并验证三阶段留出。"""

import argparse
from dataclasses import asdict
from pathlib import Path

import mlx.core as mx

import combat_dynamics as combat
import flight_dynamics as flight
import pine_dynamics as pine
from combat_f import CombatF, damage_basis
from combat_f_replay import build_combat_replay
from flight_f import FlightF
from simulate_replay import DEFAULT_SEED
from train_flight_f import evaluate as evaluate_flight
from train_pine_f import evaluate as evaluate_pine
from train_pine_f import fit_increment, write_json


HERE = Path(__file__).resolve().parent
INJURY_LIMIT = 0.025
MOISTURE_LIMIT = 0.03
HEAT_LIMIT = 0.10


def _bracket(low: float, high: float, changes_at_high) -> tuple[float, float]:
    for _ in range(18):
        middle = (low + high) / 2.0
        if changes_at_high(middle):
            high = middle
        else:
            low = middle
    return low, high


def calibrate_hit_edges() -> tuple[float, float]:
    # 距离扫描只调用离线参考，收集相邻的命中与落空样本。
    return _bracket(0.0, 1.0, lambda distance: not combat.reference_judge(distance, 0.53, 0.33, "idle")[0])


def calibrate_interruption_edges(phase: str) -> list[tuple[float, float, bool]]:
    samples = []
    for injury in (0.07, 0.27, 0.47, 0.67):
        def interrupts(effort: float) -> bool:
            return combat.reference_judge(0.05, effort, injury, phase)[2]

        if interrupts(0.0) or not interrupts(1.0):
            continue
        for effort in _bracket(0.0, 1.0, interrupts):
            _, updated, result = combat.reference_judge(0.05, effort, injury, phase)
            samples.append((updated - injury, injury, result))
    return samples


def fit_interruption(samples: list[tuple[float, float, bool]]) -> tuple[float, float]:
    positives = [(damage, injury) for damage, injury, result in samples if result]
    negatives = [(damage, injury) for damage, injury, result in samples if not result]
    if not positives or not negatives:
        raise ValueError("打断样本须覆盖命中后打断与未打断")
    # 在一组候选伤势系数中寻找正负样本间隔最大的分界。
    best_gap = float("-inf")
    best = (0.0, 0.0)
    for index in range(1001):
        slope = index / 1000.0
        lower = max(damage + slope * injury for damage, injury in negatives)
        upper = min(damage + slope * injury for damage, injury in positives)
        if upper - lower > best_gap:
            best_gap = upper - lower
            best = slope, (lower + upper) / 2.0
    if best_gap <= 0:
        raise ValueError("无法分离打断训练样本")
    return best


def fit(cases: list[combat.CombatCase], base: FlightF) -> CombatF:
    hits, misses = [], []
    damage_x, damage_y = [], []
    interruptions = {"charging": [], "casting": []}
    for case in cases:
        previous = case.initial()
        for frame in combat.rollout(case, combat.reference_step):
            if frame.ray:
                (hits if frame.hit else misses).append(combat.hit_candidate(frame.ray))
                if frame.hit:
                    delta = frame.state.fox_injury - previous.fox_injury
                    if frame.state.fox_injury < 1.0:
                        damage_x.append(damage_basis(frame.action.sword.effort, previous.fox_injury))
                        damage_y.append(delta)
                    if frame.action.spell in interruptions:
                        interruptions[frame.action.spell].append((delta, previous.fox_injury, frame.interrupt))
                break
            previous = frame.state
    last_hit, first_miss = calibrate_hit_edges()
    hits.append(last_hit)
    misses.append(first_miss)
    for phase, samples in interruptions.items():
        samples.extend(calibrate_interruption_edges(phase))
    if not hits or not misses or max(hits) >= min(misses):
        raise ValueError("无法分离命中训练样本")
    return CombatF({
        **base.weights,
        "sword_hit": mx.array([(max(hits) + min(misses)) / 2.0]),
        "sword_damage": fit_increment(damage_x, damage_y),
        "sword_interrupt": mx.array([fit_interruption(interruptions[phase]) for phase in interruptions]),
    })


def evaluate(cases: list, references: dict, model: CombatF, *, mask_sword: bool = False) -> tuple[dict, dict]:
    predictions, rows = {}, []
    for case in cases:
        track = list(combat.rollout(case, model.step, mask_sword=mask_sword))
        predictions[case.case_id] = track
        reference = references[case.case_id]
        paired = list(zip(track, reference, strict=True))
        fox_error = max(abs(a.state.fox_injury - b.state.fox_injury) for a, b in paired)
        player_error = max(abs(a.state.player.injury - b.state.player.injury) for a, b in paired)
        moisture_error = max(abs(a.state.pine.moisture - b.state.pine.moisture) for a, b in paired)
        heat_error = max(abs(a.state.pine.heat - b.state.pine.heat) for a, b in paired)
        phase_agrees = all(a.state.phase == b.state.phase for a, b in paired)
        events = {source: {
            "hit": [tick for tick, frame in enumerate(frames) if frame.hit],
            "interrupt": [tick for tick, frame in enumerate(frames) if frame.interrupt],
            "pine": [(tick, frame.pine_event) for tick, frame in enumerate(frames) if frame.pine_event],
        } for source, frames in (("model", track), ("reference", reference))}
        expected, actual = events["reference"], events["model"]
        pine_events_agree = (
            [name for _, name in actual["pine"]] == [name for _, name in expected["pine"]]
            and all(abs(a - b) <= combat.TICK_RATE // 2 for (a, _), (b, _) in zip(actual["pine"], expected["pine"]))
        )
        passed = (
            actual["hit"] == expected["hit"] and actual["interrupt"] == expected["interrupt"]
            and phase_agrees and pine_events_agree
            and max(fox_error, player_error) <= INJURY_LIMIT and moisture_error <= MOISTURE_LIMIT and heat_error <= HEAT_LIMIT
        )
        rows.append({
            "case_id": case.case_id, "group": case.group, "passed": passed, "events": events,
            "max_fox_injury_error": fox_error, "max_player_injury_error": player_error,
            "max_pine_moisture_error": moisture_error, "max_pine_heat_error": heat_error,
            "phase_agrees": phase_agrees, "fox_injury_final": track[-1].state.fox_injury,
            "player_injury_peak": max(frame.state.player.injury for frame in track),
        })
    return {"case_count": len(rows), "passed_count": sum(row["passed"] for row in rows), "cases": rows}, predictions


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=1200)
    parser.add_argument("--base-weights", type=Path, default=HERE / "flight_f_results/flight_f.safetensors")
    parser.add_argument("--output-dir", type=Path, default=HERE / "combat_f_results")
    parser.add_argument("--comparison", type=Path, default=HERE / "godot/data/combat_f_comparison.json")
    args = parser.parse_args()
    if args.count < 200:
        parser.error("--count 至少为 200，以覆盖命中和打断样本")
    train, held = combat.training_cases(args.seed, args.count), combat.held_cases()
    model = fit(train, FlightF.load(args.base_weights))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    weight_path = args.output_dir / "combat_f.safetensors"
    model.save(weight_path)
    model = CombatF.load(weight_path)
    references = {case.case_id: list(combat.rollout(case, combat.reference_step)) for case in held}
    trained, predictions = evaluate(held, references, model)
    masked, _ = evaluate(held, references, model, mask_sword=True)

    pine_held, flight_held = pine.held_cases(), flight.held_cases()
    pine_refs = {case.case_id: list(pine.rollout(case, pine.reference_step)) for case in pine_held}
    flight_refs = {case.case_id: list(flight.rollout(case, flight.reference_step)) for case in flight_held}
    pine_report, _ = evaluate_pine(pine_held, pine_refs, model.flight.pine)
    flight_report, _ = evaluate_flight(flight_held, flight_refs, model.flight)
    by_input = {case.sample_key(): case.case_id for case in held}
    independent_ids = set(by_input.values())
    independent = {
        key: sum(row["passed"] for row in result["cases"] if row["case_id"] in independent_ids)
        for key, result in (("trained", trained), ("masked_sword", masked))
    }
    report = {
        "independent_held_inputs": {"case_count": len(independent_ids), "passed_count": independent},
        "boundary_calibration": {"hit_bisection_steps": 18, "interruption_bisection_steps": 18,
                                 "interruption_injuries": [0.07, 0.27, 0.47, 0.67]},
        "seed": args.seed, "tick_rate": combat.TICK_RATE, "mlx_version": mx.__version__,
        "training_trajectories": len(train), "limits": {"injury": INJURY_LIMIT, "moisture": MOISTURE_LIMIT, "heat": HEAT_LIMIT},
        "trained": trained, "masked_sword": masked, "pine_regression": pine_report, "flight_regression": flight_report,
    }
    write_json(args.output_dir / "evaluation.json", report)
    write_json(args.output_dir / "split.json", {
        "seed": args.seed, "train": [asdict(case) for case in train], "held": [asdict(case) for case in held],
    })
    write_json(args.comparison, build_combat_replay(references, predictions), compact=True)
    for label, result in (("剑气留出", trained), ("屏蔽剑气", masked), ("松林回归", pine_report), ("御剑回归", flight_report)):
        print(f"{label}：{result['passed_count']}/{result['case_count']}")
    print(f"独立留出输入：自训 {independent['trained']}/{len(independent_ids)}，屏蔽剑气 {independent['masked_sword']}/{len(independent_ids)}")
    print(f"训练轨迹 {len(train)} 条，权重：{weight_path}")
    print(f"回放：{args.comparison}")


if __name__ == "__main__":
    main()
