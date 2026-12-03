"""使用独立开发场景评估 F，并导出参考与预测的对照回放。"""

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import file_digest
from itertools import combinations
import json
from math import dist, isclose, isfinite
from pathlib import Path

from stage2.actions import MAX_PINE_HEAT
from stage2.encounters import _close
from stage2.exam import ENCOUNTERS, TOLERANCES
from stage2.simulator import RULES_VERSION, TICK_RATE, run


SCOPE = "F 世界推演开发评估"
TRAINED_SOURCES = ("trained", "untrained", "masked")
AUXILIARY_SOURCES = ("persisted", "shuffled")
SOURCES = (*TRAINED_SOURCES, *AUXILIARY_SOURCES)
FIRE_BRANCHES = ("stop", "through", "avoid")
STREAM_EVENTS = {"fire_started", "fire_ended"}
CONTACT_EVENTS = {"fire_contact", "fire_contact_ended"}
PINE_EVENTS = {"pine_ignited", "pine_extinguished"}
WEATHER_EVENTS = {"weather_set", "weather_rejected", "weather_lightning"}
ROLE_EVENTS = {"entity_death", "mo_jiao_encounter", "veil_removed", "repeated_death_prediction"}
SUMMON_EVENTS = {"summon_arrival", "summon_rejected"}
FIRE_EVENTS = STREAM_EVENTS | CONTACT_EVENTS | {"beast_phase", "entity_death"}
EVENT_GROUPS = {
    "fire": FIRE_EVENTS,
    "weather": WEATHER_EVENTS | PINE_EVENTS,
    "trees": FIRE_EVENTS | PINE_EVENTS,
    "summon": SUMMON_EVENTS | ROLE_EVENTS,
    "encounter": SUMMON_EVENTS | ROLE_EVENTS,
    "veil": ROLE_EVENTS,
    "roles": SUMMON_EVENTS | ROLE_EVENTS,
    "long": FIRE_EVENTS | WEATHER_EVENTS | PINE_EVENTS | ROLE_EVENTS | SUMMON_EVENTS,
}
EXACT_EVENTS = {"mo_jiao_encounter", "veil_removed"}
SYNCHRONOUS = {"encounter": "mo_jiao_encounter", "veil": "veil_removed"}
EVENT_FIELDS = ("source", "target", "target_id", "stream_id", "phase", "region_id",
                "region_ids", "goal", "reason", "death_cause", "predicted_cause")
ENTITY_NUMBERS = {"injury": 1, "moisture": 1, "heat": MAX_PINE_HEAT, "fire": 1}
ENTITY_STATES = ("kind", "role", "alive", "phase", "burning", "scorched", "veiled", "death_cause", "death_tick")
WEATHER_NUMBERS = ("rain", "cloud", "light", "thunder")
MISSING = object()


def _roll_world(model, initial, actions, ticks, *, keep_ticks, coarse, hide_actions=False):
    from .world_runtime import roll_world

    return roll_world(model, initial, actions, ticks, keep_ticks=keep_ticks, coarse=coarse,
                      hide_actions=hide_actions)


def _rows_by_tick(rows):
    return {row["tick"]: row for row in rows or ()}


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _vector(value):
    return isinstance(value, (list, tuple)) and len(value) == 3 and all(map(_number, value))


def _issue(field, actual, reference, tick=None, *, error=None, limit=None, critical=False):
    return {
        "tick": tick, "field": field,
        "actual": None if actual is MISSING else actual,
        "reference": None if reference is MISSING else reference,
        "missing": [side for side, value in (("actual", actual), ("reference", reference)) if value is MISSING],
        "error": error, "limit": limit, "critical": critical,
    }


def _exact(field, actual, reference, tick=None, *, critical=False):
    if type(actual) is not type(reference) or actual != reference:
        yield _issue(field, actual, reference, tick, critical=critical)


def _error(field, actual, reference, tick, limit, *, scale=1):
    if _vector(actual) and _vector(reference):
        error = dist(actual, reference) / scale
    elif _number(actual) and _number(reference):
        error = abs(actual - reference) / scale
    else:
        return _issue(field, actual, reference, tick, limit=limit), None
    if error > limit and not isclose(error, limit, rel_tol=0, abs_tol=1e-12):
        return _issue(field, actual, reference, tick, error=error, limit=limit), error
    return None, error


