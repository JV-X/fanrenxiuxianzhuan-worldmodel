"""执行 M2 草卷、校验冻结清单及审计数据来源。"""

from argparse import ArgumentParser
from collections.abc import Iterable, Mapping
from hashlib import sha256
from itertools import combinations
import json
from math import isfinite
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from worldmodel.exams import grader as m1_grader
from worldmodel.exams.leakage import check_provenance
from worldmodel.exams.m2_cases import COMPLETE_RULE_CRITERIA, SCENARIOS, run_case
from worldmodel.runtime.service import SimulationService


_BASE = Path(__file__).resolve().parent
_SPECIFICATION = _BASE.parents[1] / "M2凡人修仙世界规则规格书.md"
MANIFEST_PATH = _BASE / "fixtures" / "m2" / "manifest.json"
PAPER_NAMES = {"A": "核心修仙卷", "B": "高阶大场面卷"}
# M1 的高两位为 0、1、2，M2 只细分余下的 3 号区段。
M2_SPLIT_POOLS = {"training": 12, "development": 13, "frozen": 14}
_SEED_INDEX_BITS = 59
_RULE_ROW = re.compile(r"^\| (R\d{2}-\d{2}) \| ([AB]) \|", re.M)
_LAYOUT_NAME = re.compile(r"m2-[a-z0-9]+(?:-[a-z0-9]+)*\Z")


def m2_seed_for(split: str, index: int) -> int:
    if not isinstance(split, str) or split not in M2_SPLIT_POOLS:
        raise ValueError(f"未知的 M2 种子用途：{split!r}")
    if type(index) is not int or not 0 <= index < 2**_SEED_INDEX_BITS:
        raise ValueError("M2 种子序号必须为非负的 59 位整数")
    return (M2_SPLIT_POOLS[split] << _SEED_INDEX_BITS) | index


def _check_m2_provenance(row: Mapping, split: str) -> None:
    seed = row.get("seed")
    if type(seed) is not int or seed < 0 or seed >> _SEED_INDEX_BITS != M2_SPLIT_POOLS[split]:
        raise ValueError(f"M2 {split} 种子不属于该用途：{seed!r}")
    layout = row.get("layout_family")
    if not isinstance(layout, str) or not _LAYOUT_NAME.fullmatch(layout):
        raise ValueError(f"M2 {split} 布局族须用有效的 m2- 名称：{layout!r}")


def _m1_frozen_rows():
    return [case for group in m1_grader.load_manifest()["groups"] for case in group["cases"]]


def _check_m1_overlap(seeds, layouts, m1_rows):
    for row in m1_rows:
        if row["seed"] in seeds:
            raise ValueError(f"M1 与 M2 的种子有交集：{row['seed']!r}")
        if row["layout_family"] in layouts:
            raise ValueError(f"M1 与 M2 的布局族有交集：{row['layout_family']!r}")


def audit_isolation(
    rows: Iterable[Mapping], *, manifest_path: Path = MANIFEST_PATH,
    m1_rows: Iterable[Mapping] = (),
) -> dict:
    """核对已生成的 M2 训练/开发来源、两卷和可选的 M1 数据来源。"""
    manifest, _ = _read_manifest(Path(manifest_path).read_bytes())
    seeds = {split: set() for split in M2_SPLIT_POOLS}
    layouts = {split: set() for split in M2_SPLIT_POOLS}

    def add(row, split):
        _check_m2_provenance(row, split)
        seeds[split].add(row["seed"])
        layouts[split].add(row["layout_family"])

    samples = 0
    for row in rows:
        split = row.get("split")
        if split not in ("training", "development"):
            raise ValueError(f"M2 数据含有未知或冻结用途：{split!r}")
        add(row, split)
        samples += 1
    for paper in manifest["papers"]:
        for case in paper["cases"]:
            add(case, "frozen")

    for split in M2_SPLIT_POOLS:
        if not seeds[split]:
            raise ValueError(f"M2 {split} 缺少可审计的来源")
    for first, second in combinations(M2_SPLIT_POOLS, 2):
        if seeds[first] & seeds[second]:
            raise ValueError(f"M2 {first} 与 {second} 的种子有交集")
        repeated = layouts[first] & layouts[second]
        if repeated:
            raise ValueError(f"M2 {first} 与 {second} 的布局族有交集：{sorted(repeated)}")

    all_seeds = set.union(*seeds.values())
    all_layouts = set.union(*layouts.values())
    _check_m1_overlap(all_seeds, all_layouts, _m1_frozen_rows())
    m1_samples = 0
    for row in m1_rows:
        split = row.get("split")
        if split not in ("training", "development"):
            raise ValueError(f"M1 数据含有未知用途：{split!r}")
        check_provenance(row, split)
        _check_m1_overlap(all_seeds, all_layouts, (row,))
        m1_samples += 1
    return {
        "samples": samples,
        "m1_dataset_samples_checked": m1_samples,
        "seeds": {split: len(values) for split, values in seeds.items()},
        "layout_families": {split: len(values) for split, values in layouts.items()},
        "seed_overlaps": 0,
        "layout_family_overlaps": 0,
    }


