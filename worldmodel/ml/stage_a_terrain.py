"""从方向地形和障碍物的几何观测学习风场的空间分类。"""

from math import cos, sin, tau

import numpy as np

from worldmodel.schema.units import AIR_LEVEL_HEIGHTS
from worldmodel.sim.environment_geometry import SHAPE, TERRAIN_SAMPLES, _flow_samples

INPUTS = 23
FLOW_CLASSES = np.array([.2, 1., 1.35])
DRIFT_CLASSES = np.array([-1., 0., 1.])


def features(grid, direction):
    x, y, z = np.moveaxis(grid.points, -1, 0)
    angle = direction * tau / 24
    normal = cos(angle), sin(angle)
    ground = y[1] - AIR_LEVEL_HEIGHTS[1]
    out = np.zeros((*SHAPE, INPUTS), dtype=np.float32)
    out[..., 0] = np.arange(SHAPE[0])[:, None, None]
    if grid.relief > 0.:
        upstream, banks = _flow_samples(normal)
        elevation = grid.terrain(upstream, ground)
        ahead, left, right = grid.terrain(banks, ground)
        out[..., 1:9] = np.moveaxis(elevation[:, None, ...] - y, 0, -1)
        out[..., 9] = ahead - y
        out[..., 10] = left - y
        out[..., 11] = right - y
        out[..., 12] = (np.maximum(0., elevation - ground) / TERRAIN_SAMPLES).max(axis=0)
    else:
        out[..., 1:12] = -y[..., None] + ground[None, ..., None]
    out[..., 13:17] = -100.
    out[..., 17:19] = 200.
    out[..., 19:21] = .0
    out[..., 21:23] = 200.
    ux, uz = normal
    for _, (cx, cy, cz), (hx, hy, hz) in grid.blockers:
        parallel = (x - cx) * ux + (z - cz) * uz
        lateral = -(x - cx) * uz + (z - cz) * ux
        length, width = hx * abs(ux) + hz * abs(uz), hx * abs(uz) + hz * abs(ux)
        extent = np.minimum(hy - abs(y - cy), width - abs(lateral))
        normalizer = max(1., hy)
        flow = (
            np.minimum(extent, parallel - length), (parallel - length) / normalizer,
            np.where(lateral < 0., np.minimum(extent, -parallel - length), -100.),
            np.where(lateral >= 0., np.minimum(extent, -parallel - length), -100.),
        )
        for i, value in enumerate(flow, 13):
            np.maximum(out[..., i], value, out=out[..., i])
        beside = (hy >= abs(y - cy)) & (length >= abs(parallel))
        ratio = length / max(width, 1e-6)
        for side, distance in enumerate((lateral - width, -lateral - width)):
            closer = beside & (distance > 0) & (distance < out[..., 17 + side])
            out[..., 17 + side] = np.where(closer, distance, out[..., 17 + side])
            out[..., 19 + side] = np.where(closer, ratio, out[..., 19 + side])
            out[..., 21 + side] = np.where(
                beside & (distance > 0.),
                np.minimum(out[..., 21 + side], distance / max(ratio, 1e-6)),
                out[..., 21 + side],
            )
    return out


class TerrainWind:
    def __init__(self, flow, drift, *, native=None):
        self.flow = flow
        self.drift = drift
        self.native = native

    def predict(self, geometry, grid, direction):
        if not grid.blockers and grid.relief <= 2.:
            return 1., 0.
        key = ("learned-wind", self, direction)
        if key not in grid.effects:
            if self.native is None:
                inputs = features(grid, direction).reshape(-1, INPUTS)
                flow, drift = self.flow(inputs), self.drift(inputs)
            else:
                inputs = self.native.terrain_features(grid, direction).reshape(-1, INPUTS)
                flow, drift = self.native.classify_terrain(inputs, self.flow, self.drift)
            grid.effects[key] = (
                FLOW_CLASSES[flow].reshape(SHAPE),
                DRIFT_CLASSES[drift].reshape(SHAPE),
            )
        return grid.effects[key]


class Tree:
    def __init__(self, rules):
        if rules.ndim != 2 or rules.shape[1] != 5 or not len(rules) or not np.isfinite(rules).all():
            raise ValueError("地形风分类权重格式错误")
        for index, (field, threshold, left, right, kind) in enumerate(rules):
            if field == -1:
                if kind not in (0, 1, 2):
                    raise ValueError("无效的地形风分类")
            elif not (field == int(field) and 0 <= field < INPUTS and
                      left == int(left) and right == int(right) and index < left < len(rules)
                      and index < right < len(rules)):
                raise ValueError("无效的地形风分类分支")
        self.rules = rules.copy()
        self.rules.flags.writeable = False

    def __call__(self, values):
        rows = np.zeros(len(values), dtype=np.int32)
        result = np.empty(len(values), dtype=np.int8)
        indexes = np.arange(len(values))
        while len(indexes):
            branch = self.rules[rows[indexes]]
            split = branch[:, 0] >= 0
            result[indexes[~split]] = branch[~split, 4]
            indexes = indexes[split]
            branch = branch[split]
            under = values[indexes, branch[:, 0].astype(int)] <= branch[:, 1]
            rows[indexes] = np.where(under, branch[:, 2], branch[:, 3])
        return result
