"""逐题核对参考模拟器的冻结考题，供正式模型训练前验收。"""

import argparse
from collections import Counter
import json
from math import ceil, dist, hypot
from pathlib import Path

from .actions import _point_distance_squared
from .exam import EXAM_SHA256, grade_genesis, load_exam, score_case
from .layouts import MEETING_DISTANCE, MEETING_HEIGHT, region_at


def _issue(field, actual, expected, branch=None, tick=None):
    return {"branch": branch, "field": field, "actual": actual, "reference": expected, "tick": tick}


def _events(run, kind):
    return [event for event in run["events"] if event["kind"] == kind]


def _frame(run, tick):
    return next(frame for frame in run["snapshots"] if frame["tick"] == tick)


def _weather_outcomes(case, branches):
    tick = case["check_ticks"][-1]
    for branch, count in (("weather_local", 1), ("weather_global", 3)):
        run = branches[branch]
        before = _frame(run, 0)["weather"]
        after = _frame(run, tick)["weather"]
        changed = [
            region for region in before
            if after[region]["rain"] > before[region]["rain"]
        ]
        if len(changed) != count:
            return _issue("weather.changed_regions", changed, count, branch, tick)


def _spell_outcomes(case, branches):
    tick = case["check_ticks"][0]
    injuries = []
    for branch, expected in (("wait", []), ("light", ["fox-1"]), ("heavy", ["fox-1"])):
        run = branches[branch]
        targets = [event["details"]["target"] for event in _events(run, "spell_hit")]
        if targets != expected:
            return _issue("spell_hit.target", targets, expected, branch)
        injuries.append(_frame(run, tick)["entities"]["fox-1"]["injury"])
    if not injuries[0] < injuries[1] < injuries[2]:
        return _issue("entities.fox-1.injury", injuries, "停手、轻击、重击的伤势严格递增", tick=tick)


def _crow_outcomes(case, branches):
    contacts = {}
    for branch in ("crow_cross", "crow_avoid"):
        run = branches[branch]
        contacts[branch] = [
            event["tick"] for event in _events(run, "fire_contact")
            if event["details"]["source"] == "crow-1" and event["details"]["target"] == "han-li"
        ]
    if not contacts["crow_cross"] or contacts["crow_avoid"]:
        return _issue("fire_contact.crow-1", contacts, "穿过支接触离火鸦火流，绕行支没有接触")
    injuries = [
        [_frame(branches[branch], tick)["entities"]["han-li"]["injury"] for tick in case["check_ticks"]]
        for branch in ("crow_cross", "crow_avoid")
    ]
    if not any(hit > avoided for hit, avoided in zip(*injuries)):
        return _issue("entities.han-li.injury", injuries, "接触火流后的某个检查点伤势比绕行高")


def _stream_weather(initial, frame, stream):
    start, end = stream["start"], stream["end"]
    count = max(1, ceil(dist(start, end) / 0.5))
    regions = set()
    for sample in range(count + 1):
        position = [a + (b - a) * sample / count for a, b in zip(start, end)]
        region = region_at(initial, position)
        if region in frame["weather"]:
            regions.add(region)
    return [frame["weather"][region]["rain"] for region in sorted(regions)]


def _crosses_rain_and_hits_both(initial, frame, stream):
    radius_sq = (stream["radius"] + 0.48) ** 2
    trees = [frame["entities"][entity] for entity in ("pine-1", "pine-2")]
    if trees[0]["moisture"] >= trees[1]["moisture"]:
        return False
    for tree in trees:
        x, y, z = tree["position"]
        if _point_distance_squared(stream["start"], stream["end"], (x, y + 1.10, z)) >= radius_sq:
            return False
    rain = _stream_weather(initial, frame, stream)
    return bool(rain) and min(rain) <= 0.05 and max(rain) >= 0.10


def _ignitions(run):
    by_tree = {"pine-1": [], "pine-2": []}
    for event in _events(run, "pine_ignited"):
        tree = event["details"]["target"]
        if tree in by_tree:
            by_tree[tree].append(event["tick"])
    return by_tree


def _fire_outcomes(case, initial, branches):
    across = branches["fire_across"]
    evidence = next((
        frame["tick"]
        for frame in across["snapshots"]
        for stream in frame["fire_streams"].values()
        if stream["source"] == "fox-1" and _crosses_rain_and_hits_both(initial, frame, stream)
    ), None)
    if evidence is None:
        return _issue("fire_streams.fire-fox-1", None, "一股狐火实际跨过降雨边界并同时扫到干湿松木", "fire_across")
    ignitions = _ignitions(across)
    dry, wet = ignitions["pine-1"], ignitions["pine-2"]
    if not dry or (wet and not (len(dry) > len(wet) or dry[0] < wet[0])):
        return _issue("pine_ignited", ignitions, "干木更常起火，或在同一股火下先起火", "fire_across", evidence)
    shifted = branches["fire_shifted"]
    if ignitions != _ignitions(shifted):
        return None
    contacts = [
        [event["tick"] for event in _events(run, "fire_contact") if event["details"]["source"] == "fox-1"]
        for run in (across, shifted)
    ]
    injuries = [
        [_frame(run, tick)["entities"]["han-li"]["injury"] for tick in case["check_ticks"]]
        for run in (across, shifted)
    ]
    if contacts[0] == contacts[1] and injuries[0] == injuries[1]:
        return _issue("fire_across.fire_shifted", {"角色伤势": injuries[0], "树木起火": ignitions},
                      "对照操作改变火流接触、伤势或起火表现")


