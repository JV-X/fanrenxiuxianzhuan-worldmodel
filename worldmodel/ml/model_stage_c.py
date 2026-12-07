"""由神经网络直接预测实体与空气、水接触后的变化。"""

from math import hypot
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import numpy as np

from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.sim import stage_c_matter as matter

MODEL_FORMAT = "s2-contact-c-direct-v1"
DRYING_FORMAT = "s2-contact-c-direct-drying-v2"
DRYING_SCALE = .001
ENV_DIM = 13
STATE_FIELDS = ("wetness", "temp", "fire_intensity", "surface_ice")
STATE_DIM = len(STATE_FIELDS)
OUTPUT_DIM = 6
CHANNEL_SCALE = (.03, 2., .03, .0001, .03)


def contact_features(entity, contact):
    air, material = contact.air, contact.material
    return (
        air.temp, air.humidity, air.light, hypot(*air.wind),
        contact.rain, contact.immersion, contact.splash, contact.water_temp,
        material.absorbency, material.conductivity, float(entity.material == "metal"),
        float(entity.burning), float(material.ignition is not None),
    )


def contact_state(entity):
    return tuple(getattr(entity, field) for field in STATE_FIELDS)


def _features(environment, state, xp):
    air_gap = environment[:, 0] - state[:, 1]
    water_gap = environment[:, 7] - state[:, 1]
    return xp.concatenate((
        environment[:, :6], xp.log1p(environment[:, 6:7]), environment[:, 7:9],
        xp.log1p(environment[:, 9:10]), environment[:, 10:],
        state, air_gap[:, None], water_gap[:, None],
    ), axis=1)


def _contact_terms(environment, state, output, xp):
    wet, temperature, fire, ice = (state[:, i] for i in range(STATE_DIM))
    rain, immersion, splash = (environment[:, i] for i in (4, 5, 6))
    water_contact = (rain > 0.) | (immersion > 0.) | (splash > 0.)
    thermal_gap = environment[:, 0] - temperature
    water_gap = xp.maximum(temperature - environment[:, 7], 0.)
    wet_change = (xp.where(water_contact, 1. - wet, -wet) * output[:, 0])
    air_change = thermal_gap * output[:, 1] / 100.
    water_change = xp.where(water_contact, -water_gap * output[:, 2], 0.)
    fire_change = xp.where(water_contact, -output[:, 3], 0.)
    ice_change = xp.where(environment[:, 0] < 0., output[:, 4], -output[:, 4]) * .01
    steam = xp.where(water_contact & (water_gap > 0.), output[:, 5], 0.)
    return wet_change, air_change, water_change, fire_change, ice_change, steam


def _project(environment, state, output, xp, *, drying=None, straight_through=False):
    # 正负方向和可达范围来自状态边界。变化幅度全部来自六个网络输出。
    def constrain(value, lower, upper):
        bounded = xp.clip(value, lower, upper)
        return value + mx.stop_gradient(bounded - value) if straight_through else bounded

    usable = constrain(output, 0., xp.array([1., 100., 1., 1., 1., float("inf")], dtype=output.dtype))
    wet, air, water, fire, ice, steam = _contact_terms(environment, state, usable, xp)
    if drying is not None:
        wet = xp.where(xp.any(environment[:, 4:7] > 0., axis=1), wet, -drying)
    can_burn = (environment[:, 11] > 0.) & (environment[:, 12] > 0.) & (environment[:, 5] < 1.)
    after_air = state[:, 1] + air
    # 空气换热不能越过环境温度，液体降温不能低于接触液体。
    water = xp.maximum(water, -xp.maximum(after_air - environment[:, 7], 0.))
    wetness = constrain(state[:, 0] + wet, 0., 1.)
    ice = xp.where((wetness > 0.) | (ice < 0.), ice, 0.)
    future = xp.stack((
        wetness,
        constrain(after_air + water, -100., matter.MAX_TEMPERATURE),
        xp.where(can_burn, constrain(state[:, 2] + fire, 0., 1.), 0.),
        constrain(state[:, 3] + ice, 0., .03),
    ), axis=1)
    return future, steam, air



