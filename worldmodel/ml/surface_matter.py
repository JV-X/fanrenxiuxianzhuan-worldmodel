"""从教师样本学习流速、地表失水、结冰和积水温度。"""

from functools import cache
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import ctypes as ct
import os
import subprocess

import numpy as np
from safetensors import SafetensorError, safe_open

from worldmodel.ml.moe_layers import SparseMoE
from worldmodel.schema.units import AIR_CELLS, DT, SURFACE_CELLS, SURFACE_CELL_M, TICK_RATE
from worldmodel.sim.stage_c_water import (
    MIN_DEPTH, _DIRECTIONS, _STREAMED_RAIN_EXPOSURE_SECONDS, _surface_grid, _surface_rain, move_water,
)

FORMAT = "s2-surface-matter-v1"
COMPACT_FORMAT = "s2-surface-matter-compact-v1"
FLOW_DIM = 4
SURFACE_DIM = 11
SURFACE_SCALE = np.array([1e-4, 1e-3, 1e-3, .1], dtype=np.float32)
_FLOW_OFFSETS = np.asarray(_DIRECTIONS)[:, ::-1]
_NATIVE_SHAPES = ((AIR_CELLS, AIR_CELLS),) * 3 + ((SURFACE_CELLS, SURFACE_CELLS),) * 3 + (
    (SURFACE_CELLS, SURFACE_CELLS, 2), (SURFACE_CELLS, SURFACE_CELLS), (SURFACE_CELLS, SURFACE_CELLS),
)


def flow_features(water, mobile, drop):
    return np.column_stack((
        np.log(np.maximum(water, MIN_DEPTH)),
        np.log(np.maximum(mobile, MIN_DEPTH)),
        np.log(np.maximum(drop, MIN_DEPTH)),
        np.log(np.maximum(drop, MIN_DEPTH) / np.maximum(mobile, MIN_DEPTH)),
    )).astype(np.float32)


def surface_features(water, base, ice, speed, soil, temp, rain, water_temp, still_speed):
    return np.column_stack((
        np.log1p(water), np.log1p(base), np.log1p(ice), np.log1p(speed), soil, temp, rain, water_temp,
        np.log1p(np.maximum(water - base, 0.)), (speed < still_speed), (water > MIN_DEPTH),
    )).astype(np.float32)


