"""离屏期间的无雨换热和晾干，变化量由独立参考轨迹学习。"""

import numpy as np

from worldmodel.schema.units import TICK_RATE


def safe_air(state, condition):
    peak = np.maximum.reduce((state[:, 0], condition[:, 0], condition[:, 0] + condition[:, 10]))
    ignition = condition[:, 9]
    return ((condition[:, 4] == 0.) & (condition[:, 5] == 0.) & (state[:, 7] < .5)
            & ((ignition <= 0.) | (peak < ignition)))


def features(condition, ticks):
    return np.column_stack((np.log1p(ticks / TICK_RATE), condition[:, :4],
                            np.log1p(condition[:, 7:9]), condition[:, 10:12])).astype(np.float32)


def contact_delta(state, condition, predicted, xp, *, training=False):
    relaxation = xp.clip(predicted[:, :2], 0., 1.)
    dry_amount = xp.maximum(predicted[:, 2], 0.)
    if training:
        relaxation = predicted[:, :2] + xp.stop_gradient(relaxation - predicted[:, :2])
        dry_amount = predicted[:, 2] + xp.stop_gradient(dry_amount - predicted[:, 2])
    gap = condition[:, 0] - state[:, 0]
    thermal = relaxation[:, 0] * gap + relaxation[:, 1] * condition[:, 10]
    return xp.stack((thermal, -dry_amount), axis=1)


class ContactHead:
    def __init__(self, mean, scale, layers):
        self.mean, self.scale, self.layers = mean, scale, layers
        self.parameters = sum(weight.size + bias.size for weight, bias in layers)

    def _predict(self, features):
        data = (features - self.mean) / self.scale
        for index, (weight, bias) in enumerate(self.layers):
            data = data @ weight.T + bias
            if index < len(self.layers) - 1:
                data /= 1 + np.exp(-np.clip(data, -80., 80.))
        return data

    @classmethod
    def load_tensors(cls, tensors):
        prefix = cls.prefix
        mean = tensors.pop(f"{prefix}.mean")
        scale = tensors.pop(f"{prefix}.scale")
        if (mean.shape != (cls.inputs,) or scale.shape != mean.shape or not np.isfinite(mean).all()
                or not np.isfinite(scale).all() or (scale <= 0.).any()):
            raise ValueError(f"离屏接触输入权重无效：{prefix}")
        inputs = len(mean)
        layers = []
        for index in range(3):
            weight = tensors.pop(f"{prefix}.{index}.weight")
            bias = tensors.pop(f"{prefix}.{index}.bias")
            if (weight.ndim != 2 or weight.shape[1] != inputs or not 1 <= weight.shape[0] <= 128
                    or bias.shape != (weight.shape[0],) or (index == 2 and len(bias) != cls.outputs)
                    or weight.dtype != np.float16 or bias.dtype != np.float16
                    or not np.isfinite(weight).all() or not np.isfinite(bias).all()):
                raise ValueError(f"离屏接触网络权重无效：{prefix}")
            layers.append((weight.astype(np.float32), bias.astype(np.float32)))
            inputs = len(bias)
        return cls(mean, scale, layers)


class PassiveAir(ContactHead):
    prefix = "passive"
    inputs = 9
    outputs = 3

    def predict(self, raw):
        return self._predict(features(raw.condition, raw.ticks))