class _DryingNetwork(nn.Module):
    def __init__(self):
        super().__init__()
        self.hidden = nn.Linear(ENV_DIM + STATE_DIM + 2, 32)
        self.output = nn.Linear(32, 1)

    def __call__(self, features):
        return nn.softplus(self.output(nn.silu(self.hidden(features)))[:, 0]) * DRYING_SCALE


class DryingHead:
    def __init__(self, mean, scale):
        mean, scale = np.asarray(mean, dtype=np.float32), np.asarray(scale, dtype=np.float32)
        if (mean.shape != (ENV_DIM + STATE_DIM + 2,) or scale.shape != mean.shape
                or not np.isfinite(mean).all() or not np.isfinite(scale).all() or (scale <= 0).any()):
            raise ValueError("晾干模型标准化参数无效")
        self.mean, self.scale = mean, scale
        self.network = _DryingNetwork()
        self.cpu_weights = None

    def forward(self, features):
        return self.network((features - mx.array(self.mean)) / mx.array(self.scale))

    def predict_cpu(self, features):
        hidden, hidden_bias, output, output_bias = self.cpu_weights
        standardized = (features - self.mean) / self.scale
        values = standardized @ hidden.T + hidden_bias
        values /= 1. + np.exp(-np.clip(values, -80., 80.))
        return np.logaddexp(0., (values @ output.T + output_bias)[:, 0]) * DRYING_SCALE

    def snapshot(self):
        from mlx.utils import tree_flatten
        return {
            "dry.mean": self.mean, "dry.scale": self.scale,
            **{f"dry.{name}": np.array(value.astype(mx.float16))
               for name, value in tree_flatten(self.network.parameters())},
        }

    @classmethod
    def load(cls, weights):
        model = cls(weights.pop("dry.mean"), weights.pop("dry.scale"))
        fields = ("hidden.weight", "hidden.bias", "output.weight", "output.bias")
        shapes = ((32, len(model.mean)), (32,), (1, 32), (1,))
        values = [weights.pop(f"dry.{field}") for field in fields]
        if any(value.shape != shape or value.dtype != np.float16 or not np.isfinite(value).all()
               for value, shape in zip(values, shapes, strict=True)):
            raise ValueError("晾干模型权重无效")
        model.cpu_weights = [value.astype(np.float32) for value in values]
        model.network.load_weights([
            (name, mx.array(value)) for name, value in zip(fields, model.cpu_weights, strict=True)
        ])
        return model