class SurfaceMatterModel:
    def __init__(self, flow, surface, flow_memory, still_speed):
        self.flow = flow
        self.surface = surface
        self.flow_memory = flow_memory
        self.still_speed = still_speed

    @classmethod
    def zero(cls):
        return cls(None, None, 1., 0.)

    @staticmethod
    def _network(data, weights, dimensions):
        if weights is None:
            return np.zeros((len(data), dimensions), dtype=np.float32)
        mean, scale, network = weights
        return SparseMoE.predict_cpu((data - mean) / scale, network)

    def _flow_prediction(self, features):
        return self._network(features, self.flow, 2)

    def _surface_prediction(self, features):
        return self._network(features, self.surface, len(SURFACE_SCALE))

    def _flow_updates(self, water, mobile, drop):
        return self._flow_prediction(flow_features(water, mobile, drop))

    def _surface_updates(self, water, base, ice, speed, soil, temp, rain, water_temp):
        features = surface_features(water, base, ice, speed, soil, temp, rain, water_temp, self.still_speed)
        return self._surface_prediction(features) * SURFACE_SCALE

    def _dry_soil_wetting(self, rain, temperature):
        dry = np.zeros_like(rain)
        return self._surface_updates(dry, dry, dry, dry, dry, temperature, rain, dry)[:, 2]

    def initialize_streamed(self, chunk):
        """新区域沿用等效淋雨时长，由学到的逐步润湿量估算初始表土含水。"""
        if not chunk.rain[1].any():
            return
        rain = _surface_rain(chunk)
        exposed = rain > 0.
        if not exposed.any():
            return
        temperature = _surface_grid(chunk.temp[1])
        step = np.clip(self._dry_soil_wetting(rain[exposed], temperature[exposed]), 0., 1.)
        # 把每步保留下来的干燥比例连乘。现有湿痕继续走原有记忆。
        ticks = round(_STREAMED_RAIN_EXPOSURE_SECONDS * TICK_RATE)
        background = 1. - np.power(1. - step, ticks)
        chunk.soil_wetness[exposed] = np.maximum(chunk.soil_wetness[exposed], background)

    def outflow(self, chunk, mobile, drop, direction):
        water = chunk.water_depth
        active = np.nonzero((direction >= 0) & (mobile > MIN_DEPTH) & (chunk.ice <= .012))
        amount = np.zeros_like(water)
        flow = chunk.water_flow
        np.multiply(flow, self.flow_memory, out=flow, where=(chunk.base_water_depth <= MIN_DEPTH)[..., None])
        if not active[0].size:
            return amount
        mobile_active = mobile[active]
        prediction = self._flow_updates(water[active], mobile_active, drop[active])
        amounts = np.clip(prediction[:, 0], 0., 1.) * mobile_active
        speeds = np.clip(prediction[:, 1], 0., 1.) * (SURFACE_CELL_M / DT)
        amount[active] = amounts
        # 位移轴来自地形选中的下坡邻居，每笔出水随后由共同账本入账。
        flow[active] += speeds[:, None] * _FLOW_OFFSETS[direction[active]]
        return amount

    def evolve(self, chunk, temperature, rain):
        water = chunk.water_depth
        base = chunk.base_water_depth
        ice = chunk.ice
        flow = chunk.water_flow
        soil = chunk.soil_wetness
        water_temp = chunk.water_temp
        active = (water > MIN_DEPTH) | (soil > 0.) | (rain > 0.)
        if active.any():
            speed = np.hypot(flow[..., 0][active], flow[..., 1][active])
            local_water = water[active]
            local_base = base[active]
            local_ice = ice[active]
            local_soil = soil[active]
            local_temperature = temperature[active]
            local_rain = rain[active]
            local_water_temp = water_temp[active]
            loss, ice_delta, soil_delta, temperature_delta = self._surface_updates(
                local_water, local_base, local_ice, speed, local_soil,
                local_temperature, local_rain, local_water_temp,
            ).T
            updated_depth = np.maximum(local_water - np.maximum(loss, 0.), local_base)
            updated_depth[updated_depth < MIN_DEPTH] = 0.
            water[active] = updated_depth
            ice_delta = np.where(local_temperature < 0., np.maximum(ice_delta, 0.),
                                 np.where(local_temperature > 0., np.minimum(ice_delta, 0.), 0.))
            ice[active] = np.clip(local_ice + ice_delta, 0., updated_depth)
            wetted = (local_rain > 0.) | (updated_depth > MIN_DEPTH)
            soil_delta = np.where(wetted, np.maximum(soil_delta, 0.), np.minimum(soil_delta, 0.))
            soil[active] = np.clip(local_soil + soil_delta, 0., 1.)
            difference = local_temperature - local_water_temp
            temperature_delta = np.clip(temperature_delta, np.minimum(difference, 0.),
                                        np.maximum(difference, 0.))
            water_temp[active] = local_water_temp + np.where(updated_depth > MIN_DEPTH, temperature_delta, 0.)
        dry = water <= MIN_DEPTH
        ice[dry] = 0.
        flow[dry] = 0.

    def move_water(self, world, ctx):
        move_water(world, ctx, outflow=self.outflow, evolve=self.evolve)

    @classmethod
    def load(cls, path: Path):
        try:
            with safe_open(str(path), framework="numpy") as source:
                metadata = source.metadata() or {}
                if "learned_rates" in metadata:
                    raise ValueError("地表模型不接受关闭学习通道")
                if metadata.get("format") == COMPACT_FORMAT:
                    return CompactSurfaceModel.load_tensors({name: source.get_tensor(name) for name in source.keys()})
                if metadata.get("format") != FORMAT:
                    raise ValueError("地表模型权重格式无效")
                width = int(metadata["width"])
                experts = int(metadata["experts"])
                if not 1 <= width <= 128 or not 2 <= experts <= 8:
                    raise ValueError("地表专家网络尺寸无效")
                data = {name: source.get_tensor(name) for name in source.keys()}
        except (KeyError, SafetensorError) as error:
            raise ValueError("地表模型权重文件不完整") from error

        def network(prefix, inputs, outputs):
            shapes = {
                "router.weight": (experts, inputs), "router.bias": (experts,),
                "encode.weight": (experts, inputs, width), "encode.bias": (experts, width),
                "hidden.weight": (experts, width, width), "hidden.bias": (experts, width),
                "decode.weight": (experts, width, outputs), "decode.bias": (experts, outputs),
                "mean": (inputs,), "scale": (inputs,),
            }
            values = {key: data.pop(f"{prefix}.{key}", None) for key in shapes}
            if any(value is None or value.shape != shapes[key] or not np.isfinite(value).all()
                   for key, value in values.items()):
                raise ValueError(f"地表模型 {prefix} 权重形状无效")
            mean, scale = values.pop("mean"), values.pop("scale")
            if (scale <= 0.).any() or any(value.dtype != np.float16 for value in values.values()):
                raise ValueError(f"地表模型 {prefix} 权重范围无效")
            return mean, scale, {key: value.astype(np.float32) for key, value in values.items()}

        flow = network("flow", FLOW_DIM, 2)
        surface = network("surface", SURFACE_DIM, len(SURFACE_SCALE))
        if data.keys() != {"flow_memory", "still_speed"}:
            raise ValueError("地表模型常量字段无效")
        memory, still_speed = float(data["flow_memory"].item()), float(data["still_speed"].item())
        if not 0. <= memory <= 1. or not np.isfinite(still_speed) or still_speed < 0.:
            raise ValueError("地表模型定标无效")
        return cls(flow, surface, memory, still_speed)


