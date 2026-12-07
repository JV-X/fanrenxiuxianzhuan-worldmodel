"""以参考模拟器生成的燃烧样本训练并检验燃烧候选。"""

import argparse
from dataclasses import replace
import json
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import mlx.optimizers as optim
import numpy as np
from mlx.utils import tree_flatten
from safetensors.numpy import save_file

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.combustion import FORMAT, INPUTS, SCALES, CombustionModel, features, transition_thresholds
from worldmodel.ml.datasets import fit_normalizer
from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.world_state import Ambient, Entity
from worldmodel.sim.stage_c_matter import Contact, _burn

MATERIALS_THAT_BURN = tuple(name for name, material in MATERIALS.items() if material.ignition is not None)
FIELDS = ("fire_intensity", "temperature", "fuel", "char", "integrity", "burnout_temperature")


def _scene(rng, index, split):
    name = MATERIALS_THAT_BURN[index % len(MATERIALS_THAT_BURN)]
    material = MATERIALS[name]
    wetness = float(rng.uniform(0., .8)) if index % 5 else 0.
    rain = float(rng.uniform(0., 1.)) if index % 4 == 0 else 0.
    immersion = float(rng.uniform(0., .98)) if index % 8 == 0 else 0.
    splash = float(rng.uniform(0., 1.5)) if index % 13 == 0 else 0.
    if split == "development":
        rain *= .97
        splash *= .93
    contact = Contact(Ambient(temp=float(rng.uniform(-15., 40.))), material,
                      rain, immersion, splash, 10.)
    fuel = float(rng.uniform(0., .004) if index % 17 == 0 else rng.uniform(.04, 1.))
    active = index % 5 != 0
    e = Entity("target", name, (0., .5, 0.), fuel=fuel, char_level=1. - fuel, wetness=wetness,
               integrity=float(rng.uniform(.1, 1.)), burning=active,
               fire_intensity=float(rng.uniform(0., 1.)) if active else 0.)
    ignition, extinction = transition_thresholds(e, contact)
    if not active or index % 7 == 0:
        e.temp = ignition + float(rng.uniform(0., 160.))
    elif index % 7 == 1:
        e.temp = extinction + float(rng.uniform(-25., 25.))
    else:
        e.temp = ignition + float(rng.uniform(-125., 450.))
    return e, contact


def _target(before, after, contact):
    extinguished = before.burning and after.fuel <= 0.
    extinction = transition_thresholds(before, contact)[1]
    residue = after.temp - extinction if extinguished else 0.
    return (
        after.fire_intensity - before.fire_intensity if before.burning else after.fire_intensity,
        max(0., after.temp - before.temp),
        before.fuel - after.fuel,
        after.char_level - before.char_level,
        before.integrity - after.integrity,
        residue,
    )


def make_data(training_count, development_count):
    origins = [
        {"split": split, "seed": seed_for(pool, 1_300_000 + index),
         "layout_family": f"combustion-{split}-probe-{index % 4}"}
        for split, pool in (("training", SeedPool.TRAINING), ("development", SeedPool.DEVELOPMENT))
        for index in range(12)
    ]
    audit = audit_against_frozen(origins)
    data = {}
    for split, count in (("training", training_count), ("development", development_count)):
        cases, inputs, targets = [], [], []
        seeds = [origin["seed"] for origin in origins if origin["split"] == split]
        for index, seed in enumerate(seeds):
            rng = np.random.default_rng(seed)
            for sample in range(index, count, len(seeds)):
                e, contact = _scene(rng, sample, split)
                teacher = replace(e)
                _burn(teacher, contact)
                cases.append((e, contact))
                inputs.append(features(e, contact))
                targets.append(_target(e, teacher, contact))
        data[split] = (cases, np.asarray(inputs, dtype=np.float32), np.asarray(targets, dtype=np.float32))
    return data, audit


