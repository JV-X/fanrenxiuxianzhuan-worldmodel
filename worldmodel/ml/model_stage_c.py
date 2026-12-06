"""阶段 C 的首个候选，学习实体与空气和水接触后的连续变化。"""

from math import hypot
from pathlib import Path

import mlx.core as mx
import numpy as np

from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.schema.units import DT
from worldmodel.sim import stage_c_matter as matter

MODEL_FORMATS = {"delta": "s2-contact-c-v1", "rates": "s2-contact-c-v2"}
MODEL_VARIANTS = {schema: name for name, schema in MODEL_FORMATS.items()}
ENV_DIM = 13
STATE_FIELDS = ("wetness", "temp", "fire_intensity", "surface_ice")
STATE_DIM = len(STATE_FIELDS)
CHANNEL_SCALE = (.15, 24., .13, .001, .25)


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


def project(environment, state, changes):
    """把连续预测映射到允许的含水、温度、火势和表面冰量。"""
    wetness, temperature, fire, ice = (state[:, i] for i in range(STATE_DIM))
    rain, immersion, splash = (environment[:, i] for i in (4, 5, 6))
    wet_exposure = (rain + immersion + splash) > 0.
    wet_change, temp_change, fire_change, ice_change, steam = (
        changes[:, i] for i in range(len(CHANNEL_SCALE))
    )
    wetting = mx.where(wet_exposure, mx.maximum(wet_change, 0.), mx.minimum(wet_change, 0.))
    wetness = mx.clip(wetness + wetting, 0., 1.)
    temperature = mx.clip(temperature + temp_change, -100., matter.MAX_TEMPERATURE)
    temperature = mx.where(immersion >= 1., mx.minimum(temperature, 94.), temperature)
    can_burn = (environment[:, 11] > 0.) & (environment[:, 12] > 0.) & (immersion < 1.)
    fire = mx.where(can_burn, mx.clip(fire + mx.minimum(fire_change, 0.), 0., 1.), 0.)
    freezing = (environment[:, 0] < 0.) & (wetness > 0.)
    icing = mx.where(freezing, mx.maximum(ice_change, 0.), mx.minimum(ice_change, 0.))
    ice = mx.clip(ice + icing, 0., .03)
    steam = mx.where(wet_exposure, mx.maximum(steam, 0.), 0.)
    return mx.stack((wetness, temperature, fire, ice), axis=-1), steam


def project_rates(environment, state, predictions):
    """用带物理驱动的速率约束学习到的连续变化。"""
    air, humidity, light, wind, rain, immersion, splash, water, absorption, conduction = (
        environment[:, i] for i in range(10)
    )
    metal = environment[:, 10] > 0.
    wetness, temperature, fire, ice = (state[:, i] for i in range(STATE_DIM))
    rates = mx.exp(mx.clip(predictions, -2., 2.))
    moisture = -mx.expm1(-splash)
    exposure = rain + immersion + splash
    wetting = (DT * (.25 * rain + 4.5 * immersion) + .36 * splash) * (.4 + 6. * absorption)
    drying = DT * .052 / (1. + 19. * absorption) * (.4 + mx.maximum(air, 0.) / 45.
               + wind / 17. + .5 * light) * (1. - .5 * humidity)
    change_wet = mx.where(exposure > 0., (1. - wetness) * -mx.expm1(-wetting * rates[:, 0]),
                          -drying * rates[:, 0])
    ambient_rate = mx.minimum(DT * (.075 + .10 * conduction / (1. + conduction)) * rates[:, 1], 1.)
    air_change = (air - temperature) * ambient_rate
    after_air = temperature + air_change
    water_rate = (immersion * .46 + rain * .042 + moisture * .48) * rates[:, 2]
    quench = metal & ((rain >= .78) | (immersion >= .55) | (moisture >= .35))
    water_rate = mx.where(quench | (immersion >= 1.),
                          mx.maximum(water_rate, .87 + .10 * mx.sigmoid(predictions[:, 2])), water_rate)
    drop = mx.maximum(0., after_air - water) * mx.minimum(water_rate, 1.)
    vapor = mx.where((after_air > 60.) & (drop > 0.), drop / 360., 0.)
    suppressed = (rain * .082 + mx.maximum(rain - .5, 0.) * .19 + immersion * .78
                  + moisture * .55) * rates[:, 3]
    wet_after = mx.clip(wetness + change_wet, 0., 1.)
    ice_change = DT * (.0013 * mx.maximum(-air, 0.) * wet_after
                       - .0025 * mx.maximum(air, 0.)) * rates[:, 4]
    changes = mx.stack((change_wet, air_change - drop, -suppressed, ice_change, vapor), axis=-1)
    return project(environment, state, changes)