def _vectors_or_scalars(group, marks, actual, reference):
    for entity in marks:
        left = actual.get("entities", {}).get(entity, {})
        right = reference.get("entities", {}).get(entity, {})
        if not right or not left:
            continue
        prefix = f"entities.{entity}"
        yield (f"{prefix}.position", left.get("position", MISSING), right.get("position", MISSING),
               TOLERANCES["position_m"], 1)
        for field, scale in ENTITY_NUMBERS.items():
            if field in right:
                yield (f"{prefix}.{field}", left.get(field, MISSING), right[field],
                       TOLERANCES["normalized"], scale)
        if right.get("death_cause") == "ordinary" and "death_tick" in right:
            yield (f"{prefix}.death_tick", left.get("death_tick", MISSING), right["death_tick"],
                   TOLERANCES["event_ticks"], 1)
    if group not in {"weather", "long"}:
        return
    for region, expected in reference.get("weather", {}).items():
        observed = actual.get("weather", {}).get(region, {})
        for parent, left, right in (("", observed, expected),
                                    ("target.", observed.get("target", {}), expected.get("target", {}))):
            for field in WEATHER_NUMBERS:
                yield (f"weather.{region}.{parent}{field}", left.get(field, MISSING), right.get(field, MISSING),
                       TOLERANCES["normalized"], 1)
            yield (f"weather.{region}.{parent}wind", left.get("wind", MISSING), right.get("wind", MISSING),
                   TOLERANCES["wind_mps"], 1)


def _snapshot_states(case, actual, reference, tick):
    long = "offscreen_seconds" in case
    for field in ("world_id", "terrain_id", "terrain_version"):
        yield from _exact(field, actual.get(field, MISSING), reference.get(field, MISSING), tick, critical=long)
    for entity in case["marks"]:
        left = actual.get("entities", {}).get(entity, {})
        right = reference.get("entities", {}).get(entity, {})
        prefix = f"entities.{entity}"
        present = [bool(actor) and actor.get("present", True) for actor in (left, right)]
        yield from _exact(f"{prefix}.present", *present, tick, critical=True)
        if not left or not right:
            continue
        for field in ENTITY_STATES:
            if field in right or field in left:
                if field == "death_tick" and right.get("death_cause") == "ordinary" and field in right:
                    continue
                critical = field in {"kind", "role", "alive", "scorched", "veiled", "death_cause", "death_tick"}
                yield from _exact(f"{prefix}.{field}", left.get(field, MISSING), right.get(field, MISSING), tick,
                                  critical=critical)


def _event_details(event):
    return event.get("details", {})


def _ordered_events(events):
    if not isinstance(events, list):
        return False
    previous = -1
    for event in events:
        if (not isinstance(event, dict) or type(event.get("tick")) is not int or event["tick"] < previous
                or not isinstance(event.get("kind"), str) or not isinstance(event.get("entity_ids"), list)
                or not all(isinstance(entity, str) for entity in event["entity_ids"])
                or not isinstance(_event_details(event), dict)):
            return False
        previous = event["tick"]
    return True


def _score_events(actual, reference, kinds):
    actual_valid, reference_valid = _ordered_events(actual), _ordered_events(reference)
    if not actual_valid or not reference_valid:
        yield _issue("events", "完整" if actual_valid else MISSING,
                     "完整" if reference_valid else MISSING, critical=True)
        return
    selected = [[event for event in events if event["kind"] in kinds] for events in (actual, reference)]
    left, right = selected
    for index in range(max(len(left), len(right))):
        a = left[index] if index < len(left) else {}
        r = right[index] if index < len(right) else {}
        tick = min(event["tick"] for event in (a, r) if event)
        actual_kind, expected_kind = (event.get("kind", MISSING) for event in (a, r))
        critical = (actual_kind in EXACT_EVENTS or expected_kind in EXACT_EVENTS
                    or actual_kind == "repeated_death_prediction" or expected_kind == "repeated_death_prediction"
                    or _event_details(r).get("death_cause") == "encounter")
        if actual_kind != expected_kind:
            yield _issue("events.kind", actual_kind, expected_kind, tick, critical=critical)
            continue
        path = f"events.{expected_kind}"
        yield from _exact(f"{path}.entity_ids", a.get("entity_ids", MISSING), r.get("entity_ids", MISSING), tick,
                          critical=critical)
        for field in EVENT_FIELDS:
            yield from _exact(f"{path}.{field}", _event_details(a).get(field, MISSING),
                              _event_details(r).get(field, MISSING), tick, critical=critical)
        if expected_kind == "summon_arrival":
            failure, _ = _error(f"{path}.position", _event_details(a).get("position", MISSING),
                                _event_details(r).get("position", MISSING), tick, TOLERANCES["position_m"])
            if failure:
                yield failure
        limit = 0 if critical or expected_kind in SUMMON_EVENTS else TOLERANCES["event_ticks"]
        if abs(a["tick"] - r["tick"]) > limit:
            yield _issue(f"{path}.tick", a["tick"], r["tick"], tick,
                         error=abs(a["tick"] - r["tick"]), limit=limit, critical=critical)


