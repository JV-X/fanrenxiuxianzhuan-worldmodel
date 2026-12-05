from collections import OrderedDict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import partial
import json
from math import ceil, isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Condition
from time import perf_counter

from worldmodel.chunks.collision import GroundCollider
from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.schema.units import CHUNK_SIZE_M, ChunkCoord, Position, chunk_at
from worldmodel.schema.world_state import TerrainChunk, WorldKey

_SAVE_VERSION = 1
_ACTIVE_RADIUS = 2
_MAX_FLIGHT_SPEED_MPS = 55.0


@dataclass(frozen=True, slots=True)
class PreparedChunk:
    terrain: TerrainChunk
    collider: GroundCollider


def prepare_chunk(world: WorldKey, coord: ChunkCoord, *, generator=generate_chunk) -> PreparedChunk:
    terrain = generator(world, coord)
    if terrain.coord != coord:
        raise ValueError("generated terrain has the wrong chunk coordinate")
    if generator is not generate_chunk:
        arrays = {
            name: getattr(terrain, name).copy()
            for name in ("height", "water_depth", "water_flow", "biome_weights")
        }
        for array in arrays.values():
            array.flags.writeable = False
        terrain = replace(terrain, **arrays)
    return PreparedChunk(terrain, GroundCollider.from_chunk(terrain))


def measure_chunk_p99(
    world: WorldKey, coords: Iterable[ChunkCoord], *, generator=None
) -> float:
    """实测完整生成与地面碰撞体构建，返回最近秩 P99（秒）。"""
    durations = []
    prepare = prepare_chunk if generator is None else partial(prepare_chunk, generator=generator)
    for coord in coords:
        start = perf_counter()
        prepare(world, coord)
        durations.append(perf_counter() - start)
    if not durations:
        raise ValueError("at least one chunk coordinate is required")
    return sorted(durations)[ceil(0.99 * len(durations)) - 1]


def preload_radius(p99_seconds: float) -> int:
    if not isfinite(p99_seconds) or p99_seconds < 0:
        raise ValueError("generation P99 must be finite and non-negative")
    return max(_ACTIVE_RADIUS, ceil(_MAX_FLIGHT_SPEED_MPS * p99_seconds / CHUNK_SIZE_M) + 1)


def _validated_position(value: object) -> Position:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("position must contain three finite coordinates")
    x, y, z = value
    for number in (x, y, z):
        if type(number) not in (int, float) or abs(number) > 2**53 or not isfinite(number):
            raise ValueError("position coordinates must be finite numbers within ±2**53 m")
    return float(x), float(y), float(z)


