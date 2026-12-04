"""从独立参考轨迹拟合术法伤害、受火后果与天气闪电。"""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from hashlib import file_digest
import json
from pathlib import Path
from statistics import median
from types import SimpleNamespace

import mlx.core as mx
import numpy as np

from stage2.layouts import MAX_PINE_HEAT, generate_layout
from stage2.scenarios import _nearby, _place, _quiet_encounter
from stage2.simulator import run

from .neural_effects import EFFECT_SHAPES, FLIGHT_FIELDS
from .neural_world_data import CAST
from .neural_world_model import NeuralWorldF
from .neural_world_rollout import _filtered_references, _rows_at
from .neural_world_train import cases, holdout_cases
from .world_atmosphere import _fit_lightning, atmosphere_calibration_cases, _draw
from .world_cases import world_cases
from .world_motion import MOTION_PARAMETER_NAMES, fit_motion, motion_calibration_cases, motion_rows
from .world_spell import SpellFit
from .world_thermal import ThermalFit


def effect_cases(seed):
    source = list(cases("train", 6, 16, seed))
    source = [case for case in source if case["group"] in ("fire", "weather", "trees", "combat", "spell")]
    for index, case in enumerate(item for item in source if item["group"] == "fire"):
        if index % 2:
            continue
        actors = case["initial"]["entities"]
        fox, crow = actors["fox-1"], actors["crow-1"]
        fire_fields = ("fire_direction", "fire_reach", "fire_radius", "fire_effort", "fire_duration_ticks")
        crow.update({key: fox[key] for key in fire_fields})
        x, y, z = fox["position"]
        _place(case["initial"], "fox-1", crow["position"])
        _place(case["initial"], "crow-1", [x, y + .27, z])
        crow.update(phase="charging", phase_tick=max(0, fox["phase_tick"] - 12))
        fox.update(phase="idle", phase_tick=0, fire_effort=0.)
    source.extend(atmosphere_calibration_cases())
    source.extend(motion_calibration_cases(count=16))
    for case in world_cases("train", 1, seed + 413, include_long=True):
        if case["group"] != "long":
            continue
        initial = case["initial"]
        actor, pine = (initial["entities"][key] for key in ("fox-2", "pine-1"))
        x, y, z = pine["position"]
        source_position = _nearby(initial, "fox-2", pine["position"], 4.5, clearance=.55)
        _place(initial, "fox-2", source_position)
        actor.update(phase="charging", phase_tick=12, fire_reach=10., fire_effort=2.4, fire_radius=1.1,
                     fire_duration_ticks=156, fire_aim=[x, y + 1.10, z])
        pine["moisture"] = .22
        source.append(case)
    return source


def fit_ignition_boundary(initials):
    design, targets = [], []
    counts = Counter()
    for source in initials:
        initial = deepcopy(source)
        _quiet_encounter(initial)
        tree = initial["entities"]["pine-1"]
        for moisture in np.linspace(.02, .98, 13):
            tree.update(moisture=float(moisture), fire=0., burning=False, scorched=False)
            below, above = 0., float(MAX_PINE_HEAT)
            for _ in range(24):
                tree["heat"] = (below + above) / 2
                step = run(initial, (), 1)["snapshots"][-1]["entities"]["pine-1"]
                if step["burning"]:
                    above = tree["heat"]
                    counts["ignited"] += 1
                else:
                    below = tree["heat"]
                    counts["stayed_off"] += 1
            tree["heat"] = (below + above) / 2
            step = run(initial, (), 1)["snapshots"][-1]["entities"]["pine-1"]
            design.append([1., step["moisture"]])
            targets.append(step["heat"])
    coefs, _, rank, _ = np.linalg.lstsq(design, targets, rcond=None)
    if rank != 2 or not counts["ignited"] or not counts["stayed_off"]:
        raise ValueError("起火边界缺少不同湿度的正反样本")
    return coefs.tolist(), dict(counts)


