"""正式评分器从冻结清单和实际初态独立生成离线参考记录。"""

import argparse
from copy import deepcopy
import hashlib
import json
import math
from collections import Counter
from pathlib import Path


EXAM_PATH = Path(__file__).parent / "fixtures" / "formal_exam.json"
EXAM_SHA256 = "04b330e0367f0ae9becac53cfb3e84d515e4589b38d974a8c27c14b178c9f88f"
ENTRIES = ("simulator", "g")
TOLERANCES = {"position_m": 3.0, "normalized": 0.10, "wind_mps": 1.0, "event_ticks": 12}
TICK_RATE = 24
MISSING = object()

ENCOUNTERS = {
    "mo_jiao_encounter": (("han-li", "nangong-wan", "mo-jiao"), "mo-jiao", "alive"),
    "veil_removed": (("han-li", "zi-ling"), "zi-ling", "veiled"),
}


def load_exam(path=EXAM_PATH, *, expected_sha256=EXAM_SHA256):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise ValueError("考题清单与冻结版本的校验值不同")
    exam = json.loads(raw)
    for case in exam["cases"]:
        case.update(deepcopy(exam["profiles"][case["profile"]]))
        case["reference_rules_version"] = exam["reference_rules_version"]
    return exam


def grade_genesis(case, first_candidate, retry_candidates=()):
    """在进入 F 前检查 G 首采及预定种子的后备候选。"""
    from .layouts import validate_layout
    from .simulator import fingerprint

    def check(candidate, seed):
        candidate = _object(candidate)
        errors = validate_layout(candidate, case["genesis"])
        if candidate.get("seed") != seed:
            errors.append(f"创世种子预期 {seed}，实测 {candidate.get('seed')!r}")
        return errors

    candidates = list(retry_candidates)
    seeds = case["backup_seeds"]
    if len(candidates) > len(seeds):
        raise ValueError("正式考题最多登记两次预定种子的重采")
    errors = check(first_candidate, case["seed"])
    attempts = [{"seed": seed, "errors": check(value, seed)} for seed, value in zip(seeds, candidates)]
    return {"legal": not errors, "errors": errors, "retries": [not attempt["errors"] for attempt in attempts],
            "retry_details": attempts, "initial_state_id": fingerprint(first_candidate) if not errors else None}


def _object(value):
    return value if isinstance(value, dict) else {}


def _read(value, path):
    for key in path:
        value = _object(value).get(key, MISSING)
    return value


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _vector(value):
    return isinstance(value, (list, tuple)) and len(value) == 3 and all(map(_number, value))


def _within(actual_error, limit):
    return actual_error <= limit or math.isclose(actual_error, limit, rel_tol=0, abs_tol=1e-12)


def _failure(field, actual, reference, tick=None, critical=False):
    return {
        "field": field,
        "actual": None if actual is MISSING else actual,
        "reference": None if reference is MISSING else reference,
        "missing": actual is MISSING or reference is MISSING,
        "tick": tick,
        "critical": critical,
    }


def _difference(path, actual, reference, tick, kind, limit=0, critical=False, bounds=None):
    if kind == "exact":
        matches = actual is not MISSING and reference is not MISSING and type(actual) is type(reference) and actual == reference
    elif kind == "scalar":
        matches = _number(actual) and _number(reference)
        if matches and bounds is not None:
            low, high = bounds
            matches = low <= actual <= high and low <= reference <= high
        matches = matches and _within(abs(actual - reference), limit)
    else:
        matches = _vector(actual) and _vector(reference) and _within(math.dist(actual, reference), limit)
    if not matches:
        return _failure(".".join(path), actual, reference, tick, critical)


def _records_by_tick(records):
    if not isinstance(records, list):
        return {}
    indexed = {}
    last_tick = -1
    for record in records:
        tick = _object(record).get("tick")
        if type(tick) is not int or tick <= last_tick:
            return {}
        indexed[tick] = record
        last_tick = tick
    return indexed


def _checked_paths(targets, actual, reference):
    for path in targets.get("exact", []):
        if "*" not in path:
            yield path
            continue
        index = path.index("*")
        left = _object(_read(actual, path[:index]))
        right = _object(_read(reference, path[:index]))
        for key in sorted(set(left) | set(right)):
            yield [*path[:index], key, *path[index + 1:]]


