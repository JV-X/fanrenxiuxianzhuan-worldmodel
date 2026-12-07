"""用现有冻结评分器复评候选后端。"""

import argparse
import json
from array import array
from functools import wraps
from math import ceil
from pathlib import Path
from time import perf_counter_ns

from worldmodel.exams.grader import grade_exam
from worldmodel.ml.backends import register_checkpoints
from worldmodel.runtime.service import REFERENCE_BACKENDS, STAGES, _load_backends

OFFLINE_GROUPS = frozenset(range(1, 8))


def latency_ms(samples):
    if not samples:
        return {"count": 0, "p50_ms": None, "p99_ms": None, "max_ms": None}
    ordered = sorted(samples)
    return {
        "count": len(ordered),
        "p50_ms": ordered[ceil(.50 * len(ordered)) - 1] / 1e6,
        "p99_ms": ordered[ceil(.99 * len(ordered)) - 1] / 1e6,
        "max_ms": ordered[-1] / 1e6,
    }


def _timed(operator, samples):
    @wraps(operator)
    def invoke(*args, **kwargs):
        start = perf_counter_ns()
        try:
            return operator(*args, **kwargs)
        finally:
            samples.append(perf_counter_ns() - start)

    return invoke


def _checks(report):
    return {
        (case["id"], check["metric"], index): check["passed"]
        for group in report["groups"]
        for case in group["cases"]
        for index, check in enumerate(case["checks"])
    }


def _grade(groups, operators, tick_samples=None):
    stages = None
    if tick_samples is not None:
        first, physics, matter, last = (operators.get(stage, REFERENCE_BACKENDS[stage]) for stage in STAGES)
        tick_started = 0

        def enter(world, context):
            nonlocal tick_started
            tick_started = perf_counter_ns()
            first(world, context)

        def leave(world, context):
            last(world, context)
            tick_samples.append(perf_counter_ns() - tick_started)

        stages = enter, physics, matter, leave
    elif operators.keys() & set(STAGES):
        stages = tuple(operators.get(stage, REFERENCE_BACKENDS[stage]) for stage in STAGES)
    report = grade_exam(
        groups,
        stages=stages,
        time_skip=operators.get("T"),
        generator=operators.get("G"),
    )
    checks = _checks(report)
    return {**report, "checks_total": len(checks), "checks_passed": sum(checks.values())}


def evaluate(candidates=None, *, compare_reference=False, groups=OFFLINE_GROUPS, measure_ticks=False) -> dict:
    candidates = {} if candidates is None else dict(candidates)
    groups = set(groups)
    if not groups or groups - OFFLINE_GROUPS:
        raise ValueError("请选择第 1～7 组离线考题")
    if any(stage not in REFERENCE_BACKENDS or not callable(operator) for stage, operator in candidates.items()):
        raise ValueError("候选必须是 A、B、C、D、G 或 T 的可调用后端")
    samples = {stage: array("Q") for stage in candidates}
    measured = {stage: _timed(operator, samples[stage]) for stage, operator in candidates.items()}
    tick_samples = array("Q") if measure_ticks else None
    candidate = _grade(groups, measured, tick_samples)
    result = {
        "candidate": candidate,
        "latency": {stage: latency_ms(times) for stage, times in samples.items()},
        "unexercised_backends": sorted(stage for stage, times in samples.items() if not times),
    }
    if measure_ticks:
        result["stages_a_to_d_latency"] = latency_ms(tick_samples)
    if compare_reference:
        reference_samples = array("Q") if measure_ticks else None
        reference = _grade(groups, {}, reference_samples) if candidates else candidate
        if measure_ticks:
            result["reference_stages_a_to_d_latency"] = latency_ms(reference_samples if candidates else tick_samples)
        expected, actual = _checks(reference), _checks(candidate)
        result["reference"] = reference
        result["changes"] = [
            {"case": case, "metric": metric, "check_index": index, "reference_passed": passed,
             "candidate_passed": actual.get((case, metric, index))}
            for (case, metric, index), passed in expected.items()
            if actual.get((case, metric, index)) != passed
        ]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="用 M1 冻结题逐项复评候选后端")
    parser.add_argument("--backend", action="append", default=[], metavar="STAGE:NAME=MODULE:CALLABLE")
    parser.add_argument("--checkpoint", action="append", default=[], metavar="STAGE:NAME=FILE")
    parser.add_argument("--checkpoint-device", choices=("cpu", "gpu"), default="cpu")
    parser.add_argument("--environment-device", choices=("cpu", "gpu"))
    parser.add_argument("--group", action="append", type=int, choices=range(1, 8))
    parser.add_argument("--compare-reference", action="store_true")
    parser.add_argument("--measure-ticks", action="store_true", help="量测每个世界步内 A 到 D 的全部阶段")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        registrations = register_checkpoints(args.checkpoint, _load_backends(args.backend),
                                             device=args.checkpoint_device, environment_device=args.environment_device)
        if any(len(operators) != 1 for operators in registrations.values()):
            raise ValueError("每个阶段请指定一个候选后端")
        report = evaluate(
            {stage: next(iter(operators.values())) for stage, operators in registrations.items()},
            compare_reference=args.compare_reference, measure_ticks=args.measure_ticks,
            groups=OFFLINE_GROUPS if args.group is None else args.group,
        )
        report["backends"] = {stage: next(iter(operators)) for stage, operators in registrations.items()}
        report["learned_components"] = {
            stage: operator.components for stage, operators in registrations.items()
            if hasattr(operator := next(iter(operators.values())), "components")
        }
        encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        if args.output:
            args.output.write_text(encoded + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(encoded)
    return int(report["candidate"]["offline_status"] != "passed" or bool(report["unexercised_backends"]))


if __name__ == "__main__":
    raise SystemExit(main())
