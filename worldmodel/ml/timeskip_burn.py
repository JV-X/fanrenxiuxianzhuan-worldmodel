"""预测已稳定燃烧的干燥物件距离烧尽还有多久。"""

import numpy as np

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import TICK_RATE


MATERIALS_TRAINED = ("dry_wood", "live_wood", "cloth")
IGNITIONS = np.array([MATERIALS[name].ignition for name in MATERIALS_TRAINED])
SCALE = np.array([30., 15., 1., 1., .12, 1., 650., 320.])
CLOCK_INPUTS = 22
TRAJECTORY_INPUTS = CLOCK_INPUTS * 7
TRAJECTORY_FIELDS = (0, 2, 4, 3, 6)


def features(state, condition):
    return np.column_stack((condition[:, (0, 3, 1, 2)], state[:, (1, 2, 0)], condition[:, 9]))


def clock_basis(observations, fuel):
    x = observations / SCALE
    fire_gap = 1. - x[:, 5]
    materials = (observations[:, 7, None] == IGNITIONS).astype(float)
    return np.column_stack((
        np.ones(len(fuel)), fuel, x[:, 7], fire_gap, x[:, 2], x[:, 4], x[:, 6], x[:, 0], x[:, 1],
        fuel * fuel, fire_gap**2, materials * fuel[:, None], materials * fire_gap[:, None],
        materials * fire_gap[:, None]**2, fuel * fire_gap, x[:, 6] * fire_gap,
    ))


def trajectory_basis(observations, fuel, elapsed):
    basis = clock_basis(observations, fuel)
    t = elapsed / (TICK_RATE * 50.)
    root = np.sqrt(t)
    short = np.exp(-elapsed / 20.)
    temporal = np.column_stack((t, root, t**2, root**3, short, short**2))
    return np.concatenate((basis, (basis[:, :, None] * temporal[:, None, :]).reshape(len(fuel), -1)), axis=1)


class SteadyBurn:
    def __init__(self, clock, trajectory):
        if clock.shape != (CLOCK_INPUTS,) or trajectory.shape != (TRAJECTORY_INPUTS, len(TRAJECTORY_FIELDS)) or (
            not np.isfinite(clock).all() or not np.isfinite(trajectory).all()
        ):
            raise ValueError("离屏燃烧时序权重无效")
        self.clock = clock
        self.trajectory = trajectory
        self.parameters = clock.size + trajectory.size

    @classmethod
    def load_tensors(cls, tensors):
        return cls(tensors.pop("burn.clock"), tensors.pop("burn.trajectory"))

    def remaining_ticks(self, observed, fuel):
        return clock_basis(observed, fuel) @ self.clock

    def apply(self, result, raw):
        state, condition, ticks = raw.state, raw.condition, raw.ticks
        stable = (
            (state[:, 7] >= .5) & (state[:, 2] >= .75) & (state[:, 4] > 0.) &
            (state[:, 0] >= condition[:, 9] + 90. * state[:, 1] + 24.) &
            (condition[:, 4] == 0.) & (condition[:, 5] == 0.) & np.isin(condition[:, 9], IGNITIONS)
        )
        if not stable.any():
            return
        prior, context, elapsed = state[stable], condition[stable], ticks[stable]
        observations = features(prior, context)
        remaining = np.rint(self.remaining_ticks(observations, prior[:, 4])) - elapsed
        reached_end = remaining <= 0.
        learned = trajectory_basis(observations, prior[:, 4], elapsed) @ self.trajectory
        learned[:, 0] = np.clip(learned[:, 0], -100., 1200.)
        learned[:, 1] = np.clip(learned[:, 1], 0., 1.)

        # 用训练出来的同一时长预测反查燃料，避免两段快进之间凭空增加剩余时间。
        future = observations.copy()
        future[:, 0] += context[:, 10]
        future[:, 5:7] = learned[:, (1, 0)]
        low, high = np.zeros(len(prior)), prior[:, 4].copy()
        for _ in range(17):
            middle = (low + high) * .5
            still_short = self.remaining_ticks(future, middle) < remaining - .5
            low = np.where(still_short, middle, low)
            high = np.where(still_short, high, middle)
        learned[:, 2] = np.clip((low + high) * .5, 1e-6, prior[:, 4])
        learned[:, 3] = np.clip(learned[:, 3], prior[:, 3], 1.)
        learned[:, 4] = np.clip(learned[:, 4], 0., prior[:, 6])
        predicted = result[stable]
        predicted[:, TRAJECTORY_FIELDS] = learned
        predicted[reached_end, 4] = predicted[reached_end, 2] = 0.
        predicted[:, 7] = ~reached_end
        result[stable] = predicted
