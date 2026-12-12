from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from itertools import chain
from math import dist, fsum, prod
from sys import float_info

from worldmodel.schema.units import Position


_CHANNELS = ("spirit", "demonic", "malice", "miasma", "ghost")
_BARRIER_EDGE_FRACTION = .25


def _object(
    value: object, label: str, *, required: frozenset[str] | set[str] = frozenset(),
    optional: frozenset[str] | set[str] = frozenset(),
) -> dict:
    if not isinstance(value, dict) or not (required <= value.keys() <= required | optional):
        raise ValueError(f"invalid {label} fields")
    return value


def _array(value: object, label: str) -> list:
    if not isinstance(value, list):
        raise ValueError(f"{label} must be an array")
    return value


def _number(value: object, label: str) -> float:
    if type(value) not in (int, float) or not -float_info.max <= value <= float_info.max:
        raise ValueError(f"{label} must be a finite number")
    return float(value)


def _fraction(value: object, label: str) -> float:
    number = _number(value, label)
    if not 0 <= number <= 1:
        raise ValueError(f"{label} must be in [0, 1]")
    return number


def _vector(value: object, label: str) -> Position:
    if not isinstance(value, (tuple, list)) or len(value) != 3:
        raise ValueError(f"{label} must contain three coordinates")
    x, y, z = value
    return _number(x, label), _number(y, label), _number(z, label)


def blend_spirit(base: float, sources: Iterable[float], surface_bonus: float) -> float:
    """用地表修正灵源贡献，远离灵源时保持凡俗底值。"""
    amplified = (source * (1. + surface_bonus) for source in sources)
    return min(1., fsum(chain((base,), amplified)))


@dataclass(frozen=True, slots=True)
class FieldSource:
    kind: str
    position: Position
    radius: float
    strength: float

    @classmethod
    def from_dict(cls, value: object) -> FieldSource:
        data = _object(value, "source", required={"kind", "position", "radius", "strength"})
        kind = data["kind"]
        if not isinstance(kind, str) or kind not in _CHANNELS:
            raise ValueError("unknown field source kind")
        position = _vector(_array(data["position"], "source position"), "source position")
        radius = _number(data["radius"], "source radius")
        if radius <= 0:
            raise ValueError("source radius must be positive")
        return cls(kind, position, radius, _fraction(data["strength"], "source strength"))

    def contribution(self, position: Position) -> float:
        distance = dist(position, self.position)
        if distance >= self.radius:
            return 0.
        return self.strength * (1 - distance / self.radius)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "position": list(self.position),
            "radius": self.radius,
            "strength": self.strength,
        }


@dataclass(frozen=True, slots=True)
class _Barrier:
    center: Position
    half: Position
    attenuation: float

    @classmethod
    def from_dict(cls, value: object) -> _Barrier:
        data = _object(value, "barrier", required={"center", "half", "attenuation"})
        center = _vector(_array(data["center"], "barrier center"), "barrier center")
        half = _vector(_array(data["half"], "barrier half"), "barrier half")
        if min(half) <= 0:
            raise ValueError("barrier half lengths must be positive")
        return cls(center, half, _fraction(data["attenuation"], "barrier attenuation"))

    def transmission(self, position: Position) -> float:
        # The nearest face in normalized box coordinates controls the fade.
        face_distance = 1 - max(
            abs(value - center) / half for value, center, half in zip(position, self.center, self.half)
        )
        edge_weight = min(1., max(0., face_distance / _BARRIER_EDGE_FRACTION))
        return 1 - self.attenuation * edge_weight

    def to_dict(self) -> dict:
        return {
            "center": list(self.center),
            "half": list(self.half),
            "attenuation": self.attenuation,
        }


@dataclass(frozen=True, slots=True)
class CultivationField:
    """Fixed sources and barriers sampled directly in world coordinates."""

    base_spirit: float
    sources: tuple[FieldSource, ...]
    barriers: tuple[_Barrier, ...]

    @classmethod
    def from_dict(cls, data: object) -> CultivationField:
        config = _object(data, "cultivation field", optional={"base_spirit", "sources", "barriers"})
        base_spirit = _fraction(config.get("base_spirit", .1), "base spirit")
        sources = tuple(FieldSource.from_dict(source) for source in _array(config.get("sources", []), "sources"))
        barriers = tuple(_Barrier.from_dict(barrier) for barrier in _array(config.get("barriers", []), "barriers"))
        return cls(base_spirit, sources, barriers)

    def to_dict(self) -> dict:
        return {
            "base_spirit": self.base_spirit,
            "sources": [source.to_dict() for source in self.sources],
            "barriers": [barrier.to_dict() for barrier in self.barriers],
        }

    def sample(self, position: Position, *, moon_phase: float, rain: float, roof: float,
               spirit_surface_bonus: float = 0., temporary_sources: Iterable[FieldSource] = ()) -> dict:
        position = _vector(position, "sample position")
        moon_phase = _fraction(moon_phase, "moon_phase")
        rain = _fraction(rain, "rain")
        roof = _fraction(roof, "roof")

        contributions: dict[str, list[float]] = {kind: [] for kind in _CHANNELS}
        for source in self.sources:
            contributions[source.kind].append(source.contribution(position))

        natural_spirit = blend_spirit(self.base_spirit, contributions["spirit"], spirit_surface_bonus)
        contributions["spirit"] = [natural_spirit]
        for source in temporary_sources:
            contributions[source.kind].append(source.contribution(position))

        transmission = prod(sorted(barrier.transmission(position) for barrier in self.barriers), start=1.)
        result = {kind: min(1., fsum(values)) * transmission for kind, values in contributions.items()}
        result["moonlight"] = moon_phase * (1 - rain) * (1 - roof) * transmission
        return result
