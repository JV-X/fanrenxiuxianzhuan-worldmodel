"""以图注意力预测实体、天气、火烟和动作结果。"""

from functools import cached_property
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import numpy as np

from .neural_effects import EFFECT_SHAPES, LearnedEffects
from .neural_world_data import ALIVE, BITS, ENTITY_IDS, EVENT, NODES, PHASES, PINE_NODES, STATE, STEPS, WEATHER_NODES


class Interaction(nn.Module):
    def __init__(self, width):
        super().__init__()
        self.query = nn.Linear(width, width)
        self.key = nn.Linear(width, width)
        self.value = nn.Linear(width, width)
        self.combine = nn.Sequential(nn.Linear(width * 2, width), nn.GELU(), nn.Linear(width, width))
        self.norm = nn.LayerNorm(width)

    def __call__(self, values, distance):
        score = self.query(values) @ self.key(values).swapaxes(-2, -1) / (values.shape[-1] ** .5)
        shared = mx.softmax(score - distance, axis=-1) @ self.value(values)
        return self.norm(values + self.combine(mx.concatenate((values, shared), axis=-1)))


def _average(values, mask):
    return mx.sum(values * mask) / mx.maximum(mx.sum(mask), 1.)


def _binary(logits, labels, mask, positive):
    errors = nn.losses.binary_cross_entropy(logits, labels, with_logits=True, reduction="none")
    return _average(errors, mask * (1. + (positive - 1.) * labels))


