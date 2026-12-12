"""修仙世界的唯一身份、持有权与不可逆事件。"""

from bisect import bisect_right
from dataclasses import dataclass, replace

from worldmodel.schema.protocol import coordinate
from worldmodel.schema.units import ChunkCoord


_REGION_KINDS = {"spawn_creature", "spawn_item", "move_creature", "move_item", "milestone"}


def _event_key(value: object) -> str:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise ValueError("身份和事件编号须为首尾无空白的非空字符串")
    return value


def identity_key(value: object) -> str:
    key = _event_key(value)
    if not key.startswith("m2:") or len(key) == len("m2:"):
        raise ValueError("修仙实体与里程碑身份须以 m2: 开头")
    return key


@dataclass(frozen=True, slots=True)
class CultivationEvent:
    event_id: str
    kind: str
    identity: str
    region: ChunkCoord | None = None
    holder: str | None = None

    @classmethod
    def parse(cls, data: object) -> "CultivationEvent":
        if not isinstance(data, dict):
            raise ValueError("修仙事件须为对象")
        kind = data.get("kind")
        fields = {"event_id", "kind", "identity"}
        if not isinstance(kind, str):
            raise ValueError("缺少修仙事件类型")
        if kind in _REGION_KINDS:
            fields.add("region")
        elif kind == "transfer_item":
            fields.add("holder" if "holder" in data else "region")
        elif kind not in {"kill_creature", "consume_item"}:
            raise ValueError(f"未知修仙事件类型 {kind}")
        if data.keys() != fields:
            raise ValueError(f"{kind} 的修仙事件字段不匹配")
        region = coordinate(data["region"]) if "region" in data else None
        holder = identity_key(data["holder"]) if "holder" in data else None
        return cls(_event_key(data["event_id"]), kind, identity_key(data["identity"]), region, holder)

    def to_dict(self) -> dict:
        data = {"event_id": self.event_id, "kind": self.kind, "identity": self.identity}
        if self.region is not None:
            data["region"] = self.region
        if self.holder is not None:
            data["holder"] = self.holder
        return data


@dataclass(frozen=True, slots=True)
class IdentityState:
    kind: str
    region: ChunkCoord
    holder: str | None = None
    alive: bool = True
    tick: int = 0
    consumed: bool = False


@dataclass(slots=True)
class LedgerBatch:
    events: dict[str, CultivationEvent]
    changes: dict[str, IdentityState]


