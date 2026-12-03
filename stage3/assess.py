"""重载创世模型 G，按冻结考题评估第 0 帧的静态合法性。"""

import argparse
from functools import partial
from hashlib import file_digest
import json
from pathlib import Path

from stage2.exam import EXAM_SHA256, grade_genesis, load_exam
from stage2.layouts import _connected, _valid_terrain

from .data import decode_world, normalize_conditions
from .model import GenesisG


def _generate_raw(model, conditions, seed):
    prediction, = model.prior([normalize_conditions(conditions)], [seed])
    return decode_world(prediction, {}, seed=seed, spatial_constraints=False)


def _assess_attempt(generate, case, seed):
    candidate = None
    connected = False
    try:
        candidate = generate(case["genesis"], seed)
        connected = (isinstance(candidate, dict) and _valid_terrain(candidate.get("terrain"), candidate.get("regions"))
                     and _connected(candidate))
        grade = grade_genesis({**case, "seed": seed}, candidate)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, RuntimeError) as error:
        operation = "生成候选" if candidate is None else "校验候选"
        grade = {"legal": False, "errors": [f"{operation}失败（{type(error).__name__}）：{error}"],
                 "initial_state_id": None}
    return {"seed": seed, "connected": connected, "legal": grade["legal"], "errors": grade["errors"],
            "initial_state_id": grade["initial_state_id"]}, candidate


def _summarize(total, cases):
    first_legal = sum(case["first"]["legal"] for case in cases)
    first_illegal = len(cases) - first_legal
    resampled_legal = sum(case["recovery_seed"] is not None for case in cases)
    return {
        "total": total, "reported": len(cases), "missing": total - len(cases),
        "first_legal": first_legal, "first_illegal": first_illegal,
        "first_connected": sum(case["first"]["connected"] for case in cases),
        "raw_first_legal": sum(case["raw_first"]["legal"] for case in cases),
        "raw_first_connected": sum(case["raw_first"]["connected"] for case in cases),
        "first_illegal_with_retries": sum(bool(case["backups"]) for case in cases),
        "backup_attempts": sum(len(case["backups"]) for case in cases),
        "resampled_legal": resampled_legal, "unrecovered": first_illegal - resampled_legal,
    }


def assess_cases(model, exam, *, submissions=None):
    """首采沿用完整生成入口，原始对照用同条件和种子，仅关闭解码时的显式条件。"""
    raw_generate = partial(_generate_raw, model)
    cases = []
    by_group = {group: [] for group in exam["groups"]}
    for case in exam["cases"]:
        first, candidate = _assess_attempt(model.generate, case, case["seed"])
        raw_first, _ = _assess_attempt(raw_generate, case, case["seed"])
        backups = []
        backup_candidates = []
        recovery_seed = None
        if not first["legal"]:
            for seed in case["backup_seeds"]:
                backup, backup_candidate = _assess_attempt(model.generate, case, seed)
                backups.append(backup)
                if submissions is not None:
                    backup_candidates.append(backup_candidate)
                if backup["legal"]:
                    recovery_seed = seed
                    break
        result = {"id": case["id"], "group": case["group"], "first": first, "raw_first": raw_first,
                  "backups": backups, "recovery_seed": recovery_seed}
        cases.append(result)
        by_group[case["group"]].append(result)
        if submissions is not None:
            submissions[case["id"]] = {"g_candidate": candidate, "g_retries": backup_candidates}

    groups = {}
    for group, limits in exam["groups"].items():
        stats = _summarize(limits["total"], by_group[group])
        stats["minimum"] = limits["minimum"]
        stats["static_threshold_met"] = stats["missing"] == 0 and stats["first_legal"] >= limits["minimum"]
        groups[group] = stats
    totals = _summarize(sum(group["total"] for group in groups.values()), cases)
    return {
        "scope": "g_only", "exam_version": exam["version"], "scoring_version": exam["scoring_version"],
        "static_thresholds_met": all(group["static_threshold_met"] for group in groups.values()),
        "totals": totals, "groups": groups, "cases": cases,
    }


def _write_json(path, value):
    with path.open("x", encoding="utf-8") as destination:
        json.dump(value, destination, ensure_ascii=False, indent=2, allow_nan=False)
        destination.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path, help="创世模型 safetensors 权重")
    parser.add_argument("output", type=Path, help="新建静态验收报告 JSON")
    parser.add_argument("--submissions", type=Path, help="另存按题号索引的 G 候选，供后续生成 F 提交记录")
    args = parser.parse_args(argv)
    outputs = [args.output] if args.submissions is None else [args.output, args.submissions]
    if len(set(path.resolve() for path in outputs)) != len(outputs):
        parser.error("验收报告和候选导出的路径必须不同")
    for path in outputs:
        if path.exists() or not path.parent.is_dir():
            parser.error(f"输出须为已存在目录中的新文件：{path}")

    submissions = {} if args.submissions is not None else None
    try:
        exam = load_exam()
        with args.weights.open("rb") as weights:
            weights_sha256 = file_digest(weights, "sha256").hexdigest()
        report = assess_cases(GenesisG.load(args.weights), exam, submissions=submissions)
        report.update(exam_sha256=EXAM_SHA256, weights_sha256=weights_sha256)
        _write_json(args.output, report)
        if args.submissions is not None:
            _write_json(args.submissions, submissions)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(2, f"{error}\n")
    print(f"G 静态验收报告已保存到 {args.output}")
    return 0 if report["static_thresholds_met"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
