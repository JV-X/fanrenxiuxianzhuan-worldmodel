"""学习燃烧后的温升、火势和残迹，运行层处理起熄火边界。"""

from pathlib import Path

import numpy as np

from worldmodel.sim.stage_c_matter import IGNITION_HYSTERESIS, MAX_TEMPERATURE

FORMAT = "s2-combustion-direct-v2"
INPUTS = 14
SCALES = np.array([.1, .8, .001, .003, .001, 1.], dtype=np.float32)


def transition_thresholds(entity, contact):
    ignition = contact.material.ignition + 90. * entity.wetness
    return ignition, ignition - IGNITION_HYSTERESIS


def features(entity, contact):
    ignition, extinction = transition_thresholds(entity, contact)
    return (
        entity.temp - ignition, entity.temp - extinction, entity.wetness, entity.fire_intensity,
        entity.fuel, entity.char_level, entity.integrity, float(entity.burning), contact.rain,
        contact.immersion, np.log1p(contact.splash), contact.air.temp,
        contact.material.density / 1000., contact.material.absorbency,
    )


class CombustionModel:
    def __init__(self, predict):
        self.predict = predict

    def burn(self, entity, contact):
        if contact.material.ignition is None or contact.immersion >= 1.:
            entity.burning = False
            entity.fire_intensity = 0.
            return False
        ignition, extinction = transition_thresholds(entity, contact)
        if not entity.burning and (entity.temp < ignition or entity.fuel <= 0.):
            return False
        if entity.burning and entity.fire_intensity <= 0. and entity.temp < extinction:
            entity.fire_intensity = 0.
            entity.burning = False
            return entity.fuel <= 0.

        prediction = np.asarray(self.predict(np.array([features(entity, contact)], dtype=np.float32)))
        if prediction.shape != (1, len(SCALES)) or not np.isfinite(prediction).all():
            raise ValueError("燃烧候选输出异常")
        intensity, heating, fuel, char, damage, residual_temperature = map(float, prediction[0])
        if not entity.burning:
            entity.fire_intensity = min(1., max(0., intensity))
            entity.burning = True
            return False

        if entity.temp < ignition:
            intensity = min(intensity, 0.)
            heating = 0.
        entity.fire_intensity = min(1., max(0., entity.fire_intensity + intensity))
        entity.temp = min(MAX_TEMPERATURE, entity.temp + max(heating, 0.))
        entity.fuel = max(0., entity.fuel - max(fuel, 0.))
        entity.char_level = min(1., entity.char_level + max(char, 0.))
        entity.integrity = min(entity.integrity, max(.01, entity.integrity - max(damage, 0.)))
        if entity.fuel <= 0.:
            entity.temp = max(-100., min(entity.temp, extinction + residual_temperature))
            entity.fire_intensity = 0.
            entity.burning = False
            return True
        if entity.fire_intensity <= 0. and entity.temp < extinction:
            entity.burning = False
        return False

    @classmethod
    def load(cls, path: Path):
        from safetensors import SafetensorError, safe_open

        from worldmodel.ml.moe_layers import SparseMoE

        try:
            with safe_open(str(path), framework="numpy") as file:
                metadata = file.metadata() or {}
                if metadata.get("format") != FORMAT:
                    raise ValueError("不支持的燃烧候选权重格式")
                width = int(metadata["width"])
                tensors = {name: file.get_tensor(name) for name in file.keys()}
            mean, scale = (tensors.pop(name) for name in ("mean", "scale"))
        except (SafetensorError, KeyError) as error:
            raise ValueError("燃烧候选权重缺失或损坏") from error
        shapes = {
            "router.weight": (6, INPUTS), "router.bias": (6,),
            "encode.weight": (6, INPUTS, width), "encode.bias": (6, width),
            "hidden.weight": (6, width, width), "hidden.bias": (6, width),
            "decode.weight": (6, width, len(SCALES)), "decode.bias": (6, len(SCALES)),
        }
        if (not 1 <= width <= 256 or mean.shape != (INPUTS,) or scale.shape != (INPUTS,)
                or np.any(scale <= 0.) or not np.isfinite(mean).all() or not np.isfinite(scale).all()
                or tensors.keys() != shapes.keys() or any(
                    value.shape != shapes[name] or value.dtype != np.float16 or not np.isfinite(value).all()
                    for name, value in tensors.items()
                )):
            raise ValueError("燃烧候选权重形状或数值无效")
        weights = {name: value.astype(np.float32) for name, value in tensors.items()}
        return cls(lambda rows: SparseMoE.predict_cpu((rows - mean) / scale, weights) * SCALES)