class ChunkManager:
    """维护脚下区块、固定活跃范围和可按实测调整的预加载范围。"""

    def __init__(
        self, world: WorldKey, *, p99_seconds: float = 0, workers: int = 2, generator=None,
        retained_chunks: int = 0,
    ) -> None:
        if type(retained_chunks) is not int or retained_chunks < 0:
            raise ValueError("retained chunk count must be a non-negative integer")
        self._world = world
        self._prepare = prepare_chunk if generator is None else partial(prepare_chunk, generator=generator)
        self._position: Position | None = None
        self._center: ChunkCoord | None = None
        self._ready_radius: int | None = None
        self._radius = preload_radius(p99_seconds)
        self._loaded: dict[ChunkCoord, PreparedChunk] = {}
        self._retained: OrderedDict[ChunkCoord, PreparedChunk] = OrderedDict()
        self._retained_limit = retained_chunks
        self._wanted: dict[ChunkCoord, None] = {}
        self._building: set[ChunkCoord] = set()
        self._failures: dict[ChunkCoord, Exception] = {}
        self._condition = Condition()
        self._workers = workers
        self._worker_count = 0
        self._closed = False
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="chunk-preload")

    @property
    def world(self) -> WorldKey:
        return self._world

    @property
    def position(self) -> Position | None:
        with self._condition:
            return self._position

    @property
    def current_chunk(self) -> TerrainChunk | None:
        with self._condition:
            if self._center is None:
                return None
            return self._loaded[self._center].terrain

    @property
    def loaded_coords(self) -> frozenset[ChunkCoord]:
        with self._condition:
            return frozenset(self._loaded)

    @property
    def active_coords(self) -> frozenset[ChunkCoord]:
        with self._condition:
            if self._center is None:
                return frozenset()
            cx, cz = self._center
            return frozenset(
                (x, z) for x, z in self._loaded if max(abs(x - cx), abs(z - cz)) <= _ACTIVE_RADIUS
            )

    def get_loaded(self, coord: ChunkCoord) -> TerrainChunk | None:
        with self._condition:
            prepared = self._loaded.get(coord)
        return prepared.terrain if prepared is not None else None

    def collision_ready(self, x: float, z: float) -> bool:
        with self._condition:
            return chunk_at(x, z) in self._loaded

    def ground_height(self, x: float, z: float) -> float | None:
        with self._condition:
            prepared = self._loaded.get(chunk_at(x, z))
        return prepared.collider.height_at(x, z) if prepared is not None else None

    def visit(self, position: Position, *, ready_radius: int | None = None) -> TerrainChunk:
        """首次定位、传送或缺块时同步保证目标碰撞就绪，周围块由线程生成。"""
        position = _validated_position(position)
        x, _, z = position
        coord = chunk_at(x, z)
        with self._condition:
            self._ensure_loaded(coord)
            if coord != self._center or ready_radius != self._ready_radius:
                self._set_window(coord, ready_radius)
                self._center = coord
                self._ready_radius = ready_radius
            self._position = position
            return self._loaded[coord].terrain

    def _ensure_loaded(self, coord: ChunkCoord) -> None:
        while coord in self._building and not self._closed:
            self._condition.wait()
        if self._closed:
            raise RuntimeError("chunk manager is closed")
        if coord not in self._loaded:
            prepared = self._retained.pop(coord, None)
            self._loaded[coord] = prepared if prepared is not None else self._prepare(self.world, coord)
            self._failures.pop(coord, None)

    def _set_window(self, center: ChunkCoord, ready_radius: int | None) -> None:
        cx, cz = center
        radius = max(self._radius, ready_radius + 1) if ready_radius is not None else self._radius

        def distance(coord: ChunkCoord) -> tuple[int, int, ChunkCoord]:
            dx, dz = abs(coord[0] - cx), abs(coord[1] - cz)
            return max(dx, dz), dx + dz, coord

        window = (
            (x, z)
            for x in range(cx - radius, cx + radius + 1)
            for z in range(cz - radius, cz + radius + 1)
        )
        wanted = dict.fromkeys(sorted(window, key=distance))
        if ready_radius is not None:
            for coord in wanted:
                if distance(coord)[0] > ready_radius:
                    break
                self._ensure_loaded(coord)
        self._wanted = wanted
        for coord in wanted:
            retained = self._retained.pop(coord, None)
            if retained is not None:
                self._loaded[coord] = retained
        if self._retained_limit:
            self._retained.update((coord, entry) for coord, entry in self._loaded.items() if coord not in wanted)
            while len(self._retained) > self._retained_limit:
                self._retained.popitem(last=False)
        self._loaded = {coord: entry for coord, entry in self._loaded.items() if coord in wanted}
        self._failures.clear()
        # 待处理坐标只保存在当前窗口。传送后旧窗口不会在执行器内积压。
        while self._worker_count < self._workers:
            self._worker_count += 1
            self._executor.submit(self._preload)
        self._condition.notify_all()

    def _pending_coord(self) -> ChunkCoord | None:
        return next((
            coord for coord in self._wanted
            if coord not in self._loaded and coord not in self._building and coord not in self._failures
        ), None)

    def _preload(self) -> None:
        while True:
            with self._condition:
                coord = None if self._closed else self._pending_coord()
                if coord is None:
                    self._worker_count -= 1
                    self._condition.notify_all()
                    return
                self._building.add(coord)
            try:
                entry = self._prepare(self.world, coord)
            except Exception as error:
                with self._condition:
                    self._building.remove(coord)
                    if coord in self._wanted:
                        self._failures[coord] = error
                    self._condition.notify_all()
            else:
                with self._condition:
                    self._building.remove(coord)
                    if not self._closed and coord in self._wanted:
                        self._loaded[coord] = entry
                    self._condition.notify_all()

    def wait_for_preload(self, *, timeout: float | None = None) -> None:
        with self._condition:
            done = self._condition.wait_for(
                lambda: self._closed or self._worker_count == 0 or bool(self._failures), timeout
            )
            if not done:
                raise TimeoutError("chunk preload did not finish in time")
            if self._failures:
                raise RuntimeError("chunk preload failed") from next(iter(self._failures.values()))
            if self._closed:
                raise RuntimeError("chunk manager is closed")

    def unload(self, coord: ChunkCoord) -> None:
        with self._condition:
            if coord != self._center:
                self._wanted.pop(coord, None)
                self._loaded.pop(coord, None)
                self._failures.pop(coord, None)
                self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            self._condition.notify_all()
        self._executor.shutdown(wait=True)

    def __enter__(self) -> "ChunkManager":
        return self

    def __exit__(self, *_exc_info: object) -> None:
        self.close()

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
    def load(cls, path: Path, *, generator=None) -> "ChunkManager":
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or type(payload.get("save_version")) is not int:
            raise ValueError("missing or invalid save version")
        if payload["save_version"] != _SAVE_VERSION:
            raise ValueError(f"unsupported save version: {payload['save_version']}")
        try:
            world = WorldKey(payload["seed"], payload["generator_version"])
            position = payload["position"]
        except KeyError as error:
            raise ValueError(f"missing save field: {error.args[0]}") from error
        manager = cls(world, generator=generator)
        if position is not None:
            try:
                manager.visit(position)
            except Exception:
                manager.close()
                raise
        return manager
