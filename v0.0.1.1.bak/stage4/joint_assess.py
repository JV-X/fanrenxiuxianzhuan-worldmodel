"""按冻结清单逐题评估模拟器初态与 G 初态上的自主 F 推演。"""

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import file_digest
import json
from math import isfinite
from pathlib import Path

from stage2.audit import audit_branch_outcomes
from stage2.exam import ENTRIES, EXAM_SHA256, grade_genesis, load_exam, score_case
from stage2.scenarios import formal_actions, formal_initial, reference_case


INPUT_ERRORS = (ValueError, TypeError, KeyError, IndexError, OverflowError)
MODEL_ERRORS = (*INPUT_ERRORS, RuntimeError)
CONTROL_NAMES = ("empty_weights", "masked_actions", "shuffled_actions")


def _genesis(g_model, case):
    conditions = case["genesis"]
    if case.get("scene"):
        conditions = {**conditions, "scene": case["scene"]}
    scored_case = case
    if "scene" in conditions:
        from stage3.scenes import split_scene_conditions

        _, static = split_scene_conditions(conditions)
        scored_case = {**case, "genesis": static}

    def attempt(seed):
        try:
            candidate = g_model.generate(conditions, seed)
            return candidate, grade_genesis({**scored_case, "seed": seed}, candidate)
        except MODEL_ERRORS as error:
            return None, {"legal": False, "initial_state_id": None, "retries": [], "retry_details": [],
                          "errors": [f"候选生成或检验失败（{type(error).__name__}）：{error}"]}

    candidate, result = attempt(case["seed"])
    if not result["legal"]:
        for seed in case["backup_seeds"]:
            _, backup = attempt(seed)
            result["retries"].append(backup["legal"])
            result["retry_details"].append({"seed": seed, "errors": backup["errors"]})
            if backup["legal"]:
                break
    return candidate, result


def _reference_failure(entry, field, actual, expected, critical, *, branch=None, tick=None):
    return {"entry": entry, "branch": branch, "field": field, "actual": actual, "reference": expected,
            "critical": critical, "tick": tick, "missing": False}


def _assess_case(case, tolerances, g_model, f_model, rollout, controls):
    candidate, genesis = _genesis(g_model, case)
    reference_failures, prediction_errors = [], []
    critical = bool(case["targets"].get("critical_events")) or "offscreen_start_tick" in case
    initials = {}
    try:
        initials["simulator"] = formal_initial(case)
    except INPUT_ERRORS as error:
        reference_failures.append(_reference_failure(
            "simulator", "reference", str(error), "生成冻结的模拟器初态", critical,
        ))
    if genesis["legal"]:
        initials["g"] = candidate

    ticks = case["duration_ticks"]
    keep_ticks = None
    if case["profile"] == "long":
        keep_ticks = set(case["check_ticks"]) | {95} | set(range(24, ticks, 24))
    entries = {}
    control_entries = {name: {} for name in CONTROL_NAMES} if controls else {}
    unavailable = set()
    for entry in ENTRIES:
        if entry not in initials:
            continue
        initial = initials[entry]
        pairs = {branch["id"]: {} for branch in case["branches"]}
        entries[entry] = {"branches": pairs}
        inputs = {}
        for branch in case["branches"]:
            branch_id = branch["id"]
            try:
                actions = formal_actions(case, initial, branch["variant"])
            except INPUT_ERRORS as error:
                reference_failures.append(_reference_failure(
                    entry, "reference", str(error), "从本入口的初态安排冻结动作", critical, branch=branch_id,
                ))
                unavailable.add(entry)
                continue
            inputs[branch_id] = actions
            try:
                pairs[branch_id]["actual"] = rollout(f_model, deepcopy(initial), actions, ticks, keep_ticks=keep_ticks)
            except MODEL_ERRORS as error:
                prediction_errors.append({"entry": entry, "branch": branch_id, "type": type(error).__name__,
                                          "message": str(error)})
        if controls and entry not in unavailable:
            shuffled = list(inputs.values())
            shuffled = dict(zip(inputs, shuffled[1:] + shuffled[:1], strict=True))
            for name, model in zip(CONTROL_NAMES, (controls, f_model, f_model), strict=True):
                control_pairs = {}
                control_entries[name][entry] = {"branches": control_pairs}
                for branch_id, actions in inputs.items():
                    candidate_actions = shuffled[branch_id] if name == "shuffled_actions" else actions
                    control_pairs[branch_id] = {}
                    try:
                        trace = rollout(model, deepcopy(initial), deepcopy(candidate_actions), ticks,
                                        keep_ticks=keep_ticks, hide_actions=name == "masked_actions")
                        # 评分保留原操作，分支只更换 F 实际收到的输入。
                        control_pairs[branch_id]["actual"] = {**trace, "actions": actions}
                    except MODEL_ERRORS as error:
                        prediction_errors.append({"entry": entry, "branch": branch_id, "control": name,
                                                  "type": type(error).__name__, "message": str(error)})

    for entry, initial in initials.items():
        if entry in unavailable:
            continue
        try:
            references = reference_case(case, initial)
            issue = audit_branch_outcomes(case, initial, references)
        except INPUT_ERRORS as error:
            reference_failures.append(_reference_failure(
                entry, "reference", str(error), "从本入口的初态生成完整参考推演", critical,
            ))
            continue
        if issue:
            reference_failures.append(_reference_failure(
                entry, f"reference.{issue['field']}", issue["actual"], issue["reference"], critical,
                branch=issue["branch"], tick=issue["tick"],
            ))
        for branch, pair in entries[entry]["branches"].items():
            pair["reference"] = references[branch]
            for compared in control_entries.values():
                compared[entry]["branches"][branch]["reference"] = references[branch]

    result = score_case(case, {"g": genesis, "entries": entries}, tolerances,
                        reference_failures=reference_failures, include_critical_failures=True)
    playback = []
    for entry, item in entries.items():
        for branch, pair in item["branches"].items():
            expected = pair.get("reference", {}).get("playback_starts")
            if expected is not None:
                actual = pair.get("actual", {}).get("playback_starts")
                playback.append({"entry": entry, "branch": branch, "matched": actual == expected,
                                 "actual": actual, "reference": expected})
    result.update(g=genesis, reference_failures=reference_failures, prediction_errors=prediction_errors,
                  playback_checks=playback)
    if controls:
        result["controls"] = {
            name: score_case(case, {"g": genesis, "entries": compared}, tolerances,
                             reference_failures=reference_failures, include_critical_failures=True)
            for name, compared in control_entries.items()
        }
    return result


