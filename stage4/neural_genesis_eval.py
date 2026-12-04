"""在独立种子上用参考模拟器核对创世场景的实际可执行性。"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path

from stage2.audit import audit_branch_outcomes
from stage2.exam import grade_genesis, load_exam, score_case
from stage2.scenarios import reference_case
from stage3.model import GenesisG
from stage3.scenes import split_scene_conditions
from .neural_exam import SCENES


def _audit(model, case, tolerances):
    try:
        initial = model.generate(case["genesis"], case["seed"])
        _, conditions = split_scene_conditions(case["genesis"])
        genesis = grade_genesis({**case, "genesis": conditions}, initial)
        if not genesis["legal"]:
            return {"static": False, "executable": False, "error": "; ".join(genesis["errors"])}
        references = reference_case(case, initial)
        expected = audit_branch_outcomes(case, initial, references)
        pairs = {key: {"actual": trace, "reference": trace} for key, trace in references.items()}
        verdict = score_case(case, {"g": genesis, "entries": {
            "simulator": {"branches": pairs}, "g": {"branches": pairs},
        }}, tolerances)
        issue = expected or verdict["first_failure"]
        return {"static": True, "executable": issue is None, "error": issue}
    except (ValueError, RuntimeError, KeyError, TypeError) as error:
        return {"static": False, "executable": False, "error": str(error)}


def compare(model, count):
    exam = load_exam()
    remaining = Counter({profile: count for profile in SCENES})
    rows = []
    groups = defaultdict(Counter)
    for case in exam["cases"]:
        profile = case["profile"]
        if remaining[profile] == 0:
            continue
        remaining[profile] -= 1
        seed = int.from_bytes(sha256(f"genesis-dev-v2:{case['id']}".encode()).digest()[:6], "big")
        base = {**case, "layout_family": f"genesis-dev-v2-{case['id']}", "seed": seed}
        constrained = {**base, "genesis": {**base["genesis"], "scene": SCENES[profile]}}
        row = {"id": base["layout_family"], "seed": seed, "profile": profile,
               "static_prompt": _audit(model, base, exam["tolerances"]),
               "scene_prompt": _audit(model, constrained, exam["tolerances"])}
        groups[profile].update(total=1, static_prompt=row["static_prompt"]["executable"],
                               scene_prompt=row["scene_prompt"]["executable"])
        rows.append(row)
    return {"scope": "创世动态可执行性开发对照", "groups": dict(groups), "cases": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--count", type=int, default=4)
    args = parser.parse_args()
    if args.output.exists() or args.count < 1:
        parser.error("输出文件须尚不存在，场景数量须为正")
    report = compare(GenesisG.load(args.weights), args.count)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
