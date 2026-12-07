"""用独立晾干轨迹补训离屏的被动换热与含水变化。"""

import argparse
import json
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from safetensors.numpy import load_file, save_file

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.model_timeskip_t import FORMAT, TimeInput, TimeSkipModel, entity_conditions, entity_state
from worldmodel.ml.model_timeskip_t_train import Predictor
from worldmodel.ml.timeskip_passive import contact_delta, features
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import DAY_TICKS, TICK_RATE
from worldmodel.schema.world_state import Ambient, Entity
from worldmodel.sim.stage_a_environment import _sun_and_moon
from worldmodel.sim.stage_c_matter import Contact, _apply_water


def _sample(seed, index):
    rng = np.random.default_rng(seed)
    name = tuple(MATERIALS)[index % len(MATERIALS)]
    material = MATERIALS[name]
    base = float(rng.uniform(-24., 44.))
    start = int(rng.integers(DAY_TICKS))
    cover = float(rng.uniform(0., 1.))
    warming = float(rng.uniform(0., 5.))
    wind = float(rng.uniform(0., 24.))
    humidity = float(rng.uniform(.1, .95))
    temperature = float(rng.uniform(-35., 105.)) if index % 3 else base + float(rng.uniform(-5., 5.))
    wetness = float(rng.uniform(0., .9 if index % 2 else .2))
    entity = Entity("passive", name, (0., 2., 0.), static=True, temp=temperature, wetness=wetness)
    initial = entity_state(entity)
    offsets = (2, 8, 32, 96, 240, 540, 1000, 1750, 2500)
    ticks = sorted(set(min(120 * TICK_RATE, max(2, round(t * rng.uniform(.67, 1.34)))) for t in offsets))

    def air(offset):
        sun, warmth = _sun_and_moon(start + offset, DAY_TICKS)
        return Ambient(wind=(wind, 0., 0.), humidity=humidity, light=max(.05, sun * cover),
                       temp=base + warmth * warming), warmth

    first, phase = air(0)
    contact = Contact(first, material, 0., 0., 0., base)
    wanted = iter(ticks)
    stop = next(wanted)
    rows = []
    for tick in range(1, ticks[-1] + 1):
        contact.air, _ = air(tick)
        _apply_water(entity, contact)
        if tick == stop:
            condition = entity_conditions(first, 0., 0., base, material, contact.air.temp - first.temp, phase)
            rows.append((initial, condition, tick, entity_state(entity)[:2]))
            stop = next(wanted, None)
    return rows


def datasets(training_count, development_count):
    splits, provenance = [], []
    for pool, name, count in ((SeedPool.TRAINING, "training", training_count),
                              (SeedPool.DEVELOPMENT, "development", development_count)):
        rows = []
        for index in range(count):
            seed = seed_for(pool, 4_380_000 + index)
            rows.extend(_sample(seed, index))
            provenance.append({"split": name, "seed": seed,
                               "layout_family": f"timeskip-passive-air-{name}-{index % 3}"})
        state, conditions, ticks, target = (np.asarray(values, dtype=np.float32) for values in zip(*rows, strict=True))
        splits.append((TimeInput(state, conditions, ticks), target))
    return *splits, audit_against_frozen(provenance)


