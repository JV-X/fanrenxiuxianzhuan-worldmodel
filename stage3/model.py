"""MLX 条件变分自编码器与独立创世。"""

from math import prod
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import numpy as np

from .data import CONDITION_SIZE, ENTITY_SIZES, SHAPES, decode_world, encode_conditions
from .scenes import SceneUnavailable, apply_scene, split_scene_conditions
from stage2.layouts import validate_layout


LATENT_SIZE = 12
HIDDEN_SIZE = 192
RECONSTRUCTION_WEIGHT = {"height": 1.2, "stream": 1.5, "anchors": 1.5, "lake": 0.12,
                         "weather": 0.4, "entities": 1.4}
WORLD_SIZE = sum(map(prod, SHAPES.values()))


def condition_reconstruction_loss(predictions, worlds):
    weather_error = predictions["weather"] - worlds["weather"]
    entity_error = predictions["entities"] - worlds["entities"]
    story_end = sum(ENTITY_SIZES[key] for key in ("han-li", "nangong-wan", "zi-ling", "mo-jiao"))
    rain = mx.mean(mx.abs(weather_error[..., 0]))
    rain_history = mx.mean(mx.square(weather_error[..., 7]))
    player_velocity = mx.mean(mx.square(entity_error[..., 3:6]))
    story_positions = mx.mean(mx.square(entity_error[..., :story_end]))
    return 0.6 * rain + 0.1 * rain_history + 0.3 * player_velocity + 0.4 * story_positions


class GenesisG(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = nn.Sequential(nn.Linear(WORLD_SIZE + CONDITION_SIZE, HIDDEN_SIZE), nn.GELU(),
                                     nn.Linear(HIDDEN_SIZE, HIDDEN_SIZE), nn.GELU(),
                                     nn.Linear(HIDDEN_SIZE, 2 * LATENT_SIZE))
        self.decoder = nn.Sequential(nn.Linear(CONDITION_SIZE + LATENT_SIZE, HIDDEN_SIZE), nn.GELU(),
                                     nn.Linear(HIDDEN_SIZE, HIDDEN_SIZE), nn.GELU())
        self.heads = {key: nn.Linear(HIDDEN_SIZE, prod(shape)) for key, shape in SHAPES.items()}

    def decode(self, conditions, latent):
        hidden = self.decoder(mx.concatenate((conditions, latent), axis=-1))
        return {key: self.heads[key](hidden).reshape((conditions.shape[0], *shape))
                for key, shape in SHAPES.items()}

    def objective(self, conditions, worlds, beta, *, sample=True, condition_loss=False):
        targets = [worlds[key].reshape(conditions.shape[0], -1) for key in SHAPES]
        features = mx.concatenate((conditions, *targets), axis=-1)
        mean, logvar = mx.split(self.encoder(features), 2, axis=-1)
        logvar = mx.clip(logvar, -6, 4)
        latent = mean
        if sample:
            latent = mean + mx.exp(logvar * 0.5) * mx.random.normal(mean.shape)
        predicted = self.decode(conditions, latent)
        reconstruction = sum(RECONSTRUCTION_WEIGHT[key] * mx.mean(mx.square(predicted[key] - worlds[key]))
                             for key in SHAPES)
        if condition_loss:
            reconstruction += condition_reconstruction_loss(predicted, worlds)
        divergence = 0.5 * mx.mean(mx.sum(mx.square(mean) + mx.exp(logvar) - logvar - 1, axis=-1))
        return reconstruction + beta * divergence

    def prior(self, conditions, seeds):
        vectors = np.stack([encode_conditions(condition) for condition in conditions])
        latent = np.stack([np.random.default_rng(seed).standard_normal(LATENT_SIZE, dtype=np.float32) for seed in seeds])
        result = self.decode(mx.array(vectors), mx.array(latent))
        mx.eval(result)
        return [{key: np.array(value[index]) for key, value in result.items()} for index in range(len(vectors))]

    def generate(self, conditions, seed):
        if type(seed) is not int or not 0 <= seed < (1 << 63):
            raise ValueError("创世种子须为 0 至 2⁶³−1 的整数")
        scene, static = split_scene_conditions(conditions)
        prediction, = self.prior([static], [seed])
        candidate = decode_world(prediction, static, seed=seed)
        return apply_scene(candidate, scene, static) if scene is not None else candidate

    def attempt(self, conditions, seeds):
        if not 1 <= len(seeds) <= 3 or len(set(seeds)) != len(seeds):
            raise ValueError("创世须提供 1 至 3 个互异种子")
        _, static = split_scene_conditions(conditions)
        attempts = []
        for seed in seeds:
            try:
                candidate = self.generate(conditions, seed)
            except SceneUnavailable as error:
                attempts.append({"seed": seed, "errors": [str(error)]})
                continue
            errors = validate_layout(candidate, static)
            attempts.append({"seed": seed, "errors": errors})
            if not errors:
                return {"accepted": candidate, "attempts": attempts}
        return {"accepted": None, "attempts": attempts}

    @classmethod
    def load(cls, path):
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"缺少 G 权重：{path}")
        model = cls()
        model.load_weights(str(path), strict=True)
        model.eval()
        return model

    def save(self, path):
        self.save_weights(str(path))
