"""复跑 S5-4 的参考前置检查和实际运行服务探测。"""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from worldmodel.exams import grader as m1_grader, m2_grader
from worldmodel.runtime.self_test import SEED
from worldmodel.runtime.service import REFERENCE, REFERENCE_BACKENDS, SimulationService
from worldmodel.schema.units import TICK_RATE


_ASSET_ROOT = Path(__file__).resolve().parents[2] / "assets"


def check_frozen_manifest(manifest_path):
    """单独核对冻结输入的校验和，覆盖率由考卷评分检查。"""
    manifest_path = Path(manifest_path)
    lock_path = manifest_path.with_suffix(".lock.json")
    try:
        locked = lock_path.read_bytes()
    except FileNotFoundError:
        return {"status": "pending", "reason": "没有 M2 考卷 SHA-256 冻结清单", "path": str(lock_path)}
    except OSError as error:
        return {"status": "failed", "reason": str(error), "path": str(lock_path)}
    try:
        raw = manifest_path.read_bytes()
        m2_grader._verify_lock(manifest_path, raw)
        if lock_path.read_bytes() != locked:
            raise ValueError("校验期间 M2 SHA-256 冻结清单发生变化")
    except (OSError, ValueError) as error:
        return {"status": "failed", "reason": str(error), "path": str(lock_path)}
    return {
        "status": "verified",
        "manifest_sha256": sha256(raw).hexdigest(),
        "lock_sha256": sha256(locked).hexdigest(),
        "path": str(lock_path),
    }


def probe_reference_runtime():
    """用实际 24 Hz 服务检查开局和单步的已选模块。"""
    service = SimulationService()
    timings = []
    try:
        start = service.handle({"op": "start", "ruleset": "m2", "seed": SEED})
        start_modules = dict(start["modules"])
        step = service.handle({"op": "step"}, step_timings=timings)
    finally:
        service.close()

    modules = step["modules"]
    expected_modules = dict.fromkeys(REFERENCE_BACKENDS, REFERENCE)
    if (
        start.get("ruleset") != "m2" or step.get("ruleset") != "m2"
        or start["tick"] != 0 or step["tick"] != 1
        or start["tick_rate"] != TICK_RATE or step["tick_rate"] != TICK_RATE
        or tuple(sorted(expected_modules)) != ("A", "B", "C", "D", "G", "T")
        or start_modules != expected_modules or modules != expected_modules
        or len(timings) != 1 or timings[0] <= 0
    ):
        raise ValueError("M2 服务的规则、步号、模块或单步计时与开局不一致")
    return {
        "status": "passed",
        "ruleset": step["ruleset"],
        "tick": step["tick"],
        "tick_rate": step["tick_rate"],
        "modules": modules,
        "step_ns": timings[0],
        "candidate_binding": {
            "status": "pending",
            "reason": "服务快照只报告注册名，缺少已加载的 M2 权重校验和与真实调用记录",
        },
    }


def _grade_m1():
    try:
        score = m1_grader.grade_exam(set(range(1, 8)))
    except (OSError, ValueError) as error:
        return {"status": "failed", "reason": str(error)}
    groups = score["groups"]
    passed = (
        score["offline_complete"] and score["offline_status"] == "passed"
        and [group["id"] for group in groups] == list(range(1, 8))
        and score["offline_cases"] > 0 and score["passed_cases"] == score["offline_cases"]
        and score["critical_errors"] == 0
    )
    return {
        "status": "passed" if passed else "failed",
        "groups": [group["id"] for group in groups],
        "cases": score["offline_cases"],
        "passed_cases": score["passed_cases"],
        "checks": sum(len(case["checks"]) for group in groups for case in group["cases"]),
        "critical_errors": score["critical_errors"],
        "failed_cases": [case for group in groups for case in group["cases"] if not case["passed"]],
    }


def _grade_m2(manifest_path):
    freeze = check_frozen_manifest(manifest_path)
    try:
        manifest_path.stat()
    except FileNotFoundError as error:
        status = "failed" if freeze["status"] == "failed" else "pending"
        return {"status": status, "reason": str(error), "freeze": freeze}
    except OSError as error:
        return {"status": "failed", "reason": str(error), "freeze": freeze}
    try:
        draft = m2_grader.grade_exam(draft=True, manifest_path=manifest_path)
    except (OSError, ValueError) as error:
        return {"status": "failed", "reason": str(error), "freeze": freeze}
    if freeze["status"] == "verified" and check_frozen_manifest(manifest_path) != freeze:
        freeze = {"status": "failed", "reason": "复评期间 SHA-256 冻结输入发生变化"}

    reports = {}
    for paper in draft["papers"]:
        cases = paper["cases"]
        checks = [check for case in cases for check in case["checks"]]
        reports[paper["id"]] = {
            "name": paper["name"],
            "cases": len(cases),
            "passed_cases": sum(case["passed"] for case in cases),
            "checks": len(checks),
            "passed_checks": sum(check["passed"] for check in checks),
            "critical_errors": sum(case["critical_errors"] for case in cases),
            "failed_cases": [case for case in cases if not case["passed"] or case["critical_errors"]],
        }
    passed = (
        draft["all_papers_evaluated"] and draft["checks_passed"] and draft["critical_errors"] == 0
        and set(reports) == m2_grader.PAPER_NAMES.keys()
    )
    coverage = draft["coverage"]
    if not passed or freeze["status"] == "failed":
        status = "failed"
    elif coverage["complete"] and freeze["status"] == "verified":
        status = "passed"
    else:
        status = "pending"
    return {
        "status": status,
        "coverage": coverage,
        "freeze": freeze,
        "scored_checks_passed": passed,
        "papers": reports,
    }


