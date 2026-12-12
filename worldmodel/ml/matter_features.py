"""M1 和 M2 接触模型共享的纯 Python 输入。"""

from math import hypot


CONTACT_ENVIRONMENT = ("air_temp", "humidity", "light", "wind_speed", "rain", "immersion", "splash", "water_temp",
                       "absorbency", "conductivity", "metal", "burning", "combustible")
STATE_FIELDS = ("wetness", "temp", "fire_intensity", "surface_ice")


def contact_features(entity, contact):
    air, material = contact.air, contact.material
    return (
        air.temp, air.humidity, air.light, hypot(*air.wind),
        contact.rain, contact.immersion, contact.splash, contact.water_temp,
        material.absorbency, material.conductivity, float(entity.material == "metal"),
        float(entity.burning), float(material.ignition is not None),
    )


def contact_state(entity):
    return tuple(getattr(entity, field) for field in STATE_FIELDS)