def _measure(cases, model):
    facts = np.zeros((len(cases), len(SCALES)), dtype=np.float32)
    actual = np.zeros_like(facts)
    matches = 0
    for index, (initial, contact) in enumerate(cases):
        teacher, student = replace(initial), replace(initial)
        _burn(teacher, contact)
        model.burn(student, contact)
        facts[index], actual[index] = _target(initial, teacher, contact), _target(initial, student, contact)
        matches += teacher.burning == student.burning
    return {
        "predicted_mae": dict(zip(FIELDS, np.abs(actual - facts).mean(axis=0).tolist(), strict=True)),
        "zero_output_mae": dict(zip(FIELDS, np.abs(facts).mean(axis=0).tolist(), strict=True)),
        "burnout_temperature_mae": float(np.abs(actual[:, -1] - facts[:, -1])[facts[:, -1] != 0.].mean()),
        "burning_state_matches": matches,
        "samples": len(cases),
    }


def _long_cases(model):
    output = {}
    for name in MATERIALS_THAT_BURN:
        definition = MATERIALS[name]
        contact = Contact(Ambient(temp=15.), definition, 0., 0., 0., 10.)
        initial = Entity(name, name, (0., 1., 0.), temp=definition.ignition + 20.,
                         fuel=.12, char_level=.88, burning=True, fire_intensity=.65)
        comparisons = []
        for candidate in (_burn, model.burn, CombustionModel(lambda x: np.zeros((len(x), len(SCALES)))).burn):
            e = replace(initial)
            for tick in range(1, 481):
                if candidate(e, contact):
                    break
            comparisons.append({"steps": tick, "fuel": e.fuel, "temperature": e.temp,
                                "char": e.char_level, "burning": e.burning})
        output[name] = dict(zip(("reference", "candidate", "zero"), comparisons, strict=True))
    return output


def train(output, count, development, epochs, width):
    data, audit = make_data(count, development)
    print(json.dumps(audit, ensure_ascii=False), flush=True)
    _, x, y = data["training"]
    dev_cases, x_dev, y_dev = data["development"]
    mean, scale = fit_normalizer(x)
    rng = np.random.default_rng(114)
    with mx.stream(mx.cpu):
        mx.random.seed(114)
        model = SparseMoE(INPUTS, len(SCALES), width=width)
        optimizer = optim.AdamW(learning_rate=.002)
        inputs, targets = mx.array((x - mean) / scale), mx.array(y / SCALES)
        development_x = mx.array((x_dev - mean) / scale)

        def loss(batch_x, batch_y):
            p, _, balance = model(batch_x)
            error = mx.abs(p - batch_y)
            return mx.where(error < 1., .5 * error.square(), error - .5).mean() + .015 * balance

        grad = nn.value_and_grad(model, loss)
        best = float("inf")
        for epoch in range(epochs):
            order = rng.permutation(len(x))
            for start in range(0, len(x), 256):
                selected = mx.array(order[start:start + 256])
                _, gradients = grad(inputs[selected], targets[selected])
                optimizer.update(model, gradients)
                mx.eval(model.parameters(), optimizer.state)
            p, _, _ = model.route(development_x)
            score = float(np.mean(np.abs(np.array(p) - y_dev / SCALES)))
            if score < best:
                best = score
                weights = {key: np.array(value, dtype=np.float16) for key, value in tree_flatten(model.parameters())}
            if (epoch + 1) % 10 == 0:
                print(json.dumps({"epoch": epoch + 1, "development_error": score}), flush=True)
    output.mkdir(parents=True, exist_ok=False)
    path = output / "combustion.safetensors"
    save_file({**weights, "mean": mean, "scale": scale}, path,
              metadata={"format": FORMAT, "width": str(width)})
    deployed = CombustionModel.load(path)
    report = {"audit": audit, "training_samples": count, "parameter_count": sum(v.size for v in weights.values()),
              "development": _measure(dev_cases, deployed), "continuous": _long_cases(deployed)}
    (output / "evaluation.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description="训练阶段 C 燃烧及焦痕候选")
    parser.add_argument("output", type=Path)
    parser.add_argument("--training-count", type=int, default=20_000)
    parser.add_argument("--development-count", type=int, default=4_000)
    parser.add_argument("--epochs", type=int, default=45)
    parser.add_argument("--width", type=int, default=48)
    args = parser.parse_args()
    if min(args.training_count, args.development_count, args.epochs, args.width) <= 0:
        parser.error("训练数量、开发数量、轮数和宽度均须为正数")
    train(args.output, args.training_count, args.development_count, args.epochs, args.width)


if __name__ == "__main__":
    main()
