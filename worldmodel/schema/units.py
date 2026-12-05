from math import floor

CHUNK_SIZE_M = 128
SURFACE_CELL_M = 4
SURFACE_CELLS = CHUNK_SIZE_M // SURFACE_CELL_M

type ChunkCoord = tuple[int, int]
type Position = tuple[float, float, float]


def chunk_at(x: float, z: float) -> ChunkCoord:
    return floor(x) // CHUNK_SIZE_M, floor(z) // CHUNK_SIZE_M