def _event_states(events, frames):
    for event in events:
        kind = event["kind"]
        if kind not in EXACT_EVENTS:
            continue
        tick = event["tick"]
        details = _event_details(event)
        target = details.get("target_id")
        checks = {"veiled": False} if kind == "veil_removed" else {
            "alive": False, "death_cause": "encounter", "death_tick": tick,
        }
        before = frames.get(tick - 1, {}).get("entities", {}).get(target, {})
        after = frames.get(tick, {}).get("entities", {}).get(target, {})
        transitioned = "veiled" if kind == "veil_removed" else "alive"
        path = f"entities.{target}"
        yield from _exact(f"{path}.{transitioned}.before", before.get(transitioned, MISSING), True, tick - 1,
                          critical=True)
        for key, expected in checks.items():
            yield from _exact(f"{path}.{key}", after.get(key, MISSING), expected, tick, critical=True)


def _check_proximity(case, events, frames):
    if not (kind := SYNCHRONOUS.get(case["group"])):
        return
    participants, target, field = ENCOUNTERS[kind]
    actual_ticks = [event["tick"] for event in events if event["kind"] == kind]
    expected_ticks = []
    for tick in range(1, case["duration_ticks"] + 1):
        before = frames.get(tick - 1, {}).get("entities", {})
        after = frames.get(tick, {}).get("entities", {})
        if before.get(target, {}).get(field) is not True:
            continue
        if field == "alive" and after.get(target, {}).get("death_cause") == "ordinary":
            continue
        if not all(after.get(entity, {}).get("alive") for entity in participants if entity != target or field != "alive"):
            continue
        positions = [after.get(entity, {}).get("position") for entity in participants]
        if all(map(_vector, positions)) and all(_close(left, right) for left, right in combinations(positions, 2)):
            expected_ticks.append(tick)
            break
    if actual_ticks != expected_ticks:
        tick = min(actual_ticks + expected_ticks, default=None)
        yield _issue(f"events.{kind}.first_near_tick", actual_ticks, expected_ticks, tick, critical=True)


def _long_visibility(case, reference, candidate, frames):
    reports = _rows_by_tick(candidate.get("visibility", []))
    start, returned = case["offscreen_start_tick"], case["return_tick"]
    end = start + case["offscreen_seconds"] * TICK_RATE
    marked = set(case["marks"])
    for tick in range(start - 1, returned + 1):
        ids = reports.get(tick, {}).get("visible_ids", MISSING)
        if not isinstance(ids, list):
            yield _issue("visible_ids", ids, "逐步可见性记录", tick, critical=True)
            return
        if tick in frames:
            expected = frames[tick].get("visible_ids", MISSING)
            if ids != expected:
                yield _issue("visible_ids", ids, expected, tick, critical=True)
                return
        visible = sorted(marked.intersection(ids))
        if tick == start - 1:
            if not visible:
                yield _issue("visible_ids", visible, "至少一个标记实体可见", tick, critical=True)
                return
        elif tick < returned:
            if visible:
                yield _issue("visible_ids", visible, [], tick, critical=True)
                return
        elif tick < end or visible != sorted(marked):
            yield _issue("visible_ids", visible, sorted(marked), tick, critical=True)
            return
    observed = _rows_by_tick(reference.get("visibility", []))
    for tick in (start, returned):
        expected = sorted(marked.intersection(observed.get(tick, {}).get("visible_ids", [])))
        actual = sorted(marked.intersection(reports.get(tick, {}).get("visible_ids", [])))
        yield from _exact("visibility.marked_entities", actual, expected, tick, critical=True)


def _verdict(failures):
    failures.sort(key=lambda issue: -1 if issue["tick"] is None else issue["tick"])
    return {"passed": not failures, "first_failure": next(iter(failures), None), "failures": failures}


