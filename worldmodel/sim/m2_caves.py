"""用同一组世界坐标定义洞府归属及可碰撞的围墙、门和顶。"""

from dataclasses import asdict, dataclass
from math import dist

from worldmodel.schema.protocol import Event, StepContext
from worldmodel.schema.units import CHUNK_SIZE_M, ChunkCoord, Position
from worldmodel.schema.world_state import Entity, WorldState, vector3


_WALL_M = .2
_GATE_REACH_M = 2.
_PART_SEPARATOR = "::cave:"
_DOOR_ACTIONS = {"open_door", "close_door"}


@dataclass(slots=True)
class Cave:
    id: str
    minimum: Position
    maximum: Position
    open: bool = False

    @property
    def gate(self) -> tuple[Position, Position]:
        x0, y0, z0 = self.minimum
        _, y1, z1 = self.maximum
        width = min(2., (z1 - z0) / 2)
        middle = (z0 + z1) / 2
        return ((x0 - _WALL_M, y0, middle - width / 2),
                (x0, min(y0 + 2.2, y1), middle + width / 2))

    def slabs(self):
        x0, y0, z0 = self.minimum
        x1, y1, z1 = self.maximum
        gate_low, gate_high = self.gate
        yield "west-south", (gate_low[0], y0, z0), (x0, y1, gate_low[2])
        yield "west-north", (gate_low[0], y0, gate_high[2]), (x0, y1, z1)
        yield "lintel", (gate_low[0], gate_high[1], gate_low[2]), (x0, y1, gate_high[2])
        yield "door", gate_low, gate_high
        yield "east", (x1, y0, z0), (x1 + _WALL_M, y1, z1)
        yield "south", (x0 - _WALL_M, y0, z0 - _WALL_M), (x1 + _WALL_M, y1, z0)
        yield "north", (x0 - _WALL_M, y0, z1), (x1 + _WALL_M, y1, z1 + _WALL_M)
        yield "floor", (x0 - _WALL_M, y0 - _WALL_M, z0 - _WALL_M), (x1 + _WALL_M, y0, z1 + _WALL_M)
        yield "roof", (x0 - _WALL_M, y1, z0 - _WALL_M), (x1 + _WALL_M, y1 + _WALL_M, z1 + _WALL_M)


