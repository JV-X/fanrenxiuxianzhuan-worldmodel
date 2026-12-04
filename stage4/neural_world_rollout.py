"""用模型自己产生的状态收集连续训练样本，并按独立闭环选权重。"""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import file_digest
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from stage2.dataset import FormalCombinationError, reject_formal_combinations
from stage2.exam import EXAM_PATH, EXAM_SHA256
from stage2.simulator import _valid_targets, resume_step, run
from .neural_world_eval import _event_counts, _measure
from .neural_world_model import NeuralWorldF
from .neural_world_train import cases, collect, fit, holdout_cases
from .world_runtime import WorldSession, roll_world


def _rows_at(records):
    result = defaultdict(list)
    for record in records:
        result[record["tick"]].append(record)
    return result


def feedback_samples(model, initial, actions, reference, *, start=0, horizon):
    session = WorldSession(model, initial)
    codec = session.transition.codec
    frames = reference["snapshots"]
    applied = _rows_at(reference["applied_actions"])
    events = _rows_at(reference["events"])
    commands = _rows_at(actions)
    if start:
        language = session.language
        for tick in range(1, start + 1):
            before, after = frames[tick - 1:tick + 1]
            if applied[tick]:
                codec.inputs(before, applied[tick], tick)
            pending = (*language.future.pop(tick, ()), *commands[tick])
            for _ in language.ready(before, pending, tick, lambda *args, **kwargs: None):
                pass
            for event in events[tick]:
                if event["kind"] in {"spell_hit", "spell_miss"}:
                    language.future[tick + 1].extend(language.queue.observe(
                        event, world_id=after["world_id"], valid_targets=_valid_targets(after),
                    ))
            language.queue.advance(world_id=after["world_id"], tick=tick, valid_targets=_valid_targets(after))
        session.world.update(deepcopy(frames[start]))
    rows = []
    for tick in range(start + 1, min(len(frames), start + horizon + 1)):
        world = session.world
        before = {**world, **{key: deepcopy(world[key])
                              for key in ("entities", "weather", "fire_streams", "smoke")}}
        for actor_id, (field, value) in codec.fire_aims.items():
            actor = before["entities"][actor_id]
            actor.pop("fire_direction" if field == "fire_aim" else "fire_aim", None)
            actor[field] = value
        for actor_id, points in codec.patrol_points.items():
            if actor_id in before["entities"]:
                before["entities"][actor_id].setdefault("patrol_points", points)
        routes = dict(codec.routes)
        session.step(commands[tick], publish=False)
        inputs = session.transition.last_inputs
        if inputs is None:
            break
        resolved = tuple(action for action in session.transition.last_actions if action["kind"] != "noop")
        try:
            expected, step_events = resume_step(before, resolved, routes=routes)
        except ValueError:
            # Batches of stale actions or invalid synthetic states have no reference label.
            break
        targets = codec.targets(inputs, before, expected, step_events)
        rows.append(inputs | targets)
    return rows


def _filtered_references(source, held_cases):
    families = {row["layout_family"] for row in held_cases}
    seeds = {seed for row in held_cases for seed in (row["seed"], *row["backup_seeds"])}
    for case in source:
        initial = case["initial"]
        if initial["layout_family"] in families or initial["seed"] in seeds:
            raise ValueError("自回归数据与冻结题重合")
        for name, actions in case["branches"].items():
            trace = run(initial, actions, case["duration_ticks"])
            try:
                reject_formal_combinations(trace["snapshots"], trace["events"], initial)
            except FormalCombinationError:
                continue
            yield (case, name, actions, trace)