def _rules_by_paper():
    rows = _RULE_ROW.findall(_SPECIFICATION.read_text(encoding="utf-8"))
    if len(rows) != 132 or len({rule for rule, _ in rows}) != len(rows):
        raise ValueError("M2 规格书应含 132 个不重复的新规则编号")
    return {paper: {rule for rule, owner in rows if owner == paper} for paper in PAPER_NAMES}


def _validate_check(check, allowed_rules):
    if not isinstance(check, dict):
        raise ValueError("M2 判据应为对象")
    rule = check.get("rule")
    if not isinstance(rule, str) or rule not in allowed_rules:
        raise ValueError(f"M2 判据规则不属于当前考卷：{rule!r}")
    op, value = check.get("op"), check.get("value")
    valid_value = (
        (type(value) is bool and op == "eq")
        or type(value) is int
        or (type(value) is float and isfinite(value))
    )
    if (not isinstance(op, str) or op not in m1_grader.OPERATORS or not valid_value
            or type(check.get("critical")) is not bool
            or type(check.get("partial", False)) is not bool
            or any(not isinstance(check.get(key), str) or not check[key].strip()
                   for key in ("metric", "criterion"))):
        raise ValueError(f"M2 判据无效：{rule}")


def _criterion_key(metric, op, value):
    return metric, op, type(value), value


def _read_manifest(raw):
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1:
        raise ValueError("M2 考卷清单版本无效")
    papers = manifest.get("papers")
    if (not isinstance(papers, list) or any(not isinstance(paper, dict) for paper in papers)
            or [paper.get("id") for paper in papers] != list(PAPER_NAMES)):
        raise ValueError("M2 清单必须按顺序登记 A、B 两卷")

    required = _rules_by_paper()
    intended_complete = {paper: set() for paper in PAPER_NAMES}
    exercised = {paper: set() for paper in PAPER_NAMES}
    required_checks = {
        (rule, scenario): {_criterion_key(*criterion) for criterion in criteria}
        for rule, scenarios in COMPLETE_RULE_CRITERIA.items() for scenario, criteria in scenarios.items()
    }
    present_checks = {key: set() for key in required_checks}
    identifiers, seeds, layouts = set(), set(), set()
    for paper in papers:
        paper_id = paper["id"]
        if not isinstance(paper.get("cases"), list) or not paper["cases"]:
            raise ValueError(f"M2 {paper_id} 卷没有可执行题目")
        for case in paper["cases"]:
            if (not isinstance(case, dict) or not isinstance(case.get("id"), str)
                    or not case["id"].startswith(paper_id + "-")
                    or not isinstance(case.get("name"), str) or not case["name"].strip()
                    or not isinstance(case.get("inputs"), dict)
                    or not isinstance(case.get("scenario"), str) or case["scenario"] not in SCENARIOS):
                raise ValueError(f"M2 {paper_id} 卷含无效题目或未知场景")
            _check_m2_provenance(case, "frozen")
            case_id, seed, layout = case["id"], case["seed"], case["layout_family"]
            if case_id in identifiers or seed in seeds or layout in layouts:
                raise ValueError(f"M2 题目编号、种子或布局族重复：{case_id}")
            identifiers.add(case_id)
            seeds.add(seed)
            layouts.add(layout)
            checks = case.get("checks")
            if not isinstance(checks, list) or not checks:
                raise ValueError(f"M2 题目没有可执行判据：{case_id}")
            for check in checks:
                _validate_check(check, required[paper_id])
                rule = check["rule"]
                scope = rule, case["scenario"]
                criterion = _criterion_key(check["metric"], check["op"], check["value"])
                exercised[paper_id].add(rule)
                known = criterion in required_checks.get(scope, ())
                if not check.get("partial", False):
                    if not known:
                        raise ValueError(f"M2 完整判据未经登记：{rule} / {case['scenario']} / {check['metric']}")
                    intended_complete[paper_id].add(rule)
                if known:
                    present_checks[scope].add(criterion)

    _check_m1_overlap(seeds, layouts, _m1_frozen_rows())
    counts = {}
    for paper in PAPER_NAMES:
        covered = {
            rule for rule in intended_complete[paper]
            if all(required_checks[rule, scenario] <= present_checks[rule, scenario]
                   for scenario in COMPLETE_RULE_CRITERIA[rule])
        }
        counts[paper] = {
            "required": len(required[paper]),
            "covered": len(covered),
            "exercised": len(exercised[paper]),
            "missing": sorted(required[paper] - covered),
            "partial": sorted(exercised[paper] - covered),
        }
    missing = sorted(rule for count in counts.values() for rule in count["missing"])
    return manifest, {
        "complete": not missing,
        "required": sum(count["required"] for count in counts.values()),
        "covered": sum(count["covered"] for count in counts.values()),
        "exercised": sum(count["exercised"] for count in counts.values()),
        "missing": missing,
        "partial": sorted(rule for count in counts.values() for rule in count["partial"]),
        "papers": counts,
    }


