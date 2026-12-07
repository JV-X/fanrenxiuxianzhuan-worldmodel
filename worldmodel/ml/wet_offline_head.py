"""物件在无雨池水中静置时的换热、含水和表面冰。"""

import numpy as np

from worldmodel.ml.timeskip_passive import ContactHead
from worldmodel.schema.units import TICK_RATE


def features(raw, water_end):
    state, condition = raw.state, raw.condition
    return np.column_stack((
        state[:, 0], state[:, 1], state[:, 5], np.log1p(raw.ticks / TICK_RATE),
        condition[:, :4], condition[:, 5:7], np.log1p(condition[:, 7:9]), condition[:, 10], water_end,
    )).astype(np.float32)


def safe_immersion(raw, water_end=None):
    state, condition = raw.state, raw.condition
    temperatures = [state[:, 0], condition[:, 0], condition[:, 0] + condition[:, 10], condition[:, 6]]
    if water_end is not None:
        temperatures.append(water_end)
    peak = np.maximum.reduce(temperatures)
    ignition = condition[:, 9]
    return ((condition[:, 5] > 0.) & (condition[:, 4] == 0.) & (state[:, 7] < .5)
            & ((ignition <= 0.) | (peak < ignition)))


def immersion_delta(state, condition, water_end, prediction, xp, *, training=False):
    # 只能向已观测或已预测的温度范围内移动，混合比例由模型预测。
    scores = prediction[:, :4]
    weights = xp.exp(scores - xp.max(scores, axis=1, keepdims=True))
    weights = weights / xp.sum(weights, axis=1, keepdims=True)
    anchors = xp.stack((state[:, 0], condition[:, 0], condition[:, 0] + condition[:, 10], water_end), axis=1)
    thermal = xp.sum(weights * anchors, axis=1) - state[:, 0]
    gain = xp.clip(prediction[:, 4], 0., 1.)
    if training:
        gain = prediction[:, 4] + xp.stop_gradient(gain - prediction[:, 4])
    return xp.stack((thermal, gain * (1. - state[:, 1]), .02 * prediction[:, 5]), axis=1)


class ImmersedContact(ContactHead):
    prefix = "wet"
    inputs = 14
    outputs = 6

    def predict(self, raw, water_end):
        return self._predict(features(raw, water_end))