def _snapshot_errors(case, actual, reference, tolerances):
    targets = case["targets"]
    long_run = "offscreen_start_tick" in case
    critical = {tuple(path) for path in targets.get("critical", [])}
    for tick in sorted({0, *case["check_ticks"]}):
        left = actual.get(tick, MISSING)
        right = reference.get(tick, MISSING)
        if left is MISSING or right is MISSING:
            yield _failure("snapshots", "完整" if left is not MISSING else MISSING,
                           "完整" if right is not MISSING else MISSING, tick, long_run or bool(critical))
            continue
        for path in _checked_paths(targets, left, right):
            failure = _difference(path, _read(left, path), _read(right, path), tick, "exact",
                                  critical=long_run or tuple(path) in critical)
            if failure:
                yield failure
        if targets.get("entity_ids"):
            old_ids = sorted(_object(_read(reference.get(0), ["entities"])))
            for field, frame in (("entities", left), ("reference.entities", right)):
                ids = frame.get("entities", MISSING)
                ids = sorted(ids) if isinstance(ids, dict) else MISSING
                if ids is MISSING or ids != old_ids or not old_ids:
                    yield _failure(field, ids, old_ids, tick, long_run)
            for entity in old_ids:
                for attribute in ("kind", "role", "death_cause"):
                    path = ["entities", entity, attribute]
                    observed, expected = _read(left, path), _read(right, path)
                    if attribute != "kind" and observed is MISSING and expected is MISSING:
                        continue
                    failure = _difference(path, observed, expected, tick, "exact", critical=long_run or bool(critical))
                    if failure:
                        yield failure
        for kind, limit, paths in (
            ("scalar", tolerances["normalized"], targets.get("scalar", [])),
            ("vector", tolerances["wind_mps"], targets.get("vector", [])),
            ("position", tolerances["position_m"], [["entities", entity, "position"] for entity in targets.get("position", [])]),
        ):
            for path in paths:
                bounds = targets.get("ranges", {}).get(".".join(path), [0.0, 1.0]) if kind == "scalar" else None
                physical_error = limit * (bounds[1] - bounds[0]) if bounds else limit
                failure = _difference(path, _read(left, path), _read(right, path), tick, kind, physical_error, bounds=bounds)
                if failure:
                    yield failure


def _events(run, kinds, through):
    events = run.get("events")
    if not isinstance(events, list):
        return None
    selected = []
    last_tick = -1
    for event in events:
        tick = _object(event).get("tick")
        if type(tick) is not int or tick < last_tick:
            return None
        last_tick = tick
        if event.get("kind") in kinds and 0 <= tick <= through:
            ids = event.get("entity_ids")
            if not isinstance(ids, list) or any(not isinstance(entity, str) for entity in ids):
                return None
            selected.append(event)
    return selected


def _death_cause(event):
    details = _object(event.get("details"))
    return details.get("death_cause", details.get("cause", MISSING))


def _event_errors(case, left, right, event_tolerance):
    synchronous = set(case["targets"].get("synchronous", []))
    critical_kinds = set(case["targets"].get("critical_events", [])) | synchronous
    attempts = "offscreen_start_tick" in case
    if left is None or right is None:
        yield _failure("events", MISSING if left is None else "完整",
                       MISSING if right is None else "完整", critical=bool(critical_kinds) or attempts)
        return
    for index in range(max(len(left), len(right))):
        actual = left[index] if index < len(left) else {}
        reference = right[index] if index < len(right) else {}
        actual_kind = actual.get("kind")
        reference_kind = reference.get("kind")
        tick = min(event["tick"] for event in (actual, reference) if event)
        critical = attempts or actual_kind in critical_kinds or reference_kind in critical_kinds
        for field in ("kind", "entity_ids"):
            if actual.get(field) != reference.get(field):
                yield _failure(f"events.{field}", actual.get(field, MISSING), reference.get(field, MISSING), tick, critical)
                break
        else:
            if actual_kind == "entity_death" and _death_cause(actual) != _death_cause(reference):
                yield _failure("events.details.death_cause", _death_cause(actual), _death_cause(reference), tick, critical)
            for field in ("spell", "target", "target_id", "requested_target", "action_id", "interrupted", "source",
                          "region_id", "stream_id", "phase", "predicted_cause"):
                value = _read(actual, ["details", field])
                expectation = _read(reference, ["details", field])
                if type(value) is not type(expectation) or value != expectation:
                    yield _failure(f"events.details.{field}", value, expectation, tick, critical)
            exact_tick = actual_kind in synchronous or _death_cause(reference) == "encounter"
            if abs(actual["tick"] - reference["tick"]) > (0 if exact_tick else event_tolerance):
                yield _failure("events.tick", actual["tick"], reference["tick"], tick, critical)


