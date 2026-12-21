"""活动区自然拾放与实体坐标共用唯一物品流水。"""

from math import dist

from worldmodel.schema.units import chunk_at


def _region(entity):
    return chunk_at(entity.pos[0], entity.pos[2])


def _carrier_identity(carrier):
    return "m2:player" if carrier.id == "player" else carrier.id


def _event(kind, entity, step, phase, **fields):
    return {"kind": kind, "identity": entity, "event_id": f"runtime:carry:{step}:{phase}:{entity}", **fields}


def validate_manual_custody(world, offscreen, events):
    """手动登记现有附着物时，持有人须与实物关联树的根一致。"""
    for event in events:
        if event.kind == "move_item":
            raise ValueError("物品跨区由物理位置写入账本")
        if event.kind not in {"spawn_item", "transfer_item", "consume_item"}:
            continue
        entities = world.entities
        if event.identity not in entities:
            entities = next((saved.entities for saved in offscreen.values() if event.identity in saved.entities), {})
        item = entities.get(event.identity)
        if item is None:
            continue
        root = item
        visited = set()
        while root is not None and (parent := root.attached_to or root.container_id) is not None:
            if parent in visited:
                root = None
                break
            visited.add(parent)
            root = world.entities.get(parent) or entities.get(parent)
        if event.kind == "spawn_item":
            if event.region != _region(root or item):
                raise ValueError("实物登记区块须与所在位置一致")
        elif item is not root and (event.kind != "transfer_item" or root is None or _carrier_identity(root) != event.holder):
            raise ValueError("已挂载物品须通过场景动作脱手或消耗")


def admit_arrival(world, ledger, item, source, tick):
    """权威账本与实物投递分别结算。过期的自由物副本不得覆盖现有状态。"""
    if ledger is None or item is None:
        return True
    state = ledger.inspect(item.id, tick)
    if state is None or state["kind"] != "item":
        return True
    if state.get("consumed") or item.id in world.entities:
        return False
    if item.attached_to is not None or item.container_id is not None:
        return True
    region = _region(item)
    if source == region:
        # 所有者可人器分离，账本投影跟随人，留置原件仍在原区。
        return state["holder"] is not None or state["region"] == region
    return state["holder"] is None and state["region"] == region


def remember_replayed_item_crossing(world, ledger, crossing):
    """源区回放确认的自然越界可回填历史。返回是否接收这条物理流水。"""
    item = crossing.entity
    if (ledger is None or crossing.kind != "entity" or item is None or not item.id.startswith("m2:")
            or item.attached_to is not None or item.container_id is not None):
        return True
    state = ledger.inspect(item.id, world.tick)
    if state is None or state["kind"] != "item":
        return True
    if item.id in world.entities or _region(item) != crossing.to_region:
        return False
    move = _event("move_item", item.id, crossing.tick, "cross", region=crossing.to_region)
    return ledger.record_replayed_item_move(crossing.tick, crossing.from_region, move)


def remember_saved_item_crossings(world, records):
    """旧档可能已发现物理越界、还未登记物品。以留存的源区流水补齐。"""
    if records.cultivation is not None:
        for crossing in records.crossings:
            if crossing.kind == "entity":
                remember_replayed_item_crossing(world, records.cultivation, crossing)


def pickup(world, ledger, item, carrier, ordinal):
    """M2 使用两米接触距离，已登记物品还需通过权属和同区检查。"""
    if ledger is None:
        return True
    if dist(item.pos, carrier.pos) > 2. or carrier.health <= 0:
        return False
    if not item.id.startswith("m2:"):
        return True
    state = ledger.inspect(item.id, world.tick)
    if state is None or state["kind"] != "item":
        return True
    region = _region(item)
    identity = _carrier_identity(carrier)
    if (state.get("consumed") or state["holder"] not in (None, identity)
            or (state["holder"] is None and state["region"] != region)
            or region != _region(carrier)):
        return False
    registered = ledger.inspect(identity, world.tick)
    if registered is None or registered["kind"] != "creature" or not registered["alive"]:
        return False
    events = []
    if registered["region"] != region:
        events.append(_event("move_creature", identity, world.tick, ordinal, region=region))
    if state["holder"] is None:
        events.append(_event("transfer_item", item.id, world.tick, ordinal, holder=identity))
    if events:
        ledger.commit(world.tick, ledger.prepare(world.tick, events))
    return True


def release(world, ledger, item, carrier, ordinal):
    if ledger is None or not item.id.startswith("m2:"):
        return True
    state = ledger.inspect(item.id, world.tick)
    if state is None or state["kind"] != "item":
        return True
    identity = _carrier_identity(carrier)
    if state.get("consumed") or state["holder"] != identity or carrier.health <= 0:
        return False
    region = _region(carrier)
    events = []
    if state["region"] != region:
        events.append(_event("move_creature", identity, world.tick, ordinal, region=region))
    events.append(_event("transfer_item", item.id, world.tick, ordinal, region=region))
    ledger.commit(world.tick, ledger.prepare(world.tick, events))
    _reset_equipment(world, item)
    return True


def _reset_equipment(world, item):
    if not item.id.startswith('m2:story:'):
        return
    scene = world.cultivation_runtime
    relics = scene.components.get('relics') if scene is not None else None
    if relics is not None:
        from worldmodel.runtime.s5_campaign import reset_equipment

        reset_equipment(item, relics)


def cross_free_item(world, ledger, entity, region):
    if ledger is None or not entity.id.startswith("m2:") or entity.attached_to or entity.container_id:
        return
    state = ledger.inspect(entity.id, world.tick)
    if (state is None or state["kind"] != "item" or state.get("consumed")
            or state["holder"] is not None or state["region"] == region):
        return
    move = _event("move_item", entity.id, world.tick, "cross", region=region)
    ledger.commit(world.tick, ledger.prepare(world.tick, [move]))


def release_dead_carriers(world, ledger):
    """载体死亡即解除实物挂载，留在倒下的位置。"""
    for item in world.entities.values():
        packed = item.container_id == "player" and item.id.startswith("m2:story:")
        if not item.id.startswith("m2:") or (item.attached_to is None and not packed):
            continue
        carrier = world.entities.get(item.attached_to or item.container_id)
        if carrier is None:
            continue
        identity = _carrier_identity(carrier)
        carrier_state = ledger.inspect(identity, world.tick)
        if carrier_state is None or carrier_state["kind"] != "creature":
            continue
        dead = carrier.health <= 0 or carrier.integrity <= 0
        if carrier_state["alive"] and not dead:
            continue
        state = ledger.inspect(item.id, world.tick)
        if (state is None or state["kind"] != "item" or state.get("consumed")
                or state["holder"] not in (None, identity)):
            continue
        if carrier_state["alive"]:
            if state["holder"] != identity:
                continue
            events = []
            region = _region(carrier)
            if region != carrier_state["region"]:
                events.append(_event("move_creature", identity, world.tick, "fall", region=region))
            events.append(_event("kill_creature", identity, world.tick, "fall"))
            ledger.commit(world.tick, ledger.prepare(world.tick, events))
        item.container_id = item.attached_to = item.support_parent = None
        item.static = False
        item.solid = item.integrity > 0
        _reset_equipment(world, item)
        cross_free_item(world, ledger, item, _region(item))
