"""环境场直接学习与确定性世界步边界。"""

from math import atan2, cos, dist, hypot, sin, tau
import os
from pathlib import Path

import numpy as np

from worldmodel.schema.units import AIR_CELLS, AIR_LEVEL_HEIGHTS, DT, SURFACE_CELLS
from worldmodel.sim import stage_a_environment as reference
from worldmodel.sim.environment_geometry import OPEN_AIR

FORMAT = "s2-environment-fields-v2"
FIELD_NAMES = ("temp", "rain", "storm", "light", "humidity", "fog", "wind_along", "wind_cross", "wind_up")
LEARNED_FIELDS = (0, 4, 5, 6, 7, 8)
INPUTS = 18
SCALES = np.array([20., 1., 1., 1., .01, .012, 25., 1., 3.], dtype=np.float32)
FIELD_SHAPE = (len(AIR_LEVEL_HEIGHTS), AIR_CELLS, AIR_CELLS)
LAYER = np.arange(len(AIR_LEVEL_HEIGHTS), dtype=np.float32)[:, None, None]


def _geometry_inputs(world, geometry, coord, regional_wind, terrain):
    grid = geometry.grids[coord]
    middle = AIR_CELLS // 2
    sample = regional_wind if regional_wind.ndim == 1 else regional_wind[middle, middle]
    bearing = atan2(sample[2], sample[0])
    direction = round(24 * bearing / tau) % 24
    tilt = round(min(24., hypot(sample[0], sample[2]) * .6) / 2) * 2
    if terrain is None:
        return (*geometry.at(world, coord, direction, tilt), bearing)
    cover = _roof_cover(world, geometry, grid, direction, tilt)
    flow, drift = terrain.predict(geometry, grid, direction)
    return cover, flow, drift, bearing


def _roof_cover(world, geometry, grid, direction, tilt):
    if not grid.blockers and grid.relief <= 2.:
        return OPEN_AIR[0]
    exact = grid.effects.get((direction, tilt))
    if exact is not None:
        return exact[0]
    key = ("roof", direction, tilt)
    cover = grid.effects.get(key)
    if cover is None:
        direct = grid.effects.get("direct")
        if direct is None:
            direct = grid.effects["direct"] = geometry._roof_ray(world, grid, (0., 24., 0.))
        angle = direction * tau / 24
        tilted = geometry._roof_ray(world, grid, (-tilt * cos(angle), 24., -tilt * sin(angle))) if tilt else direct
        cover = .5 * (direct.astype(float) + tilted)
        grid.effects[key] = cover
    return cover


def _water_observations(chunk):
    cells = SURFACE_CELLS // AIR_CELLS
    water = chunk.water_depth
    if not water.any():
        return 0., 0.
    depth = water.reshape(AIR_CELLS, cells, AIR_CELLS, cells).max(axis=(1, 3))
    nearby = depth.copy()
    for dest, donor in ((nearby[1:], depth[:-1]), (nearby[:-1], depth[1:]),
                        (nearby[:, 1:], depth[:, :-1]), (nearby[:, :-1], depth[:, 1:])):
        np.maximum(dest, donor, out=dest)
    return depth, nearby


def _fill_fields(out, world, geometry, coord, chunk, sun, warmth, terrain):
    grid = geometry.grids[coord]
    rain, storm, regional = reference._weather_fields(world, coord)
    regional = reference._regional_wind(regional, grid.regional_flow)
    cover, flow, drift, bearing = _geometry_inputs(world, geometry, coord, regional, terrain)
    x, y, z = np.moveaxis(regional, -1, 0)
    planar = np.hypot(x, z)
    depth, nearby = _water_observations(chunk)
    values = (chunk.base_temp, chunk.base_humidity, warmth, sun, grid.points[..., 1],
              LAYER, rain, storm, cover, depth, nearby, chunk.humidity, chunk.fog,
              planar, y, flow, drift, np.sin(grid.gust_phase + world.tick * DT * .09))
    for index, data in enumerate(values):
        out[..., index] = data
    return rain, storm, regional, cover, bearing