class Caves:
    def __init__(self, caves: dict[str, Cave]) -> None:
        self.caves = caves
        self.bound_chunks: frozenset[ChunkCoord] = frozenset()
        self.edge_obstacles: tuple[Entity, ...] = ()

    @classmethod
    def from_dict(cls, data: object) -> "Caves":
        if not isinstance(data, dict) or data.keys() - {"caves"} or not isinstance(data.get("caves", []), list):
            raise ValueError("caves 需要洞府数组")
        caves = {}
        for raw in data.get("caves", []):
            if not isinstance(raw, dict) or not {"id", "minimum", "maximum"} <= raw.keys() <= {
                    "id", "minimum", "maximum", "open"}:
                raise ValueError("洞府需要编号及世界坐标边界")
            identity = raw["id"]
            if (not isinstance(identity, str) or not identity.startswith("m2:") or len(identity) <= 3
                    or _PART_SEPARATOR in identity or identity in caves or type(raw.get("open", False)) is not bool):
                raise ValueError("洞府编号或门状态无效")
            minimum, maximum = vector3(raw["minimum"]), vector3(raw["maximum"])
            if any(end - start < 2. for start, end in zip(minimum, maximum, strict=True)):
                raise ValueError("洞府每边至少 2 米")
            if any(all(a < d and c < b for a, b, c, d in zip(
                    minimum, maximum, other.minimum, other.maximum, strict=True)) for other in caves.values()):
                raise ValueError("洞府内部不能重叠")
            caves[identity] = Cave(identity, minimum, maximum, raw.get("open", False))
        return cls(caves)

    def to_dict(self) -> dict:
        return {"caves": [asdict(cave) for cave in self.caves.values()]}

    def describe(self, positions: list[Position]) -> dict:
        def interior(point):
            return next((cave.id for cave in self.caves.values() if all(a <= b < c for a, b, c in zip(
                cave.minimum, point, cave.maximum, strict=True))), None)

        return {**self.to_dict(), "positions": [{"position": point, "cave": interior(point)} for point in positions]}

    def _pieces(self, cx: int, cz: int):
        left, right = cx * CHUNK_SIZE_M, (cx + 1) * CHUNK_SIZE_M
        near, far = cz * CHUNK_SIZE_M, (cz + 1) * CHUNK_SIZE_M
        for cave in self.caves.values():
            x0, _, z0 = cave.minimum
            x1, _, z1 = cave.maximum
            if x1 + _WALL_M <= left or right <= x0 - _WALL_M or z1 + _WALL_M <= near or far <= z0 - _WALL_M:
                continue
            for part, low, high in cave.slabs():
                start = max(left, low[0]), low[1], max(near, low[2])
                end = min(right, high[0]), high[1], min(far, high[2])
                if any(b <= a for a, b in zip(start, end, strict=True)):
                    continue
                identity = f"{cave.id}{_PART_SEPARATOR}{part}:{cx}:{cz}"
                half = tuple((b - a) / 2 for a, b in zip(start, end, strict=True))
                position = tuple(a + side for a, side in zip(start, half, strict=True))
                door = part == "door"
                yield Entity(identity, "rock", position, half=half, mass=2600 * 8 * half[0] * half[1] * half[2],
                             static=True, solid=not door or not cave.open, kind="cave_door" if door else "cave_wall")

    def bind(self, world: WorldState, coords: set[ChunkCoord]) -> None:
        if coords == self.bound_chunks:
            return
        for coord in sorted(coords - self.bound_chunks):
            for piece in self._pieces(*coord):
                existing = world.entities.get(piece.id)
                if existing is None:
                    world.add(piece)
                else:
                    existing.solid = piece.solid
        # 先用相邻区块的墙体完成扫掠，再按玩家新位置加载区块。边缘构件不进入实体表。
        fringe = {(cx + dx, cz + dz) for cx, cz in coords for dx in (-1, 0, 1) for dz in (-1, 0, 1)} - coords
        self.edge_obstacles = tuple(piece for coord in sorted(fringe) for piece in self._pieces(*coord))
        self.bound_chunks = frozenset(coords)

    def apply_doors(self, world: WorldState, ctx: StepContext) -> None:
        # 同一步对同一扇门只处理最后一道操作，保持状态与碰撞一致。
        actions = {action.target: action for action in ctx.actions if action.kind in _DOOR_ACTIONS}
        for target, action in actions.items():
            cave = self.caves.get(target)
            actor = world.entities.get(action.source or "player")
            desired = action.kind == "open_door"
            if (cave is None or cave.open == desired or actor is None or actor.kind not in {"player", "character"}
                    or actor.integrity <= 0. or actor.health <= 0.):
                continue
            low, high = cave.gate
            nearest = tuple(max(a, min(b, value)) for a, b, value in zip(low, high, actor.pos, strict=True))
            if dist(actor.pos, nearest) > _GATE_REACH_M:
                continue
            if not desired and any(entity.solid and entity.integrity > 0. and not owns_structure(entity.id)
                                   and not (entity.attached_to or entity.container_id)
                                   and all(a < x + h and x - h < b for a, b, x, h in zip(
                                       low, high, entity.pos, entity.half, strict=True))
                                   for entity in world.entities.values()):
                continue
            cave.open = desired
            for entity in (*world.entities.values(), *self.edge_obstacles):
                if entity.id.startswith(cave.id + _PART_SEPARATOR + "door:"):
                    entity.solid = not desired
            ctx.drafts.append(Event(world.tick, "cave_door_open" if desired else "cave_door_close",
                                    cave.id, actor.id, nearest))

    def collision_cue(self, world: WorldState, ctx: StepContext, door: Entity, body: Entity) -> None:
        cave_id, _, part = door.id.partition(_PART_SEPARATOR)
        if part.startswith("door:") and cave_id in self.caves:
            ctx.drafts.append(Event(world.tick, "cave_door_collision", cave_id, body.id, body.pos))


def owns_structure(identity: str) -> bool:
    return identity.startswith("m2:") and _PART_SEPARATOR in identity


def is_structure(entity: Entity) -> bool:
    return entity.kind in {"cave_door", "cave_wall"} and owns_structure(entity.id)