def _close_enough(positions):
    if not all(_vector(position) for position in positions):
        return None
    return all(
        math.hypot(first[0] - second[0], first[2] - second[2]) <= 4.0
        and abs(first[1] - second[1]) <= 2.0
        for index, first in enumerate(positions) for second in positions[index + 1:]
    )


def _synchronous_errors(case, frames, events):
    if events is None:
        return
    for kind in case["targets"].get("synchronous", []):
        ids, subject, status = ENCOUNTERS[kind]
        first_near = None
        for tick in range(1, case["duration_ticks"] + 1):
            before = _object(frames.get(tick - 1)).get("entities", {})
            after = _object(frames.get(tick)).get("entities", {})
            previous_state = _read(before, [subject, status])
            if type(previous_state) is not bool:
                yield _failure(f"entities.{subject}.{status}", previous_state, "布尔值", tick - 1, True)
                break
            if previous_state is False:
                continue
            ready = [_read(after, [entity, "alive"]) for entity in ids if not (entity == subject and status == "alive")]
            if MISSING in ready:
                yield _failure("encounter.alive", MISSING, list(ids), tick, True)
                break
            if not all(ready):
                continue
            if status == "alive" and _read(after, [subject, "death_cause"]) == "ordinary":
                continue
            positions = [_read(after, [entity, "position"]) for entity in ids]
            close = _close_enough(positions)
            if close is None:
                yield _failure("encounter.position", "缺少位置", list(ids), tick, True)
                break
            if close:
                first_near = tick
                state = _read(after, [subject, status])
                if state is not False:
                    yield _failure(f"entities.{subject}.{status}", state, False, tick, True)
                if status == "alive":
                    for field, expected in (("death_cause", "encounter"), ("death_tick", tick)):
                        value = _read(after, [subject, field])
                        if value != expected:
                            yield _failure(f"entities.{subject}.{field}", value, expected, tick, True)
                break
        ticks = [event["tick"] for event in events if event["kind"] == kind]
        expected_ticks = [first_near] if first_near is not None else []
        if ticks != expected_ticks:
            yield _failure(f"events.{kind}.tick", ticks, expected_ticks, first_near or (ticks[0] if ticks else None), True)
        for event in events:
            if event["kind"] == kind and event["entity_ids"] != list(ids):
                yield _failure(f"events.{kind}.entity_ids", event["entity_ids"], list(ids), event["tick"], True)
        if kind == "mo_jiao_encounter" and first_near is not None:
            deaths = [event["tick"] for event in events if event["kind"] == "entity_death"
                      and event["entity_ids"] == [subject] and _death_cause(event) == "encounter"]
            if deaths != [first_near]:
                yield _failure("events.entity_death.tick", deaths, [first_near], first_near, True)


def _expected_event_errors(case, branch, events):
    if events is None:
        return
    counts = Counter(event["kind"] for event in events)
    for kind, expected in branch.get("event_counts", {}).items():
        if counts[kind] != expected:
            yield _failure(f"events.{kind}.count", counts[kind], expected, case["duration_ticks"],
                           critical=kind in case["targets"].get("critical_events", []))


def _horizontal(first, second):
    return math.hypot(first[0] - second[0], first[2] - second[2])


