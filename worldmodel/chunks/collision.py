from dataclasses import dataclass
from math import floor

from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, SURFACE_CELLS
from worldmodel.schema.world_state import SurfaceGrid, TerrainChunk


@dataclass(frozen=True, slots=True, eq=False)
class GroundCollider:
    """参考地面碰撞体，在地形顶点之间双线性采样。"""

    origin_x: int
    origin_z: int
    height: SurfaceGrid

    @classmethod
    def from_chunk(cls, chunk: TerrainChunk) -> "GroundCollider":
        cx, cz = chunk.coord
        return cls(cx * CHUNK_SIZE_M, cz * CHUNK_SIZE_M, chunk.height)

    def height_at(self, x: float, z: float) -> float:
        local_x = (x - self.origin_x) / SURFACE_CELL_M
        local_z = (z - self.origin_z) / SURFACE_CELL_M
        if not (0 <= local_x <= SURFACE_CELLS and 0 <= local_z <= SURFACE_CELLS):
            raise ValueError("ground sample must be within the collider bounds")
        column = min(floor(local_x), SURFACE_CELLS - 1)
        row = min(floor(local_z), SURFACE_CELLS - 1)
        along_x = local_x - column
        along_z = local_z - row
        south = (1 - along_x) * self.height[row, column] + along_x * self.height[row, column + 1]
        north = (1 - along_x) * self.height[row + 1, column] + along_x * self.height[row + 1, column + 1]
        return float((1 - along_z) * south + along_z * north)
