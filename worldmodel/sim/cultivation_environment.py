"""从当前世界时钟和自然天气计算修仙场采样。"""

from math import cos, tau

from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.units import Position
from worldmodel.schema.world_state import WorldState


def sample_field(field: CultivationField, world: WorldState, position: Position) -> dict:
    day_phase = (world.tick % world.day_ticks) / world.day_ticks
    moon = 0. if .25 <= day_phase <= .75 else cos(tau * day_phase)
    ambient = world.ambient(position)
    roof = min(1., max(0., ambient.roof))
    open_sky = 1. - roof
    # M1 的局地雨量已被屋檐减弱。先还原露天雨量，再分别应用云量和遮挡。
    exposed_rain = ambient.rain / open_sky if open_sky > 0. else 0.
    cloud = min(1., max(0., exposed_rain, ambient.storm))
    static = field.sample(position, moon_phase=moon, rain=cloud, roof=roof)
    scene = world.cultivation_runtime
    atmosphere = scene.components.get("atmosphere") if scene is not None else None
    if atmosphere is not None:
        for name, value in atmosphere.sample(world, position).items():
            static[name] = min(1., static[name] + value) if name in static else value
    return static