def score_branch(case, reference, actual):
    """核对给定分支的有效检查点、事件与离屏回访。"""
    failures = list(_exact("initial_state_id", actual.get("initial_state_id", MISSING),
                           reference.get("initial_state_id", MISSING), critical=True))
    observed = _rows_by_tick(actual.get("snapshots", []))
    expected = _rows_by_tick(reference.get("snapshots", []))
    measurements = {}
    for tick in case["check_ticks"]:
        left, right = observed.get(tick), expected.get(tick)
        if left is None or right is None:
            failures.append(_issue("snapshots", "已记录" if left else MISSING,
                                   "已记录" if right else MISSING, tick, critical=True))
            continue
        failures.extend(_snapshot_states(case, left, right, tick))
        errors = {}
        for field, value, target, limit, scale in _vectors_or_scalars(case["group"], case["marks"], left, right):
            failure, error = _error(field, value, target, tick, limit, scale=scale)
            errors[field] = error
            if failure:
                failures.append(failure)
        measurements[str(tick)] = errors

    kinds = EVENT_GROUPS[case["group"]]
    failures.extend(_score_events(actual.get("events"), reference.get("events"), kinds))
    if kinds & EXACT_EVENTS and _ordered_events(actual.get("events")):
        events = actual["events"]
        failures.extend(_event_states(events, observed))
        failures.extend(_check_proximity(case, events, observed))
        if "mo_jiao_encounter" in kinds:
            failures.extend(_exact("playback_starts", actual.get("playback_starts", MISSING),
                                   reference.get("playback_starts", MISSING), critical=True))
    if "offscreen_seconds" in case:
        failures.extend(_long_visibility(case, reference, actual, observed))
    return {**_verdict(failures), "checkpoint_errors": measurements}


def _intervals(events, ticks, opening, closing):
    intervals, active = [], {}
    for event in events:
        if event["kind"] not in {opening, closing}:
            continue
        fields = _event_details(event)
        key = fields.get("stream_id"), fields.get("source"), fields.get("target")
        tick = event["tick"]
        if event["kind"] == opening:
            row = dict(zip(("stream_id", "source", "target"), key, strict=True),
                       start_tick=tick, end_tick=None, duration_ticks=ticks + 1 - tick)
            intervals.append(row)
            active[key] = row
        elif key in active:
            row = active.pop(key)
            row.update(end_tick=tick, duration_ticks=tick - row["start_tick"])
    return intervals


def _light_trace(case, replay, keep_ticks):
    raw_events = replay.get("events")
    events = [event for event in raw_events if event["kind"] in EVENT_GROUPS[case["group"]]] \
        if _ordered_events(raw_events) else []
    selected = set(keep_ticks)
    selected.update(event["tick"] for event in events)
    entity_fields = {"position", "fire_exposure", *ENTITY_STATES, *ENTITY_NUMBERS}
    frames = []
    for frame in replay.get("snapshots", []):
        if frame["tick"] not in selected:
            continue
        frames.append({
            "tick": frame["tick"],
            "visible_ids": frame.get("visible_ids"),
            "entities": {key: {field: value for field, value in found.items() if field in entity_fields}
                         for key in case["marks"] if (found := frame.get("entities", {}).get(key))},
            "weather": frame.get("weather", {}),
            "fire_streams": frame.get("fire_streams", {}),
        })
    duration = case["duration_ticks"]
    phases = [{"tick": event["tick"], "entity_ids": event["entity_ids"], "phase": _event_details(event).get("phase")}
              for event in events if event["kind"] == "beast_phase"]
    return {
        "frames": frames, "events": events,
        "fire_streams": _intervals(events, duration, "fire_started", "fire_ended"),
        "fire_contacts": _intervals(events, duration, "fire_contact", "fire_contact_ended"),
        "beast_phases": phases, "step_schedule": replay.get("step_schedule"),
    }


def _persist(reference, sampled, ticks):
    frame = reference["snapshots"][0]
    return {
        "initial_state_id": reference["initial_state_id"],
        "snapshots": [{**frame, "tick": tick} for tick in (range(ticks + 1) if sampled is None else sorted(sampled))],
        "events": [],
        "playback_starts": [],
    }


def _order(values):
    if any(value is None for value in values):
        return None
    return [(first > second) - (first < second) for first, second in zip(values, values[1:])]


def _fire_values(trace, field, duration):
    frames = trace["frames"]
    if field == "injury":
        if not frames or frames[-1]["tick"] != duration:
            return None
        return frames[-1]["entities"].get("han-li", {}).get("injury")
    if field == "contact":
        return sum(row["duration_ticks"] for row in trace["fire_contacts"] if row["target"] == "han-li")
    heights = [entity["position"][1] for frame in frames if (entity := frame["entities"].get("han-li"))
               and _vector(entity.get("position"))]
    return max(heights, default=None)


def _fire_comparisons(case, branches, sources):
    result = {}
    duration = case["duration_ticks"]
    for source in ("reference", *sources):
        comparisons = {}
        for field in ("injury", "contact", "height"):
            values = [_fire_values(branches[name]["traces"][source], field, duration) for name in FIRE_BRANCHES]
            order = _order(values)
            comparisons[f"{field}_by_branch"] = dict(zip(FIRE_BRANCHES, values, strict=True))
            comparisons[f"{field}_order"] = order
            comparisons[f"{field}_order_matches"] = (
                order is not None and (source == "reference" or order == result["reference"][f"{field}_order"])
            )
        result[source] = comparisons
    return result