def _input_hashes(manifest_raw):
    sources = sorted(_BASE.glob("m2_cases*.py"))
    paths = [
        *sources, Path(__file__).resolve(), Path(m1_grader.__file__).resolve(),
        _SPECIFICATION, m1_grader.MANIFEST_PATH, m1_grader.MANIFEST_PATH.with_suffix(".sha256"),
    ]
    return {
        "manifest.json": sha256(manifest_raw).hexdigest(),
        **{path.relative_to(_BASE.parents[1]).as_posix(): sha256(path.read_bytes()).hexdigest()
           for path in paths},
    }


def _lock_path(manifest_path):
    return manifest_path.with_suffix(".lock.json")


def _verify_lock(manifest_path, raw):
    try:
        lock = json.loads(_lock_path(manifest_path).read_bytes())
    except (OSError, ValueError) as error:
        raise ValueError("M2 考卷缺少有效的 SHA-256 冻结清单") from error
    expected = {"schema_version": 1, "inputs": _input_hashes(raw)}
    if lock != expected:
        raise ValueError("M2 考卷 SHA-256 冻结输入与清单不一致")


def _require_coverage(coverage):
    if not coverage["complete"]:
        raise ValueError(
            f"M2 规则覆盖不足：{coverage['covered']}/{coverage['required']}，"
            f"缺少 {', '.join(coverage['missing'])}"
        )


def _read_path(path: Path, draft: bool):
    raw = path.read_bytes()
    if not draft:
        _verify_lock(path, raw)
    manifest, coverage = _read_manifest(raw)
    if not draft:
        _require_coverage(coverage)
    return manifest, coverage


def load_manifest(path: Path = MANIFEST_PATH, *, draft: bool = False) -> dict:
    """读取考卷输入。正式读取先确认冻结锁及规则覆盖。"""
    manifest, _ = _read_path(Path(path), draft)
    return manifest


def _grade_papers(manifest, selected, service_factory):
    papers = []
    for paper in manifest["papers"]:
        paper_id = paper["id"]
        if paper_id not in selected:
            continue
        results = []
        for case in paper["cases"]:
            report = {"id": case["id"], "name": case["name"], "scenario": case["scenario"]}
            try:
                metrics = run_case(case, service_factory=service_factory)
            except Exception as error:
                metrics = {}
                report["execution_error"] = f"{type(error).__name__}: {error}"
            checks = m1_grader.evaluate_checks(case["checks"], metrics)
            passed = all(check["passed"] for check in checks)
            critical = sum(check["critical"] for check in checks if not check["passed"])
            results.append({**report, "checks": checks, "passed": passed,
                            "critical_errors": max(critical, int("execution_error" in report))})
        papers.append({
            "id": paper_id, "name": PAPER_NAMES[paper_id], "cases": results,
            "checks_passed": all(case["passed"] for case in results),
        })
    return papers


def _reference_results(manifest):
    m1 = m1_grader.grade_exam(set(range(1, 8)))
    papers = _grade_papers(manifest, PAPER_NAMES, SimulationService)
    return {
        "m1_status": m1["offline_status"],
        "m1_cases": m1["offline_cases"],
        "m1_passed_cases": m1["passed_cases"],
        "m1_critical_errors": m1["critical_errors"],
        "m2_papers": papers,
        "passed": (
            m1["offline_complete"] and m1["offline_status"] == "passed"
            and m1["offline_cases"] > 0 and m1["passed_cases"] == m1["offline_cases"]
            and m1["critical_errors"] == 0 and all(paper["checks_passed"] for paper in papers)
        ),
    }