def reference_readiness(manifest_path=m2_grader.MANIFEST_PATH):
    """返回当次参考证据及仍缺正式候选实测的验收项。"""
    manifest_path = Path(manifest_path)
    m2 = _grade_m2(manifest_path)
    m1 = _grade_m1()
    try:
        runtime = probe_reference_runtime()
    except (OSError, RuntimeError, ValueError) as error:
        runtime = {"status": "failed", "reason": str(error)}

    requirements = {
        "candidate_binding": "同一运行服务加载并实际调用 G/A/B/C/D/T 六份候选权重",
        "frozen_exams": "同一候选组合满分通过 M1 七组、M2 A 卷和 B 卷且零关键错误",
        "data_isolation": "实际训练、开发与两份冻结卷的种子和布局族零交集",
        "total_parameters": "六份实际权重共 22000000 至 25000000 个参数",
        "weight_size": "六份可离线使用的权重共 45 至 100 MB",
        "step_activation": "逐步记录实际调用的参数并集，每步不超过 4100000",
        "routing": "按真实工作批次记录六簇两级路由，核对专家无塌缩",
        "main_loop_p99": "同一候选组合在 24 Hz 主循环实测 P99 小于 8 毫秒",
        "conservation": "原地十分钟、离开十分钟、分两次各离开五分钟的唯一实体及生死全守恒",
        "burn_return": "用同一候选组合复跑原燃烧回访路线，离线补算不超过 1 秒",
        "cold_pond": "用同一候选组合实测冷潭原地、一次离开和分次离开的冰厚，两条回访路线相对在场的绝对冰厚差均须 ≤0.01 米",
    }
    candidate = {
        gate: {"status": "pending", "requirement": requirement}
        for gate, requirement in requirements.items()
    }
    if "candidate_binding" in runtime:
        candidate["candidate_binding"]["reason"] = runtime["candidate_binding"]["reason"]
    candidate["cold_pond"]["reason"] = "规则 R11-08 要求分别对照在场冰厚"
    reference = {"m1": m1, "m2": m2, "runtime": runtime}
    return {
        "stage": "S5-4",
        "mode": "reference-readiness",
        "status": "failed" if any(check["status"] == "failed" for check in reference.values()) else "pending",
        "reference": reference,
        "candidate": candidate,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.set_defaults(run=reference_readiness)
    parser.add_argument("--reference-readiness", dest="run", action="store_const", const=reference_readiness,
                        help="复跑 M1 七组与 M2 两卷，并探测实际 M2 服务（默认）")
    parser.add_argument("--manifest", type=Path, default=m2_grader.MANIFEST_PATH,
                        help="M2 A、B 卷共用的考卷清单")
    parser.add_argument('--weights', type=Path, help='六簇权重及对应训练报告所在目录')
    parser.add_argument('--dataset', type=Path, help='候选使用的正式数据清单')
    parser.add_argument('--prior-dataset', type=Path, help='复用内容相同分片的旧版正式清单')
    parser.add_argument('--replace-through', choices=('G', 'A', 'B', 'C', 'D', 'T'), help='只开启到指定专家簇，逐簇复验')
    parser.add_argument('--realtime', action='store_true', help='六簇总验的热区路线按真实 24 Hz 时钟运行')
    parser.add_argument("--output", type=Path, help="另存报告，路径须在项目的 assets/ 内")
    args = parser.parse_args()
    output = args.output.resolve() if args.output is not None else None
    if output is not None:
        if output == _ASSET_ROOT or not output.is_relative_to(_ASSET_ROOT):
            parser.error("--output 必须是被 Git 忽略的 assets/ 目录内的文件")
        inputs = (args.manifest, args.manifest.with_suffix(".lock.json"))
        if output in tuple(path.resolve() for path in inputs):
            parser.error("--output 不能覆盖 M2 考卷清单或冻结锁")

    if args.replace_through is not None and (args.weights is None or args.dataset is not None):
        parser.error('--replace-through 需要 --weights，逐簇全卷复验不读取数据目录')
    if args.replace_through is None and (args.weights is None) != (args.dataset is None):
        parser.error('--weights 和 --dataset 需要一起指定')
    if args.realtime and (args.weights is None or args.replace_through is not None):
        parser.error('--realtime 仅用于提供 --weights 和 --dataset 的六簇总验')
    if args.prior_dataset is not None and args.dataset is None:
        parser.error('--prior-dataset 需要六簇总验的 --dataset')

    def progress(message):
        print(message, file=sys.stderr, flush=True)

    try:
        if args.replace_through is not None:
            from worldmodel.ml.m2_candidate_acceptance import grade_cluster_replacement
            from worldmodel.ml.m2_experts import CLUSTERS

            chosen = CLUSTERS[:CLUSTERS.index(args.replace_through) + 1]
            weights = {cluster: args.weights / f'{cluster}.safetensors' for cluster in chosen}
            report = grade_cluster_replacement(weights, args.manifest, progress=progress)
        elif args.weights is None:
            report = args.run(args.manifest)
        else:
            from worldmodel.ml.m2_candidate_acceptance import evaluate_candidate

            history = {'prior_dataset': args.prior_dataset} if args.prior_dataset is not None else {}
            report = evaluate_candidate(args.weights, args.dataset, args.manifest, realtime=args.realtime,
                                        progress=progress, **history)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f'M2 验收未完成：{error}\n')
    encoded = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if output is not None:
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=output.parent, prefix=".m2-acceptance-") as directory:
                staged = Path(directory) / "report.json"
                staged.write_text(encoded + "\n", encoding="utf-8")
                staged.replace(output)
        except OSError as error:
            parser.exit(1, f"无法写入 M2 验收报告：{error}\n")
    print(encoded)
    return {"passed": 0, "failed": 1, "pending": 2}[report["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
