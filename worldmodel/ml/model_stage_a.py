"""环境场直接学习与确定性世界步边界。"""

from math import atan2, cos, dist, hypot, sin, tau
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


def _write_fields(chunk, values, state):
    prescribed_rain, prescribed_storm, regional, cover, _ = state
    chunk.roof[:] = cover
    np.clip(values[..., 0], -100., 100., out=chunk.temp)
    np.clip(values[..., 1], 0., prescribed_rain, out=chunk.rain)
    np.copyto(chunk.rain, 0., where=cover >= 1.)
    np.clip(values[..., 2], 0., prescribed_storm, out=chunk.storm)
    np.clip(values[..., 3], .05, 1., out=chunk.light)
    np.copyto(chunk.light, .05, where=values[..., 3] <= np.float32(.05))
    np.add(chunk.humidity, values[..., 4], out=chunk.humidity)
    np.clip(chunk.humidity, 0., 1., out=chunk.humidity)
    # 规格书明确规定湿度超过 0.75 才能生成雾。已有雾可经过干燥格并消散。
    fog_delta = np.where(chunk.humidity > .75, values[..., 5], np.minimum(values[..., 5], 0.))
    np.add(chunk.fog, fog_delta, out=chunk.fog)
    np.clip(chunk.fog, 0., 1., out=chunk.fog)
    np.copyto(chunk.fog, 0., where=chunk.fog < 1e-8)
    east, vertical, north = np.moveaxis(regional, -1, 0)
    speed = np.hypot(east, north)
    normal = np.divide(1., speed, out=np.zeros_like(speed), where=speed > 0.)
    vx, vz = east * normal, north * normal
    forward, cross = values[..., 6], values[..., 7]
    wind = chunk.wind
    wind[..., 0] = vx * forward - vz * cross
    wind[..., 2] = vz * forward + vx * cross
    np.copyto(wind[..., 1], np.where((speed > 0.) | (vertical != 0.), values[..., 8], 0.))
    norm = np.sqrt(np.einsum("...i,...i->...", wind, wind))
    peak = norm.max()
    if peak > reference.WIND_LIMIT:
        wind *= (reference.WIND_LIMIT / np.maximum(reference.WIND_LIMIT, norm))[..., None]
    return bool(peak > .5 and chunk.fog.any())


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
    def __init__(self, fields, *, terrain=None, smoke=None, transition=None, pool=False):
        self.fields = fields
        self.terrain = terrain
        self.smoke = smoke
        self.transition = transition
        self.pool = pool
        self.components = ["environment_field"]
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
        keys = sorted(world.chunks) if coords is None else coords
        chunks = [(coord, world.chunks[coord]) for coord in keys]
        if not chunks:
            return False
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
        if output.shape != (len(flat), len(FIELD_NAMES)) or not np.isfinite(output).all():
            raise ValueError("环境模型输出尺寸或数值无效")
        fog = False
        for result, (_, chunk), state in zip(output.reshape(*rows.shape[:-1], -1), chunks, resolved, strict=True):
            fog |= _write_fields(chunk, result, state)
        return fog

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
    terrain = TerrainWind(Tree(params.pop("terrain_flow")), Tree(params.pop("terrain_drift")))
    smoke = SmokeModel(*(params.pop(name) for name in required[2:]))
    transition = WeatherTransition(params.pop("weather_transition")) if "weather_transition" in params else None
    temperature = None
    temperature_fields = ("temperature_dry", "temperature_wet", "temperature_knots")
    if any(name in params for name in temperature_fields):
        from worldmodel.ml.stage_a_temperature import AirTemperature

        if any(name not in params for name in temperature_fields):
            raise ValueError("环境候选权重缺少气温分量")
        temperature = AirTemperature(*(params.pop(name) for name in temperature_fields))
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
    return StageAModel(fields, terrain=terrain, smoke=smoke, transition=transition, pool=pool)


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
