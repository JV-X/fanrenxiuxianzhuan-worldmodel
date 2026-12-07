"""用学习到的火线与热传递替换阶段 C 的相应步骤。"""

from collections import defaultdict
from math import ceil, floor, hypot
from pathlib import Path

import numpy as np

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Event
from worldmodel.schema.units import AIR_CELL_M, CHUNK_SIZE_M, SURFACE_CELL_M, chunk_at
from worldmodel.schema.world_state import air_layer
from worldmodel.sim.geometry import box_contact, line_blocked
from worldmodel.sim.stage_c_electric import touching

MODEL_FORMAT = "s2-heat-transfer-v1"
FIRE_INPUTS = 10
FIRE_SPATIAL_INPUTS = 18
CONDUCT_INPUTS = 8
WIDTH = 48
EXPERTS = 6
# 求值窗口按游戏空间网格定义。够不够远、雨水衰减多少由网络预测。
FIRE_SEARCH_M = 4 * AIR_CELL_M
FIRE_PROBE_SPACING_M = 1.5
FIRE_PATH_CONTEXT = 7
FIRE_PATH_SAMPLES = ceil(FIRE_SEARCH_M / FIRE_PROBE_SPACING_M) - 1
FIRE_COLUMN_COUNT = FIRE_PATH_CONTEXT + 4 * FIRE_PATH_SAMPLES


def _sample_path(world, x, y, z):
    chunk, row, col = world.surface_cell(x, z)
    ground, _ = chunk.ground(x, z)
    clearance = y - ground
    depth = wetness = rain = 0.
    for peer, r, c, weight in world._field_samples(chunk, row, col, x, z, SURFACE_CELL_M):
        depth += weight * peer.water_depth[r, c]
        wetness += weight * peer.soil_wetness[r, c]
    layer = air_layer(clearance)
    row = floor((z - chunk.coord[1] * CHUNK_SIZE_M) / AIR_CELL_M)
    col = floor((x - chunk.coord[0] * CHUNK_SIZE_M) / AIR_CELL_M)
    for peer, r, c, weight in world._field_samples(chunk, row, col, x, z, AIR_CELL_M, allow_passive=False):
        rain += weight * peer.rain[layer, r, c]
    return depth, wetness, clearance, rain


