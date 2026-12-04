"""把任一正式考题的共同初态及参考分支导出为 JSON。"""

import argparse
import json
from pathlib import Path

from .exam import load_exam
from .scenarios import formal_actions, formal_initial, reference_case
from .simulator import RULES_VERSION, TICK_RATE, run


def build_replay(case, seed=None, *, full=False):
    initial = formal_initial(case, seed)
    if full:
        branches = {
            branch["id"]: run(initial, formal_actions(case, initial, branch["variant"]), case["duration_ticks"])
            for branch in case["branches"]
        }
    else:
        branches = reference_case(case, initial)
    return {
        "schema_version": 1, "rules_version": RULES_VERSION, "tick_rate": TICK_RATE,
        "case_id": case["id"], "duration_ticks": case["duration_ticks"],
        "check_ticks": case["check_ticks"], "initial": initial, "branches": branches,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_id", help="冻结清单题号")
    parser.add_argument("output", type=Path, help="JSON 输出路径")
    parser.add_argument("--backup", type=int, choices=(1, 2), help="使用第 1 或第 2 个后备种子")
    parser.add_argument("--full", action="store_true", help="长程题也保留每个世界步的完整快照")
    args = parser.parse_args()
    matching = [case for case in load_exam()["cases"] if case["id"] == args.case_id]
    if not matching:
        parser.error(f"未找到考题 {args.case_id!r}")
    case, = matching
    seed = None if args.backup is None else case["backup_seeds"][args.backup - 1]
    report = build_replay(case, seed, full=args.full)
    with args.output.open("w", encoding="utf-8") as destination:
        json.dump(report, destination, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        destination.write("\n")


if __name__ == "__main__":
    main()
