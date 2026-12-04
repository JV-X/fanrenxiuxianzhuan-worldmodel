"""在发行包已有的 NumPy 环境中执行与 MLX 相同的实体图网络。"""

from math import erf, sqrt

import numpy as np
from safetensors.numpy import load_file

from .neural_effects import EFFECT_SHAPES, LearnedEffects
from .neural_world_data import BITS, CONTEXT, EVENT, NODES, PHASES, PINE_NODES, STATE, STEPS, WEATHER_NODES


def _gelu(values):
    shaped = values / np.float32(sqrt(2))
    cdf = np.fromiter((erf(value) for value in shaped.flat), dtype=np.float32, count=values.size)
    return values * ((1. + cdf.reshape(values.shape)) * .5)


def _softmax(values):
    shifted = np.exp(values - np.max(values, axis=-1, keepdims=True))
    return shifted / np.sum(shifted, axis=-1, keepdims=True)


class PortableNeuralWorldF:
    def __init__(self, weights):
        self.weights = weights
        self.uses_local_weather = "weather_rate" in weights
        self.uses_consistent_state = "moisture_rate" in weights
        self.uses_local_patrol = "patrol_rate" in weights
        self._validate_weights()
        self.effects = (LearnedEffects(*(weights[name] for name in EFFECT_SHAPES))
                        if "effect_player" in weights else None)
        version = (5 if self.effects is not None else 4 if self.uses_local_patrol else
                   3 if self.uses_consistent_state else 2 if self.uses_local_weather else 1)
        self.rules_version = f"stage4-neural-world-v{version}"

    def _validate_weights(self):
        width = 96
        expected = {"identity.weight": (len(NODES), 16)}

        def linear(name, incoming, outgoing):
            expected[f"{name}.weight"] = (outgoing, incoming)
            expected[f"{name}.bias"] = (outgoing,)

        linear("encode.layers.0", STATE + BITS + len(PHASES) + CONTEXT + 16, width)
        linear("encode.layers.2", width, width)
        for index in range(2):
            layer = f"graph.{index}"
            for name in ("query", "key", "value"):
                linear(f"{layer}.{name}", width, width)
            linear(f"{layer}.combine.layers.0", width * 2, width)
            linear(f"{layer}.combine.layers.2", width, width)
            expected[f"{layer}.norm.weight"] = expected[f"{layer}.norm.bias"] = (width,)
        linear("output.layers.0", width * 2, width)
        linear("output.layers.2", width, width)
        for name, outgoing in (("delta", STATE), ("bits", BITS), ("phase", len(PHASES)),
                               ("events", len(EVENT)), ("arrival", 3), ("damage", 2)):
            linear(name, width, outgoing)
        if self.uses_local_weather:
            expected["weather_rate"] = (7,)
            linear("lightning", 3, 1)
        if self.uses_consistent_state:
            expected["moisture_rate"] = (4,)
            linear("death", width, 3)
            linear("route_fraction", 3, 1)
            linear("beast_advance", 4, 1)
        if self.uses_local_patrol:
            expected["patrol_rate"] = (4, 2)
        if "phase_threshold" in self.weights:
            expected["phase_threshold"] = (2,)
        if any(name in self.weights for name in EFFECT_SHAPES):
            if not {"moisture_rate", "patrol_rate", "phase_threshold"}.issubset(self.weights):
                raise ValueError("世界作用权重需要经过校准的移动模型")
            expected.update(EFFECT_SHAPES)
        if set(expected) != set(self.weights) or any(
            self.weights[key].shape != shape or not np.isfinite(self.weights[key]).all()
            for key, shape in expected.items()
        ):
            raise ValueError("神经网络 F 权重与图模型结构不匹配")

    @classmethod
    def load(cls, path):
        return cls(load_file(str(path)))

    def make_transition(self, initial):
        from .neural_world_runtime import NeuralTransition

        return NeuralTransition(self, initial, self.effects)

    def _linear(self, values, name):
        return values @ self.weights[f"{name}.weight"].T + self.weights[f"{name}.bias"]

    def _mlp(self, values, name):
        return self._linear(_gelu(self._linear(values, f"{name}.layers.0")), f"{name}.layers.2")

    def inference_numpy(self, batch):
        state, bits, phase = batch["state"], batch["bits"], batch["phase"]
        ids = np.broadcast_to(self.weights["identity.weight"], (*state.shape[:2], 16))
        phase_vector = np.eye(len(PHASES), dtype=np.float32)[phase]
        own = self._mlp(np.concatenate((state, bits, phase_vector, batch["context"], ids), axis=-1), "encode")
        locations = batch["coords"]
        distance = np.sqrt(np.sum((locations[:, :, None] - locations[:, None, :]) ** 2, axis=-1) + 1e-6)
        nearby = own
        for index in range(2):
            layer = f"graph.{index}"
            query = self._linear(nearby, f"{layer}.query")
            key = self._linear(nearby, f"{layer}.key")
            value = self._linear(nearby, f"{layer}.value")
            score = query @ key.swapaxes(-2, -1) / np.float32(sqrt(nearby.shape[-1]))
            shared = _softmax(score - distance) @ value
            nearby = nearby + self._mlp(np.concatenate((nearby, shared), axis=-1), f"{layer}.combine")
            centered = nearby - nearby.mean(axis=-1, keepdims=True)
            variance = np.mean(centered ** 2, axis=-1, keepdims=True)
            nearby = (centered / np.sqrt(variance + 1e-5) * self.weights[f"{layer}.norm.weight"]
                      + self.weights[f"{layer}.norm.bias"])
        values = self._mlp(np.concatenate((own, nearby), axis=-1), "output")
        delta = self._linear(values, "delta")
        events = self._linear(values, "events") - 3
        if self.uses_local_weather:
            self._local_weather(state, batch["context"], delta, events)
        result = {
            "delta": delta,
            "bits": self._linear(values, "bits") + (bits * 2 - 1) * 2,
            "phase": self._linear(values, "phase") + phase_vector * 2,
            "events": events,
            "arrival": self._linear(values, "arrival"),
            "damage": np.clip(self._linear(values, "damage"), 0., 1.),
        }
        if self.uses_consistent_state:
            self._consistent_outputs(batch, values, result)
        if self.uses_local_patrol:
            rate = self.weights["patrol_rate"]
            result["patrol_speed"] = np.maximum(0., rate[:, 0] - state[:, 4:8, 9] * rate[:, 1])
        return result

    def _consistent_outputs(self, batch, values, result):
        state, context, phase = batch["state"], batch["context"], batch["phase"]
        delta = result["delta"]
        environment = state[:, WEATHER_NODES, :7] + delta[:, WEATHER_NODES, :7] * STEPS[WEATHER_NODES, :7]
        local = context[:, PINE_NODES, 48:51] @ environment
        rain, light = local[..., 0], local[..., 2]
        wind = np.sqrt(np.sum(local[..., 4:7] ** 2, axis=-1) + 1.e-12) * 8
        rate = np.logaddexp(self.weights["moisture_rate"], 0)
        wetness = state[:, PINE_NODES, 10]
        change = np.where(rain > 1.e-7, rain * rate[0], -(rate[1] + light * rate[2] + wind * rate[3]))
        delta[:, PINE_NODES, 10] = ((np.clip(wetness + change / 24, 0., 1.) - wetness)
                                    / STEPS[PINE_NODES.start, 10])
        result["death"] = self._linear(values, "death") + np.array([4., 0., 0.], dtype=state.dtype)
        route = np.stack((context[..., 3], context[..., 6], state[..., 9]), axis=-1)
        result["route_fraction"] = 1 / (1 + np.exp(-self._linear(route, "route_fraction")[..., 0]))
        patrol = phase == PHASES.index("patrol")
        readiness = np.where(patrol, -context[..., 49], context[..., 48])
        motion = np.stack((readiness, patrol.astype(state.dtype), context[..., 82], np.ones_like(readiness)), axis=-1)
        result["beast_advance"] = self._linear(motion, "beast_advance")[..., 0] + readiness * 16
        if "phase_threshold" in self.weights:
            result["beast_advance"] = readiness - self.weights["phase_threshold"][patrol.astype(np.intp)]

    def _local_weather(self, state, context, delta, events):
        current = state[:, WEATHER_NODES, :7]
        gap = context[:, WEATHER_NODES, 14:21] - current
        scale = STEPS[WEATHER_NODES]
        change = np.sign(gap) * np.minimum(np.abs(gap), np.logaddexp(self.weights["weather_rate"], 0) * scale[:, :7])
        rain = current[..., 0] + change[..., 0]
        delta[:, WEATHER_NODES, :7] = change / scale[:, :7]
        delta[:, WEATHER_NODES, 7] = rain / (24 * 12) / scale[:, 7]
        draw = context[:, WEATHER_NODES, 33]
        features = np.stack((rain * (current[..., 3] + change[..., 3]), draw, current[..., 0] > 0), axis=-1)
        events[:, WEATHER_NODES, EVENT["weather_lightning"]] = self._linear(features, "lightning")[..., 0]
