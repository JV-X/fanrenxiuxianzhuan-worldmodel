"""在本机生成训练轨迹、拟合松林 F、重载权重并导出留出评估。"""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from time import perf_counter

import mlx.core as mx

from pine_dynamics import TICK_RATE, held_cases, reference_step, rollout, training_cases
from pine_f import PineF, heat_features, moisture_features, next_moisture
from simulate_replay import DEFAULT_SEED, build_replay


HERE = Path(__file__).resolve().parent
MOISTURE_LIMIT = 0.03
HEAT_LIMIT = 0.10
EVENT_TICKS_LIMIT = TICK_RATE // 2


def fit_increment(rows: list[tuple], targets: list[float]) -> mx.array:
    design = mx.array(rows)
    result = mx.array(targets)
    gram = design.T @ design
    covariance = design.T @ result
    # 二参数最小二乘。线性方程组在 MLX 的 CPU 流上求解。
    return mx.linalg.solve(gram, covariance, stream=mx.cpu)


def fit(cases: list) -> tuple[PineF, int]:
    trajectories = [list(rollout(case, reference_step)) for case in cases]
    moisture_basis, moisture_targets = [], []
    for track in trajectories:
        for previous, current in zip(track, track[1:]):
            value = current.state.moisture
            if 0.0 < value < 1.0:
                moisture_basis.append(moisture_features(current.action))
                moisture_targets.append(value - previous.state.moisture)
    moisture_weights = fit_increment(moisture_basis, moisture_targets)
    coefficients = moisture_weights.tolist()

    heat_basis, heat_targets = [], []
    for track in trajectories:
        for previous, current in zip(track, track[1:]):
            if current.state.heat > 0.0:
                moisture = next_moisture(previous.state, current.action, coefficients)
                heat_basis.append(heat_features(moisture, current.action))
                heat_targets.append(current.state.heat - previous.state.heat)
    heat_weights = fit_increment(heat_basis, heat_targets)

    samples = {name: ([], []) for name in ("ignited", "scorched", "fire_ended")}
    for track in trajectories:
        for previous, current in zip(track, track[1:]):
            old, new = previous.state, current.state
            if not old.burning and not old.finished:
                samples["ignited"][current.event == "ignited"].append(new.heat)
            if old.burning and not old.scorched:
                samples["scorched"][current.event == "scorched"].append(new.burn_age)
            if old.burning:
                samples["fire_ended"][current.event == "fire_ended"].append(new.burn_age)

    bounds = []
    for event, (negative, positive) in samples.items():
        if not negative or not positive or max(negative) >= min(positive):
            raise ValueError(f"训练样本不足以拟合事件边界：{event}")
        bounds.append((max(negative) + min(positive)) / 2)

    weights = {"moisture": moisture_weights, "heat": heat_weights, "events": mx.array(bounds)}
    return PineF(weights), sum(len(track) - 1 for track in trajectories)


def event_log(frames: list) -> list[dict]:
    return [{"kind": frame.event, "tick": tick} for tick, frame in enumerate(frames) if frame.event]


def evaluate(cases: list, references: dict, model: PineF, *, mask_actions: bool = False) -> tuple[dict, dict]:
    rows, predictions = [], {}
    for case in cases:
        actual = list(rollout(case, model.step, mask_actions=mask_actions))
        expected = references[case.case_id]
        predictions[case.case_id] = actual
        moisture = max(abs(a.state.moisture - b.state.moisture) for a, b in zip(actual, expected, strict=True))
        heat = max(abs(a.state.heat - b.state.heat) for a, b in zip(actual, expected, strict=True))
        predicted_events, reference_events = event_log(actual), event_log(expected)
        same_kinds = [event["kind"] for event in predicted_events] == [event["kind"] for event in reference_events]
        max_event_ticks = max(
            (abs(a["tick"] - b["tick"]) for a, b in zip(predicted_events, reference_events)),
            default=0,
        ) if same_kinds else None
        passed = moisture <= MOISTURE_LIMIT and heat <= HEAT_LIMIT and same_kinds and max_event_ticks <= EVENT_TICKS_LIMIT
        rows.append({
            "case_id": case.case_id, "group": case.group, "passed": passed,
            "max_moisture_error": moisture, "max_heat_error": heat,
            "max_event_error_ticks": max_event_ticks,
            "predicted_events": predicted_events, "reference_events": reference_events,
        })
    return {"case_count": len(rows), "passed_count": sum(row["passed"] for row in rows), "cases": rows}, predictions


def write_json(path: Path, value, *, compact: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    options = {"separators": (",", ":")} if compact else {"indent": 2}
    path.write_text(json.dumps(value, ensure_ascii=False, **options) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--count", type=int, default=320)
    parser.add_argument("--output-dir", type=Path, default=HERE / "pine_f_results")
    parser.add_argument("--comparison", type=Path, default=HERE / "godot/data/pine_f_comparison.json")
    options = parser.parse_args()
    if options.count < 64:
        parser.error("--count 至少为 64，以覆盖训练状态")
    options.output_dir.mkdir(parents=True, exist_ok=True)

    cases = training_cases(options.seed, options.count)
    held = held_cases()
    started = perf_counter()
    fitted, transitions = fit(cases)
    weight_path = options.output_dir / "pine_f.safetensors"
    fitted.save(weight_path)
    model = PineF.load(weight_path)
    fit_seconds = perf_counter() - started

    references = {case.case_id: list(rollout(case, reference_step)) for case in held}
    trained, predicted = evaluate(held, references, model)
    masked, _ = evaluate(held, references, model, mask_actions=True)
    baseline = PineF({"moisture": mx.zeros(2), "heat": mx.zeros(2), "events": mx.full((3,), float("inf"))})
    untrained, _ = evaluate(held, references, baseline)
    report = {
        "seed": options.seed, "tick_rate": TICK_RATE, "training_transition_count": transitions,
        "fit_and_reload_seconds": fit_seconds, "mlx_version": mx.__version__,
        "default_device": str(mx.default_device()),
        "limits": {"moisture": MOISTURE_LIMIT, "heat": HEAT_LIMIT, "event_seconds": EVENT_TICKS_LIMIT / TICK_RATE},
        "trained": trained, "action_masked": masked, "untrained": untrained,
    }
    write_json(options.output_dir / "evaluation.json", report)
    write_json(options.output_dir / "split.json", {
        "seed": options.seed, "train": [asdict(case) for case in cases], "held": [asdict(case) for case in held],
    })

    by_id = {case.case_id: case for case in held}
    paired = {"wet": by_id["hold-wet"], "dry": by_id["hold-dry"]}
    comparison = build_replay(DEFAULT_SEED, paired, {branch: predicted[case.case_id] for branch, case in paired.items()})
    write_json(options.comparison, comparison, compact=True)
    total = trained["case_count"]
    print(f"训练轨迹 {len(cases)} 条，状态转移 {transitions} 步，拟合与重载 {fit_seconds:.2f} 秒")
    print(f"留出通过：自训 F {trained['passed_count']}/{total}，屏蔽动作 {masked['passed_count']}/{total}，未训练 {untrained['passed_count']}/{total}")
    print(f"权重：{weight_path}")
    print(f"回放：{options.comparison}")


if __name__ == "__main__":
    main()
