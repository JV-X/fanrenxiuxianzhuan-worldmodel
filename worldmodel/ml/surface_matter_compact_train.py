"""拟合适合大面积逐格更新的小型地表网络。"""

import argparse
import json
from pathlib import Path

import numpy as np
from safetensors.numpy import save_file

from worldmodel.ml.surface_matter import COMPACT_FORMAT, SurfaceMatterModel
from worldmodel.ml.surface_matter_data import surface_datasets
from worldmodel.ml.surface_matter_train import _evaluate, _still_speed
from worldmodel.sim.stage_c_water import MIN_DEPTH


def _knots(x, count=40, anchors=()):
    regular = np.linspace(x.min(), x.max(), count)
    return np.unique(np.concatenate((regular, anchors)))


def _basis(x, knots):
    column = np.searchsorted(knots, x, side="right").clip(1, len(knots) - 1)
    alpha = np.clip((x - knots[column - 1]) / (knots[column] - knots[column - 1]), 0., 1.)
    values = np.zeros((len(x), len(knots)))
    rows = np.arange(len(x))
    values[rows, column - 1], values[rows, column] = 1. - alpha, alpha
    return values


def _fit(x, y, count=40, anchors=()):
    knots = _knots(x, count, anchors)
    values = np.linalg.lstsq(_basis(x, knots), y, rcond=1e-10)[0]
    return knots, values


def _learn(train):
    flow_water, flow_mobile, drop = train.flow_inputs.T
    fraction, speed = train.flow_targets.T
    ratio = np.log(drop / flow_mobile)
    water, base, ice, speed_before, soil, temp, rain, water_temp = train.surface_inputs.T
    loss, ice_delta, soil_delta, water_delta = train.surface_targets.T
    wet = water - loss > MIN_DEPTH
    still_speed = _still_speed(train)

    # 截断后的样本只表明可用量耗尽。拟合时选还能观测到变化幅度的样本。
    loss_visible = water - base > loss + MIN_DEPTH
    freeze_visible = (temp <= 0.) & wet & (speed_before < still_speed) & (ice + ice_delta < water - loss)
    thaw_visible = (temp >= 0.) & (ice + ice_delta > 0.)
    dry_visible = ~wet & (rain <= 0.) & (soil + soil_delta > 0.)
    wet_visible = (wet | (rain > 0.)) & (soil < .98)
    rain_input = rain[wet_visible]
    water_input = (water - loss)[wet_visible]
    rain_knots, puddle_knots = _knots(rain_input, 10), _knots(water_input, 100)
    rain_basis = rain_input[:, None] * _basis(rain_input, rain_knots)
    puddle_basis = _basis(water_input, puddle_knots)[:, 1:]
    wet_fit = np.linalg.lstsq(np.column_stack((rain_basis, puddle_basis)),
                              soil_delta[wet_visible] / (1. - soil[wet_visible]), rcond=1e-10)[0]
    curves = {
        "flux": _fit(ratio, fraction, anchors=(0.,)),
        "velocity": _fit(ratio, speed * flow_water / flow_mobile, anchors=(0.,)),
        "loss": _fit(temp[loss_visible], loss[loss_visible], anchors=(0.,)),
        "freeze": _fit(temp[freeze_visible], ice_delta[freeze_visible], anchors=(0.,)),
        "thaw": _fit(temp[thaw_visible], ice_delta[thaw_visible], anchors=(0.,)),
        "dry_soil": _fit(temp[dry_visible], soil_delta[dry_visible], anchors=(0.,)),
        "rain_soil": (rain_knots, wet_fit[:len(rain_knots)]),
        "puddle_soil": (puddle_knots, np.append(0., wet_fit[len(rain_knots):])),
        "water_temp": _fit((temp - water_temp)[wet], water_delta[wet], anchors=(0.,)),
    }
    # 跨过水的相变边界时，两种变化分别从零开始。
    for name in ("freeze", "thaw"):
        x, y = curves[name]
        y[x == 0.] = 0.
    return curves, still_speed


def train(output, fields):
    if fields < 3 or output.exists():
        raise ValueError("输出目录已存在，或制样数量无效")
    train_data, dev, audit = surface_datasets(fields)
    curves, still_speed = _learn(train_data)
    output.mkdir(parents=True)
    path = output / "surface-matter.safetensors"
    weights = {f"{name}.{key}": value for name, pair in curves.items()
               for key, value in zip(("x", "y"), pair, strict=True)}
    weights["flow_memory"] = np.array(train_data.flow_memory.mean(), dtype=np.float32)
    weights["still_speed"] = np.array(still_speed, dtype=np.float32)
    save_file(weights, path, metadata={"format": COMPACT_FORMAT})
    report = {"data_isolation": audit, "training_cells": len(train_data.flow_inputs),
              "development_cells": len(dev.flow_inputs), "weight_bytes": path.stat().st_size,
              "parameters": sum(v.size for k, v in weights.items() if not k.endswith(".x")),
              **_evaluate(SurfaceMatterModel.load(path), dev)}
    (output / "surface-matter.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description="拟合低延迟的阶段 C 地表候选")
    parser.add_argument("output", type=Path)
    parser.add_argument("--fields", type=int, default=3)
    args = parser.parse_args()
    train(args.output, args.fields)


if __name__ == "__main__":
    main()