def feedback_starts(case, actions, trace, horizon):
    duration = case["duration_ticks"]
    pivots = {action["tick"] for action in actions}
    for kind in ("spell_hit", "entity_death", "mo_jiao_encounter", "veil_removed", "weather_lightning",
                 "fire_started", "fire_contact", "fire_contact_ended", "pine_ignited", "pine_extinguished"):
        ticks = [event["tick"] for event in trace["events"] if event["kind"] == kind]
        if ticks:
            pivots.update((ticks[0], ticks[-1]))
    frames = trace.get("snapshots", ())
    for pine in ("pine-1", "pine-2"):
        contacts = [after["tick"] for before, after in zip(frames, frames[1:])
                    if (before["entities"][pine].get("fire_exposure", 0.) == 0.
                        and after["entities"][pine].get("fire_exposure", 0.) > 0.)]
        if contacts:
            pivots.update((contacts[0], contacts[-1]))
    if "offscreen_seconds" in case:
        pivots.update(case["check_ticks"])
    last = max(0, duration - horizon)
    return sorted({0, last, *(max(0, min(last, tick - horizon // 3)) for tick in pivots)})


def collect_feedback(model, source, horizon):
    chunks = defaultdict(list)
    coverage = Counter()
    for case, _name, actions, trace in source:
        for start in feedback_starts(case, actions, trace, horizon):
            rows = feedback_samples(model, case["initial"], actions, trace, start=start, horizon=horizon)
            coverage[case["group"]] += len(rows)
            for row in rows:
                for key, value in row.items():
                    chunks[key].append(value)
    return {key: np.stack(values) for key, values in chunks.items()}, dict(coverage)


def _selection(model, probes):
    by_group = defaultdict(list)
    critical_kinds = {"entity_death", "mo_jiao_encounter", "veil_removed", "summon_arrival", "summon_rejected"}
    critical_errors = 0
    for case, _name, actions, reference in probes:
        ticks = case["duration_ticks"]
        keep = {*range(24, ticks + 1, 24), *case.get("check_ticks", ()), ticks}
        actual = roll_world(model, case["initial"], [a for a in actions if a["tick"] <= ticks], ticks, keep_ticks=keep)
        metrics = _measure(reference, actual, keep)
        events = _event_counts({"events": [e for e in reference["events"] if e["tick"] <= ticks]}, actual)
        def critical_order(events):
            return [(event["kind"], event["tick"], tuple(event["entity_ids"]), event["details"].get("death_cause"))
                    for event in events if event["kind"] in critical_kinds and event["tick"] <= ticks]

        critical_errors += critical_order(reference["events"]) != critical_order(actual["events"])
        event_errors = sum(expected + predicted - 2 * aligned
                           for kind, (expected, predicted, aligned) in events.items() if kind in (
                               "spell_hit", "spell_miss", "summon_arrival", "summon_rejected",
                               "mo_jiao_encounter", "veil_removed", "pine_ignited", "pine_extinguished",
                               "fire_started", "fire_ended", "fire_contact", "fire_contact_ended",
                               "weather_lightning", "entity_death",
                           ))
        value = (metrics.get("player_position_m", 0.) / 3 + metrics.get("rain", 0.) * 10
                 + metrics.get("pine_moisture", 0.) * 10 + metrics.get("pine_heat", 0.) / .3
                 + metrics.get("injury", 0.) * 10 + event_errors)
        group = case["group"]
        if "offscreen_seconds" in case:
            group = f"long-{case['offscreen_seconds']}"
        by_group[group].append(value)
    means = {key: float(np.mean(values)) for key, values in by_group.items()}
    return (critical_errors, max(means.values()), float(np.mean(list(means.values())))), means


def group_regressions(baseline, candidate):
    if baseline.keys() != candidate.keys():
        raise ValueError("候选与基线的开发分组须相同")
    return {key: candidate[key] - value for key, value in baseline.items()
            if candidate[key] > value + 1.e-6}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("initial_weights", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--seed", type=int, default=20261223)
    parser.add_argument("--count", type=int, default=2)
    parser.add_argument("--epochs", type=int, default=2)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--exam", type=Path, default=EXAM_PATH)
    parser.add_argument("--exam-sha256", default=EXAM_SHA256)
    parser.add_argument("--windows", type=int, nargs="+", default=(8, 24, 120))
    args = parser.parse_args()
    if min(args.count, args.epochs, args.workers, *args.windows) < 1:
        parser.error("场景、训练轮数与并发必须为正")
    args.output.mkdir(parents=True)
    held = holdout_cases(args.exam, args.exam_sha256)
    baseline = NeuralWorldF.load(args.initial_weights)
    source = list(cases("train", args.count, args.count * 2, args.seed, long_count=1))
    dev = list(cases("dev", 2, 4, args.seed, long_count=1))
    train_anchor, train_report = collect(source, args.workers, 8, held_cases=held,
                                         consistent=baseline.uses_consistent_state)
    validation, dev_report = collect(dev, args.workers, 8, held_cases=held,
                                     consistent=baseline.uses_consistent_state)
    probes = list(_filtered_references(dev, held))
    baseline_rank, baseline_groups = _selection(baseline, probes)

    def select(model):
        rank, metrics = _selection(model, probes)
        regressions = group_regressions(baseline_groups, metrics)
        return (len(regressions), *rank), metrics

    history = []
    best_score, best_metrics = (0, *baseline_rank), baseline_groups
    current = args.initial_weights
    final = args.output / "world_f.safetensors"
    baseline.save_weights(str(final))
    started = perf_counter()
    for horizon in args.windows:
        model = NeuralWorldF.load(current)
        feedback, counts = collect_feedback(model, _filtered_references(source, held), horizon)
        print(f"已采集 {horizon} 步反馈样本 {sum(counts.values())} 个", flush=True)
        training = {key: np.concatenate((train_anchor[key], feedback[key])) for key in train_anchor}
        candidate = args.output / f"window-{horizon}.safetensors"
        rows, _ = fit(training, validation, candidate, epochs=args.epochs, batch_size=192,
                      seed=args.seed + horizon, model=model, learning_rate=.00025, select=select)
        selected = NeuralWorldF.load(candidate)
        rank, metrics = select(selected)
        history.append({"window": horizon, "coverage": counts, "history": rows, "score": rank, "groups": metrics,
                        "regressions": group_regressions(baseline_groups, metrics)})
        if rank < best_score:
            best_score, best_metrics = rank, metrics
            selected.save_weights(str(final))
            current = candidate
    with final.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    report = {"baseline": str(args.initial_weights), "baseline_score": (0, *baseline_rank),
              "baseline_groups": baseline_groups,
              "exam_sha256": args.exam_sha256, "probe_branches": len(probes),
              "rank_columns": ["退化的分组数", "关键事件有误的分支数", "最差分组误差", "各组平均误差"],
              "selected_score": best_score, "selected_groups": best_metrics,
              "weights_sha256": digest, "elapsed_seconds": perf_counter() - started,
              "train_coverage": train_report, "dev_coverage": dev_report, "windows": history}
    (args.output / "rollout-training.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