class NeuralWorldF(nn.Module):
    def __init__(self, *, local_weather=True, consistent=False):
        super().__init__()
        from .neural_world_data import CONTEXT

        width = 96
        self.identity = nn.Embedding(len(NODES), 16)
        self.encode = nn.Sequential(nn.Linear(STATE + BITS + len(PHASES) + CONTEXT + 16, width),
                                    nn.GELU(), nn.Linear(width, width))
        self.graph = [Interaction(width), Interaction(width)]
        self.output = nn.Sequential(nn.Linear(width * 2, width), nn.GELU(), nn.Linear(width, width))
        self.delta = nn.Linear(width, STATE)
        self.bits = nn.Linear(width, BITS)
        self.phase = nn.Linear(width, len(PHASES))
        self.events = nn.Linear(width, len(EVENT))
        self.arrival = nn.Linear(width, 3)
        self.damage = nn.Linear(width, 2)
        if local_weather:
            self.weather_rate = mx.full((7,), -0.5)
            self.lightning = nn.Linear(3, 1)
        if consistent:
            if not local_weather:
                raise ValueError("一致状态预测需要局部天气")
            self.death = nn.Linear(width, 3)
            self.route_fraction = nn.Linear(3, 1)
            self.beast_advance = nn.Linear(4, 1)
            self.moisture_rate = mx.full((4,), -4.)

    @property
    def uses_local_weather(self):
        return "weather_rate" in self

    @property
    def rules_version(self):
        if "effect_player" in self:
            return "stage4-neural-world-v5"
        if self.uses_local_patrol:
            return "stage4-neural-world-v4"
        if self.uses_consistent_state:
            return "stage4-neural-world-v3"
        return "stage4-neural-world-v2" if self.uses_local_weather else "stage4-neural-world-v1"

    @property
    def uses_consistent_state(self):
        return "moisture_rate" in self

    @property
    def uses_local_patrol(self):
        return "patrol_rate" in self

    def local_weather(self, state, context, graph_delta, graph_events):
        current = state[:, WEATHER_NODES, :7]
        gap = context[:, WEATHER_NODES, 14:21] - current
        step_scale = mx.array(STEPS[WEATHER_NODES, :])
        change = mx.sign(gap) * mx.minimum(mx.abs(gap), nn.softplus(self.weather_rate) * step_scale[:, :7])
        rain = current[..., 0] + change[..., 0]
        history = (rain / (24 * 12)) / step_scale[:, 7]
        weather = mx.concatenate((change / step_scale[:, :7], history[..., None],
                                  graph_delta[:, WEATHER_NODES, 8:]), axis=-1)
        delta = mx.concatenate((graph_delta[:, :WEATHER_NODES.start], weather,
                                graph_delta[:, WEATHER_NODES.stop:]), axis=1)
        draw = context[:, WEATHER_NODES, 33]
        lightning = self.lightning(mx.stack((rain * (current[..., 3] + change[..., 3]), draw,
                                               (current[..., 0] > 0).astype(mx.float32)), axis=-1))
        index = EVENT["weather_lightning"]
        events = mx.concatenate((graph_events[:, WEATHER_NODES, :index], lightning,
                                 graph_events[:, WEATHER_NODES, index + 1:]), axis=-1)
        return delta, mx.concatenate((graph_events[:, :WEATHER_NODES.start], events,
                                      graph_events[:, WEATHER_NODES.stop:]), axis=1)

    def __call__(self, batch):
        state, bits, phase = batch["state"], batch["bits"], batch["phase"]
        ids = mx.broadcast_to(self.identity(mx.arange(len(NODES))), (*state.shape[:2], 16))
        phase_vector = mx.eye(len(PHASES))[phase]
        own = self.encode(mx.concatenate((state, bits, phase_vector, batch["context"], ids), axis=-1))
        positions = batch["coords"]
        distance = mx.sqrt(mx.sum((positions[:, :, None] - positions[:, None, :]) ** 2, axis=-1) + 1e-6)
        nearby = own
        for layer in self.graph:
            nearby = layer(nearby, distance)
        values = self.output(mx.concatenate((own, nearby), axis=-1))
        delta, events = self.delta(values), self.events(values) - 3
        if self.uses_local_weather:
            delta, events = self.local_weather(state, batch["context"], delta, events)
        result = {
            "delta": delta,
            "bits": self.bits(values) + (bits * 2 - 1) * 2,
            "phase": self.phase(values) + phase_vector * 2,
            "events": events,
            "arrival": self.arrival(values),
            "damage": mx.clip(self.damage(values), 0., 1.),
        }
        if self.uses_consistent_state:
            self._consistent_outputs(batch, values, result)
        if self.uses_local_patrol:
            result["patrol_speed"] = mx.maximum(0., self.patrol_rate[:, 0] -
                                                 batch["state"][:, 4:8, 9] * self.patrol_rate[:, 1])
        return result

    def _consistent_outputs(self, batch, values, result):
        state, context, phase = batch["state"], batch["context"], batch["phase"]
        delta = result["delta"]
        environment = state[:, WEATHER_NODES, :7] + delta[:, WEATHER_NODES, :7] * mx.array(STEPS[WEATHER_NODES, :7])
        local = context[:, PINE_NODES, 48:51] @ environment
        rain, light = local[..., 0], local[..., 2]
        wind = mx.sqrt(mx.sum(local[..., 4:7] ** 2, axis=-1) + 1.e-12) * 8
        rate = nn.softplus(self.moisture_rate)
        wetness = state[:, PINE_NODES, 10]
        change = mx.where(rain > 1.e-7, rain * rate[0], -(rate[1] + light * rate[2] + wind * rate[3]))
        moisture = (mx.clip(wetness + change / 24, 0., 1.) - wetness) / float(STEPS[PINE_NODES.start, 10])
        pine = mx.concatenate((delta[:, PINE_NODES, :10], moisture[..., None], delta[:, PINE_NODES, 11:]), axis=-1)
        result["delta"] = mx.concatenate((delta[:, :PINE_NODES.start], pine, delta[:, PINE_NODES.stop:]), axis=1)
        result["death"] = self.death(values) + mx.array([4., 0., 0.])
        route = mx.stack((context[..., 3], context[..., 6], state[..., 9]), axis=-1)
        result["route_fraction"] = mx.sigmoid(self.route_fraction(route)[..., 0])
        patrol = phase == PHASES.index("patrol")
        readiness = mx.where(patrol, -context[..., 49], context[..., 48])
        motion = mx.stack((readiness, patrol.astype(mx.float32), context[..., 82], context[..., 85] * 0 + 1), axis=-1)
        result["beast_advance"] = self.beast_advance(motion)[..., 0] + readiness * 16
        if "phase_threshold" in self:
            result["beast_advance"] = readiness - self.phase_threshold[patrol.astype(mx.int32)]

    def loss(self, batch):
        output = self(batch)
        delta = mx.clip(batch["delta"], -40., 40.)
        error = nn.losses.huber_loss(output["delta"], delta, delta=0.7, reduction="none")
        state_loss = _average(error, batch["delta_mask"] * (1. + 4. * (mx.abs(delta) > .025)))
        if self.uses_local_weather:
            moving = mx.abs(delta[:, WEATHER_NODES, :7]) > .025
            state_loss = state_loss + _average(error[:, WEATHER_NODES, :7], moving)
        bits = batch["next_bits"]
        bit_mask = 1. + 50. * (bits != batch["bits"])
        if self.uses_consistent_state:
            bit_mask *= mx.array([[float(not (column == ALIVE or (node >= WEATHER_NODES.stop
                                      and node < len(NODES) - 2 and column == 0)))
                                  for column in range(BITS)] for node in range(len(NODES))])
        bit_loss = _binary(output["bits"], bits, bit_mask, 1.)
        phases = batch["next_phase"]
        phase_error = nn.losses.cross_entropy(output["phase"], phases, reduction="none")
        phase_loss = _average(phase_error[:, :len(ENTITY_IDS)],
                              (1. + 55. * (phases != batch["phase"]))[:, :len(ENTITY_IDS)])
        events = batch["events"]
        event_loss = _binary(output["events"], events, batch["event_mask"], 28.)
        arrival = _average(mx.mean((output["arrival"] - batch["arrival"]) ** 2, axis=-1), events[..., EVENT["summon_arrival"]])
        damage = _average((output["damage"] - batch["damage"]) ** 2, events[..., :2])
        loss = state_loss * 5 + bit_loss + phase_loss + event_loss * 2 + arrival * 2 + damage * 10
        if self.uses_consistent_state:
            dying = batch["death"] != 0
            death_loss = _average(nn.losses.cross_entropy(output["death"], batch["death"], reduction="none"),
                                  batch["bits"][..., ALIVE] * (1. + 22. * dying))
            route_loss = _average((output["route_fraction"] - batch["route_fraction"]) ** 2, batch["route_mask"])
            beast_loss = _binary(output["beast_advance"], batch["beast_advance"], batch["beast_mask"], 3.)
            plants = error[:, PINE_NODES, 10]
            moisture_loss = _average(plants, batch["delta_mask"][:, PINE_NODES, 10])
            loss = loss + death_loss + route_loss * 5 + moisture_loss * 80 + beast_loss
        return loss

    def make_transition(self, initial):
        from .neural_world_runtime import NeuralTransition

        effects = (LearnedEffects(*(np.asarray(getattr(self, name)) for name in EFFECT_SHAPES))
                   if "effect_player" in self else None)
        return NeuralTransition(self, initial, effects)

    @cached_property
    def inference(self):
        return mx.compile(self.__call__, inputs=self.state)

    @classmethod
    def load(cls, path):
        weights = mx.load(str(Path(path)))
        model = cls(local_weather="weather_rate" in weights, consistent="moisture_rate" in weights)
        if "patrol_rate" in weights:
            model.patrol_rate = mx.zeros((4, 2))
        if "phase_threshold" in weights:
            model.phase_threshold = mx.zeros((2,))
        if any(name in weights for name in EFFECT_SHAPES):
            if not {"moisture_rate", "patrol_rate", "phase_threshold"}.issubset(weights) or any(
                name not in weights or weights[name].shape != shape
                or not mx.all(mx.isfinite(weights[name])).item() for name, shape in EFFECT_SHAPES.items()
            ):
                raise ValueError("世界作用权重与神经网络 F 结构不匹配")
            for name, shape in EFFECT_SHAPES.items():
                setattr(model, name, mx.zeros(shape))
        model.load_weights(list(weights.items()), strict=True)
        model.eval()
        mx.eval(model.parameters())
        return model
