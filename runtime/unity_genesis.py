"""使用已发布的 G 解码器在 macOS 和 Windows 上推理。"""

from math import erf, prod, sqrt
from pathlib import Path

import numpy as np
from safetensors.numpy import load_file

from stage2.layouts import validate_layout
from stage3.data import CONDITION_SIZE, SHAPES, decode_world, encode_conditions
from stage3.scenes import SceneUnavailable, apply_scene, split_scene_conditions

LATENT_SIZE = 12
HIDDEN_SIZE = 192


class PortableGenesis:
    def __init__(self, weights):
        self.weights = weights
        layers = {"decoder.layers.0": (HIDDEN_SIZE, CONDITION_SIZE + LATENT_SIZE),
                  "decoder.layers.2": (HIDDEN_SIZE, HIDDEN_SIZE)}
        layers.update({f"heads.{name}": (prod(shape), HIDDEN_SIZE) for name, shape in SHAPES.items()})
        for layer, shape in layers.items():
            if (getattr(weights.get(f"{layer}.weight"), "shape", None) != shape
                    or getattr(weights.get(f"{layer}.bias"), "shape", None) != shape[:1]):
                raise ValueError(f"创世 G 权重不匹配：{layer}")

    @classmethod
    def load(cls, path):
        return cls(load_file(str(Path(path))))

    def _linear(self, values, layer):
        return values @ self.weights[f"{layer}.weight"].T + self.weights[f"{layer}.bias"]

    def prior(self, conditions, seeds):
        vectors = np.stack([encode_conditions(condition) for condition in conditions])
        latent = np.stack([np.random.default_rng(seed).standard_normal(LATENT_SIZE, dtype=np.float32) for seed in seeds])
        values = np.concatenate((vectors, latent), axis=1)
        for name in ("decoder.layers.0", "decoder.layers.2"):
            values = self._linear(values, name)
            errors = np.fromiter((erf(float(value) / sqrt(2)) for value in values.flat), dtype=np.float32)
            values *= (1 + errors.reshape(values.shape)) * np.float32(0.5)
        heads = {name: self._linear(values, f"heads.{name}").reshape(len(vectors), *shape)
                 for name, shape in SHAPES.items()}
        return [{name: values[index] for name, values in heads.items()} for index in range(len(vectors))]

    def attempt(self, conditions, seeds):
        scene, static = split_scene_conditions(conditions)
        failures = []
        for seed in seeds:
            prediction, = self.prior([static], [seed])
            try:
                world = decode_world(prediction, static, seed=seed)
                if scene is not None:
                    world = apply_scene(world, scene, static)
            except SceneUnavailable as error:
                failures.append(str(error))
                continue
            errors = validate_layout(world, static)
            if not errors:
                return world
            failures.extend(errors)
        raise ValueError("创世未通过校验：" + "；".join(dict.fromkeys(failures)))