def _evaluate_case(model, untrained, case, coarse, extra_baselines):
    initial, ticks = case["initial"], case["duration_ticks"]
    long = "offscreen_seconds" in case
    keep = {0, ticks, *case["check_ticks"], *range(0, ticks + 1, TICK_RATE if long else 4)}
    sampled = keep if long else None
    names = tuple(case["branches"])
    use_extras = (extra_baselines and not long and len(names) > 1
                  and any(case["branches"][name] != case["branches"][names[0]] for name in names))
    sources = SOURCES if use_extras else TRAINED_SOURCES
    shuffled = dict(zip(names, names[1:] + names[:1], strict=True))
    branches = {}
    for name, actions in case["branches"].items():
        reference = run(initial, actions, ticks, keep_ticks=sampled)
        traces = {"reference": _light_trace(case, reference, keep)}
        scores = {}
        for source in sources:
            other_actions = case["branches"][shuffled[name]] if source == "shuffled" else actions
            try:
                if source == "persisted":
                    candidate = _persist(reference, sampled, ticks)
                else:
                    candidate = _roll_world(untrained if source == "untrained" else model,
                                            deepcopy(initial), deepcopy(other_actions), ticks,
                                            keep_ticks=sampled, coarse=coarse, hide_actions=source == "masked")
            except (RuntimeError, ValueError) as error:
                traces[source] = _light_trace(case, {}, keep)
                scores[source] = _verdict([_issue("rollout", str(error), "完成推演", critical=True)])
                continue
            scores[source] = score_branch(case, reference, candidate)
            traces[source] = _light_trace(case, candidate, keep)
        branches[name] = {"actions": actions, "scores": scores, "traces": traces}
        if use_extras:
            branches[name]["shuffled_from"] = shuffled[name]

    comparisons = (_fire_comparisons(case, branches, sources)
                   if case["group"] == "fire" and all(name in branches for name in FIRE_BRANCHES) else {})
    verdicts = {}
    for source in sources:
        failures = [dict(failure, branch=name) for name, branch in branches.items()
                    for failure in branch["scores"][source]["failures"]]
        for field in ("injury", "contact", "height"):
            if comparisons and not comparisons[source][f"{field}_order_matches"]:
                failures.append(_issue(f"comparisons.{field}_order", comparisons[source][f"{field}_order"],
                                       comparisons["reference"][f"{field}_order"], ticks))
        verdict = _verdict(failures)
        del verdict["failures"]
        verdicts[source] = verdict
    return {**{key: value for key, value in case.items() if key not in {"initial", "branches"}},
            "initial_state_id": reference["initial_state_id"], "branches": branches,
            "comparisons": comparisons, "verdicts": verdicts}


def _summarize(rows):
    summary = {}
    for source in SOURCES:
        verdicts = [row["verdicts"][source] for row in rows if source in row["verdicts"]]
        if verdicts:
            passed = sum(row["passed"] for row in verdicts)
            failures = Counter(row["first_failure"]["field"] for row in verdicts if not row["passed"])
            summary[source] = {"passed": passed, "failed": len(verdicts) - passed, "total": len(verdicts),
                               "first_failure_fields": dict(failures.most_common())}
    return summary


def evaluate_world(model, cases, *, untrained=None, coarse=False, extra_baselines=True):
    """对照训练权重、未拟合模型、屏蔽动作及短分支的辅助基线。"""
    if untrained is None:
        from .world_model import WorldF

        initialize = getattr(model, "untrained", None)
        untrained = initialize() if callable(initialize) else WorldF()
    results = [_evaluate_case(model, untrained, case, coarse, extra_baselines) for case in cases]
    groups = sorted({case["group"] for case in results})
    durations = sorted({case["offscreen_seconds"] for case in results if "offscreen_seconds" in case})
    return {
        "scope": SCOPE, "reference_rules_version": RULES_VERSION, "tick_rate": TICK_RATE,
        "tolerances": {**TOLERANCES, "event_seconds": TOLERANCES["event_ticks"] / TICK_RATE},
        "baselines": {
            "untrained": "未拟合模型" if getattr(untrained, "weights", None) is not None
            else "空权重对照可能与保持初态相同",
            "masked": "对已拟合模型屏蔽玩家操作", "persisted": "所有时刻保持各分支共同初态",
            "shuffled": "同一初态下轮换分支的操作序列",
        },
        "coarse": coarse, "summary": {group: _summarize([row for row in results if row["group"] == group])
                                    for group in groups},
        "long_by_seconds": {str(duration): _summarize(
            [row for row in results if row.get("offscreen_seconds") == duration]) for duration in durations},
        "overall": _summarize(results), "cases": results,
    }


