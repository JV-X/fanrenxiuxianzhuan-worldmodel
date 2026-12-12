"""M2 海域星象与按绝对世界步推进的局地海风暴。"""

from dataclasses import dataclass
from functools import lru_cache
from math import cos, hypot, tau

import numpy as np

from worldmodel.schema.units import AIR_CELL_M, CHUNK_SIZE_M, ChunkCoord, Position
from worldmodel.schema.world_state import Ambient, finite_number, vector3


# 世界东向每跨过这么多米，星图经度走满一周。
SKY_CIRCUMFERENCE_M = 65_536
_AIR_CENTERS = np.arange(AIR_CELL_M / 2, CHUNK_SIZE_M, AIR_CELL_M)


@dataclass(frozen=True, slots=True)
class _SeaStorm:
    center: Position
    radius: float
    start_tick: int
    end_tick: int
    peak: float

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or value.keys() != {"center", "radius", "start_tick", "end_tick", "peak"}:
            raise ValueError("海风暴需要中心、半径、开始步、到期步和峰值")
        center = vector3(value["center"])
        radius, start, end, peak = (value[key] for key in ("radius", "start_tick", "end_tick", "peak"))
        if not finite_number(radius) or radius <= 0:
            raise ValueError("海风暴半径必须为正数")
        if type(start) is not int or type(end) is not int or not 0 <= start < end:
            raise ValueError("海风暴到期步必须晚于非负的开始步")
        if not finite_number(peak) or not 0 <= peak <= 1:
            raise ValueError("海风暴峰值必须在 0～1 之间")
        return cls(center, float(radius), start, end, float(peak))

    def to_dict(self):
        return {"center": list(self.center), "radius": self.radius, "start_tick": self.start_tick,
                "end_tick": self.end_tick, "peak": self.peak}

    def active(self, tick):
        return self.peak > 0 and self.start_tick <= tick < self.end_tick

    def intersects(self, coord):
        x, _, z = self.center
        left, bottom = (value * CHUNK_SIZE_M for value in coord)
        dx = max(0., left - x, x - (left + CHUNK_SIZE_M))
        dz = max(0., bottom - z, z - (bottom + CHUNK_SIZE_M))
        return self.peak > 0 and hypot(dx, dz) < self.radius

    def _strength(self, distance):
        # 先限制距离，极小半径也不会让除法溢出。用平滑衰减避免边缘风雨突变。
        weight = 1 - distance / self.radius
        return self.peak * weight * weight * (3 - 2 * weight)

    def at(self, x, z):
        sx, _, sz = self.center
        return self._strength(min(self.radius, hypot(x - sx, z - sz)))

    @lru_cache(maxsize=256)
    def grid(self, coord):
        sx, _, sz = self.center
        x = (coord[0] * CHUNK_SIZE_M - sx) + _AIR_CENTERS
        z = (coord[1] * CHUNK_SIZE_M - sz) + _AIR_CENTERS
        distance = np.minimum(self.radius, np.hypot(x[None, :], z[:, None]))
        return self._strength(distance)


@dataclass(frozen=True, slots=True)
class SeaWeather:
    storms: tuple[_SeaStorm, ...]

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict) or value.keys() - {"storms"} or not isinstance(value.get("storms", []), list):
            raise ValueError("海况只接受 storms 风暴配置列表")
        return cls(tuple(_SeaStorm.from_dict(storm) for storm in value.get("storms", [])))

    def to_dict(self):
        return {"storms": [storm.to_dict() for storm in self.storms]}

    def intersects(self, coord: ChunkCoord) -> bool:
        return any(storm.intersects(coord) for storm in self.storms)

    def overlaps_steps(self, coords, after, through) -> bool:
        # 离屏起点已经在暴雨中时，需要结算到期步才能清除当时保存的雨场。
        return any(storm.start_tick <= through and after < storm.end_tick
                   and any(storm.intersects(coord) for coord in coords) for storm in self.storms)

    def has_active_storm(self, tick) -> bool:
        return any(storm.active(tick) for storm in self.storms)

    def required_coords(self, tick, coords):
        storms = [storm for storm in self.storms if storm.start_tick <= tick <= storm.end_tick]
        return (coord for coord in coords if any(storm.intersects(coord) for storm in storms)) if storms else ()

    def weather_fields(self, coord: ChunkCoord, tick, rain, storm, wind):
        local = [source.grid(coord) for source in self.storms if source.active(tick) and source.intersects(coord)]
        if not local:
            return rain, storm, wind
        intensity = np.maximum.reduce(local)
        # 风暴增强原有来风。静风时使用固定的东向来风，使时间零点也有定义。
        x, _, z = np.moveaxis(wind, -1, 0)
        speed = np.hypot(x, z)
        east = np.divide(x, speed, out=np.ones_like(speed), where=speed > 0)
        north = np.divide(z, speed, out=np.zeros_like(speed), where=speed > 0)
        direction = np.stack((east, np.zeros_like(speed), north), axis=-1)
        gust = (26 * intensity)[..., None] * direction
        return rain + (1 - rain) * intensity, np.maximum(storm, intensity), wind + gust

    def sample(self, position: Position, tick: int, day_ticks: int, ambient: Ambient) -> dict:
        phase = (tick % day_ticks) / day_ticks
        x, _, z = position
        sky_phase = (phase + (x % SKY_CIRCUMFERENCE_M) / SKY_CIRCUMFERENCE_M) % 1.
        night = 0. if .25 <= phase <= .75 else cos(tau * phase)
        strength = max((storm.at(x, z) for storm in self.storms if storm.active(tick)), default=0.)
        visibility = night * (1 - ambient.roof) * (1 - ambient.rain) * (1 - ambient.fog)
        return {"star_phase": sky_phase, "star_visibility": min(1., max(0., visibility)),
                "sea_storm_intensity": strength}