def _write_weather(chunk, temp, rain, storm, light, state):
    prescribed_rain, prescribed_storm, _, cover, _ = state
    chunk.roof[:] = cover
    np.clip(temp, -100., 100., out=chunk.temp)
    if np.isscalar(prescribed_rain) and prescribed_rain == 0.:
        chunk.rain.fill(0.)
    else:
        np.clip(rain, 0., prescribed_rain, out=chunk.rain)
        np.copyto(chunk.rain, 0., where=cover >= 1.)
    if np.isscalar(prescribed_storm) and prescribed_storm == 0.:
        chunk.storm.fill(0.)
    else:
        np.clip(storm, 0., prescribed_storm, out=chunk.storm)
    np.minimum(light, 1., out=chunk.light)
    np.copyto(chunk.light, .05, where=light <= np.float32(.05))


def _project_moisture(humidity, fog, humidity_delta, fog_delta):
    np.add(humidity, humidity_delta, out=humidity)
    np.clip(humidity, 0., 1., out=humidity)
    # 规格书明确规定湿度超过 0.75 才能生成雾。已有雾可经过干燥格并消散。
    fog_delta = np.where(humidity > .75, fog_delta, np.minimum(fog_delta, 0.))
    np.add(fog, fog_delta, out=fog)
    np.clip(fog, 0., 1., out=fog)
    np.copyto(fog, 0., where=fog < 1e-8)


def _project_wind(wind, regional, along, cross, up):
    east, vertical, north = np.moveaxis(regional, -1, 0)
    speed = np.hypot(east, north)
    normal = np.divide(1., speed, out=np.zeros_like(speed), where=speed > 0.)
    vx, vz = east * normal, north * normal
    wind[..., 0] = vx * along - vz * cross
    wind[..., 2] = vz * along + vx * cross
    wind[..., 1] = np.where((speed > 0.) | (vertical != 0.), up, 0.)
    squared = np.einsum("...i,...i->...", wind, wind)
    peaks = np.sqrt(squared.max(axis=(-3, -2, -1), keepdims=True))
    limited = peaks > reference.WIND_LIMIT
    if limited.any():
        np.sqrt(squared, out=squared)
        scale = reference.WIND_LIMIT / np.maximum(reference.WIND_LIMIT, squared)
        np.multiply(wind, scale[..., None], out=wind, where=limited[..., None])
    return peaks.ravel()


def _write_fields(chunks, output, states):
    fields = np.moveaxis(output, -1, 0)
    if len(chunks) == 1:
        chunk, = chunks
        state, = states
        temp, rain, storm, light, humidity, fog, along, cross, up = fields[:, 0]
        _write_weather(chunk, temp, rain, storm, light, state)
        _project_moisture(chunk.humidity, chunk.fog, humidity, fog)
        peak, = _project_wind(chunk.wind, state[2], along, cross, up)
        return bool(peak > .5 and chunk.fog.any())

    # 让全窗口的每个通道连续存放，再批量计算湿度、雾和三维风。
    temp, rain, storm, light, humidity, fog, along, cross, up = np.ascontiguousarray(fields)
    current_humidity = np.stack([chunk.humidity for chunk in chunks])
    current_fog = np.stack([chunk.fog for chunk in chunks])
    _project_moisture(current_humidity, current_fog, humidity, fog)
    regional = np.stack([np.broadcast_to(state[2], (AIR_CELLS, AIR_CELLS, 3)) for state in states])[:, None]
    wind = np.empty((*temp.shape, 3), dtype=chunks[0].wind.dtype)
    peaks = _project_wind(wind, regional, along, cross, up)
    for i, (chunk, state) in enumerate(zip(chunks, states, strict=True)):
        _write_weather(chunk, temp[i], rain[i], storm[i], light[i], state)
        chunk.humidity[:] = current_humidity[i]
        chunk.fog[:] = current_fog[i]
        chunk.wind[:] = wind[i]
    return bool(((peaks > .5) & current_fog.any(axis=(1, 2, 3))).any())