def _role_outcomes(branches):
    for branch, run in branches.items():
        encounter = _events(run, "mo_jiao_encounter")
        expected = [(event["world_id"], "mo-jiao", event["tick"]) for event in encounter]
        starts = [tuple(item) for item in run["playback_starts"]]
        if starts != expected:
            return _issue("playback_starts", starts, expected, branch)
        if branch == "trio_near" and encounter:
            entities = _frame(run, 0)["entities"]
            player, visitor, dragon = (entities[entity]["position"] for entity in ("han-li", "nangong-wan", "mo-jiao"))
            if all(hypot(player[0] - position[0], player[2] - position[2]) <= MEETING_DISTANCE
                   and abs(player[1] - position[1]) <= MEETING_HEIGHT for position in (visitor, dragon)):
                return _issue("entities.han-li.position", player, "韩立开局在相遇范围之外，飞近后触发", branch, 0)
            tick = encounter[0]["tick"]
            moment = _frame(run, tick)
            regions = [moment["entities"][key]["region"] for key in ("han-li", "nangong-wan", "mo-jiao")]
            rain = moment["weather"]["wetland"]["rain"]
            if regions != ["wetland"] * 3 or rain <= 0:
                return _issue("mo_jiao_encounter", {"regions": regions, "rain": rain},
                              "三者在有雨的溪潭汇合", branch, tick)
        if branch == "ziling_near":
            for event in _events(run, "veil_removed"):
                tick = event["tick"]
                origin = _frame(run, 0)["entities"]["zi-ling"]["region"]
                entities = _frame(run, tick)["entities"]
                x, y, z = entities["zi-ling"]["position"]
                px, py, pz = entities["pine-1"]["position"]
                moisture = entities["pine-1"]["moisture"]
                separation = hypot(x - px, z - pz)
                if (origin != "ridge" or entities["zi-ling"]["region"] == "ridge"
                        or separation > MEETING_DISTANCE or abs(y - py) > MEETING_HEIGHT or moisture < 0.6):
                    return _issue("veil_removed", {"origin": origin, "horizontal_distance": separation,
                                                  "vertical_distance": abs(y - py), "moisture": moisture},
                                  "紫灵离开山脊，在仍湿润的松木旁摘纱", branch, tick)


def audit_branch_outcomes(case, initial, branches):
    """用人工写定的对照方向检验参考结果。"""
    profile = case["profile"]
    if profile == "weather":
        return _weather_outcomes(case, branches)
    if profile == "spell":
        return _spell_outcomes(case, branches)
    if profile == "crow":
        return _crow_outcomes(case, branches)
    if profile == "fire":
        return _fire_outcomes(case, initial, branches)
    if profile == "long":
        run = branches["visit"]
        for tick, expected in ((case["offscreen_start_tick"], "ridge"), (case["return_tick"], "pine_valley")):
            player = _frame(run, tick)["entities"]["han-li"]
            region = region_at(initial, player["position"])
            if player["region"] != expected or region != expected:
                return _issue("entities.han-li.region", region, expected, "visit", tick)
    if profile in {"trio", "ziling", "long"}:
        return _role_outcomes(branches)
    raise ValueError(f"未知正式考题类型：{profile!r}")


def audit_case(case, tolerances):
    from .scenarios import formal_initial, reference_case

    try:
        initial = formal_initial(case)
        genesis = grade_genesis(case, initial)
        if not genesis["legal"]:
            return _issue("genesis", genesis["errors"], "首测初态满足所有创世条件"), 0
        branches = reference_case(case, initial)
    except ValueError as error:
        return _issue("reference", str(error), "能够生成完整参考推演"), 0
    pairs = {name: {"actual": run, "reference": run} for name, run in branches.items()}
    entries = {entry: {"branches": pairs} for entry in ("simulator", "g")}
    result = score_case(case, {"g": genesis, "entries": entries}, tolerances)
    failure = result["first_failure"] or audit_branch_outcomes(case, initial, branches)
    return failure, len(branches)


def audit_exam(case_id=None):
    exam = load_exam()
    cases = [case for case in exam["cases"] if case_id is None or case["id"] == case_id]
    if not cases:
        raise ValueError(f"正式清单中没有题号 {case_id!r}")
    groups = {}
    results = []
    for case in cases:
        failure, paths = audit_case(case, exam["tolerances"])
        group = groups.setdefault(case["group"], Counter(checked=0, passed=0, reference_runs=0))
        group.update(checked=1, passed=int(failure is None), reference_runs=paths)
        outcome = {"id": case["id"], "group": case["group"], "passed": failure is None}
        if failure:
            outcome["first_failure"] = failure
        results.append(outcome)
    return {
        "exam_version": exam["version"], "exam_sha256": EXAM_SHA256,
        "reference_rules_version": exam["reference_rules_version"],
        "result_type": "reference_audit",
        "passed": all(result["passed"] for result in results),
        "checked_cases": len(results),
        "reference_runs": sum(group["reference_runs"] for group in groups.values()),
        "groups": groups, "cases": results,
    }


def main():
    parser = argparse.ArgumentParser(description="逐题生成并核对冻结考题的参考推演")
    parser.add_argument("--case", help="只核对指定的正式题号")
    parser.add_argument("--output", type=Path, help="写出逐题核对结果的路径")
    args = parser.parse_args()
    result = audit_exam(args.case)
    report = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output is None:
        print(report, end="")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report, encoding="utf-8")
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
