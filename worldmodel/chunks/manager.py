import json
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.schema.units import ChunkCoord, Position, chunk_at
from worldmodel.schema.world_state import TerrainChunk, WorldKey

_SAVE_VERSION = 1


def _validated_position(value: object) -> Position:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("position must contain three finite coordinates")
    x, y, z = value
    for number in (x, y, z):
        if type(number) not in (int, float) or abs(number) > 2**53 or not isfinite(number):
            raise ValueError("position coordinates must be finite numbers within ±2**53 m")
    return float(x), float(y), float(z)


class ChunkManager:
    def __init__(self, world: WorldKey) -> None:
        self._world = world
        self._position: Position | None = None
        self._loaded: dict[ChunkCoord, TerrainChunk] = {}

    @property
    def world(self) -> WorldKey:
        return self._world

    @property
    def position(self) -> Position | None:
        return self._position

    @property
    def current_chunk(self) -> TerrainChunk | None:
        if self._position is None:
            return None
        x, _, z = self._position
        return self._loaded.get(chunk_at(x, z))

    def visit(self, position: Position) -> TerrainChunk:
        position = _validated_position(position)
        x, _, z = position
        coord = chunk_at(x, z)
        if coord not in self._loaded:
            self._loaded[coord] = generate_chunk(self.world, coord)
        self._position = position
        return self._loaded[coord]

    def unload(self, coord: ChunkCoord) -> None:
        self._loaded.pop(coord, None)

    def save(self, path: Path) -> None:
        payload = {
            "save_version": _SAVE_VERSION,
            "generator_version": self.world.generator_version,
            "seed": self.world.seed,
            "position": self.position,
        }
        temporary = None
        try:
            with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
                temporary = Path(file.name)
                json.dump(payload, file, indent=2, allow_nan=False)
                file.write("\n")
            temporary.replace(path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: Path) -> "ChunkManager":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or type(payload.get("save_version")) is not int:
            raise ValueError("missing or invalid save version")
        if payload["save_version"] != _SAVE_VERSION:
            raise ValueError(f"unsupported save version: {payload['save_version']}")
        try:
            manager = cls(WorldKey(payload["seed"], payload["generator_version"]))
            position = payload["position"]
        except KeyError as error:
            raise ValueError(f"missing save field: {error.args[0]}") from error
        if position is not None:
            manager.visit(position)
        return manager
