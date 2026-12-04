"""在不同布局族和种子上重新冻结同规格考题。"""

import argparse
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from random import Random

from stage2.audit import audit_case
from stage2.exam import EXAM_PATH, load_exam

SCENES = {"spell": "sword_qi", "crow": "crow_fire_lane", "fire": "fox_fire_boundary",
          "trio": "mo_jiao_encounter", "ziling": "zi_ling_encounter"}


def _validated_case(job):
    template, profile, tolerances, rules, cohort = job
    rng = Random(f"{cohort}:{template['id']}")
    family = f"replacement-{cohort}-{template['id']}"
    for _ in range(96):
        seeds = rng.sample(range(1 << 34, 1 << 43), 3)
        candidate = {**template, "layout_family": family, "seed": seeds[0], "backup_seeds": seeds[1:]}
        reference_case = {**candidate, **deepcopy(profile), "reference_rules_version": rules}
        issue, _ = audit_case(reference_case, tolerances)
        if issue is None:
            return candidate
    raise ValueError(f"清单题 {template['id']} 找不到可完成参考推演的新开局")


def freeze(template, cohort, workers, *, scene_prompts=False):
    jobs = ((case, template["profiles"][case["profile"]], template["tolerances"],
             template["reference_rules_version"], cohort) for case in template["cases"])
    with ProcessPoolExecutor(max_workers=workers) as pool:
        cases = []
        for case in pool.map(_validated_case, jobs):
            if scene_prompts and case["profile"] in SCENES:
                case["scene"] = SCENES[case["profile"]]
            cases.append(case)
            if len(cases) % 20 == 0:
                print(f"已核对 {len(cases)}/{len(template['cases'])} 道参考题", flush=True)
    seeds = [seed for case in cases for seed in (case["seed"], *case["backup_seeds"])]
    if len(seeds) != len(set(seeds)):
        raise RuntimeError("冻结清单的种子存在重复")
    return {**template, "version": f"{template['version']}-replacement-{cohort}", "cases": cases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cohort", type=int, required=True)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--scene-prompts", action="store_true")
    args = parser.parse_args()
    if args.output.exists() or args.workers < 1:
        parser.error("输出须为新文件，进程数须为正")
    load_exam()
    original = json.loads(EXAM_PATH.read_bytes())
    candidate = freeze(original, args.cohort, args.workers, scene_prompts=args.scene_prompts)
    contents = (json.dumps(candidate, ensure_ascii=False, indent=2) + "\n").encode()
    with args.output.open("xb") as destination:
        destination.write(contents)
    print(f"{len(candidate['cases'])} 道参考题已核验，SHA-256 {sha256(contents).hexdigest()}", flush=True)


if __name__ == "__main__":
    main()
