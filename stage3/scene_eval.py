"""在独立场景上对照 G 的空间解码以及实际的 F 自主推演。"""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import cycle, product
import json
from pathlib import Path

from stage2.audit import audit_branch_outcomes
from stage2.exam import (
    TOLERANCES, _event_errors, _events, _expected_event_errors, _records_by_tick, _snapshot_errors, _synchronous_errors,
)
from stage2.layouts import DIRECTIONS, validate_layout
from stage2.scenarios import formal_actions
from stage2.simulator import TICK_RATE, run
from stage4.world_model import WorldF
from stage4.world_runtime import roll_world

from .model import GenesisG
from .scenes import SceneUnavailable, split_scene_conditions


_SCENES = {
    "sword_qi": ("spell", ("wait", "light", "heavy"), ("han-li", "fox-1"),
                 ("spell_hit", "spell_miss")),
    "crow_fire_lane": ("crow", ("crow_cross", "crow_avoid"), ("han-li", "crow-1"), ("fire_contact",)),
    "fox_fire_boundary": ("fire", ("fire_across", "fire_shifted"), ("han-li", "pine-1", "pine-2"),
                          ("pine_ignited", "pine_extinguished", "fire_contact")),
    "mo_jiao_encounter": ("trio", ("trio_near", "trio_far"), ("han-li", "nangong-wan", "mo-jiao", "zi-ling"),
                         ("mo_jiao_encounter", "entity_death", "veil_removed")),
    "zi_ling_encounter": ("ziling", ("ziling_near", "ziling_far"), ("han-li", "nangong-wan", "mo-jiao", "zi-ling"),
                         ("mo_jiao_encounter", "entity_death", "veil_removed")),
}


def scene_cases(split, count, seed):
    if split not in {"dev", "showcase"} or type(count) is not int or count < 1:
        raise ValueError("场景评估需要有效的数据分组与正整数样本数")
    for name, (profile, variants, ids, events) in _SCENES.items():
        axes = cycle(product(DIRECTIONS, repeat=2))
        for index, (ridge, stream) in zip(range(count), axes):
            case_id = f"g-scenes-{split}-{name}-{seed}-{index:03d}"
            offset = int.from_bytes(sha256(case_id.encode()).digest()[:6], "big")
            world_seed = (1 << 59) + ((1 << 48) if split == "showcase" else 0) + offset
            conditions = {"scene": name, "ridge_side": ridge, "stream_direction": stream}
            if profile == "spell":
                conditions["spawn_region"] = ("wetland", "ridge", "pine_valley")[index % 3]
            branches = [{"id": variant, "variant": variant} for variant in variants]
            if profile in {"trio", "ziling"}:
                for branch in branches:
                    near = branch["id"].endswith("_near")
                    branch["event_counts"] = {"entity_death": int(near and profile == "trio"),
                                              "mo_jiao_encounter": int(near and profile == "trio"),
                                              "veil_removed": int(near and profile == "ziling")}
            ticks = 10 * TICK_RATE
            targets = {"position": list(ids), "events": list(events), "scalar": [
                ["entities", actor, "injury"] for actor in ids if not actor.startswith("pine-")],
                "exact": [["entities", actor, "alive"] for actor in ids]}
            if profile == "fire":
                targets["scalar"].extend(["entities", tree, field] for tree in ("pine-1", "pine-2")
                                         for field in ("moisture", "fire"))
            if profile in {"trio", "ziling"}:
                targets.update(synchronous=["mo_jiao_encounter", "veil_removed"], critical_events=list(events))
                targets["exact"].append(["entities", "zi-ling", "veiled"])
            yield {"id": case_id, "seed": world_seed, "profile": profile, "conditions": conditions,
                   "duration_ticks": ticks, "check_ticks": [24, 120, ticks], "branches": branches, "targets": targets}


def _failure(stage, field, **values):
    return {"passed": False, "first_failure": {"stage": stage, "field": field, **values}}


