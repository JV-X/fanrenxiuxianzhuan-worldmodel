"""使用独立开发集训练并测量地表水和冰候选。"""

import argparse
import json
from pathlib import Path
from time import perf_counter_ns

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from mlx.utils import tree_flatten
from safetensors.numpy import save_file

from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.eval_suite import latency_ms
from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.ml.surface_matter import (
    FORMAT, SURFACE_SCALE, SurfaceMatterModel, flow_features, surface_features,
)
from worldmodel.ml.surface_matter_data import surface_datasets
from worldmodel.schema.units import DT, SURFACE_CELL_M
from worldmodel.schema.world_state import WorldKey, WorldState


def _still_speed(data):
    depth, _, ice, speed, _, temperature, _, _ = data.surface_inputs.T
    readable = (temperature < -1.) & (depth > .01) & (ice + .01 < depth)
    grows = data.surface_targets[:, 1] > 0.
    lower = speed[readable & grows].max()
    upper = speed[readable & ~grows].min()
    return (lower + upper) * .5


def _fit(x, y, dev_x, dev_y, width, epochs, seed):
    mean, scale = fit_normalizer(x)
    x, dev_x = mx.array((x - mean) / scale), mx.array((dev_x - mean) / scale)
    y, dev_y = mx.array(y.astype(np.float32)), mx.array(dev_y.astype(np.float32))
    network = SparseMoE(x.shape[1], y.shape[1], width=width)
    optimizer = optim.Adam(learning_rate=2e-3)
    rng = np.random.default_rng(seed)

    def loss(model, features, targets):
        predicted, _, balance = model(features)
        error = mx.abs(predicted - targets)
        return mx.mean(mx.where(error <= .1, 5. * error.square(), error - .05)) + .004 * balance

    gradient = nn.value_and_grad(network, loss)
    best = float("inf")
    for epoch in range(epochs):
        permutation = rng.permutation(len(x))
        for start in range(0, len(x), 512):
            indices = mx.array(permutation[start:start + 512])
            _, derivatives = gradient(network, x[indices], y[indices])
            optimizer.update(network, derivatives)
            mx.eval(network.parameters(), optimizer.state)
        score = loss(network, dev_x, dev_y).item()
        if score < best:
            best = score
            saved = {key: np.asarray(value, dtype=np.float16) for key, value in tree_flatten(network.parameters())}
        if epoch % 8 == 0 or epoch == epochs - 1:
            print(json.dumps({"epoch": epoch + 1, "development_loss": score}), flush=True)
    return {**saved, "mean": mean, "scale": scale}


def _error(expected, actual, labels):
    return {
        "cases": len(expected),
        "model_mae": dict(zip(labels, np.mean(np.abs(expected - actual), axis=0).tolist(), strict=True)),
        "zero_mae": dict(zip(labels, np.mean(np.abs(expected), axis=0).tolist(), strict=True)),
    }


def _evaluate(model, dev):
    water, mobile, drop = dev.flow_inputs.T
    prediction = np.clip(model._flow_updates(water, mobile, drop), 0., 1.)
    units = np.column_stack((mobile, np.full_like(mobile, SURFACE_CELL_M / DT)))
    flow = _error(dev.flow_targets * units, prediction * units, ("flux_depth", "flow_speed"))
    depths, base, ice, speed, soil, temp, rain, water_temp = dev.surface_inputs.T
    predicted = np.empty_like(dev.surface_targets)
    world = WorldState(WorldKey(123), flat_ground=0.)
    chunk = world.chunk((0, 0))
    shape = chunk.water_depth.shape
    times = []
    for offset in range(0, len(depths), np.prod(shape)):
        segment = slice(offset, offset + np.prod(shape))
        air = temp[segment].reshape(shape)
        rains = rain[segment].reshape(shape)
        chunk.water_depth[:] = depths[segment].reshape(shape)
        chunk.base_water_depth[:] = base[segment].reshape(shape)
        chunk.ice[:] = ice[segment].reshape(shape)
        chunk.water_flow[..., 0] = speed[segment].reshape(shape)
        chunk.soil_wetness[:] = soil[segment].reshape(shape)
        chunk.water_temp[:] = water_temp[segment].reshape(shape)
        start = perf_counter_ns()
        model.evolve(chunk, air, rains)
        times.append(perf_counter_ns() - start)
        predicted[segment] = np.column_stack((
            depths[segment] - chunk.water_depth.ravel(), chunk.ice.ravel() - ice[segment],
            chunk.soil_wetness.ravel() - soil[segment], chunk.water_temp.ravel() - water_temp[segment],
        ))
    labels = ("water_loss", "ice_depth", "soil_wetness", "water_temperature")
    report = {"flow": flow, "surface": _error(dev.surface_targets, predicted, labels)}
    for name, selected in (("freezing", dev.surface_targets[:, 1] > 0.), ("thawing", dev.surface_targets[:, 1] < 0.)):
        truth, actual = dev.surface_targets[selected], predicted[selected]
        report[name] = _error(truth, actual, labels)
        report[name]["correct_direction"] = int(np.sum(np.sign(truth[:, 1]) == np.sign(actual[:, 1])))
    report["surface_chunk_latency"] = latency_ms(times)
    return report


def train(output, fields, epochs, width, seed):
    if fields < 3 or epochs < 1 or not 1 <= width <= 128 or output.exists():
        raise ValueError("输出目录已存在，或地表候选训练参数无效")
    train_data, dev, audit = surface_datasets(fields)
    speed = _still_speed(train_data)
    with mx.stream(mx.cpu):
        mx.random.seed(seed)
        flow = _fit(flow_features(*train_data.flow_inputs.T), train_data.flow_targets,
                    flow_features(*dev.flow_inputs.T), dev.flow_targets, width, epochs, seed)
        surface = _fit(surface_features(*train_data.surface_inputs.T, speed),
                       train_data.surface_targets / SURFACE_SCALE,
                       surface_features(*dev.surface_inputs.T, speed), dev.surface_targets / SURFACE_SCALE,
                       width, epochs, seed)
    output.mkdir(parents=True)
    path = output / "surface-matter.safetensors"
    weights = {f"{prefix}.{name}": value for prefix, fields in (("flow", flow), ("surface", surface))
               for name, value in fields.items()}
    weights["flow_memory"] = np.array(train_data.flow_memory.mean(), dtype=np.float32)
    weights["still_speed"] = np.array(speed, dtype=np.float32)
    save_file(weights, path, metadata={"format": FORMAT, "width": str(width), "experts": "6"})
    report = {"data_isolation": audit, "training_cells": len(train_data.flow_inputs),
              "development_cells": len(dev.flow_inputs), "weight_bytes": path.stat().st_size,
              "parameters": sum(v.size for k, v in weights.items() if not k.endswith((".mean", ".scale"))),
              **_evaluate(SurfaceMatterModel.load(path), dev)}
    (output / "surface-matter.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description="训练阶段 C 地表候选")
    parser.add_argument("output", type=Path)
    parser.add_argument("--fields", type=int, default=3)
    parser.add_argument("--epochs", type=int, default=36)
    parser.add_argument("--width", type=int, default=32)
    parser.add_argument("--seed", type=int, default=34)
    args = parser.parse_args()
    train(args.output, args.fields, args.epochs, args.width, args.seed)


if __name__ == "__main__":
    main()