_HTML = r"""<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>世界推演对照</title>
<style>
:root {color-scheme: dark; font: 16px/1.5 system-ui,sans-serif; background: #16211e; color: #e9f0ea}
body {margin: 0 auto; max-width: 1250px; padding: 24px}
h1 {margin: 0 0 14px; font-size: 25px}
h2 {margin: 0; font-size: 17px; color: #bde8d6}
label {display: inline-flex; gap: 8px; align-items: center; flex-wrap: wrap}
select,button {font: inherit; padding: 6px 10px; max-width: 100%}
.control {display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 12px}
.timeline input {flex: 1; min-width: 140px}
.views {display: grid; grid-template-columns: 1fr 1fr; gap: 16px}
article {background: #25352f; padding: 14px; border-radius: 6px; min-width: 0}
canvas {display: block; width: 100%; height: auto; border: 1px solid #3d5349; margin-top: 10px}
pre {font-size: 13px; white-space: pre-wrap; overflow-wrap: anywhere}
@media(max-width: 680px) {body {padding: 14px} .views {grid-template-columns: 1fr}}
</style>
<body>
<h1>世界推演对照</h1>
<div class="control">
  <label>场景 <select id="case"></select></label>
  <label>动作 <select id="branch"></select></label>
  <label>预测来源 <select id="source"></select></label>
  <label>观察平面 <select id="axes"><option value="2">俯视 XZ</option><option value="1">高度 XY</option></select></label>
</div>
<div class="control timeline">
  <button id="play" type="button">播放</button>
  <label for="time">世界时间</label><input id="time" type="range" min="0" value="0" step="1">
  <output id="seconds" for="time"></output>
</div>
<div class="views">
  <article><h2>参考模拟器</h2><canvas id="left" width="566" height="300"></canvas><pre id="reference"></pre></article>
  <article><h2 id="title"></h2><canvas id="right" width="566" height="300"></canvas><pre id="prediction"></pre></article>
</div>
<p id="verdict"></p>
<script type="application/json" id="report">__REPORT__</script>
<script>
const byId = id => document.getElementById(id);
const report = JSON.parse(byId("report").textContent);
const labels = {
  trained:"已训练 F", untrained: report.baselines.untrained, masked:"F 屏蔽动作", persisted:"保持初态", shuffled:"打乱操作",
  fire:"狐火路线", weather:"区域天气", trees:"干湿松木", summon:"召唤",
  encounter:"墨蛟相遇", veil:"紫灵摘面纱", long:"离屏回访",
  stop:"停手", through:"穿火", avoid:"抬升", heated:"扫过松木", away:"瞄离松木",
  local:"局部降雨", global:"全域降雨", stop_rain:"收雨", near:"接近", far:"保持距离",
  forward:"按序召唤", reverse:"反序召唤", reject:"拒绝召唤", rain:"离屏降雨", dry:"离屏停雨"
};
const phases = {idle:"静止", patrol:"巡游", charging:"蓄火", casting:"喷火", recovering:"恢复", dead:"死亡"};
const eventNames = {
  beast_phase:"灵兽换相", fire_started:"火流开始", fire_ended:"火流结束",
  fire_contact:"接触火流", fire_contact_ended:"脱离火流", pine_ignited:"松木起火", pine_extinguished:"松木熄灭",
  weather_set:"改天", weather_rejected:"拒绝改天", weather_lightning:"天气雷闪",
  summon_arrival:"召唤到场", summon_rejected:"拒绝召唤", entity_death:"实体死亡",
  mo_jiao_encounter:"墨蛟相遇", veil_removed:"紫灵摘纱", repeated_death_prediction:"重复预测死亡"
};
const colors = ["#f6d78b","#9ee5d1","#eea68d","#acd1f5","#bdb5ff"];
const labelsFor = key => labels[key] || key;
const selects = (id, entries) => byId(id).replaceChildren(...entries.map(
  ([value, label]) => new Option(label, value)));
let playing = null;
function stopPlayback() {
  clearInterval(playing);
  playing = null;
  byId("play").textContent = "播放";
}
function showCase() {
  stopPlayback();
  const current = report.cases[Number(byId("case").value)];
  selects("branch", Object.keys(current.branches).map(key => [
    key, key === "stop" && current.group === "fire" ? "停手（停在火线）" : labelsFor(key)
  ]));
  byId("time").max = current.duration_ticks;
  byId("time").value = 0;
  showBranch();
}
function showBranch() {
  const branch = report.cases[Number(byId("case").value)].branches[byId("branch").value];
  const previous = byId("source").value;
  selects("source", Object.keys(branch.scores).map(key => [key, labelsFor(key)]));
  if (previous in branch.scores) byId("source").value = previous;
  draw();
}
function latest(trace, tick) {
  let frame;
  for (const row of trace.frames) {
    if (row.tick > tick) break;
    frame = row;
  }
  return frame;
}
function viewport(traces, axis) {
  const points = traces.flatMap(trace => trace.frames.flatMap(frame =>
    Object.values(frame.entities).map(entity => entity.position).filter(Boolean)));
  if (!points.length) return [-1,-1,2,2];
  const x = points.map(point => point[0]);
  const y = points.map(point => point[axis]);
  const lowerX = Math.min(...x) - 2, lowerY = Math.min(...y) - 2;
  return [lowerX, lowerY, Math.max(...x) + 2 - lowerX, Math.max(...y) + 2 - lowerY];
}
function map(canvas, trace, frame, tick, marks, axis, bounds) {
  const ctx = canvas.getContext("2d");
  const [x, y, w, h] = bounds;
  const scale = Math.min(canvas.width/w, canvas.height/h);
  const coord = point => [
    (point[0]-x)*scale + (canvas.width-w*scale)/2,
    canvas.height - (point[axis]-y)*scale - (canvas.height-h*scale)/2
  ];
  ctx.fillStyle = "#1b2824";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.font = "14px system-ui";
  marks.forEach((key, index) => {
    const positions = trace.frames.filter(row => row.tick <= tick).map(row => row.entities[key]?.position).filter(Boolean);
    const current = frame?.entities[key]?.position;
    ctx.strokeStyle = colors[index % colors.length];
    ctx.fillStyle = ctx.strokeStyle;
    ctx.lineWidth = 2;
    ctx.beginPath();
    positions.forEach((position, pointIndex) => {
      if (pointIndex === 0) ctx.moveTo(...coord(position));
      else ctx.lineTo(...coord(position));
    });
    ctx.stroke();
    if (current) {
      const [cx, cy] = coord(current);
      ctx.beginPath();
      ctx.arc(cx, cy, 4, 0, 2*Math.PI);
      ctx.fill();
      ctx.fillText(key, Math.min(canvas.width-90,cx+7), Math.max(16,cy-6));
    }
  });
  ctx.strokeStyle = "#ff8b56";
  ctx.lineWidth = 4;
  Object.values(frame?.fire_streams || {}).forEach(stream => {
    if (stream.start && stream.end) {
      ctx.beginPath();
      ctx.moveTo(...coord(stream.start));
      ctx.lineTo(...coord(stream.end));
      ctx.stroke();
    }
  });
}
function details(trace, frame, tick) {
  if (!frame) return "缺少快照";
  const number = value => typeof value === "number" ? value.toFixed(3) : "—";
  const entities = Object.entries(frame.entities).map(([key, entity]) =>
    [key, phases[entity.phase] || entity.phase || "—", "伤势 "+number(entity.injury),
     ...("moisture" in entity ? ["湿度 "+number(entity.moisture), "火势 "+number(entity.fire)] : []),
     ...("veiled" in entity ? [entity.veiled ? "戴面纱" : "已摘面纱"] : [])].join(" · "));
  const weather = Object.entries(frame.weather).map(([key, region]) => key+" 雨强 "+number(region.rain));
  const recent = trace.events.filter(event => event.tick <= tick).slice(-4)
    .map(event => (event.tick/report.tick_rate).toFixed(2)+" 秒 · "+
                  (eventNames[event.kind] || event.kind)+" "+event.entity_ids.join("、"));
  const active = trace.fire_contacts.filter(row => row.start_tick <= tick && (row.end_tick === null || tick < row.end_tick));
  return ["快照 "+(frame.tick/report.tick_rate).toFixed(2)+" 秒", ...entities, ...weather,
          "火流 "+Object.keys(frame.fire_streams).length+" 股 · 接触 "+active.length+" 股", ...recent].join("\n");
}
function draw() {
  const current = report.cases[Number(byId("case").value)];
  const branch = current.branches[byId("branch").value];
  const source = byId("source").value;
  const tick = Number(byId("time").value), axis = Number(byId("axes").value);
  const traces = [branch.traces.reference, branch.traces[source]];
  const bounds = viewport(traces, axis);
  byId("seconds").textContent = (tick/report.tick_rate).toFixed(2)+" 秒";
  byId("title").textContent = labelsFor(source);
  traces.forEach((trace,index) => {
    const frame = latest(trace, tick);
    map(byId(index ? "right" : "left"), trace, frame, tick, current.marks, axis, bounds);
    byId(index ? "prediction" : "reference").textContent = details(trace, frame, tick);
  });
  const result = branch.scores[source];
  byId("verdict").textContent = result.passed ? "当前分支通过" : "当前分支首个失败项 "+result.first_failure.field;
}
if (report.cases.length) {
  selects("case", report.cases.map((item, index) => [
    index, labelsFor(item.group)+" · "+(item.offscreen_seconds ? item.offscreen_seconds+" 秒 · " : "")+item.id
  ]));
  byId("case").onchange = showCase;
  byId("branch").onchange = showBranch;
  for (const id of ["source","axes","time"]) byId(id).oninput = draw;
  byId("play").onclick = () => {
    if (playing !== null) return stopPlayback();
    const timeline = byId("time");
    if (Number(timeline.value) >= Number(timeline.max)) timeline.value = 0;
    byId("play").textContent = "暂停";
    playing = setInterval(() => {
      timeline.value = Number(timeline.value) + 1;
      draw();
      if (Number(timeline.value) >= Number(timeline.max)) stopPlayback();
    }, 1000/report.tick_rate);
  };
  showCase();
} else {
  byId("verdict").textContent = "没有开发场景";
}
</script>
</body>
</html>
"""