def assess_cases(g_model, f_model, exam, *, rollout=None, leakage_check=False, controls=None,
                 progress=None, case_results=None):
    """完成一题的双入口预测、参考与评分后，才开始下一题。"""
    if rollout is None:
        from .world_runtime import roll_world

        rollout = roll_world

    groups = {key: {**limits, "reported": 0, "passed": 0, "critical_error_cases": 0}
              for key, limits in exam["groups"].items()}
    cases, retried = [], Counter(first_legal=0, first_illegal=0, first_illegal_with_retries=0, resampled_legal=0)
    if case_results is None:
        case_results = (_assess_case(case, exam["tolerances"], g_model, f_model, rollout, controls)
                        for case in exam["cases"])
    for case, result in zip(exam["cases"], case_results, strict=True):
        cases.append(result)
        group = groups[case["group"]]
        group["reported"] += 1
        group["passed"] += result["passed"]
        group["critical_error_cases"] += result["first_critical_failure"] is not None
        genesis = result["g"]
        retried["first_legal" if genesis["legal"] else "first_illegal"] += 1
        if genesis["retry_details"]:
            retried["first_illegal_with_retries"] += 1
            retried["resampled_legal"] += any(not retry["errors"] for retry in genesis["retry_details"])
        if progress is not None:
            progress(result)
    for group in groups.values():
        group["missing"] = group["total"] - group["reported"]

    total = sum(group["total"] for group in groups.values())
    critical_errors = sum(group["critical_error_cases"] for group in groups.values())
    thresholds_met = all(group["missing"] == 0 and group["passed"] >= group["minimum"] for group in groups.values())
    report = {
        "scope": "g_f", "exam_version": exam["version"], "scoring_version": exam["scoring_version"],
        "reference_rules_version": exam["reference_rules_version"],
        "passed": leakage_check is True and critical_errors == 0 and thresholds_met,
        "leakage_check": leakage_check, "critical_error_cases": critical_errors,
        "totals": {"total": total, "reported": len(cases), "missing": total - len(cases),
                   "passed": sum(group["passed"] for group in groups.values())},
        "groups": groups, "g_first_and_retry": dict(retried), "cases": cases,
    }
    if controls:
        report["controls"] = {
            name: {"passed": sum(row["controls"][name]["passed"] for row in cases), "total": len(cases)}
            for name in CONTROL_NAMES
        }
    return report


def _json_values(value):
    if isinstance(value, float) and not isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {key: _json_values(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_values(item) for item in value]
    return value


def _weight_identifiers(g_path, f_path):
    weights = {}
    for name, path in (("g", g_path), ("f", f_path)):
        if not path.is_file():
            raise FileNotFoundError(f"缺少 {name.upper()} 权重：{path}")
        with path.open("rb") as source:
            weights[name] = {"path": str(path), "sha256": file_digest(source, "sha256").hexdigest()}
    return weights


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("g_weights", type=Path, help="G 创世权重文件")
    parser.add_argument("f_weights", type=Path, help="F 自主推演权重文件")
    parser.add_argument("--output", type=Path, help="逐题报告的写入路径")
    parser.add_argument("--leakage-check-passed", action="store_true", help="已独立核验训练及调参与正式留出无交集")
    parser.add_argument("--action-controls", action="store_true", help="在同一批题记录空权重、屏蔽操作和打乱分支操作的对照")
    args = parser.parse_args(argv)
    if args.output is not None and args.output.exists():
        parser.error(f"报告路径已存在：{args.output}")

    try:
        weights = _weight_identifiers(args.g_weights, args.f_weights)
        from stage3.model import GenesisG
        from .world_model import WorldF

        exam = load_exam()
        model = WorldF.load(args.f_weights)
        report = assess_cases(GenesisG.load(args.g_weights), model, exam, leakage_check=args.leakage_check_passed,
                              controls=model.untrained() if args.action_controls else None)
        report.update(exam_sha256=EXAM_SHA256, weights=weights)
        body = json.dumps(_json_values(report), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        if args.output is None:
            print(body, end="")
        else:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as destination:
                destination.write(body)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(2, f"{error}\n")
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
