from math import floor

CHUNK_SIZE_M = 128
SURFACE_CELL_M = 4
SURFACE_CELLS = CHUNK_SIZE_M // SURFACE_CELL_M

type ChunkCoord = tuple[int, int]
type Position = tuple[float, float, float]


def chunk_at(x: float, z: float) -> ChunkCoord:
    return floor(x) // CHUNK_SIZE_M, floor(z) // CHUNK_SIZE_M

TICK_RATE = 24
DT = 1 / TICK_RATE
AIR_CELL_M = 8
AIR_CELLS = CHUNK_SIZE_M // AIR_CELL_M
AIR_LAYERS = 4
AIR_LEVEL_HEIGHTS = (-4.0, 2.0, 40.0, 500.0)
DAY_TICKS = 24 * 60 * TICK_RATE
