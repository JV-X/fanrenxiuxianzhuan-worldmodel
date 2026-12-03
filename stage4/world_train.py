"""用独立参考轨迹拟合完整世界 F 的分模块动力学。"""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

import numpy as np

from stage2.dataset import FormalCombinationError, reject_formal_combinations
from stage2.exam import EXAM_SHA256, load_exam
from stage2.layouts import generate_layout, region_at
from stage2.simulator import run
from .combat import combat_cases
from .runtime import _starting_world
from .world_atmosphere import atmosphere_rows, fit_atmosphere
from .world_cases import world_cases
from .world_control import WorldControl
from .world_events import DEATH_ENCOUNTER, story_features, story_targets
from .world_model import WorldF
from .world_motion import MOTION_PARAMETER_NAMES, fit_motion, motion_calibration_cases, motion_rows
from .world_spell import SpellFit
from .world_story_fit import StoryFit
from .world_thermal import ThermalFit


def _spell_calibration(seed):
    for index in range(48):
        layout = generate_layout(f"f-spell-fit-{seed}", (1 << 53) + index, {"rain": 0, "recent_rain": False})
        entities = layout["entities"]
        player, fox = entities["han-li"], entities["fox-1"]
        effort = (0.35, 0.65, 0.95)[index % 3]
        spell = ("sword_qi", "lightning")[(index // 3) % 2]
        distance = (5, 10, 14, 19, 27, 36, 5, 10)[index // 6]
        for entity in entities.values():
            if entity["kind"] == "pine":
                continue
            entity.update(position=[0, 18, 18], region=region_at(layout, (0, 18, 18)))
        player.update(position=[-18, 20, 0], region=region_at(layout, (-18, 20, 0)))
        fox.update(position=[-18 + distance, 20, 0], region=region_at(layout, (-18 + distance, 20, 0)),
                   phase="charging", injury=0.05 * (index % 9))
        # 其他实体保持互不重叠，且离扫过的剑气足够远。
        others = [entity for name, entity in entities.items() if name not in {"han-li", "fox-1"} and entity["kind"] != "pine"]
        for order, entity in enumerate(others):
            entity["position"] = [2.0 * order, 18, 18]
            entity["region"] = region_at(layout, entity["position"])
        target = "fox-1"
        if index >= 36:
            target = "pine-1"
            spell = "lightning"
            point = entities[target]["position"]
            entities[target]["moisture"] = 0.15 if index % 2 else 0.75
            player.update(position=[point[0], point[1] + 7, point[2]], region=entities[target]["region"])
        cast = {"tick": 1, "kind": "cast", "spell": spell, "target": target, "effort": effort}
        yield {"id": f"spell-{seed}-{index}", "initial": layout, "group": "spell",
               "duration_ticks": 4, "branches": {"cast": [cast]}}


def _fit_stories(fit, before, after, actions, events, tick):
    # 将到场后的坐标用于几何监督，以步前的生死和面纱描述是否仍可触发。
    proposals = {key: dict(entity) for key, entity in after["entities"].items()}
    labels = story_targets({"events": events, "applied_actions": actions, "snapshots": [after]}, tick)
    dragon = proposals["mo-jiao"]
    if labels["death"] == DEATH_ENCOUNTER:
        dragon["alive"] = True
        dragon.pop("death_cause", None)
        dragon.pop("death_tick", None)
    features = story_features(before, proposals, actions, summon_predictions=labels["summon"])
    fit.observe(features, labels)


def _multistep_fit(weights, windows):
    """在同一训练分支内展开完整预测，按检查点优化雨量和受火响应。"""
    from .world_runtime import roll_world

    def error(parameters, horizon):
        errors = []
        for initial, actions, frames in windows:
            last = min(horizon, len(frames) - 1)
            keep = {max(1, last // 2), last}
            active = [action for action in actions if action["tick"] <= last]
            rollout = roll_world(WorldF(parameters), initial, active, last, keep_ticks=keep)
            for actual in rollout["snapshots"]:
                tick = actual["tick"]
                if tick not in keep:
                    continue
                expected = frames[tick]
                for field in ("injury", "moisture", "heat", "fire"):
                    errors.extend(abs(actor[field] - expected["entities"][key][field]) / (3 if field == "heat" else 1)
                                  for key, actor in actual["entities"].items() if field in actor and
                                  field in expected["entities"][key])
                errors.extend(abs(state["rain"] - expected["weather"][key]["rain"])
                              for key, state in actual["weather"].items())
        return float(np.mean(errors)) if errors else 0.0

    history = []
    for horizon in (24, 120, 240):
        starting = error(weights, horizon)
        best, factors = starting, {}
        for component, field, index in (("thermal", "player", 0), ("thermal", "heat", 0),
                                        ("atmosphere", "rates", "rain")):
            original = weights[component][field][index]
            trials = []
            for scale in (0.97, 1.03):
                weights[component][field][index] = original * scale
                trials.append((error(weights, horizon), scale))
            measured, scale = min([(best, 1.0), *trials], key=lambda item: (item[0], abs(item[1] - 1)))
            weights[component][field][index] = original * scale
            factors[f"{component}.{field}.{index}"] = scale
            best = measured
        history.append({"horizon_ticks": horizon, "branches": len(windows),
                        "starting_mae": starting, "selected_mae": best, "scales": factors})
    return history


def fit_world(cases, *, progress=None, formal_identities=()):
    identities = set(formal_identities)
    motion, atmosphere, windows = [], [], []
    window_groups = Counter()
    thermal, spell, story = ThermalFit(), SpellFit(), StoryFit()
    counts, skipped = Counter(), Counter()
    fire_numerator, fire_denominator = np.zeros(2), np.zeros(2)
    seeds = set()
    for index, case in enumerate(cases, 1):
        initial = case["initial"]
        if initial["seed"] in identities or initial["layout_family"] in identities:
            raise ValueError("校准场景与冻结题身份重叠")
        if initial["seed"] in seeds:
            raise ValueError("校准场景重复使用种子")
        seeds.add(initial["seed"])
        for actions in case["branches"].values():
            trace = run(initial, actions, case["duration_ticks"])
            snapshots = trace["snapshots"]
            try:
                reject_formal_combinations(snapshots, trace["events"], initial)
            except FormalCombinationError as error:
                skipped[error.group] += 1
                continue
            by_tick, inputs = defaultdict(list), defaultdict(list)
            for row in trace["events"]:
                by_tick[row["tick"]].append(row)
            for row in trace["applied_actions"]:
                inputs[row["tick"]].append(row)
            control = WorldControl(initial)
            if case["group"] in {"weather", "fire", "trees", "atmosphere"} and window_groups[case["group"]] < 4:
                stop = min(240, len(snapshots) - 1)
                windows.append((initial, trace["actions"], snapshots[:stop + 1]))
                window_groups[case["group"]] += 1
            for prev, post in zip(snapshots, snapshots[1:]):
                tick = post["tick"]
                recent_events, recent_actions = by_tick[tick], inputs[tick]
                before = {**prev, "terrain": initial["terrain"]}
                # 控制器只更新动作意图，不从下一帧取监督之外的信息。
                command_world = {**before}
                control.apply(command_world, recent_actions, tick, lambda *args, **kwargs: None)
                motion.extend(motion_rows(command_world, post, control, recent_events, tick))
                atmosphere.extend(atmosphere_rows(before, post, recent_events, tick, seed=initial["seed"]))
                thermal.observe(before, post, recent_events)
                if recent_actions:
                    spell.observe(before, post, recent_actions, recent_events)
                _fit_stories(story, before, post, recent_actions, recent_events, tick)
                for line in post["fire_streams"].values():
                    actor = before["entities"][line["source"]]
                    flying = actor["kind"] == "fire_crow"
                    features = np.array([actor.get("fire_radius", 0.90 if flying else 0.72),
                                         actor.get("fire_effort", 1.45 if flying else 1.75)])
                    fire_numerator += features * [line["radius"], line["effort"]]
                    fire_denominator += features ** 2
            counts[case["group"]] += 1
        if progress and index % 12 == 0:
            progress(index)
    fire = np.divide(fire_numerator, fire_denominator, out=np.ones(2), where=fire_denominator > 0)
    motion_weights = fit_motion(motion)
    fitted = WorldF({
        "motion": motion_weights.tolist(), "thermal": thermal.finish(),
        "atmosphere": fit_atmosphere(atmosphere), "spell": spell.finish(), "story": story.finish(),
        "fire": {"radius_scale": float(fire[0]), "effort_scale": float(fire[1])},
    })
    multi = _multistep_fit(fitted.weights, windows)
    return fitted, {"branch_counts": dict(counts), "held_combination_rejections": dict(skipped),
                    "training_seeds": len(seeds), "motion": dict(zip(MOTION_PARAMETER_NAMES, motion_weights.tolist(), strict=True)),
                    "multistep_fit": multi}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="尚未创建的权重输出目录")
    parser.add_argument("--count", type=int, default=6, help="每个世界训练组的初态数")
    parser.add_argument("--combat", type=int, default=24, help="独立剑气训练初态数")
    parser.add_argument("--seed", type=int, default=20261203)
    args = parser.parse_args()
    if min(args.count, args.combat) < 1:
        parser.error("每组世界和剑气训练初态数须为正整数")
    from .world_atmosphere import atmosphere_calibration_cases

    exam = load_exam()
    forbidden = {name for case in exam["cases"] for name in (case["layout_family"], case["seed"], *case["backup_seeds"])}
    args.output.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    spell_cases = ({**case, "group": "combat"} for case in combat_cases("train", args.combat, args.seed + 5))
    from itertools import chain
    model, diagnostics = fit_world(chain(world_cases("train", args.count, args.seed), spell_cases,
                                         motion_calibration_cases(), atmosphere_calibration_cases(),
                                         _spell_calibration(args.seed)), formal_identities=forbidden,
                                   progress=lambda count: print(f"已校准 {count} 个初态", flush=True))
    path = args.output / "world_f.json"
    model.save(path)
    model = WorldF.load(path)
    report = {"scope": "完整世界 F 分模块校准", "weights_sha256": sha256(path.read_bytes()).hexdigest(),
              "exam_sha256": EXAM_SHA256, "seed": args.seed, "count": args.count, "combat_count": args.combat,
              "fit_seconds": round(perf_counter() - started, 3), **diagnostics,
              "sample_counts": {key: section.get("samples") for key, section in model.weights.items()
                                if isinstance(section, dict) and "samples" in section}}
    (args.output / "training.json").write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
                                               encoding="utf-8")
    print(f"拟合参数和校准报告已保存到 {args.output}", flush=True)


if __name__ == "__main__":
    main()