def _browser_trace(trace):
    states = {"position", "phase", "injury", "moisture", "fire", "veiled"}
    frames = [{
        "tick": row["tick"],
        "entities": {key: {field: value for field, value in actor.items() if field in states}
                     for key, actor in row["entities"].items()},
        "weather": {key: {"rain": weather.get("rain")} for key, weather in row["weather"].items()},
        "fire_streams": {key: {"start": layer.get("start"), "end": layer.get("end")}
                         for key, layer in row["fire_streams"].items()},
    } for row in trace["frames"]]
    return {
        "frames": frames,
        "events": [{key: event[key] for key in ("tick", "kind", "entity_ids")} for event in trace["events"]],
        "fire_contacts": [{key: event[key] for key in ("start_tick", "end_tick")} for event in trace["fire_contacts"]],
    }


def _browser_payload(report):
    cases = []
    for case in report["cases"]:
        entry = {key: case[key] for key in ("id", "group", "marks", "duration_ticks")}
        entry["offscreen_seconds"] = case.get("offscreen_seconds")
        entry["branches"] = {}
        for key, branch in case["branches"].items():
            entry["branches"][key] = {
                "traces": {source: _browser_trace(trace) for source, trace in branch["traces"].items()},
                "scores": {source: {key: score[key] for key in ("passed", "first_failure")}
                           for source, score in branch["scores"].items()},
            }
        cases.append(entry)
    return {"tick_rate": report["tick_rate"], "baselines": report["baselines"], "cases": cases}


