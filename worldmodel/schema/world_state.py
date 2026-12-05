from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from worldmodel.schema.units import ChunkCoord, Position

GENERATOR_VERSION = 1

type PlanarPoint = tuple[float, float]
type SurfaceGrid = NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class WorldKey:
    seed: int
    generator_version: int = GENERATOR_VERSION

    def __post_init__(self) -> None:
        if type(self.seed) is not int or not 0 <= self.seed < 2**63:
            raise ValueError("seed must be a non-negative 63-bit integer")
        if type(self.generator_version) is not int or self.generator_version != GENERATOR_VERSION:
            raise ValueError(f"unsupported generator version: {self.generator_version!r}")


@dataclass(frozen=True, slots=True)
class InitialObject:
    id: str
    kind: str
    position: Position


@dataclass(frozen=True, slots=True, eq=False)
class TerrainChunk:
    coord: ChunkCoord
    height: SurfaceGrid
    water_depth: SurfaceGrid
    river_centerline: tuple[PlanarPoint, ...]
    road_centerline: tuple[PlanarPoint, ...]
    objects: tuple[InitialObject, ...]