def grade_exam(
    papers: set[str] | None = None, *, draft: bool = False, manifest_path: Path = MANIFEST_PATH,
    service_factory=SimulationService,
) -> dict:
    selected = set(PAPER_NAMES) if papers is None else set(papers)
    if not selected or selected - PAPER_NAMES.keys():
        raise ValueError("请选择 M2 A 卷或 B 卷")
    manifest, coverage = _read_path(Path(manifest_path), draft)
    reference = None
    if not draft:
        reference = _reference_results(manifest)
        if not reference["passed"]:
            return {"status": "reference_failed", "coverage": coverage, "reference": reference,
                    "papers": reference["m2_papers"], "checks_passed": False}
    if reference is not None and service_factory is SimulationService:
        results = [paper for paper in reference["m2_papers"] if paper["id"] in selected]
    else:
        results = _grade_papers(manifest, selected, service_factory)
    passed = all(paper["checks_passed"] for paper in results)
    complete = selected == PAPER_NAMES.keys()
    status = "draft" if draft else ("partial" if not complete and passed else "passed" if passed else "failed")
    return {
        "status": status,
        "coverage": coverage,
        "all_papers_evaluated": complete,
        "papers": results,
        "checks_passed": passed,
        "critical_errors": sum(case["critical_errors"] for paper in results for case in paper["cases"]),
    }


def freeze_exam(*, manifest_path: Path = MANIFEST_PATH) -> Path:
    """完整覆盖且 M1 七组及 M2 两卷参考满分后，才生成冻结清单。"""
    manifest_path = Path(manifest_path)
    lock_path = _lock_path(manifest_path)
    if lock_path.exists():
        raise ValueError(f"M2 SHA-256 清单已存在：{lock_path}")
    raw = manifest_path.read_bytes()
    hashes = _input_hashes(raw)
    manifest, coverage = _read_manifest(raw)
    _require_coverage(coverage)
    if not _reference_results(manifest)["passed"]:
        raise ValueError("参考模拟器未满分通过 M1 七组和 M2 两卷，无法冻结")
    if _input_hashes(manifest_path.read_bytes()) != hashes:
        raise ValueError("参考验证期间 M2 考卷 SHA-256 输入发生变化")
    contents = json.dumps({"schema_version": 1, "inputs": hashes}, ensure_ascii=False, indent=2)
    with TemporaryDirectory(dir=manifest_path.parent, prefix=".m2-lock-") as root:
        temporary = Path(root, lock_path.name)
        temporary.write_text(contents + "\n", encoding="utf-8")
        lock_path.hardlink_to(temporary)
    return lock_path


def _ndjson_rows(path):
    with path.open(encoding="utf-8") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def main() -> int:
    parser = ArgumentParser(description="运行 M2 修仙世界模型考卷")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--draft", action="store_true", help="执行已有题目并列出覆盖缺口")
    mode.add_argument("--freeze", action="store_true", help="参考满分后冻结完整考卷")
    mode.add_argument("--audit-rows", type=Path, help="审计 M2 训练和开发数据的 NDJSON 来源")
    parser.add_argument("--m1-rows", type=Path, help="同时核对给定的 M1 样本 NDJSON 来源")
    parser.add_argument("--paper", choices=tuple(PAPER_NAMES), action="append")
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.paper and (args.freeze or args.audit_rows):
        parser.error("冻结或审计要求包含 A、B 两卷")
    if args.m1_rows and not args.audit_rows:
        parser.error("--m1-rows 需要 --audit-rows")
    try:
        if args.freeze:
            report = {"status": "locked", "lock": str(freeze_exam(manifest_path=args.manifest))}
        elif args.audit_rows:
            report = audit_isolation(
                _ndjson_rows(args.audit_rows), manifest_path=args.manifest,
                m1_rows=() if args.m1_rows is None else _ndjson_rows(args.m1_rows),
            )
        else:
            report = grade_exam(args.paper, draft=args.draft, manifest_path=args.manifest)
        output = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
        if args.output is not None:
            args.output.write_text(output + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.exit(2, f"{error}\n")
    print(output)
    return int(not report.get("checks_passed", True))


if __name__ == "__main__":
    raise SystemExit(main())