def _outcomes(case, initial, runs):
    issue = audit_branch_outcomes(case, initial, runs)
    if issue:
        return issue
    for branch in case["branches"]:
        trace = runs[branch["id"]]
        events = trace["events"]
        issue = next(_expected_event_errors(case, branch, events), None)
        if issue is None and case["targets"].get("synchronous"):
            issue = next(_synchronous_errors(case, _records_by_tick(trace["snapshots"]), events), None)
        if issue:
            return {**issue, "branch": branch["id"]}


def _check_candidate(case, formal, initial, model_f):
    errors = validate_layout(initial, formal)
    if errors:
        return _failure("static", "layout", errors=errors)
    try:
        actions = {branch["id"]: formal_actions(case, initial, branch["variant"]) for branch in case["branches"]}
    except ValueError as error:
        return _failure("actions", "geometry", message=str(error))
    ticks = case["duration_ticks"]
    predictions = {name: roll_world(model_f, initial, branch, ticks) for name, branch in actions.items()}
    references = {name: run(initial, branch, ticks) for name, branch in actions.items()}
    for stage, traces in (("reference", references), ("f", predictions)):
        issue = _outcomes(case, initial, traces)
        if issue:
            return _failure(stage, **issue)
    kinds = set(case["targets"]["events"])
    for name, actual in predictions.items():
        expected = references[name]
        frames = [_records_by_tick(trace["snapshots"]) for trace in (actual, expected)]
        events = [_events(trace, kinds, ticks) for trace in (actual, expected)]
        issue = next(_snapshot_errors(case, *frames, TOLERANCES), None)
        if issue is None:
            issue = next(_event_errors(case, *events, TOLERANCES["event_ticks"]), None)
        if issue:
            return _failure("comparison", branch=name, **issue)
        if actual["playback_starts"] != expected["playback_starts"]:
            return _failure("comparison", "playback_starts", branch=name)
    return {"passed": True, "first_failure": None}


def assess_scene(model_g, model_f, case):
    conditions = case["conditions"]
    _, static = split_scene_conditions(conditions)
    raw = model_g.generate(static, case["seed"])
    reference = _check_candidate(case, static, raw, model_f)
    try:
        resolved = model_g.generate(conditions, case["seed"])
    except SceneUnavailable as error:
        return {"baseline": reference, "constrained": _failure("genesis", "scene", message=str(error)),
                "same_terrain": None}
    same_terrain = raw["terrain"] == resolved["terrain"]
    constrained = (_check_candidate(case, static, resolved, model_f) if same_terrain
                   else _failure("genesis", "terrain"))
    return {"baseline": reference, "constrained": constrained, "same_terrain": same_terrain}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("g_weights", type=Path)
    parser.add_argument("f_weights", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--split", choices=("dev", "showcase"), default="dev")
    parser.add_argument("--count", type=int, default=12, help="每个场景的独立初态数")
    parser.add_argument("--seed", type=int, default=20261203)
    args = parser.parse_args()
    if args.count < 1 or args.output.exists():
        parser.error("每组样本数须大于零，输出文件须尚不存在")
    model_g, model_f = GenesisG.load(args.g_weights), WorldF.load(args.f_weights)
    rows = [{**{key: case[key] for key in ("id", "seed", "conditions")}, **assess_scene(model_g, model_f, case)}
            for case in scene_cases(args.split, args.count, args.seed)]
    summary = {scene: {"total": args.count, **{
        source: sum(row[source]["passed"] for row in rows if row["conditions"]["scene"] == scene)
        for source in ("baseline", "constrained")}} for scene in _SCENES}
    failures = Counter((row["constrained"]["first_failure"]["stage"] for row in rows if not row["constrained"]["passed"]))
    weights = {name: sha256(path.read_bytes()).hexdigest()
               for name, path in (("g", args.g_weights), ("f", args.f_weights))}
    report = {"scope": "动态创世场景开发验收", "split": args.split, "seed": args.seed, "weights_sha256": weights,
              "summary": summary, "failure_stages": dict(failures), "cases": rows}
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write("\n")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