def _patrol_errors(case, frames):
    for entity, constraints in case["targets"].get("patrol", {}).items():
        previous_tick, previous_position, home = None, None, None
        for tick, frame in frames.items():
            if tick > case["duration_ticks"]:
                break
            actor = _read(frame, ["entities", entity])
            position = _read(actor, ["position"])
            velocity = _read(actor, ["velocity"])
            region = _read(actor, ["region"])
            speed = math.hypot(velocity[0], velocity[2]) if _vector(velocity) else MISSING
            low, high = constraints["horizontal_speed"]
            checks = (
                ("region", region, constraints["area"], region == constraints["area"]),
                ("position", position, "三维坐标", _vector(position)),
                ("horizontal_speed", speed, [low, high], speed is not MISSING and low <= speed and _within(speed, high)),
            )
            for field, actual, expected, matched in checks:
                if not matched:
                    yield _failure(f"entities.{entity}.{field}", actual, expected, tick)
                    break
            else:
                if home is None:
                    home = position
                radius = _horizontal(position, home)
                if not _within(radius, constraints["home_radius_m"]):
                    yield _failure(f"entities.{entity}.patrol_radius", radius, constraints["home_radius_m"], tick)
                    break
                if previous_position is not None:
                    displacement = _horizontal(position, previous_position)
                    maximum = high * (tick - previous_tick) / TICK_RATE
                    if not _within(displacement, maximum):
                        yield _failure(f"entities.{entity}.patrol_route", displacement, maximum, tick)
                        break
                previous_tick, previous_position = tick, position
                continue
            break


def _visibility_error(case, run, frames):
    if "offscreen_start_tick" not in case:
        return None
    visibility = _records_by_tick(run["visibility"]) if "visibility" in run else frames
    start = case["offscreen_start_tick"]
    end = start + case["offscreen_ticks"]
    returned = case["return_tick"]
    marked = set(case["marked_entities"])
    for tick in range(start - 1, returned + 1):
        value = _read(visibility.get(tick), ["visible_ids"])
        if not isinstance(value, list) or any(not isinstance(entity, str) for entity in value):
            return _failure("visible_ids", value, "逐步可见性记录", tick)
        if tick in frames and value != frames[tick].get("visible_ids"):
            return _failure("visible_ids", value, frames[tick].get("visible_ids", MISSING), tick)
        present = marked.intersection(value)
        if tick == start - 1 and not present:
            return _failure("visible_ids", sorted(present), "至少一个标记对象可见", tick)
        if start <= tick <= end and present:
            return _failure("visible_ids", sorted(present), [], tick)
        if tick > end and tick < returned and present:
            return _failure("visible_ids", sorted(present), [], tick)
        if tick == returned and present != marked:
            return _failure("visible_ids", sorted(present), sorted(marked), tick)
    return None


def _long_state_errors(case, frames):
    if "weather_change" not in case:
        return
    start = case["offscreen_start_tick"]
    midpoint = start + case["offscreen_ticks"] // 2
    pine, beast = case["marked_entities"]
    scorched = _read(frames.get(start), ["entities", pine, "scorched"])
    injury = _read(frames.get(start), ["entities", beast, "injury"])
    if scorched is not True:
        yield _failure(f"entities.{pine}.scorched", scorched, True, start, True)
    if not _number(injury) or injury <= 0:
        yield _failure(f"entities.{beast}.injury", injury, "离屏起点已有伤势", start)
    direction = 1 if case["weather_change"] == "rain" else -1
    for path in (["weather", "pine_valley", "rain"], ["entities", pine, "moisture"]):
        earlier = _read(frames.get(start), path)
        later = _read(frames.get(midpoint), path)
        if not _number(earlier) or not _number(later) or direction * (later - earlier) <= 0:
            yield _failure(".".join(path), later, {"离屏前": earlier if earlier is not MISSING else None,
                                                  "预期变化": "增加" if direction > 0 else "减少"}, midpoint)


def _metric(comparison, frames, events):
    metric, tick = comparison["metric"], comparison["tick"]
    if metric == "delta":
        path = comparison["path"]
        start = _read(frames.get(comparison.get("start_tick", 0)), path)
        end = _read(frames.get(tick), path)
        return end - start if _number(start) and _number(end) else MISSING
    if events is None:
        return MISSING
    hits = [
        event["tick"] for event in events
        if event["kind"] == comparison["event"] and event["tick"] <= tick
        and comparison["entity"] in event["entity_ids"]
    ]
    if metric == "count":
        return len(hits)
    return hits[0] if hits else tick + 1