class ContactModel:
    def __init__(self, mean, scale, *, width=432, device=mx.gpu, variant="rates"):
        mean, scale = np.asarray(mean), np.asarray(scale)
        if (mean.shape != (ENV_DIM + STATE_DIM,) or scale.shape != mean.shape
                or not np.isfinite(mean).all() or not np.isfinite(scale).all()
                or (scale <= 0.).any() or width < 1 or variant not in MODEL_FORMATS):
            raise ValueError("阶段 C 的标准化参数或网络配置无效")
        self.device = device
        self.variant = variant
        self.set_learned_rates((1,) * len(CHANNEL_SCALE))
        self.mean = mx.array(mean, dtype=mx.float32)
        self.scale = mx.array(scale, dtype=mx.float32)
        self.width = width
        self.network = SparseMoE(ENV_DIM + STATE_DIM, len(CHANNEL_SCALE), width=width)

    def set_learned_rates(self, mask):
        mask = tuple(mask)
        if len(mask) != len(CHANNEL_SCALE) or any(rate not in (0, 1) for rate in mask):
            raise ValueError("阶段 C 学习速率开关无效")
        self.learned_rates = mask
        self._rate_mask = mx.array(mask, dtype=mx.float32)

    def input_features(self, environment, state):
        data = mx.concatenate((environment, state), axis=-1)
        return (data - self.mean) / self.scale

    def apply_prediction(self, environment, state, prediction):
        values = prediction.astype(mx.float32)
        if self.variant == "rates":
            return project_rates(environment, state, values * self._rate_mask)
        return project(environment, state, values * mx.array(CHANNEL_SCALE))

    def forward(self, environment, state, *, training=False, mask=None):
        data = self.input_features(environment, state).astype(self.network.router.weight.dtype)
        if training:
            prediction, indices, balance = self.network(data, mask=mask)
        else:
            prediction, indices, _ = self.network.route(data)
            balance = None
        future, steam = self.apply_prediction(environment, state, prediction)
        return future, steam, indices, balance

    def predict(self, environment, state):
        with mx.stream(self.device):
            future, steam, _, _ = self.forward(mx.array(environment), mx.array(state))
            mx.eval(future, steam)
            return np.array(future), np.array(steam)

    @classmethod
    def load(cls, file: Path, *, device=mx.gpu):
        from mlx.utils import tree_flatten
        from safetensors import SafetensorError, safe_open

        try:
            with safe_open(str(file), framework="numpy") as source:
                metadata = source.metadata() or {}
                variant = MODEL_VARIANTS.get(metadata.get("format"))
                if variant is None:
                    raise ValueError("不支持的阶段 C 权重格式")
                width = int(metadata["width"])
                mask = tuple(int(value) for value in metadata.get("learned_rates", "11111"))
                weights = {name: source.get_tensor(name) for name in source.keys()}
        except SafetensorError as error:
            raise ValueError(f"Safetensors 文件损坏：{error}") from error
        mean = weights.pop("input_mean")
        scale = weights.pop("input_scale")
        with mx.stream(device):
            model = cls(mean, scale, width=width, device=device, variant=variant)
            model.set_learned_rates(mask)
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
            return model


class StageCContact:
    def __init__(self, model):
        self.model = model

    def __call__(self, world, context):
        matter.step(world, context, settle=self._settle)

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
        # 投影之后再次执行硬闸门，防止物体在全浸水状态留下燃烧标记。
        for entity, values, vapor in zip(entities, future, steam, strict=True):
            contact = contacts[entity.id]
            for field, value in zip(STATE_FIELDS, values, strict=True):
                setattr(entity, field, float(value))
            contact.steam = float(vapor)
            if contact.immersion >= 1.:
                entity.temp = min(entity.temp, 94.)
                entity.fire_intensity = 0.
                entity.burning = False