class CultivationLedger:
    def __init__(self) -> None:
        self._events: dict[str, tuple[int, CultivationEvent]] = {}
        self._history: dict[str, list[tuple[int, IdentityState]]] = {}

    def _state(self, identity: str, tick: int | None = None) -> IdentityState | None:
        history = self._history.get(identity)
        if history is None:
            return None
        if tick is None:
            return history[-1][1]
        index = bisect_right(history, tick, key=lambda entry: entry[0])
        return history[index - 1][1] if index else None

    def _prior_event(self, event_id: str) -> CultivationEvent | None:
        previous = self._events.get(event_id)
        return previous[1] if previous is not None else None

    def inspect(self, identity: str, at_tick: int) -> dict | None:
        state = self._state(identity, at_tick)
        if state is None:
            return None
        if state.kind == "item":
            if state.consumed:
                return {"kind": "item", "region": state.region, "holder": None, "consumed": True}
            carrier = self._state(state.holder, at_tick) if state.holder is not None else None
            return {"kind": "item", "region": carrier.region if carrier else state.region,
                    "holder": state.holder if carrier and carrier.alive else None}
        data = {"kind": state.kind, "region": state.region}
        if state.kind == "creature":
            data["alive"] = state.alive
        else:
            data["tick"] = state.tick
        return data

    def prepare(self, tick: int, events: list) -> LedgerBatch:
        pending, changes = {}, {}

        def current(identity):
            return changes[identity] if identity in changes else self._state(identity)

        for raw in events:
            event = CultivationEvent.parse(raw)
            prior = pending.get(event.event_id)
            if prior is None:
                prior = self._prior_event(event.event_id)
            if prior is not None:
                if prior != event:
                    raise ValueError(f"事件编号 {event.event_id} 已用于不同内容")
                continue

            state = current(event.identity)
            if event.kind in {"spawn_creature", "spawn_item", "milestone"}:
                if state is not None:
                    raise ValueError(f"身份 {event.identity} 已登记")
                kind = event.kind.removeprefix("spawn_")
                changes[event.identity] = IdentityState(kind, event.region, tick=tick)
            elif event.kind in {"move_creature", "kill_creature"}:
                if state is None or state.kind != "creature" or not state.alive:
                    raise ValueError(f"{event.identity} 不是存活生物")
                if event.kind == "move_creature":
                    if state.region == event.region:
                        raise ValueError("迁移必须进入另一区块")
                    changes[event.identity] = replace(state, region=event.region)
                else:
                    changes[event.identity] = replace(state, alive=False)
            elif event.kind == "move_item":
                if state is None or state.kind != "item" or state.consumed:
                    raise ValueError(f"{event.identity} 不是可移动的唯一物品")
                carrier = current(state.holder) if state.holder is not None else None
                region = carrier.region if carrier is not None else state.region
                if (carrier is not None and carrier.alive) or region == event.region:
                    raise ValueError("只有脱手物品才能独立跨区")
                changes[event.identity] = replace(state, holder=None, region=event.region)
            else:
                if state is None or state.kind != "item":
                    raise ValueError(f"{event.identity} 不是已登记的唯一物品")
                if state.consumed:
                    raise ValueError(f"物品 {event.identity} 已消耗")
                old_holder = current(state.holder) if state.holder is not None else None
                region = old_holder.region if old_holder else state.region
                consumed = event.kind == "consume_item"
                if event.holder is not None:
                    holder = current(event.holder)
                    if holder is None or holder.kind != "creature" or not holder.alive:
                        raise ValueError(f"{event.holder} 不是存活持有人")
                    if holder.region != region:
                        raise ValueError("物品与新持有人必须在同一区块")
                elif not consumed and event.region != region:
                    raise ValueError("物品只能放在当前区块")
                changes[event.identity] = replace(state, region=region, holder=event.holder,
                                                  consumed=consumed)
            pending[event.event_id] = event
        return LedgerBatch(pending, changes)

    def commit(self, tick: int, batch: LedgerBatch) -> None:
        for identity, state in batch.changes.items():
            self._history.setdefault(identity, []).append((tick, state))
        self._events.update((key, (tick, event)) for key, event in batch.events.items())

    def record_replayed_item_move(self, tick: int, source: ChunkCoord, raw: dict) -> bool:
        """按物理世界步补记脱手物品越界。该物品已有较新的权威变更时拒绝回填。"""
        event = CultivationEvent.parse(raw)
        if tick < 1 or event.kind != "move_item" or event.region == source:
            raise ValueError("回放移动需要有效的世界步和两个区块")
        previous = self._events.get(event.event_id)
        if previous is not None:
            return previous == (tick, event)
        history = self._history.get(event.identity)
        if not history or history[-1][0] > tick:
            return False
        state = self.inspect(event.identity, tick)
        if state["kind"] != "item" or state.get("consumed") or state["holder"] is not None or state["region"] != source:
            return False
        self.commit(tick, self.prepare(tick, [raw]))
        return True

    def to_data(self) -> list:
        # 回访可以晚于真实越界步。稳定排序保留同一步的权威发布顺序。
        return [[tick, event.to_dict()] for tick, event in sorted(self._events.values(), key=lambda row: row[0])]

    @classmethod
    def from_data(cls, data: object, world_tick: int) -> "CultivationLedger":
        if not isinstance(data, list):
            raise ValueError("修仙流水须为事件列表")
        ledger = cls()
        previous = 1
        for row in data:
            if not isinstance(row, list) or len(row) != 2:
                raise ValueError("无效的修仙流水记录")
            tick, raw = row
            if type(tick) is not int or not previous <= tick <= world_tick:
                raise ValueError("修仙流水时点必须有序且不大于世界步")
            batch = ledger.prepare(tick, [raw])
            if not batch.events:
                raise ValueError("修仙流水含重复事件")
            ledger.commit(tick, batch)
            previous = tick
        return ledger


class CultivationStep(CultivationLedger):
    """物理步骤看到本步准备和发生的事件，成功后才并入永久账本。"""

    def __init__(self, ledger: CultivationLedger, tick: int, prepared: LedgerBatch | None = None) -> None:
        super().__init__()
        self._ledger = ledger
        self._tick = tick
        if prepared is not None:
            self.commit(tick, prepared)

    def _state(self, identity: str, tick: int | None = None) -> IdentityState | None:
        return super()._state(identity, tick) or self._ledger._state(identity, tick)

    def _prior_event(self, event_id: str) -> CultivationEvent | None:
        return super()._prior_event(event_id) or self._ledger._prior_event(event_id)

    def to_data(self) -> list:
        return self._ledger.to_data() + super().to_data()

    def publish(self) -> None:
        if self._events:
            self._ledger.commit(self._tick, LedgerBatch(
                {key: event for key, (_, event) in self._events.items()},
                {key: history[-1][1] for key, history in self._history.items()},
            ))