def fit(training, development, *, epochs, width, seed):
    source, target = training
    train_features = features(source.condition, source.ticks)
    mean, scale = fit_normalizer(train_features)
    network = Predictor(train_features.shape[1], 3, width)
    optimizer = optim.Adam(learning_rate=.001)
    random = np.random.default_rng(seed)

    def arrays(raw, observed):
        data = (features(raw.condition, raw.ticks) - mean) / scale
        return tuple(mx.array(values) for values in (data, raw.state, raw.condition, observed))

    def loss(data, state, condition, target):
        raw = network(data) * mx.array([1., 1., .35])
        delta = contact_delta(state, condition, raw, mx, training=True)
        temperature = state[:, 0] + delta[:, 0]
        wetness = mx.maximum(state[:, 1] + delta[:, 1], 0.)
        residual = mx.stack(((temperature - target[:, 0]) / 2., (wetness - target[:, 1]) / .04), axis=1)
        return mx.mean(mx.log1p(residual.square()))

    update = nn.value_and_grad(network, loss)
    rows, dev = arrays(source, target), arrays(*development)
    best = float("inf")
    best_weights, trace = {}, []
    for epoch in range(1, epochs + 1):
        positions = random.permutation(len(source.state))
        for offset in range(0, len(positions), 256):
            part = mx.array(positions[offset:offset + 256])
            _, gradients = update(*(values[part] for values in rows))
            optimizer.update(network, gradients)
            mx.eval(network.parameters(), optimizer.state)
        score = float(loss(*dev).item())
        trace.append(score)
        if score < best:
            best = score
            best_weights = {f"passive.{index}.{part}": np.asarray(getattr(layer, part), dtype=np.float32)
                            for index, layer in enumerate((network.first, network.second, network.third))
                            for part in ("weight", "bias")}
        if epoch == 1 or epoch % 10 == 0 or epoch == epochs:
            print(json.dumps({"epoch": epoch, "development_loss": score}), flush=True)
    best_weights["passive.2.weight"][2] *= .35
    best_weights["passive.2.bias"][2] *= .35
    weights = {name: tensor.astype(np.float16) for name, tensor in best_weights.items()}
    return weights | {"passive.mean": mean, "passive.scale": scale}, trace


def evaluation(baseline, model, development):
    raw, target = development
    previous = baseline._predict_entity(raw)[:, :2]
    next_state = model._predict_entity(raw)[:, :2]

    def metrics(predicted, selected):
        diff = abs(predicted[selected] - target[selected])
        return {"temperature_mae_c": float(diff[:, 0].mean()), "wetness_mae": float(diff[:, 1].mean()),
                "still_wet_when_reference_dry": int(np.count_nonzero((target[selected, 1] == 0.)
                                                                    & (predicted[selected, 1] > .005)))}

    subsets = {"all": raw.ticks > 0., "within_10s": raw.ticks <= 10 * TICK_RATE,
               "over_30s": raw.ticks > 30 * TICK_RATE}
    return {name: {"samples": int(selected.sum()), **{
        mode: metrics(prediction, selected) for mode, prediction in
        (("old", previous), ("learned", next_state), ("zero", raw.state[:, :2]))
    }} for name, selected in subsets.items()}


def main():
    parser = argparse.ArgumentParser(description="补训离屏被动接触")
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--training-count", type=int, default=810)
    parser.add_argument("--development-count", type=int, default=180)
    parser.add_argument("--epochs", type=int, default=70)
    parser.add_argument("--width", type=int, default=48)
    parser.add_argument("--seed", type=int, default=55)
    parser.add_argument("--device", choices=("cpu", "gpu"), default="cpu")
    args = parser.parse_args()
    if min(args.training_count, args.development_count) < len(MATERIALS) or args.epochs < 1 or not 8 <= args.width <= 128:
        parser.error("训练和开发至少各覆盖一套材质，网络宽度须在 8 至 128 之间，且至少训练一轮")
    baseline = TimeSkipModel.load(args.source)
    if baseline.passive is not None:
        parser.error("初始权重需要是未附带被动接触学习头的 TimeSkip-T")
    if args.output.exists():
        raise FileExistsError(args.output)
    training, development, audit = datasets(args.training_count, args.development_count)
    print(json.dumps({"data_audit": audit}), flush=True)
    with mx.stream(getattr(mx, args.device)):
        mx.random.seed(args.seed)
        weights, trace = fit(training, development, epochs=args.epochs, width=args.width, seed=args.seed)
    args.output.mkdir(parents=True)
    checkpoint = args.output / "time-skip.safetensors"
    save_file(load_file(args.source) | weights, checkpoint, metadata={"format": FORMAT})
    result = {"audit": audit, "development_loss": trace, "run": evaluation(baseline, TimeSkipModel.load(checkpoint),
                                                                           development)}
    (args.output / "passive-development.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result["run"], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