_CURVES = ("flux", "velocity", "loss", "freeze", "thaw", "dry_soil", "rain_soil", "puddle_soil", "water_temp")


class CompactSurfaceModel(SurfaceMatterModel):
    """使用从训练样本拟合的分段响应，减少整片地表逐格推理的开销。"""

    def __init__(self, curves, flow_memory, still_speed):
        super().__init__(None, None, flow_memory, still_speed)
        self.curves = curves
        self._native_surface = _compile_native_surface()
        if self._native_surface is not None:
            self._native_curves = tuple(
                tuple(np.require(part, dtype=np.float64, requirements=("C", "A")) for part in curves[name])
                for name in _CURVES
            )
            self._native_curve_table = (_NativeCurve * len(_CURVES))(*(
                _NativeCurve(_double_pointer(x), _double_pointer(y), len(x))
                for x, y in self._native_curves
            ))

    def move_water(self, world, ctx):
        if self._native_surface is None:
            return super().move_water(world, ctx)
        move_water(world, ctx, outflow=self.outflow, evolve_raw=self._evolve_native)

    def _evolve_native(self, chunk):
        fields = (chunk.temp[1], chunk.rain[1], chunk.roof[1], chunk.water_depth, chunk.base_water_depth,
                  chunk.ice, chunk.water_flow, chunk.soil_wetness, chunk.water_temp)
        writable = (chunk.water_depth, chunk.ice, chunk.water_flow, chunk.soil_wetness, chunk.water_temp)
        if all(field.flags.writeable for field in writable) and all(
            field.shape == shape and field.dtype == np.float64 and field.flags.c_contiguous and field.flags.aligned
            for field, shape in zip(fields, _NATIVE_SHAPES, strict=True)
        ):
            updated = self._native_surface(
                self._native_curve_table, _numpy_fuses_interp(), self.still_speed, MIN_DEPTH,
                SURFACE_CELLS, AIR_CELLS, *(field.ctypes.data for field in fields),
            )
            if updated:
                return
        self.evolve(chunk, _surface_grid(chunk.temp[1]), _surface_rain(chunk))

    def _curve(self, name, features):
        return np.interp(features, *self.curves[name])

    def _flow_updates(self, water, mobile, drop):
        ratio = np.log(drop / mobile)
        flux = self._curve("flux", ratio)
        velocity = self._curve("velocity", ratio) * mobile / water
        return np.column_stack((flux, velocity))

    def _dry_soil_wetting(self, rain, temperature):
        return rain * self._curve("rain_soil", rain)

    def _soil_update(self, water, soil, temp, rain, wet):
        wetted = self._dry_soil_wetting(rain, temp) + self._curve("puddle_soil", water)
        return np.where(wet, (1. - soil) * wetted, self._curve("dry_soil", temp))

    def _surface_updates(self, water, base, ice, speed, soil, temp, rain, water_temp):
        wet = water > MIN_DEPTH
        loss = self._curve("loss", temp)
        frozen = (wet & (speed < self.still_speed)) * self._curve("freeze", temp)
        thawed = self._curve("thaw", temp)
        soil_delta = self._soil_update(water, soil, temp, rain, wet | (rain > 0.))
        water_delta = wet * self._curve("water_temp", temp - water_temp)
        return np.column_stack((loss, frozen + thawed, soil_delta, water_delta))

    def evolve(self, chunk, temperature, rain):
        water = chunk.water_depth
        if water.any() or chunk.base_water_depth.any():
            wet = water > MIN_DEPTH
            steady = (wet.any() and np.min(temperature) >= 0. and not chunk.ice.any()
                      and np.array_equal(water, chunk.base_water_depth) and not np.any((water > 0.) & ~wet))
            if steady:
                self._evolve_steady_water(chunk, temperature, rain, wet)
            else:
                super().evolve(chunk, temperature, rain)
            return

        # 无积水的地表仍按学到的曲线保留雨痕和干燥速度。
        soil = chunk.soil_wetness
        wet = rain > 0.
        active = wet | (soil > 0.)
        if active.any():
            local_soil = soil[active]
            local_wet = wet[active]
            change = self._soil_update(0., local_soil, temperature[active], rain[active], local_wet)
            change = np.where(local_wet, np.maximum(change, 0.), np.minimum(change, 0.))
            soil[active] = np.clip(local_soil + change, 0., 1.)
        chunk.ice.fill(0.)
        chunk.water_flow.fill(0.)

    def _evolve_steady_water(self, chunk, temperature, rain, wet):
        # 无冰且不低于零度的源流格，蒸发不能低于基础水位，冻融后仍无冰。
        soil = chunk.soil_wetness
        active = wet | (rain > 0.) | (soil > 0.)
        soaked = wet[active] | (rain[active] > 0.)
        local_soil = soil[active]
        change = self._soil_update(chunk.water_depth[active], local_soil, temperature[active], rain[active], soaked)
        change = np.where(soaked, np.maximum(change, 0.), np.minimum(change, 0.))
        soil[active] = np.clip(local_soil + change, 0., 1.)
        water_temp = chunk.water_temp
        gap = temperature[wet] - water_temp[wet]
        water_temp[wet] += np.clip(self._curve("water_temp", gap), np.minimum(gap, 0.), np.maximum(gap, 0.))
        chunk.water_flow[~wet] = 0.

    @classmethod
    def load_tensors(cls, data):
        expected = {"flow_memory", "still_speed"} | {f"{name}.{key}" for name in _CURVES for key in ("x", "y")}
        if data.keys() != expected or any(not np.isfinite(value).all() for value in data.values()):
            raise ValueError("地表分段权重字段无效")
        curves = {}
        for name in _CURVES:
            x, y = data[f"{name}.x"], data[f"{name}.y"]
            if x.ndim != 1 or y.shape != x.shape or len(x) < 2 or np.any(np.diff(x) <= 0.):
                raise ValueError(f"地表分段网络节点无效：{name}")
            curves[name] = x, y
        memory, speed = float(data["flow_memory"].item()), float(data["still_speed"].item())
        if not 0. <= memory <= 1. or speed < 0.:
            raise ValueError("地表模型定标无效")
        return cls(curves, memory, speed)