def write_report(report, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    (output / "evaluation.json").write_text(
        json.dumps(report, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8",
    )
    serialized = json.dumps(_browser_payload(report), ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    page = _HTML.replace("__REPORT__", serialized.replace("<", r"\u003c"))
    (output / "comparison.html").write_text(page, encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=SCOPE)
    parser.add_argument("weights", type=Path, help="完整世界 F 权重")
    parser.add_argument("output", type=Path, help="开发报告目录")
    parser.add_argument("--count", type=int, default=1, help="每组独立场景数")
    parser.add_argument("--seed", type=int, default=20261203)
    parser.add_argument("--split", choices=("dev", "demo"), default="dev")
    parser.add_argument("--include-long", action="store_true", help="添加离屏 30、120、300 秒回访")
    parser.add_argument("--coarse", action="store_true", help="请求远区低频推演并记录实际步频")
    args = parser.parse_args(argv)
    if args.count < 1:
        parser.error("--count 须大于零")

    from .world_cases import world_cases
    from .world_model import WorldF

    model = WorldF.load(args.weights)
    with args.weights.open("rb") as stream:
        weights_sha256 = file_digest(stream, "sha256").hexdigest()
    cases = world_cases(args.split, args.count, args.seed, include_long=args.include_long)
    report = evaluate_world(model, cases, coarse=args.coarse)
    report.update(weights_sha256=weights_sha256, split=args.split, seed=args.seed, count_per_group=args.count)
    write_report(report, args.output)
    print(json.dumps(report["overall"], ensure_ascii=False))


if __name__ == "__main__":
    main()
