"""用独立参考轨迹拟合自主巡逻速度并写入同一份 F 权重。"""

import argparse
from collections import defaultdict
from hashlib import file_digest
import json
from math import hypot
from pathlib import Path

import mlx.core as mx
import numpy as np

from stage2.layouts import height_at
from .neural_world_data import BEAST_SUCCESSOR, BEASTS, phase_readiness
from .neural_world_model import NeuralWorldF
from .neural_world_rollout import _filtered_references
from .neural_world_train import holdout_cases
from .world_motion import motion_calibration_cases
from .world_cases import world_cases


def calibrate(source):
    samples = defaultdict(list)
    readiness = defaultdict(lambda: ([], []))
    identities = set()
    for case, _, actions, trace in source:
        initial = case["initial"]
        identities.add((initial["layout_family"], initial["seed"]))
        scripted = {action.get("entity") for action in actions if action["kind"] == "navigate"}
        frames = trace["snapshots"]
        for before, after in zip(frames, frames[1:]):
            for key in BEASTS:
                first, second = before["entities"].get(key), after["entities"].get(key)
                if key in scripted or not first or not second:
                    continue
                old, new = first["phase"], second["phase"]
                if old not in BEAST_SUCCESSOR or new not in (old, BEAST_SUCCESSOR[old]):
                    continue
                points = second.get("patrol_points")
                goal = list(points[first.get("patrol_index", 0) % len(points)]) if points else first["position"]
                if points and key.startswith("crow"):
                    goal[1] = max(goal[1], height_at(initial, goal) + 2.5)
                offset = [a - b for a, b in zip(goal, first["position"], strict=True)]
                age, distance = phase_readiness(key, first, offset)
                patrol = old == "patrol"
                if not patrol or points:
                    readiness[patrol][new != old].append(-distance if patrol else age)
                if not patrol or new != "patrol" or not points:
                    continue
                axis = (0, 2) if key.startswith("fox-") else (0, 1, 2)
                remaining = hypot(*(goal[i] - first["position"][i] for i in axis))
                speed = hypot(*(second["velocity"][i] for i in axis))
                if 0 < speed and remaining > speed / 24 + .02:
                    samples[key].append((first["injury"], speed))
    rates = []
    for key in BEASTS:
        injury, speed = np.asarray(samples[key]).T
        design = np.stack((np.ones_like(injury), -injury), axis=-1)
        coefs, _, rank, _ = np.linalg.lstsq(design, speed, rcond=None)
        if rank != 2 or np.any(coefs < 0):
            raise ValueError(f"{key} 的巡逻样本缺少伤势变化")
        rates.append(coefs.tolist())
    thresholds = []
    for patrol in (False, True):
        staying, advancing = readiness[patrol]
        if not staying or not advancing:
            raise ValueError("阶段切换缺少正反训练样本")
        candidates = sorted({*staying, *advancing})
        midpoints = (np.asarray(candidates[1:]) + candidates[:-1]) / 2
        ordered_stays, ordered_advances = np.sort(staying), np.sort(advancing)
        errors = (1 - np.searchsorted(ordered_stays, midpoints) / len(staying)
                  + np.searchsorted(ordered_advances, midpoints) / len(advancing))
        thresholds.append(float(midpoints[np.argmin(errors)]))
    return rates, thresholds, {key: len(values) for key, values in samples.items()}, sorted(identities)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--exam", type=Path, required=True)
    parser.add_argument("--exam-sha256", required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    held = holdout_cases(args.exam, args.exam_sha256)
    source = list(world_cases("train", 4, 202612131, expanded=True, include_long=True))
    source = [case for case in source if case.get("offscreen_seconds", 30) <= 30]
    source.extend(motion_calibration_cases(count=16))
    for index, case in enumerate(source):
        for offset, key in enumerate(BEASTS):
            case["initial"]["entities"][key]["injury"] = .12 * ((index + offset) % 6)
    rates, thresholds, samples, identities = calibrate(_filtered_references(source, held))
    model = NeuralWorldF.load(args.weights)
    model.patrol_rate = mx.array(rates, dtype=mx.float32)
    model.phase_threshold = mx.array(thresholds, dtype=mx.float32)
    path = args.output / "world_f.safetensors"
    model.save_weights(str(path))
    NeuralWorldF.load(path)
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    report = {"weights_sha256": digest, "exam_sha256": args.exam_sha256, "base_weights": str(args.weights),
              "samples": samples, "identities": identities, "rates": dict(zip(BEASTS, rates, strict=True)),
              "phase_threshold": thresholds}
    (args.output / "patrol-calibration.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
