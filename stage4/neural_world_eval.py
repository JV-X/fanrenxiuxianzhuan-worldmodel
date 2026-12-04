"""用独立场景和冻结评分器验证神经网络 F 的闭环推演。"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from hashlib import file_digest
import json
from math import dist
from pathlib import Path
from time import perf_counter

import numpy as np

from stage2.exam import EXAM_PATH, EXAM_SHA256, load_exam
from stage2.simulator import run
from .combat import combat_cases
from .neural_world_data import smoke_by_tree
from .neural_world_model import NeuralWorldF
from .world_cases import world_cases
from .world_eval import EVENT_GROUPS, score_branch
from .world_runtime import roll_world

EVENTS = frozenset({
    "beast_phase", "entity_death", "fire_contact", "fire_contact_ended", "fire_started", "fire_ended",
    "mo_jiao_encounter", "pine_extinguished", "pine_ignited", "spell_hit", "spell_miss",
    "summon_arrival", "summon_rejected", "veil_removed", "weather_lightning",
})
_FORMAL_MODELS = None


def _load_formal_models(genesis, weights, portable=False):
    from stage3.model import GenesisG

    global _FORMAL_MODELS
    if portable:
        import mlx.core as mx
        from .portable_neural_world import PortableNeuralWorldF

        mx.set_default_device(mx.cpu)
        _FORMAL_MODELS = GenesisG.load(genesis), PortableNeuralWorldF.load(weights)
    else:
        _FORMAL_MODELS = GenesisG.load(genesis), NeuralWorldF.load(weights)


def _score_formal(arguments):
    from .joint_assess import _assess_case

    case, tolerances = arguments
    genesis, dynamics = _FORMAL_MODELS
    return _assess_case(case, tolerances, genesis, dynamics, roll_world, None)


def _event_counts(reference, replay):
    def signatures(record):
        return Counter((event["kind"], event["tick"], tuple(event["entity_ids"]),
                        event["details"].get("region_id"), event["details"].get("stream_id"))
                       for event in record["events"] if event["kind"] in EVENTS)

    expected, predicted = signatures(reference), signatures(replay)
    counts = defaultdict(lambda: [0, 0, 0])
    for i, values in enumerate((expected, predicted, expected & predicted)):
        for (kind, *_), amount in values.items():
            counts[kind][i] += amount
    return dict(counts)


def _measure(reference, replay, checks):
    frames = {frame["tick"]: frame for frame in reference["snapshots"]}
    errors = defaultdict(list)
    for after in replay["snapshots"]:
        tick = after["tick"]
        if tick not in checks:
            continue
        expected = frames[tick]
        for name, actor in expected["entities"].items():
            predicted = after["entities"].get(name)
            if predicted is None:
                errors["missing_entities"].append(1.)
                continue
            if name == "han-li":
                errors["player_position_m"].append(dist(predicted["position"], actor["position"]))
            if name in {"zi-ling", "nangong-wan", "mo-jiao"}:
                errors[f"{name}_position_m"].append(dist(predicted["position"], actor["position"]))
            if "moisture" in actor:
                errors["pine_moisture"].append(abs(predicted["moisture"] - actor["moisture"]))
                errors["pine_heat"].append(abs(predicted["heat"] - actor["heat"]))
            if name == "han-li" or name.startswith(("fox-", "crow-")):
                errors["injury"].append(abs(predicted["injury"] - actor["injury"]))
        for region, weather in expected["weather"].items():
            errors["rain"].append(abs(weather["rain"] - after["weather"][region]["rain"]))
        for group, label in ((expected["fire_streams"], "reference_fire"), (after["fire_streams"], "predicted_fire")):
            errors[label].append(len(group))
        for group, label in ((expected, "reference_smoke"), (after, "predicted_smoke")):
            errors[label].append(sum(map(len, smoke_by_tree(group).values())))
    return {key: float(np.mean(values)) for key, values in errors.items()}


def _development(model, count, *, long, quick):
    source = world_cases("demo", count, 48617, include_long=long)
    cases = list(source)
    cases.extend({**case, "group": "combat"} for case in combat_cases("demo", count * 2, 48617, include_miss=True))
    groups = defaultdict(lambda: {"branches": 0, "passed": Counter(), "events": defaultdict(lambda: [0, 0, 0]),
                                  "errors": defaultdict(list)})
    rows = []
    for case in cases:
        group = groups[case["group"]]
        initial = case["initial"]
        ticks = case["duration_ticks"]
        checks = {*case.get("check_ticks", ()), *(t for t in (24, 120, 240) if t <= ticks), ticks}
        for name, actions in case["branches"].items():
            keep = checks if case["group"] == "long" else None
            reference = run(initial, actions, ticks, keep_ticks=keep)
            group["branches"] += 1
            branch = {"case": case["id"], "group": case["group"], "branch": name, "scores": {}}
            if "offscreen_seconds" in case:
                branch["offscreen_seconds"] = case["offscreen_seconds"]
            sources = (False,) if quick or case["group"] == "long" else (False, True)
            sources = {masked: "masked" if masked else "trained" for masked in sources}
            for masked, label in sources.items():
                started = perf_counter()
                actual = roll_world(model, initial, actions, ticks, keep_ticks=keep, hide_actions=masked)
                metrics = _measure(reference, actual, checks)
                counts = _event_counts(reference, actual)
                score = None
                if case["group"] in EVENT_GROUPS:
                    verdict = score_branch(case, reference, actual)
                    score = verdict["passed"]
                    group["passed"][label] += score
                    failures = dict(Counter(row["field"] for row in verdict["failures"]))
                else:
                    failures = {}
                branch["scores"][label] = {"passed": score, "failures": failures, "metrics": metrics,
                                            "events": counts, "seconds": perf_counter() - started}
                if not masked:
                    for field, value in metrics.items():
                        group["errors"][field].append(value)
                    for kind, values in counts.items():
                        for i, value in enumerate(values):
                            group["events"][kind][i] += value
            rows.append(branch)
        print(f"已推演 {case['id']}，{len(case['branches'])} 个动作分支", flush=True)
    summary = {key: {"branches": value["branches"], "passed": dict(value["passed"]),
                     "events": dict(value["events"]),
                     "mean_metrics": {field: float(np.mean(values)) for field, values in value["errors"].items()}}
               for key, value in groups.items()}
    return {"scope": "独立开发场景", "event_count_columns": ["reference", "predicted", "same_tick_and_entities"],
            "summary": summary, "branches": rows}


def _formal(weights, genesis_weights, *, skip_long, leakage, workers, exam_path, exam_sha, portable):
    from .joint_assess import _json_values, assess_cases

    exam = load_exam(exam_path, expected_sha256=exam_sha)
    if skip_long:
        exam = {**exam, "cases": [case for case in exam["cases"] if case["profile"] != "long"]}
    completed = 0

    def progress(_):
        nonlocal completed
        completed += 1
        if completed % 10 == 0:
            print(f"已评分 {completed}/{len(exam['cases'])} 道冻结题", flush=True)

    with ProcessPoolExecutor(max_workers=workers, initializer=_load_formal_models,
                             initargs=(genesis_weights, weights, portable)) as pool:
        tasks = ((case, exam["tolerances"]) for case in exam["cases"])
        scored = pool.map(_score_formal, tasks)
        report = assess_cases(None, None, exam, leakage_check=leakage, progress=progress, case_results=scored)
    return _json_values({**report, "exam_sha256": exam_sha, "f_backend": "numpy" if portable else "mlx"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=2)
    parser.add_argument("--long", action="store_true")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--formal", type=Path, metavar="G_WEIGHTS")
    parser.add_argument("--skip-long", action="store_true")
    parser.add_argument("--leakage-check-passed", action="store_true")
    parser.add_argument("--workers", type=int, default=4, help="冻结题的评分进程数")
    parser.add_argument("--exam", type=Path, default=EXAM_PATH)
    parser.add_argument("--exam-sha256", default=EXAM_SHA256)
    parser.add_argument("--portable", action="store_true", help="按发行包的 NumPy 推理路径验收")
    args = parser.parse_args()
    if min(args.workers, args.count) < 1 or args.output.exists():
        parser.error("场景数须为正数，评测报告路径须尚不存在")
    if args.formal:
        report = _formal(args.weights, args.formal, skip_long=args.skip_long, leakage=args.leakage_check_passed,
                         workers=args.workers, exam_path=args.exam, exam_sha=args.exam_sha256, portable=args.portable)
    else:
        if args.portable:
            from .portable_neural_world import PortableNeuralWorldF

            model = PortableNeuralWorldF.load(args.weights)
        else:
            model = NeuralWorldF.load(args.weights)
        report = _development(model, args.count, long=args.long, quick=args.quick)
        report["f_backend"] = "numpy" if args.portable else "mlx"
    with args.weights.open("rb") as stream:
        report["f_weights_sha256"] = file_digest(stream, "sha256").hexdigest()
    with args.output.open("x", encoding="utf-8") as destination:
        json.dump(report, destination, ensure_ascii=False, indent=2, allow_nan=False)
        destination.write("\n")
    print(f"已写入闭环评测 {args.output}", flush=True)
    if args.formal and not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
