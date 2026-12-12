"""从实体和介质状态学习运动受力，交由确定性积分器推进。"""

from dataclasses import dataclass
from math import asinh, hypot, log, log1p
from pathlib import Path

import numpy as np
from safetensors import SafetensorError, safe_open

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.units import DT, Position
from worldmodel.sim import stage_b_physics as physics

MODEL_FORMAT = "s2-stage-b-direct-v3"
EARLY_FORMATS = ("s2-stage-b-direct-v1", "s2-stage-b-direct-v2")
CHANNELS = ("grip", "air", "buoyancy", "water_drag", "water_flow")
FEATURE_COUNT = 28
EXPERTS = 6


@dataclass(frozen=True, slots=True)
class Response:
    grip: float
    air: Position
    water: Position
    flow: Position


def area_scale(entity):
    x, y, z = entity.half
    return x * y + x * z + y * z


def features(entity, surface, floor, wind, mass, immersion, *, air_normalized, medium_relative):
    material = MATERIALS[entity.material]
    ground = MATERIALS.get(floor.material, MATERIALS["soil"])
    relative = tuple(w - v for w, v in zip(wind, entity.vel, strict=True))
    speed = hypot(*relative)
    direction = tuple(abs(axis) / speed for axis in relative) if speed else (0., 0., 0.)
    coverage = entity.pos[1] - surface.height
    x, y, z = entity.half
    box_volume = 8. * x * y * z
    if air_normalized:
        extent = max(x, y, z)
        scale = area_scale(entity)
        dimensions = (log(x / extent), log(y / extent), log(z / extent))
        areas = (x * y / scale, x * z / scale, y * z / scale)
    else:
        dimensions = (log(x), log(y), log(z))
        areas = (x * y, x * z, y * z)
    water_depth = max(0., surface.water_depth)
    water_position = coverage / max(water_depth, y)
    bed_relative = coverage / (2. * y)
    depth_relative = water_depth / (2. * y)
    projected = ()
    if medium_relative:
        # 无水接触时离水底的距离没有物理意义，也不应影响空气受力。
        if immersion <= 0.:
            water_position = bed_relative = 0.
        water_position = asinh(water_position)
        bed_relative = asinh(bed_relative)
        depth_relative = log1p(depth_relative)
        # 截面来自物体的当前轮廓。通过气流会施加多大的力仍由网络输出。
        projected = (sum(axis * area for axis, area in zip(direction, reversed(areas), strict=True)),)
    return (
        material.friction, ground.friction, floor.wetness, log1p(100. * floor.ice), floor.normal[1],
        log1p(water_depth), water_position, immersion,
        log(material.density), log(mass), log(box_volume / mass),
        float(entity.kind in ("player", "character")), float(entity.material == "cloth"),
        *direction, *dimensions, log1p(speed), log1p(hypot(*entity.vel)),
        log1p(hypot(*surface.water_flow)), depth_relative, bed_relative, *areas, *projected,
    )