def fire_features(world, source, target, air, rain, *, spatial=False):
    offset = tuple(b - a for a, b in zip(source.pos, target.pos, strict=True))
    distance = hypot(*offset)
    wind_along = sum(a * b for a, b in zip(offset, air.wind, strict=True)) / max(distance, 1e-6)
    # 路径观测按地面采样分辨率获得，不推导传播距离或预计算热损失。
    samples = max(2, ceil(distance / (SURFACE_CELL_M / 4)))
    rain_samples = [rain]
    path = []
    for index in range(1, samples):
        t = index / samples
        row = _sample_path(
            world, *(value + t * delta for value, delta in zip(source.pos, offset, strict=True)),
        )
        path.append(row)
        rain_samples.append(row[3])
    deepest = max(path, key=lambda row: (row[0], -row[2]))
    wettest = max(path, key=lambda row: (row[1], -row[2]))
    lowest = min(path, key=lambda row: row[2])
    base = (
        distance, wind_along, hypot(*air.wind), source.fire_intensity,
        rain, sum(rain_samples) / len(rain_samples), max(rain_samples),
        deepest[0], wettest[1], lowest[2],
    )
    if not spatial:
        return base
    # 保留发生在同一采样位置的水深、湿度和高度，以及整段与中央观测。
    return (*base, deepest[2], wettest[2], lowest[0], lowest[1],
            sum(row[0] for row in path) / len(path), sum(row[1] for row in path) / len(path),
            path[len(path) // 2][0], path[len(path) // 2][1])


def pointwise_fire_features(world, source, target, air, rain):
    offset = tuple(b - a for a, b in zip(source.pos, target.pos, strict=True))
    distance = hypot(*offset)
    wind_along = sum(a * b for a, b in zip(offset, air.wind, strict=True)) / max(distance, 1e-6)
    steps = min(FIRE_PATH_SAMPLES + 1, max(1, ceil(distance / FIRE_PROBE_SPACING_M)))
    path = np.zeros((FIRE_PATH_SAMPLES, 4), dtype=np.float32)
    rain_samples = [rain]
    for index in range(1, steps):
        station = tuple(value + index / steps * delta for value, delta in zip(source.pos, offset, strict=True))
        depth, wetness, clearance, path_rain = _sample_path(world, *station)
        path[index - 1] = depth, wetness, clearance, 1.
        rain_samples.append(path_rain)
    return (
        distance, wind_along, hypot(*air.wind), source.fire_intensity,
        rain, sum(rain_samples) / len(rain_samples), max(rain_samples),
        *path.ravel(),
    )


def _path_prediction(open_prediction, obstruction_prediction, inputs):
    heat = open_prediction(inputs[:, :FIRE_PATH_CONTEXT])
    points = inputs[:, FIRE_PATH_CONTEXT:].reshape(len(inputs), FIRE_PATH_SAMPLES, 4)
    valid = (points[:, :, 3] > 0.) & (heat > 0.)
    if valid.any():
        blocked = np.zeros(valid.shape, dtype=bool)
        blocked[valid] = obstruction_prediction(points[valid, :3])[:, 0]
        heat[blocked.any(axis=1)] = 0.
    return heat


def conduct_features(source, target):
    material = MATERIALS[target.material]
    return (
        source.temp, target.temp, source.temp - target.temp,
        MATERIALS[source.material].conductivity, material.conductivity,
        float(material.ignition is not None),
        float(target.material == "flesh" or target.kind == "character"), target.health,
    )


def _conduct_context(features):
    # 两个量描述受热端：当前材质是否可燃、是否为可受伤角色。
    return (features[:, (5, 5, 6)] > 0.).astype(np.intp)


def _conduct_support(features, fitted):
    groups = _conduct_context(features)
    minima = fitted[groups, np.arange(fitted.shape[1])]
    active = features[:, :1] > minima
    active[:, :2] &= features[:, 2:3] > 0.
    return active


def _visible(world, source, target, blockers):
    offset = tuple(b - a for a, b in zip(source.pos, target.pos, strict=True))
    if hypot(*offset) > FIRE_SEARCH_M:
        return False
    if line_blocked(world, source.pos, target.pos, ignore=(source.id, target.id)):
        return False
    return not any(
        blocker.id != target.id and box_contact(source.pos, offset, blocker.pos, blocker.half) is not None
        for blocker in blockers
    )


def _fully_submerged(world, entity):
    x, y, z = entity.pos
    surface = world.surface(x, z)
    return surface.water_depth > 0. and y + entity.half[1] <= surface.height + surface.water_depth


def _outputs(operator, rows, size):
    output = np.asarray(operator(np.asarray(rows, dtype=np.float32)))
    if output.shape != (len(rows), size) or not np.isfinite(output).all():
        raise ValueError("热传递模型返回了无效数据")
    return np.maximum(output, 0.)


class HeatTransfer:
    def __init__(self, fire, conduct, *, spatial=False, pointwise=False):
        self.fire = fire
        self.conduction = conduct
        self.spatial = spatial
        self.pointwise = pointwise

    @classmethod
    def load(cls, directory: Path):
        fire, inputs = _load_network(
            directory / "fire.safetensors", (FIRE_INPUTS, FIRE_SPATIAL_INPUTS, FIRE_PATH_CONTEXT), 1,
        )
        conduct, _ = _load_network(directory / "conduct.safetensors", (CONDUCT_INPUTS,), 3)
        if inputs == FIRE_PATH_CONTEXT:
            obstruction, _ = _load_network(directory / "fire-obstructions.safetensors", (3, 6), 1, classify=True)

            def predict(features):
                return _path_prediction(fire, obstruction, features)

            return cls(predict, conduct, pointwise=True)
        return cls(fire, conduct, spatial=inputs == FIRE_SPATIAL_INPUTS)

    def _fire_features(self, world, source, target, contact):
        if self.pointwise:
            return pointwise_fire_features(world, source, target, contact.air, contact.rain)
        return fire_features(world, source, target, contact.air, contact.rain, spatial=self.spatial)

    def spread(self, world, entities, contacts, doses, ctx):
        from worldmodel.schema.ledger import Crossing

        rows, pairs = [], []
        offline = ctx.records.offscreen if ctx.records is not None else {}
        for source in entities:
            if not source.burning or source.fire_intensity <= 0. or contacts[source.id].immersion >= 1.:
                continue
            region = chunk_at(source.pos[0], source.pos[2])
            contact = contacts[source.id]
            neighbors = [
                (coord, entry) for coord, entry in offline.items()
                if max(abs(region[0] - coord[0]), abs(region[1] - coord[1])) <= 1
            ]
            blockers = tuple(
                entity for _, entry in neighbors for entity in entry.entities.values()
                if entity.static and entity.solid and entity.integrity > 0.
            )
            for target in entities:
                if (target is source or target.integrity <= 0. or contacts[target.id].immersion >= 1.
                        or not _visible(world, source, target, blockers)):
                    continue
                pairs.append((source, target, region, chunk_at(target.pos[0], target.pos[2]), True))
                rows.append(self._fire_features(world, source, target, contact))
            for coord, entry in neighbors:
                for target in entry.entities.values():
                    if (target.integrity <= 0. or not _visible(world, source, target, blockers)
                            or _fully_submerged(world, target)):
                        continue
                    pairs.append((source, target, region, coord, False))
                    rows.append(self._fire_features(world, source, target, contact))
        if not rows:
            return
        for (source, target, region, target_region, active), (value,) in zip(
            pairs, _outputs(self.fire, rows, 1), strict=True,
        ):
            if value <= 0.:
                continue
            dose = float(value)
            if active:
                doses[target.id].append(dose)
            if ctx.records is not None and region != target_region:
                ctx.records.record_crossing(Crossing(
                    world.tick, "heat", region, target_region, target.pos, dose, source.id, target.id,
                ))

    def conduct(self, world, entities, doses, ctx):
        rows, pairs = [], []
        for source in entities:
            if source.material != "metal" or source.integrity <= 0.:
                continue
            for target in entities:
                if target is source or target.integrity <= 0. or not touching(source, target):
                    continue
                pairs.append((source, target))
                rows.append(conduct_features(source, target))
        if not rows:
            return
        losses = defaultdict(float)
        for (source, target), (transfer, loss, damage) in zip(
            pairs, _outputs(self.conduction, rows, 3), strict=True,
        ):
            if source.temp > target.temp and transfer > 0.:
                doses[target.id].append(float(transfer))
                losses[source.id] += float(loss)
            if target.material == "flesh" or target.kind == "character":
                damage = min(target.health, float(damage))
                if damage > 0.:
                    target.health -= damage
                    ctx.drafts.append(Event(
                        world.tick, "scald", source.id, target.id, target.pos,
                        min(1., damage / 10.), 12,
                    ))
        for entity_id, loss in losses.items():
            entity = world.entities[entity_id]
            entity.temp = max(-100., entity.temp - loss)


def _decode(raw, scale, *, using, linear=False):
    half = raw.shape[1] // 2
    magnitude = raw[:, :half]
    values = using.maximum(magnitude, 0.) if linear else using.expm1(using.clip(magnitude, 0., 6.))
    return using.where(raw[:, half:] > 0., values * scale, 0.)


def _decode_conduct(raw, features, target_scale, support):
    magnitude = np.maximum(raw[:, :len(target_scale)], 0.) * target_scale
    return np.where(_conduct_support(features, support), magnitude, 0.)


def _obstruction_basis(features, fitted):
    center, scale = fitted
    return np.concatenate((features, np.tanh((features - center) / scale)), axis=1)


def _load_network(path, input_options, outputs, *, classify=False):
    import mlx.core as mx
    from mlx.utils import tree_flatten
    from safetensors import SafetensorError, safe_open

    from worldmodel.ml.moe_layers import SparseMoE

    try:
        with safe_open(str(path), framework="numpy") as sf:
            meta = sf.metadata() or {}
            if meta.get("format") != MODEL_FORMAT:
                raise ValueError("热传递权重格式不支持")
            width = int(meta["width"])
            inputs = int(meta["inputs"])
            encoding = meta.get("encoding", "log")
            if encoding not in ("linear", "log"):
                raise ValueError("热传递输出编码无效")
            if not 8 <= width <= 256 or inputs not in input_options or int(meta["outputs"]) != outputs:
                raise ValueError("热传递权重结构无效")
            saved = {key: sf.get_tensor(key) for key in sf.keys()}
            mean, scale, target_scale = (saved.pop(name) for name in ("mean", "scale", "target_scale"))
            support = saved.pop("support", None)
            basis = saved.pop("input_basis", None)
    except (SafetensorError, KeyError) as error:
        raise ValueError("无法读取热传递权重") from error

    if (mean.shape != (inputs,) or scale.shape != (inputs,) or target_scale.shape != (outputs,)
            or any(not np.isfinite(value).all() for value in (mean, scale, target_scale))
            or np.any(scale <= 0.) or np.any(target_scale <= 0.)):
        raise ValueError("热传递模型的标准化参数无效")
    if support is not None and (
        inputs != CONDUCT_INPUTS or outputs != 3 or support.shape != (2, outputs)
        or np.isnan(support).any() or np.isneginf(support).any()
    ):
        raise ValueError("导热的学习触发参数无效")
    if basis is not None and (
        not classify or inputs != 6 or basis.shape != (2, 3)
        or not np.isfinite(basis).all() or np.any(basis[1] <= 0.)
    ):
        raise ValueError("火线路径观测的归一化参数无效")
    with mx.stream(mx.cpu):
        dimensions = outputs if support is not None else 2 * outputs
        network = SparseMoE(inputs, dimensions, width=width, experts=EXPERTS)
        spec = dict(tree_flatten(network.parameters()))
    if saved.keys() != spec.keys() or any(
        values.shape != spec[name].shape or values.dtype != np.float16 or not np.isfinite(values).all()
        for name, values in saved.items()
    ):
        raise ValueError("热传递模型的网络权重无效")
    weights = {key: value.astype(np.float32) for key, value in saved.items()}

    def predict(features):
        data = _obstruction_basis(features, basis) if basis is not None else features
        raw = SparseMoE.predict_cpu((data - mean) / scale, weights)
        if classify:
            return raw[:, outputs:] > 0.
        if support is not None:
            return _decode_conduct(raw, features, target_scale, support)
        return _decode(raw, target_scale, using=np, linear=encoding == "linear")

    return predict, inputs