def fit_effects(source):
    thermal, spells = ThermalFit(), SpellFit()
    flashes = []
    movement = defaultdict(list)
    by_group = defaultdict(Counter)
    contact_sources = defaultdict(Counter)
    identities = set()
    for case, _branch, _actions, trace in source:
        initial = case["initial"]
        identities.add((initial["layout_family"], initial["seed"]))
        counts = by_group[case["group"]]
        counts["branches"] += 1
        events = _rows_at(trace["events"])
        actions = _rows_at(trace["applied_actions"])
        frames = trace["snapshots"]
        control = SimpleNamespace(routes={})
        for before, after in zip(frames, frames[1:]):
            tick = after["tick"]
            step_events = events.get(tick, ())
            thermal.observe(before, after, step_events)
            if tick in actions:
                spells.observe(before, after, actions[tick], step_events)
            if case["group"] == "motion":
                for field, observation in motion_rows(before, after, control, step_events, tick):
                    movement[field].append(observation)
            if tick % 24 == 0:
                lightning_regions = {event["details"]["region_id"] for event in step_events
                                     if event["kind"] == "weather_lightning"}
                for region, weather in after["weather"].items():
                    intensity = weather["rain"] * weather["thunder"]
                    if intensity > 0.:
                        flashes.append((intensity, _draw(initial["seed"], tick, region), region in lightning_regions))
        counts.update(event["kind"] for event in trace["events"] if event["kind"] in (
            "fire_contact", "pine_ignited", "pine_extinguished", "spell_hit", "weather_lightning",
        ))
        contact_sources[case["group"]].update(event["details"]["source"] for event in trace["events"]
                                             if event["kind"] == "fire_contact")
    fitted, magic = thermal.finish(), spells.finish()
    if not all(fitted["samples"].values()) or not all(magic["samples"][spell] for spell in CAST):
        raise ValueError("训练轨迹缺少伤害、燃烧或冷却样本")
    if not any(yes for _, _, yes in flashes) or not any(not yes for _, _, yes in flashes):
        raise ValueError("训练轨迹缺少雷闪正反样本")
    measured = (*FLIGHT_FIELDS[:4], FLIGHT_FIELDS[5], "fox.healing", "crow.healing")
    if any(not movement[field] for field in measured):
        raise ValueError("训练轨迹缺少飞行惯性或灵兽恢复样本")
    motion = dict(zip(MOTION_PARAMETER_NAMES, fit_motion(
        (field, value) for field, values in movement.items() for value in values
    ), strict=True))
    values = {
        "effect_damage": [magic["damage"][spell] for spell in CAST],
        "effect_player": fitted["player"],
        "effect_heat": fitted["heat"],
        "effect_burn": fitted["burn"],
        "effect_ignition": [*fitted["ignition"], fitted["ignition_strength"]],
        "effect_lightning": [_fit_lightning(flashes)],
        "effect_spell_heat": [magic["pine_heat"]],
        "effect_motion": [float(motion[field]) for field in FLIGHT_FIELDS] + [
            median(movement[field]) for field in ("fox.healing", "crow.healing")
        ],
        "effect_wet": fitted["wet"],
    }
    report = {"groups": {group: dict(counts) for group, counts in by_group.items()},
              "contact_sources": {group: dict(counts) for group, counts in contact_sources.items() if counts},
              "thermal_samples": fitted["samples"], "spell_samples": magic["samples"],
              "lightning_samples": len(flashes), "motion_samples": {field: len(values) for field, values in movement.items()},
              "identities": sorted(identities), "coefficients": values}
    return values, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--exam", type=Path, required=True)
    parser.add_argument("--exam-sha256", required=True)
    parser.add_argument("--seed", type=int, default=202612407)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    held = holdout_cases(args.exam, args.exam_sha256)
    model = NeuralWorldF.load(args.weights)
    if not model.uses_local_patrol or "phase_threshold" not in model:
        raise ValueError("世界作用训练需要巡逻校准权重")
    values, report = fit_effects(_filtered_references(effect_cases(args.seed), held))
    training_worlds = [generate_layout("stage4-world-train-ignition", -args.seed - index, {"rain": rain})
                       for index, rain in enumerate((0., .2, .6))]
    held_families = {case["layout_family"] for case in held}
    held_seeds = {seed for case in held for seed in (case["seed"], *case["backup_seeds"])}
    if any(world["layout_family"] in held_families or world["seed"] in held_seeds for world in training_worlds):
        raise ValueError("起火边界训练与冻结题重合")
    boundary, samples = fit_ignition_boundary(training_worlds)
    values["effect_ignition"] = [*boundary, values["effect_ignition"][2]]
    report["ignition_boundary_samples"] = samples
    report["identities"] = sorted([*report["identities"], *((world["layout_family"], world["seed"])
                                                          for world in training_worlds)])
    for name, shape in EFFECT_SHAPES.items():
        fitted = mx.array(values[name], dtype=mx.float32)
        if fitted.shape != shape or not mx.all(mx.isfinite(fitted)).item():
            raise ValueError(f"拟合结果无效：{name}")
        setattr(model, name, fitted)
    path = args.output / "world_f.safetensors"
    model.save_weights(str(path))
    NeuralWorldF.load(path)
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    report.update(weights_sha256=digest, exam_sha256=args.exam_sha256, base_weights=str(args.weights), seed=args.seed)
    (args.output / "effects-training.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"已训练并保存世界作用模型，共 {len(report['identities'])} 个开局", flush=True)


if __name__ == "__main__":
    main()
