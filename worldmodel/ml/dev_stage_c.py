"""通过开发集真实世界步复查阶段 C 的临界行为。"""

import argparse
import json
from collections import defaultdict
from pathlib import Path
from time import perf_counter_ns

from worldmodel.exams.generator import sample_world_from_dict
from worldmodel.ml.backends import register_checkpoints
from worldmodel.ml.datasets import AuditedDataset
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.schema.protocol import action_from_dict
from worldmodel.sim.engine import DEFAULT_STAGES, Simulator


def _find_entity(snapshot, name):
    return next(entity for entity in snapshot["entities"] if entity["id"] == name)


def _observed(criterion, world, events):
    if criterion == "ice_load":
        return any(event.kind == "ice_break" and event.target == "threshold_target" for event in events)
    if criterion == "wet_heat":
        return world.entities["threshold_target"].wetness <= 1e-8
    return world.entities["ignition_target"].burning


def _expected(criterion, frame):
    if criterion == "ice_load":
        return any(event["kind"] == "ice_break" and event["target"] == "threshold_target"
                   for event in frame["events"])
    snapshot = frame["stages"][2]["state"]
    if criterion == "wet_heat":
        return _find_entity(snapshot, "threshold_target")["wetness"] <= 1e-8
    return _find_entity(snapshot, "ignition_target")["burning"]


def evaluate_thresholds(candidate, rows):
    by_case = defaultdict(lambda: {
        "total": 0, "first_correct": 0, "sequence_correct": 0, "extra_transitions": 0,
        "steps_total": 0, "steps_correct": 0,
    })
    examples = []
    times = []
    tick_times = []

    def measured(world, context):
        start = perf_counter_ns()
        candidate(world, context)
        times.append(perf_counter_ns() - start)

    stages = (*DEFAULT_STAGES[:2], measured, DEFAULT_STAGES[3])
    for row in rows:
        criterion = row.get("threshold")
        if criterion not in ("ignition", "extinction", "ice_load", "wet_heat") or len(row["frames"]) < 12:
            continue
        world = sample_world_from_dict(row["input"])
        simulation = Simulator(world, stages=stages)
        initial = world.entities["ignition_target"].burning if criterion in ("ignition", "extinction") else None
        actual, expected = [], []
        for frame in row["frames"]:
            actions = tuple(action_from_dict(action) for action in frame["actions"])
            started = perf_counter_ns()
            events = simulation.step(actions)
            tick_times.append(perf_counter_ns() - started)
            actual.append(_observed(criterion, world, events))
            expected.append(_expected(criterion, frame))
        case = by_case[f"{criterion}/{row['threshold_side']}"]
        first_correct = actual[0] == expected[0]
        exact = actual == expected
        case["total"] += 1
        case["first_correct"] += first_correct
        case["sequence_correct"] += exact
        case["steps_total"] += len(actual)
        case["steps_correct"] += sum(left == right for left, right in zip(actual, expected, strict=True))
        if initial is not None:
            actual_edges = sum(a != b for a, b in zip((initial, *actual), actual))
            expected_edges = sum(a != b for a, b in zip((initial, *expected), expected))
            case["extra_transitions"] += max(0, actual_edges - expected_edges)
        if not exact and not any(example["case"] == f"{criterion}/{row['threshold_side']}" for example in examples):
            examples.append({"case": f"{criterion}/{row['threshold_side']}", "sample": row["id"],
                             "teacher": expected, "candidate": actual})
    critical = [item for key, item in by_case.items() if key.startswith(("ignition/", "extinction/"))]
    total = sum(item["total"] for item in critical)
    if not total:
        raise ValueError("开发数据缺少起火与熄火双侧")
    accuracy = sum(item["first_correct"] for item in critical) / total
    transitions = sum(item["extra_transitions"] for item in critical)
    behavior_passed = accuracy >= .98 and transitions == 0 and all(
        item["steps_correct"] / item["steps_total"] >= .98 for item in by_case.values()
    )
    return {
        "combustion_first_accuracy": accuracy,
        "extra_combustion_transitions": transitions,
        "passed": behavior_passed,
        "scope": "development_behavior",
        "criteria": dict(sorted(by_case.items())), "examples": examples,
        "latency": latency_ms(times), "world_tick_latency": latency_ms(tick_times),
    }


def main():
    parser = argparse.ArgumentParser(description="在开发场景复查阶段 C 临界行为")
    parser.add_argument("manifests", nargs="+", type=Path)
    parser.add_argument("--checkpoint", type=Path)
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--compare-zero", action="store_true", help="同时量测全零预测的接触对照")
    args = parser.parse_args()
    dataset = AuditedDataset(args.manifests)
    candidate = DEFAULT_STAGES[2] if args.checkpoint is None else register_checkpoints(
        [f"C:contact={args.checkpoint}"], device=args.device,
    )["C"]["contact"]
    result = evaluate_thresholds(candidate, dataset.rows("development", "Causal-MoE-F"))
    if args.checkpoint is not None:
        result["learned_components"] = candidate.components
    if args.compare_zero:
        import numpy as np

        from worldmodel.ml.model_stage_c import StageCContact

        class ZeroContact:
            def predict(self, environment, state):
                return state.copy(), np.zeros(len(state), dtype=state.dtype)

        control = StageCContact(ZeroContact()) if args.checkpoint is None else candidate.with_contact(ZeroContact())
        result["zero_contact"] = evaluate_thresholds(control, dataset.rows("development", "Causal-MoE-F"))
    encoded = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(encoded)
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
