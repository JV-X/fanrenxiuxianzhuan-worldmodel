"""独立学习环境气温，保留昼夜、海拔、遮挡和水域的因果输入。"""

import numpy as np


def _air_rows(rows):
    canopy = rows[:, 8]
    base = (np.ones(len(rows)), rows[:, 0], rows[:, 2], rows[:, 4] / 100.)
    return np.column_stack((*base, *(item * canopy for item in base)))


def _water_rows(rows, dry, knots):
    wetness = np.column_stack((rows[:, 9:11], rows[:, 9:10] > 0., rows[:, 10:11] > 0.))
    hinges = np.maximum(rows[:, 9:11, None] - knots[None, None, :], 0.).reshape(len(rows), -1)
    landscape = np.column_stack((wetness, hinges))
    return np.concatenate((landscape, landscape * dry[:, None], landscape * rows[:, 8:9]), axis=1)


class AirTemperature:
    def __init__(self, dry, wet, knots):
        width = (4 + 2 * knots.shape[-1]) * 3 if knots.ndim == 1 else 0
        if dry.shape != (8,) or wet.shape != (4, width) or knots.shape != (5,) or not all(
            np.isfinite(arr).all() for arr in (dry, wet, knots)
        ):
            raise ValueError("独立气温权重无效")
        self.dry, self.wet, self.knots = dry, wet, knots

    def __call__(self, rows):
        temperature = np.einsum("nd,d->n", _air_rows(rows), self.dry)
        contact = rows[:, 10] > 0.
        for layer in range(4):
            wet = contact & (rows[:, 5] == layer)
            if wet.any():
                basis = _water_rows(rows[wet], temperature[wet], self.knots)
                temperature[wet] += np.einsum("nd,d->n", basis, self.wet[layer])
        return temperature


def fit_temperature(rows, measured):
    dry_air = rows[:, 10] == 0
    dry = np.linalg.lstsq(_air_rows(rows[dry_air]), measured[dry_air], rcond=None)[0]
    dry_prediction = _air_rows(rows) @ dry
    nearest = rows[~dry_air, 10]
    knots = np.quantile(nearest, np.linspace(.05, .85, 5))
    weights = np.zeros((4, (4 + 2 * len(knots)) * 3))
    residual = measured - dry_prediction
    for layer in range(4):
        selection = (~dry_air) & (rows[:, 5] == layer)
        if selection.any():
            features = _water_rows(rows[selection], dry_prediction[selection], knots)
            weights[layer] = np.linalg.lstsq(features, residual[selection], rcond=None)[0]
    return {"temperature_dry": dry, "temperature_wet": weights, "temperature_knots": knots}


def main():
    import argparse
    import json
    from pathlib import Path

    from safetensors.numpy import load_file

    from worldmodel.exams.leakage import audit_against_frozen
    from worldmodel.ml.model_stage_a import StageAModel
    from worldmodel.ml.stage_a_train import _save, samples

    parser = argparse.ArgumentParser(description="在独立数据上训练阶段 A 气温头")
    parser.add_argument("--environment", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True)
    x, tx, training, *_ = samples(
        "training", 72, 8, start=8_750_000, layout="stage-a-temperature", include_terrain=False,
    )
    a, ty, dev, *_ = samples(
        "development", 24, 8, start=8_760_000, layout="stage-a-temperature", include_terrain=False,
    )
    audit = audit_against_frozen(training + dev)
    temperatures = fit_temperature(x, tx[:, 0])
    base = StageAModel.load(args.environment).fields(a)[:, 0]
    weights = load_file(args.environment)
    if "temperature_dry" in weights:
        raise ValueError("请提供仍由环境专家联合预测气温的通用模型")
    weights["decode.weight"] = weights["decode.weight"][..., 1:].copy()
    weights["decode.bias"] = weights["decode.bias"][..., 1:].copy()
    weights.update(temperatures)
    path = args.output / "stage-a.safetensors"
    _save(weights, path, False)
    model = StageAModel.load(path)
    predicted = model.fields.temperature(a)

    def compare(selection):
        return {
            "samples": int(np.count_nonzero(selection)),
            "candidate_mae_c": float(np.mean(abs(predicted[selection]-ty[selection, 0]))),
            "previous_mae_c": float(np.mean(abs(base[selection]-ty[selection, 0]))),
            "unchanged_mae_c": float(np.mean(abs(a[selection, 0]-ty[selection, 0]))),
        }

    report = {
        "audit": audit, "training_cells": len(x), "development_cells": len(a),
        "dry": compare(a[:, 10] == 0.), "near_water": compare(a[:, 10] > 0.),
        "all": compare(np.ones(len(a), dtype=bool)),
    }
    (args.output / "temperature.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