def _sign(left, right):
    if left is MISSING or right is MISSING:
        return MISSING
    return (left > right) - (left < right)


def _compare_branches(comparison, traces):
    first, second = comparison["branches"]
    if first not in traces or second not in traces:
        return None
    result = {}
    for side in ("actual", "reference"):
        values = [_metric(comparison, *traces[branch][side]) for branch in (first, second)]
        result[side] = _sign(*values)
    return _difference(["comparisons", comparison["metric"]], result["actual"], result["reference"], comparison["tick"], "exact")


def _reference_errors(case, actual, reference):
    version = case.get("reference_rules_version")
    if version is None:
        return
    actual_version = reference.get("rules_version", MISSING)
    if actual_version != version:
        yield _failure("reference.rules_version", actual_version, version)
    observed, expected = (run.get("actions", MISSING) for run in (actual, reference))
    if not isinstance(expected, list) or observed != expected:
        yield _failure("actions", observed, expected)


def score_case(case, submission, tolerances=TOLERANCES, *, reference_failures=(), include_critical_failures=False):
    submission = _object(submission)
    failures = list(reference_failures)
    genesis = _object(submission.get("g"))
    g_check = genesis.get("legal", MISSING)
    if g_check is not True:
        failures.append(dict(_failure("g.legal", g_check, True), details=genesis.get("errors", [])))
    for entry in ENTRIES:
        branches = _object(_read(submission, ["entries", entry, "branches"]))
        traces = {}
        initial_state_id = MISSING
        for branch in case["branches"]:
            branch_id = branch["id"]
            pair = _object(branches.get(branch_id))
            issues = []
            actual, reference = (_object(pair.get(side)) for side in ("actual", "reference"))
            if not actual or not reference:
                issues.append(_failure("run", "已提交" if actual else MISSING, "已提交" if reference else MISSING,
                                       critical=bool(case["targets"].get("critical")) or "offscreen_start_tick" in case))
            else:
                issues.extend(_reference_errors(case, actual, reference))
                current = actual.get("initial_state_id", MISSING)
                expected = reference.get("initial_state_id", MISSING)
                if not isinstance(current, str) or not current or current != expected:
                    issues.append(_failure("initial_state_id", current, expected))
                if initial_state_id is MISSING:
                    initial_state_id = expected
                if expected != initial_state_id:
                    issues.append(_failure("branches.initial_state_id", expected, initial_state_id))
                if entry == "g" and genesis.get("initial_state_id") and current != genesis["initial_state_id"]:
                    issues.append(_failure("g.initial_state_id", current, genesis["initial_state_id"]))
                actual_frames = _records_by_tick(actual.get("snapshots"))
                reference_frames = _records_by_tick(reference.get("snapshots"))
                issues.extend(_snapshot_errors(case, actual_frames, reference_frames, tolerances))
                kinds = set(case["targets"].get("events", []))
                actual_events = _events(actual, kinds, case["duration_ticks"])
                reference_events = _events(reference, kinds, case["duration_ticks"])
                issues.extend(_event_errors(case, actual_events, reference_events, tolerances["event_ticks"]))
                for run, frames, events in ((actual, actual_frames, actual_events), (reference, reference_frames, reference_events)):
                    issues.extend(_synchronous_errors(case, frames, events))
                    issues.extend(_expected_event_errors(case, branch, events))
                    issues.extend(_patrol_errors(case, frames))
                    issues.extend(_long_state_errors(case, frames))
                    visibility = _visibility_error(case, run, frames)
                    if visibility:
                        issues.append(visibility)
                traces[branch_id] = {"actual": (actual_frames, actual_events), "reference": (reference_frames, reference_events)}
            failures.extend(dict(issue, entry=entry, branch=branch_id) for issue in issues)
        for comparison in case.get("comparisons", []):
            failure = _compare_branches(comparison, traces)
            if failure:
                failures.append(dict(failure, entry=entry, branch=comparison["branches"]))
    failures.sort(key=lambda issue: -1 if issue["tick"] is None else issue["tick"])
    score = {
        "id": case["id"], "group": case["group"], "passed": not failures,
        "first_failure": next(iter(failures), None),
        "first_critical_failure": next((failure for failure in failures if failure["critical"]), None),
    }
    if include_critical_failures:
        score["critical_failures"] = [failure for failure in failures if failure["critical"]]
        score["entry_first_failures"] = {
            entry: next((failure for failure in failures if failure.get("entry") == entry), None)
            for entry in ENTRIES
        }
    return score