def pooled_features(rows):
    """让开阔且观测接近的 2×2 格共享模型计算，保留明显变化的格点。"""
    chunks, layers, height, width, fields = rows.shape
    shape = (chunks, layers, height // 2, 2, width // 2, 2)
    tiles = rows.reshape(*shape, fields).transpose(0, 1, 2, 4, 3, 5, 6).reshape(-1, 4, fields)
    # 屋顶、近水、风向遮挡的台阶需要保留。运动量使用格点误差预算判定。
    exact = (8, 9, 10, 15, 16)
    smooth = (4, 11, 12, 13, 14)
    limits = np.array([1., .0125, .006, .4, .2], dtype=rows.dtype)
    irregular = np.any(tiles[:, 1:, exact] != tiles[:, :1, exact], axis=(1, 2))
    irregular |= np.any(np.abs(tiles[:, 1:, smooth]-tiles[:, :1, smooth]) > limits, axis=(1, 2))
    regular = np.flatnonzero(~irregular)
    detailed = np.flatnonzero(irregular)
    reduced = np.concatenate((tiles[regular].mean(axis=1), tiles[detailed].reshape(-1, fields)))
    tile_to_row = np.empty((len(tiles), 4), dtype=np.int32)
    tile_to_row[regular] = np.arange(len(regular), dtype=np.int32)[:, None]
    tile_to_row[detailed] = np.arange(len(regular), len(reduced), dtype=np.int32).reshape(-1, 4)
    restore = tile_to_row.reshape(chunks, layers, height//2, width//2, 2, 2).transpose(0, 1, 2, 4, 3, 5)
    return reduced, restore.ravel()


class StageAModel:
    def __init__(self, fields, *, terrain=None, smoke=None, transition=None, pool=False, native=None, regional=None):
        self.fields = fields
        self.terrain = terrain
        self.smoke = smoke
        self.transition = transition
        self.pool = pool
        self.native = native
        self.components = ["environment_field"]
        self.regional = regional
        if regional is not None:
            self.components.append("regional_wind")
        if terrain is not None:
            self.components.append("terrain_wind")
        if smoke is not None:
            self.components.append("smoke_transport")
        if transition is not None:
            self.components.append("weather_transition")

    def __call__(self, world, context):
        transport = reference._transport if self.smoke is None else self.smoke
        update = reference._update_weather if self.transition is None else self.transition
        reference.step(world, context, publish=self._publish, transport=transport, update=update)

    def refresh(self, world, coords):
        """为刚加载的区块发布候选气象，没有推进世界时钟。"""
        from worldmodel.sim.environment_geometry import geometry_for

        geometry = geometry_for(world)
        geometry.sync(world)
        self._publish(world, geometry, *reference._sun_and_moon(world.tick, world.day_ticks), coords=coords)

    def _publish(self, world, geometry, sun, warmth, *, coords=None):
        keys = world.scheduled_chunks() if coords is None else coords
        chunks = [(coord, world.chunks[coord]) for coord in keys]
        if not chunks:
            return False
        batch = None
        if self.native is not None:
            from worldmodel.ml.stage_a_native import UnsupportedLayout

            if (self.regional is None and not self.pool and isinstance(self.fields, FieldNetwork)
                    and self.fields.temperature is not None
                    and self.native.supports_fused and len(self.fields.active_fields) == 5):
                try:
                    return self.native.step_fused(
                        world, geometry, [coord for coord, _ in chunks], sun, warmth, self.terrain, self.fields,
                    )
                except UnsupportedLayout:
                    pass
            try:
                rows, batch = self.native.collect(
                    world, geometry, [coord for coord, _ in chunks], sun, warmth, self.terrain,
                )
            except UnsupportedLayout:
                pass
        if batch is None:
            rows = np.empty((len(chunks), *FIELD_SHAPE, INPUTS), dtype=np.float32)
            resolved = [
                _fill_fields(inputs, world, geometry, coord, chunk, sun, warmth, self.terrain)
                for inputs, (coord, chunk) in zip(rows, chunks, strict=True)
            ]
        flat = rows.reshape(-1, INPUTS)
        if self.pool:
            feature_rows, restore = pooled_features(rows)
            output = self.fields.pooled(flat, feature_rows, restore)
        else:
            output = self.fields(flat)
        output = np.asarray(output)
        if self.regional is not None and output.shape == (len(flat), len(FIELD_NAMES)):
            observations = self.native.regional_features(flat) if batch is not None else None
            output = self.regional(flat, output, observations=observations)
        if output.shape != (len(flat), len(FIELD_NAMES)) or not np.isfinite(output).all():
            raise ValueError("环境模型输出尺寸或数值无效")
        output = output.reshape(*rows.shape[:-1], -1)
        if batch is not None and output.dtype == np.float32:
            return self.native.publish(batch, output)
        if batch is not None:
            resolved = [
                _fill_fields(inputs, world, geometry, coord, chunk, sun, warmth, self.terrain)
                for inputs, (coord, chunk) in zip(rows, chunks, strict=True)
            ]
        return _write_fields([chunk for _, chunk in chunks], output, resolved)

    @classmethod
    def load(cls, path: Path, *, device=None):
        return _load_fields(path, device=device)


def _load_fields(path, *, device=None):
    from safetensors import SafetensorError, safe_open

    try:
        with safe_open(str(path), framework="numpy") as source:
            meta = source.metadata() or {}
            if meta.get("format") != FORMAT:
                raise ValueError("环境候选权重格式错误")
            params = {name: source.get_tensor(name).astype(np.float32) for name in source.keys()}
    except SafetensorError as error:
        raise ValueError(f"环境候选权重损坏：{error}") from error
    from worldmodel.ml.stage_a_terrain import TerrainWind, Tree

    required = ("terrain_flow", "terrain_drift", "smoke_horizontal", "smoke_vertical", "smoke_loss")
    if any(name not in params for name in required):
        raise ValueError("环境候选权重缺少学习的地形风或烟雾分量")
    flow, drift = Tree(params.pop("terrain_flow")), Tree(params.pop("terrain_drift"))
    smoke = SmokeModel(*(params.pop(name) for name in required[2:]))
    transition = WeatherTransition(params.pop("weather_transition")) if "weather_transition" in params else None
    temperature = None
    temperature_fields = ("temperature_dry", "temperature_wet", "temperature_knots")
    if any(name in params for name in temperature_fields):
        from worldmodel.ml.stage_a_temperature import AirTemperature

        if any(name not in params for name in temperature_fields):
            raise ValueError("环境候选权重缺少气温分量")
        temperature = AirTemperature(*(params.pop(name) for name in temperature_fields))
    regional = None
    if any(name.startswith("regional.") for name in params):
        from worldmodel.ml.stage_a_regional import PREFIX, RegionalWind

        regional = RegionalWind({
            name.removeprefix(PREFIX): params.pop(name) for name in tuple(params) if name.startswith(PREFIX)
        })
    fields = FieldNetwork(params, temperature=temperature)
    if device is not None:
        import mlx.core as mx

        if device == mx.gpu:
            from worldmodel.ml.stage_a_gpu import MetalFieldNetwork

            metal = MetalFieldNetwork(params, active_fields=fields.active_fields, temperature=temperature)
            fields.experts = metal
            if temperature is not None:
                fields.fused = metal.with_weather
    pool = meta.get("spatial_pool") == "2"
    native = None
    native_path = os.getenv("WORLDMODEL_STAGE_A_NATIVE")
    if native_path:
        from worldmodel.ml.stage_a_native import NativeWindow

        native = NativeWindow(native_path)
    terrain = TerrainWind(flow, drift, native=native)
    return StageAModel(fields, terrain=terrain, smoke=smoke, transition=transition, pool=pool,
                       native=native, regional=regional)


class FieldNetwork:
    def __init__(self, parameters, *, temperature=None):
        self.parameters = parameters
        self.temperature = temperature
        self.active_fields = LEARNED_FIELDS if temperature is None else LEARNED_FIELDS[1:]
        # 保存的是模型实际推理用的一组稀疏系数。
        first = parameters.get("encode.bias")
        if first is None or first.ndim != 2 or not 1 <= first.shape[1] <= 128:
            raise ValueError("环境权重的专家宽度错误")
        width = first.shape[1]
        outputs = len(self.active_fields)
        shapes = {
            "mean": (INPUTS,), "scale": (INPUTS,), "router.weight": (6, INPUTS), "router.bias": (6,),
            "encode.weight": (6, INPUTS, width), "encode.bias": (6, width),
            "hidden.weight": (6, width, width), "hidden.bias": (6, width),
            "decode.weight": (6, width, outputs), "decode.bias": (6, outputs),
            "linear_rain": (4,), "linear_storm": (4,), "linear_light": (10,), "light_floor": (1,),
        }
        if parameters.keys() != shapes.keys() or any(parameters[name].shape != shape for name, shape in shapes.items()):
            raise ValueError("环境权重字段或形状错误")
        if (parameters["scale"] <= 0.).any() or not all(np.isfinite(values).all() for values in parameters.values()):
            raise ValueError("环境权重值域错误")

        self.experts = self._cpu
        self.fused = None

    def _cpu(self, rows):
        from worldmodel.ml.moe_layers import SparseMoE

        weights = self.parameters
        val = SparseMoE.predict_cpu((rows - weights["mean"]) / weights["scale"], weights)
        return val * SCALES[list(self.active_fields)]

    def __call__(self, rows):
        if self.fused is not None:
            return self.fused(rows)
        return self._add_weather(rows, self.experts(rows))

    def pooled(self, original, rows, restore):
        return self._add_weather(original, self.experts(rows)[restore])

    def _add_weather(self, rows, core):
        result = np.empty((len(rows), len(FIELD_NAMES)), dtype=np.float32)
        result[:, self.active_fields] = core
        if self.temperature is not None:
            result[:, 0] = self.temperature(rows)
        for column, name in ((1, "rain"), (2, "storm"), (3, "light")):
            weights = self.parameters[f"linear_{name}"]
            predicted = np.full(len(rows), weights[0], dtype=rows.dtype)
            for coefficient, term in zip(weights[1:], feature_terms(rows, name), strict=True):
                predicted += coefficient * term
            if name == "light":
                predicted = np.maximum(self.parameters["light_floor"][0], predicted)
            result[:, column] = predicted
        return result


def feature_terms(rows, field):
    rain, storm, cover, sun = rows[:, 6], rows[:, 7], rows[:, 8], rows[:, 3]
    # 基底包含原始观测及少量乘积，系数由教师标签拟合。
    if field == "rain":
        feats = rain, cover, rain * cover
    elif field == "storm":
        feats = storm, rain, cover
    else:
        feats = sun, cover, rain, storm, sun * cover, sun * rain, sun * storm, sun * cover * rain, sun * cover * storm
    return feats


def feature_series(rows, field):
    return np.column_stack((np.ones(len(rows), dtype=rows.dtype), *feature_terms(rows, field)))


def smoke_basis(density, wind, roof, *, xp=np):
    zero = xp.ones_like(density)
    vertical = wind[..., 1]
    openness = 1. - roof
    # 通用双线性基底。拟合出来的量代表每个格子里烟团可向上或向下移动的速度。
    return xp.stack((zero, vertical, density, openness, density * openness), axis=-1)


class SmokeModel:
    def __init__(self, horizontal, vertical, loss):
        if (horizontal.shape != (2,) or vertical.shape != (5,) or loss.shape != (2,)
                or not all(np.isfinite(values).all() for values in (horizontal, vertical, loss))):
            raise ValueError("烟雾系数的形状或数值错误")
        self.horizontal_weights = horizontal
        self.vertical_weights = vertical
        self.loss = loss

    def __call__(self, world, field, diffuse=0., buoyancy=False):
        if not buoyancy:
            reference._transport(world, field, horizontal=self.horizontal)
            return
        reference._transport(
            world, field, diffuse, buoyancy, horizontal=self.horizontal,
            vertical=self.vertical, remaining=lambda rain: 1. - np.clip(self.loss[0] + rain * self.loss[1], 0., 1.),
        )

    def horizontal(self, density, wind, diffuse):
        bias, gain = self.horizontal_weights
        bias = bias if diffuse > 0. else 0.
        return tuple(
            density * np.clip(bias + gain * np.maximum(0., wind[..., axis] * sign), 0., .24)
            for axis, sign in ((0, -1), (0, 1), (2, -1), (2, 1))
        )

    def vertical(self, density, wind, roof):
        signed = smoke_basis(density, wind, roof) @ self.vertical_weights
        return (
            density * np.clip(np.maximum(signed, 0.) / reference.LAYER_GAPS_UP, 0., .24),
            density * np.clip(np.maximum(-signed, 0.) / reference.LAYER_GAPS_DOWN, 0., .24),
        )

class WeatherTransition:
    """从连续采样得到指令天气的速度和转向幅度。"""

    def __init__(self, weights):
        if weights.shape != (5,) or not np.isfinite(weights).all() or np.any((weights < 0) | (weights > 1)):
            raise ValueError("天气过渡权重无效")
        self.weights = tuple(map(float, weights))

    def __call__(self, weather, tick, climate, parent=None):
        reference._update_weather(weather, tick, climate, parent, rain_update=self.rain,
                                  storm_update=self.storm, wind_update=self.wind)

    def rain(self, current, target):
        return current + max(-self.weights[0], min(self.weights[0], target - current))

    def storm(self, current, target):
        return current + max(-self.weights[1], min(self.weights[1], target - current))

    def wind(self, current, target, active):
        if current == target:
            return current
        u, v = hypot(*current), hypot(*target)
        alpha = self.weights[2 if active else 3]
        speed = (1. - alpha) * u + alpha * v
        if not u or not v:
            return tuple(value * speed / (u or v) for value in (current if u else target))
        if alpha > 0. and dist(current, target) < .001:
            return target
        source = tuple(x / u for x in current)
        dest = tuple(x / v for x in target)
        dot = min(1., max(-1., sum(x * y for x, y in zip(source, dest, strict=True))))
        part = self.weights[4]
        complement = 1. - part
        if dot > 1. - 1e-10:
            return tuple(x * speed for x in dest)
        if dot < -1. + 1e-10:
            # 对向转弯有多条等长曲线，选与起始方向最不平行的轴作为旋转平面。
            axis = min(range(3), key=lambda i: abs(source[i]))
            plane = tuple(float(i == axis) - source[axis] * x for i, x in enumerate(source))
            c, s = cos(part * tau / 2), sin(part * tau / 2) / hypot(*plane)
            return tuple(speed * (c * x + s * y) for x, y in zip(source, plane, strict=True))
        angle = atan2((1. - dot * dot) ** .5, dot)
        normal = speed / sin(angle)
        left, right = normal * sin(complement * angle), normal * sin(part * angle)
        return tuple(left * x + right * y for x, y in zip(source, dest, strict=True))