class ContactModel:
    def __init__(self, mean, scale, *, width=64, device=mx.gpu):
        mean, scale = np.asarray(mean), np.asarray(scale)
        if (mean.shape != (ENV_DIM + STATE_DIM + 2,) or scale.shape != mean.shape
                or not np.isfinite(mean).all() or not np.isfinite(scale).all()
                or (scale <= 0.).any() or not 1 <= width <= 512):
            raise ValueError("阶段 C 的标准化参数或网络配置无效")
        self.device = device
        self.mean = mx.array(mean, dtype=mx.float32)
        self.scale = mx.array(scale, dtype=mx.float32)
        self.width = width
        self.network = SparseMoE(len(mean), OUTPUT_DIM, width=width)
        self._cpu_weights = None
        self.drying = None

    def apply_prediction(self, environment, state, output):
        future, steam, _ = _project(environment, state, output, mx)
        return future, steam

    def forward(self, environment, state, *, training=False, mask=None):
        features = _features(environment, state, mx)
        data = ((features - self.mean) / self.scale).astype(self.network.router.weight.dtype)
        if training:
            output, indices, balance = self.network(data, mask=mask)
        else:
            output, indices, _ = self.network.route(data)
            balance = None
        drying = self.drying.forward(features) if self.drying is not None else None
        future, steam, air = _project(environment, state, output.astype(mx.float32), mx,
                                      drying=drying, straight_through=training)
        return future, steam, indices, balance, air

    def predict(self, environment, state):
        if self._cpu_weights is not None:
            mean, scale, weights = self._cpu_weights
            features = _features(environment, state, np)
            raw = self.network.predict_cpu((features - mean) / scale, weights)
            drying = None
            if self.drying is not None:
                exposed = (~np.any(environment[:, 4:7] > 0., axis=1)) & (state[:, 0] > 0.)
                drying = np.zeros(len(state), np.float32)
                if exposed.any():
                    drying[exposed] = self.drying.predict_cpu(features[exposed])
            future, steam, _ = _project(environment, state, raw, np, drying=drying)
            return future, steam
        with mx.stream(self.device):
            future, steam, _, _, _ = self.forward(mx.array(environment), mx.array(state))
            return np.array(future), np.array(steam)

    @classmethod
    def load(cls, file: Path, *, device=mx.gpu):
        from mlx.utils import tree_flatten
        from safetensors import SafetensorError, safe_open

        try:
            with safe_open(str(file), framework="numpy") as source:
                metadata = source.metadata() or {}
                if metadata.get("format") not in (MODEL_FORMAT, DRYING_FORMAT):
                    raise ValueError("旧版阶段 C 权重已停用，须重新训练直接预测模型")
                if "learned_rates" in metadata:
                    raise ValueError("直接预测模型不允许关闭学习通道")
                width = int(metadata["width"])
                weights = {name: source.get_tensor(name) for name in source.keys()}
        except SafetensorError as error:
            raise ValueError(f"Safetensors 文件损坏：{error}") from error
        mean = weights.pop("input_mean")
        scale = weights.pop("input_scale")
        with mx.stream(device):
            model = cls(mean, scale, width=width, device=device)
            if metadata["format"] == DRYING_FORMAT:
                try:
                    model.drying = DryingHead.load(weights)
                except KeyError as error:
                    raise ValueError("晾干模型权重字段不完整") from error
            spec = tree_flatten(model.network.parameters())
            if weights.keys() != {name for name, _ in spec}:
                raise ValueError("阶段 C 权重字段不完整或包含未知字段")
            for name, expected in spec:
                value = weights[name]
                if value.shape != expected.shape or value.dtype != np.float16 or not np.isfinite(value).all():
                    raise ValueError(f"阶段 C 权重无效：{name}")
            dtype = mx.float32 if device == mx.cpu else mx.float16
            model.network.load_weights([(name, mx.array(weights[name], dtype=dtype)) for name, _ in spec])
            mx.eval(model.network.parameters())
            if device == mx.cpu:
                model._cpu_weights = (mean, scale, {name: value.astype(np.float32) for name, value in weights.items()})
            return model


class StageCContact:
    def __init__(self, model, *, transfer=None, wet_heat=None, combustion=None, surface=None, electric=None):
        self.model = model
        self.transfer = transfer
        self.wet_heat = wet_heat
        self.combustion = combustion
        self.surface = surface
        self.electric = electric
        self.components = ["entity_contact"]
        self._operators = {"settle": self._settle}
        if transfer is not None:
            self._operators.update(spread=transfer.spread, conduct=transfer.conduct)
            self.components.extend(("fire_spread", "contact_conduction"))
        if wet_heat is not None:
            self._operators["spend"] = wet_heat.spend_heat
            self.components.append("wet_heat")
        if combustion is not None:
            self._operators["burn"] = combustion.burn
            self.components.append("combustion")
        if surface is not None:
            self._operators["move"] = surface.move_water
            self.components.append("surface_matter")
        if electric is not None:
            self._operators["electric"] = electric.apply_lightning
            self.components.append("electrical_propagation")

    def with_contact(self, model):
        return StageCContact(model, transfer=self.transfer, wet_heat=self.wet_heat, combustion=self.combustion,
                             surface=self.surface, electric=self.electric)

    def __call__(self, world, context):
        matter.step(world, context, **self._operators)

    def _settle(self, entities, contacts):
        if not entities:
            return
        environment = np.array([contact_features(entity, contacts[entity.id]) for entity in entities],
                               dtype=np.float32)
        state = np.array([contact_state(entity) for entity in entities], dtype=np.float32)
        future, steam = self.model.predict(environment, state)
        if future.shape != state.shape or steam.shape != (len(state),):
            raise ValueError("阶段 C 模型输出尺寸错误")
        if not np.isfinite(future).all() or not np.isfinite(steam).all():
            raise ValueError("阶段 C 模型输出包含非有限数值")
        for entity, values, vapor in zip(entities, future, steam, strict=True):
            contact = contacts[entity.id]
            for field, value in zip(STATE_FIELDS, values, strict=True):
                setattr(entity, field, float(value))
            contact.steam = float(vapor)
            if contact.immersion >= 1.:
                entity.fire_intensity = 0.
                entity.burning = False