def _score_submitted_case(case, submission, tolerances):
    from .audit import audit_branch_outcomes
    from .scenarios import formal_initial, reference_case

    submission = _object(submission)
    candidate = submission.get("g_candidate")
    retries = submission.get("g_retries", [])
    try:
        if not isinstance(retries, (list, tuple)):
            raise ValueError("重采候选须按清单顺序提供")
        genesis = grade_genesis(case, candidate, retries)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
        genesis = {"legal": False, "errors": [f"无法检查创世候选：{error}"]}

    entries, reference_failures = {}, []
    critical = bool(case["targets"].get("critical_events")) or "offscreen_start_tick" in case
    for entry in ENTRIES:
        if entry == "g" and not genesis["legal"]:
            continue
        actual_by_branch = {
            branch["id"]: _read(submission, ["entries", entry, "branches", branch["id"], "actual"])
            for branch in case["branches"]
        }
        if not any(_object(actual) for actual in actual_by_branch.values()):
            continue
        try:
            initial = formal_initial(case) if entry == "simulator" else candidate
            references = reference_case(case, initial)
            issue = audit_branch_outcomes(case, initial, references)
        except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
            failure = _failure("reference", str(error), "从本入口的初态生成完整参考推演", critical=critical)
            reference_failures.append(dict(failure, entry=entry, branch=None))
            continue
        if issue:
            failure = _failure(f"reference.{issue['field']}", issue["actual"], issue["reference"], issue["tick"], critical)
            reference_failures.append(dict(failure, entry=entry, branch=issue["branch"]))
        entries[entry] = {"branches": {
            branch: {"actual": actual, "reference": references[branch]} for branch, actual in actual_by_branch.items()
        }}
    trusted = {"g": genesis, "entries": entries}
    return score_case(case, trusted, tolerances, reference_failures=reference_failures), genesis


def score_exam(submissions, *, leakage_check=False):
    exam = load_exam()
    submissions = _object(submissions)
    scores = []
    retried = Counter()
    for case in exam["cases"]:
        if case["id"] not in submissions:
            scores.append(score_case(case, {}, exam["tolerances"]))
            continue
        score, g = _score_submitted_case(case, submissions[case["id"]], exam["tolerances"])
        scores.append(score)
        if g.get("legal") is True:
            retried["first_legal"] += 1
        elif g.get("legal") is False:
            retried["first_illegal"] += 1
            attempts = g.get("retries")
            if isinstance(attempts, list) and 1 <= len(attempts) <= 2:
                retried["first_illegal_with_retries"] += 1
                retried["resampled_legal"] += any(attempt is True for attempt in attempts)
    counts = Counter(result["group"] for result in scores if result["passed"])
    groups = {group: dict(limit, passed=counts[group]) for group, limit in exam["groups"].items()}
    critical_errors = sum(result["first_critical_failure"] is not None for result in scores)
    return {
        "exam_version": exam["version"], "exam_sha256": EXAM_SHA256, "scoring_version": exam["scoring_version"],
        "passed": leakage_check is True and not critical_errors and all(group["passed"] >= group["minimum"] for group in groups.values()),
        "leakage_check": leakage_check,
        "groups": groups, "critical_error_cases": critical_errors, "g_first_and_retry": dict(retried),
        "cases": scores,
    }


def main():
    parser = argparse.ArgumentParser(description="按照冻结清单评阅双入口推演记录")
    parser.add_argument("submissions", type=Path, help="按题号索引的创世候选和双入口预测记录")
    parser.add_argument("--output", type=Path, help="逐题报告的写入路径")
    parser.add_argument("--leakage-check-passed", action="store_true", help="已独立验证训练与正式留出无交集")
    args = parser.parse_args()
    result = score_exam(json.loads(args.submissions.read_text(encoding="utf-8")), leakage_check=args.leakage_check_passed)
    report = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