class StageB:
    components = ["surface_grip", "air_force", "buoyancy", "water_drag", "current_drift"]

    def __init__(self, predict, *, format_version=MODEL_FORMAT):
        self.predict = predict
        self.air_normalized = format_version != EARLY_FORMATS[0]
        self.medium_relative = format_version == MODEL_FORMAT

    def __call__(self, world, context):
        physics.step(world, context, response=self.response)

    def response(self, entity, surface, floor, wind, mass, immersion, released):
        return self.responses(((entity, surface, floor, wind, mass, immersion, released),))[0]

    def responses(self, requests):
        requests = tuple(requests)
        if not requests:
            return ()
        data = np.asarray([features(
            entity, surface, floor, wind, mass, immersion,
            air_normalized=self.air_normalized, medium_relative=self.medium_relative,
        ) for entity, surface, floor, wind, mass, immersion, _ in requests], dtype=np.float32)
        result = np.asarray(self.predict(data))
        if result.shape != (len(requests), len(CHANNELS)) or not np.isfinite(result).all():
            raise ValueError("阶段 B 模型输出无效")
        return tuple(self._response(row, entity, surface, wind, mass, immersion, released)
                     for row, (entity, surface, _, wind, mass, immersion, released)
                     in zip(np.maximum(0., result).tolist(), requests, strict=True))

    def _response(self, row, entity, surface, wind, mass, immersion, released):
        grip, aero, lift, drag, drift = row
        relative = tuple(w - v for w, v in zip(wind, entity.vel, strict=True))
        # 阻力朝介质的速度方向，单步内不超过相对速度差。
        air_strength = aero * area_scale(entity) if self.air_normalized else aero
        air_rate = 0. if released else min(1. / DT, air_strength * hypot(*relative) / mass)
        air = tuple(air_rate * value for value in relative)
        current = min(1., drift) if immersion > 0. else 0.
        flow = (current * surface.water_flow[0], 0., current * surface.water_flow[1])
        water_rate = min(1. / DT, drag * immersion)
        water = tuple(water_rate * (f - v) for f, v in zip(flow, entity.vel, strict=True))
        return Response(min(1., grip), air, (water[0], water[1] + lift * immersion, water[2]), flow)

    @classmethod
    def load(cls, filename: Path):
        from worldmodel.ml.moe_layers import SparseMoE

        try:
            with safe_open(str(filename), framework="numpy") as checkpoint:
                meta = checkpoint.metadata() or {}
                if meta.get("format") not in (MODEL_FORMAT, *EARLY_FORMATS):
                    raise ValueError("阶段 B 权重格式无效")
                width = int(meta["width"])
                saved = {key: checkpoint.get_tensor(key) for key in checkpoint.keys()}
        except (KeyError, SafetensorError) as error:
            raise ValueError("阶段 B 权重不完整") from error
        outputs = len(CHANNELS)
        inputs = FEATURE_COUNT if meta["format"] == MODEL_FORMAT else 27
        shapes = {
            "router.weight": (EXPERTS, inputs), "router.bias": (EXPERTS,),
            "encode.weight": (EXPERTS, inputs, width), "encode.bias": (EXPERTS, width),
            "hidden.weight": (EXPERTS, width, width), "hidden.bias": (EXPERTS, width),
            "decode.weight": (EXPERTS, width, outputs), "decode.bias": (EXPERTS, outputs),
            "input_mean": (inputs,), "input_scale": (inputs,), "output_scale": (outputs,),
        }
        if not 8 <= width <= 256 or saved.keys() != shapes.keys() or any(
            saved[key].shape != shape or not np.isfinite(saved[key]).all() for key, shape in shapes.items()
        ):
            raise ValueError("阶段 B 权重结构无效")
        mean, scale, out_scale = (saved.pop(key).astype(np.float32) for key in
                                  ("input_mean", "input_scale", "output_scale"))
        if (scale <= 0.).any() or (out_scale <= 0.).any():
            raise ValueError("阶段 B 的标准化参数无效")
        if any(matrix.dtype != np.float16 for matrix in saved.values()):
            raise ValueError("阶段 B 网络权重需要为 FP16")
        weights = {key: matrix.astype(np.float32) for key, matrix in saved.items()}

        def predict(data):
            normalized = (data - mean) / scale
            if len(normalized) == 1:
                raw = _predict_single(normalized[0], weights)[None, :]
            else:
                raw = SparseMoE.predict_cpu(normalized, weights)
            return decode(raw, out_scale)

        return cls(predict, format_version=meta["format"])


def _predict_single(features, weights):
    logits = weights["router.weight"] @ features + weights["router.bias"]
    first, second = np.argpartition(-logits, kth=1)[:2]
    gates = np.exp(logits[[first, second]] - max(logits[first], logits[second]))
    gates /= gates.sum()
    result = np.zeros_like(weights["decode.bias"][first])
    for expert, gate in zip((first, second), gates, strict=True):
        values = features
        for layer in ("encode", "hidden"):
            values = values @ weights[f"{layer}.weight"][expert] + weights[f"{layer}.bias"][expert]
            values /= 1. + np.exp(-np.clip(values, -80., 80.))
        output = values @ weights["decode.weight"][expert] + weights["decode.bias"][expert]
        result += gate * output
    return result


def decode(raw, scale):
    return np.expm1(np.clip(raw, 0., 9.)) * scale