class _NativeCurve(ct.Structure):
    _fields_ = [("inputs", ct.c_void_p), ("outputs", ct.c_void_p), ("count", ct.c_size_t)]


def _double_pointer(array):
    return array.ctypes.data


@cache
def _numpy_fuses_interp():
    # 两种浮点舍入在此样本上有可见差异，匹配本机 NumPy 构建方式。
    return np.interp(.8, (0., 3.), (1. / 7., -1. / 3.)) == .015873015873015865


@cache
def _compile_native_surface():
    # 机器上的编译器缺席时继续使用同一组曲线的 Python 实现。
    source = Path(__file__).with_name("surface_matter_native.cpp")
    try:
        bundled = os.getenv("WORLDMODEL_SURFACE_NATIVE")
        if bundled:
            library = Path(bundled)
        else:
            identity = sha256(source.read_bytes()).hexdigest()[:20]
            directory = Path.home() / ".cache" / "fanren-s2" / "surface"
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            library = directory / f"{identity}.so"
            if not library.is_file():
                with TemporaryDirectory(dir=directory) as workspace:
                    staging = Path(workspace) / library.name
                    subprocess.run(
                        [os.environ.get("CXX", "c++"), "-std=c++17", "-O3", "-ffp-contract=off",
                         "-shared", "-fPIC", str(source), "-o", str(staging)],
                        check=True, capture_output=True, timeout=20,
                    )
                    staging.replace(library)
        kernel = ct.CDLL(str(library)).s2_evolve_surface
        kernel.argtypes = [ct.POINTER(_NativeCurve), ct.c_bool, ct.c_double, ct.c_double, ct.c_int,
                           ct.c_int, *([ct.c_void_p] * 9)]
        kernel.restype = ct.c_bool
        return kernel
    except (AttributeError, OSError, subprocess.SubprocessError):
        return None
