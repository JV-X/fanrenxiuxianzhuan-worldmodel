"""通过 M2 服务检查月华蓄积、阵眼供能和破阵修葺。"""

from math import dist, isclose

from worldmodel.exams.m2_cases_relics import (
    _PLAYER, _action, _entity, _event, _identity, _register, _relics, _saved_snapshot, _step,
)


def _moon_capacity(request, inputs):
    start = inputs["start"]
    request(op="start", **start)
    bottle, herb = inputs["bottle"], inputs["herb"]
    exposed = start["position"]

    def state():
        return request(op="m2_state", domain="resources")["scene"]["bottle"]

    def moonlight(position):
        return request(op="m2_environment", positions=[position])["field"][0]["moonlight"]

    def transfer(label, **fields):
        return _event("transfer_item", bottle, label, **fields)

    def apply():
        return {"kind": "apply_green_liquid", "target": herb}

    _step(request)
    unheld = state()
    unheld_moon = moonlight(exposed)
    _register(request, inputs["region"], items=[bottle])
    first = state()
    first_moon = moonlight(exposed)
    _step(request)
    second = state()
    second_moon = moonlight(exposed)
    cap_ticks = first["charge_ticks"]

    request(op="teleport", position=inputs["shelter"])
    _step(request, ticks=8)
    sheltered = state()
    blocked_moon = moonlight(inputs["shelter"])
    request(op="teleport", position=exposed)
    _step(request, ticks=2)
    near_cap = state()
    formed_at = _step(request)["tick"]
    first_drop = state()
    restored = _saved_snapshot(request)
    restored_drop = state()
    _step(request, ticks=12)
    still_full = state()

    used, repeated = _step(request, apply(), apply())["m2_results"]
    empty = state()
    _step(request, ticks=cap_ticks + 2)
    second_drop = state()
    used_again = _step(request, apply())["m2_results"][0]
    off_frame = _step(request, events=[transfer("leave-bottle", region=inputs["region"])])
    time = off_frame["tick"]
    while time < inputs["day_tick"]:
        time = _step(request, ticks=min(240, inputs["day_tick"] - time))["tick"]
    daylight = _step(request, events=[transfer("recover-at-day", holder=_PLAYER)])
    _step(request, ticks=cap_ticks + 2)
    daytime = state()
    return {
        "bottle_requires_holder": unheld_moon > 0. and unheld["charge"] == unheld["drops_generated"] == 0,
        "bottle_accumulates_each_lit_step": (
            0 < first["charge"] < second["charge"] < 1.
            and isclose(first["charge"], first_moon / cap_ticks)
            and isclose(second["charge"] - first["charge"], second_moon / cap_ticks)
        ),
        "bottle_preserves_partial_charge_under_cover": blocked_moon == 0. and sheltered == second,
        "bottle_waits_for_capacity": .75 < near_cap["charge"] < 1. and near_cap["drops"] == 0
            and near_cap["drops_generated"] == 0,
        "bottle_first_drop_at_capacity": first_drop["charge"] == first_drop["drops"] == first_drop["drops_generated"] == 1,
        "bottle_does_not_duplicate_after_reload": (
            restored["tick"] == formed_at and first_drop == restored_drop == still_full
        ),
        "bottle_requires_fresh_charge_and_allocates_new_dose": (
            used["ok"] and not repeated["ok"] and empty["charge"] == empty["drops"] == 0
            and empty["drops_generated"] == 1 and second_drop["charge"] == second_drop["drops"] == 1
            and second_drop["drops_generated"] == 2
            and used_again["ok"] and used["dose"] == f"{bottle}#drop:1" and used_again["dose"] == f"{bottle}#drop:2"
        ),
        "bottle_stays_empty_in_daylight": daylight["tick"] == inputs["day_tick"] + 1
            and moonlight(exposed) == 0. and _identity(request, bottle)["holder"] == _PLAYER
            and daytime["charge"] == daytime["drops"] == 0 and daytime["drops_generated"] == 2,
    }


def _ward_channels(request, inputs):
    eye = inputs["eye"]
    fuel, reserve, foreign = inputs["stones"]
    observer, target, walker = (row["id"] for row in inputs["creatures"])
    region = inputs["region"]

    def action(kind, **fields):
        return _action(kind, formation=eye, **fields)

    def ward():
        return _relics(request)["formations"][eye]

    def walker_x():
        creatures = request(op="m2_state", domain="ecology")["scene"]["creatures"]
        return next(row["position"][0] for row in creatures if row["id"] == walker)

    def find_target():
        view = request(op="m2_state", domain="ecology", creature_id=observer)["perception"]
        return (target in view["vision"], any(clue.get("identity") == target for clue in view["spirit"]))

    def registered_stone(stone, owner):
        return [_event("spawn_item", stone, "registered", region=region),
                _event("transfer_item", stone, "initial-owner", holder=owner)]

    rival = inputs["rival"]
    registration = [_event("spawn_creature", owner, "registered", region=region) for owner in (_PLAYER, rival)]
    registration += registered_stone(fuel, _PLAYER) + registered_stone(reserve, _PLAYER)
    registration += registered_stone(foreign, rival)
    channel_trials = {}
    for channel in ("physical", "visible", "spirit"):
        config = {**inputs["formation"], "channels": {channel: 1.}}
        request(op="start", **inputs["start"], m2_world={
            "relics": {"items": {stone: {"kind": "spirit_stone"} for stone in inputs["stones"]},
                       "formations": {eye: config}},
            "ecology": {"creatures": inputs["creatures"]},
        })
        without_stone = _step(request, action("feed_formation", stone=foreign),
                              action("set_formation", enabled=True), events=registration)
        unfed = ward()
        clear = find_target()
        enabled = _step(request, action("feed_formation", stone=fuel), action("set_formation", enabled=True))
        states, frames = [ward()], []
        sight_active = find_target()
        before_stride = walker_x()
        for _ in range(3):
            frames.append(_step(request))
            states.append(ward())
        after_stride = walker_x()
        depleted_sight = find_target()
        no_restart = _step(request, action("feed_formation", stone=fuel), action("set_formation", enabled=True))
        final_stride = walker_x()
        ending = ward()
        depletion_notices = [frame["tick"] for frame in (*frames, no_restart)
                             for result in frame["m2_results"] if result["kind"] == "formation_depleted"
                             and result["formation"] == eye]
        channel_trials[channel] = {
            "ward_only_spends_owned_fresh_stone": (
                not any(result["applied"] for result in without_stone["m2_results"])
                and not unfed["active"] and unfed["energy"] == 0
                and all(result["applied"] for result in enabled["m2_results"])
                and enabled["m2_results"][0]["energy"] == 20 and _identity(request, fuel)["consumed"]
                and _identity(request, foreign)["holder"] == rival
                and not any(result.get("applied") for result in no_restart["m2_results"])
            ),
            "ward_energy_decreases_with_stock_limit": [row["energy"] for row in states] == [20, 13, 6, 0],
            "ward_depletion_closes_once": (
                [row["active"] for row in states] == [True, True, True, False]
                and not ending["active"] and not ending["broken"] and ending["energy"] == 0
                and depletion_notices == [frames[-1]["tick"]]
            ),
            "clear": clear,
            "sight_active": sight_active,
            "depleted_sight": depleted_sight,
            "while_active_stride": after_stride - before_stride,
            "after_depletion_stride": final_stride - after_stride,
        }

    refilled = _step(request, action("feed_formation", stone=reserve), action("set_formation", enabled=True))
    _step(request)
    close = _step(request, action("set_formation", enabled=False))
    closed = ward()
    _step(request, ticks=5)
    keys = ("ward_only_spends_owned_fresh_stone", "ward_energy_decreases_with_stock_limit", "ward_depletion_closes_once")
    return {
        **{key: all(row[key] for row in channel_trials.values()) for key in keys},
        "ward_manual_close_preserves_charge": (
            all(result["applied"] for result in refilled["m2_results"]) and _identity(request, reserve)["consumed"]
            and close["m2_results"][0]["applied"] and not closed["active"] and 0 < closed["energy"] < 20
            and closed == ward()
        ),
        "ward_channels_act_independently": all(
            row["clear"] == row["depleted_sight"] == (True, True)
            and row["sight_active"] == (channel != "visible", channel != "spirit")
            and isclose(row["while_active_stride"], 0. if channel == "physical" else .75)
            and isclose(row["after_depletion_stride"], .25)
            for channel, row in channel_trials.items()
        ),
    }


def _ward_repair(request, inputs):
    eye = inputs["eye"]
    fuel, repair, replacement_fuel = inputs["stones"]

    def action(kind, **fields):
        return _action(kind, formation=eye, **fields)

    def ward():
        return _relics(request)["formations"][eye]

    def start(feedback):
        request(op="start", **inputs["start"], m2_world={"relics": {
            "items": {stone: {"kind": "spirit_stone"} for stone in inputs["stones"]},
            "formations": {eye: {**inputs["formation"], "feedback": feedback}},
        }})
        _register(request, inputs["region"], items=inputs["stones"])
        _step(request, action("feed_formation", stone=fuel), action("set_formation", enabled=True))
        _step(request, ticks=2)

    break_eye = action("break_formation")
    reopen = action("set_formation", enabled=True)
    start(0.)
    quiet_charge = ward()["energy"]
    quiet_break = _step(request, break_eye)
    quiet_state = ward()
    start(.75)
    intact = ward()
    before_health = request(op="snapshot")["snapshot"]["player"]["health"]
    first_break = _step(request, break_eye, break_eye)
    broken, rejected = first_break["m2_results"]
    broken_state = ward()
    restored = _saved_snapshot(request)
    restored_state = ward()
    denied = _step(request, break_eye, reopen, action("feed_formation", stone=replacement_fuel),
                   action("repair_formation", stone=fuel))
    still_broken = ward()
    repair_results = _step(request, action("repair_formation", stone=repair), reopen,
                           action("repair_formation", stone=replacement_fuel))["m2_results"]
    repaired = ward()
    repair_consumed = _identity(request, repair)["consumed"]
    remaining_stone_held = _identity(request, replacement_fuel)["holder"] == _PLAYER
    refuel, rearmed = _step(request, action("feed_formation", stone=replacement_fuel), reopen)["m2_results"]
    new_break = _step(request, break_eye)
    new_broken = new_break["m2_results"][0]
    new_repeat = _step(request, break_eye)
    return {
        "ward_break_without_feedback_disperses_charge": (
            quiet_charge == 14 and quiet_break["m2_results"][0]["applied"]
            and quiet_break["m2_results"][0]["feedback"] == 0 and quiet_break["player"]["health"] == 100
            and not quiet_state["active"] and quiet_state["broken"] and quiet_state["energy"] == 0
        ),
        "ward_feedback_is_bounded_by_current_charge": (
            intact["active"] and intact["energy"] == 14 and broken["applied"] and broken["feedback"] == 10.5
            and before_health - first_break["player"]["health"] == broken["feedback"]
            and not broken_state["active"] and broken_state["broken"] and broken_state["energy"] == 0
        ),
        "ward_break_event_and_damage_do_not_repeat_on_reload": (
            bool(broken["event_id"]) and not rejected["applied"] and "event_id" not in rejected
            and restored["tick"] == first_break["tick"] and restored_state == broken_state
            and restored["player"]["health"] == first_break["player"]["health"] == denied["player"]["health"]
            and all(not result["applied"] and "event_id" not in result for result in denied["m2_results"])
            and still_broken == broken_state
        ),
        "ward_repair_requires_a_fresh_stone_then_new_charge": (
            [result["applied"] for result in repair_results] == [True, False, False]
            and repair_consumed and remaining_stone_held and not repaired["broken"] and not repaired["active"]
            and repaired["revision"] == broken_state["revision"] + 1 and repaired["energy"] == 0
            and refuel["applied"] and rearmed["applied"] and _identity(request, replacement_fuel)["consumed"]
        ),
        "ward_new_break_emits_once_for_new_revision": (
            new_broken["applied"] and new_broken["event_id"] != broken["event_id"]
            and new_broken["feedback"] == 15 and denied["player"]["health"] - new_break["player"]["health"] == 15
            and not new_repeat["m2_results"][0]["applied"] and "event_id" not in new_repeat["m2_results"][0]
            and new_repeat["player"]["health"] == new_break["player"]["health"]
            and ward()["broken"] and not ward()["active"]
        ),
    }


def _storage_boundaries(request, inputs):
    start, region = inputs["start"], inputs["region"]
    bag, second, sealed = inputs["bags"]
    cargo, overflow, remote, foreign = inputs["cargo"]
    rival = inputs["rival"]
    request(op="start", **start)
    events = [_event("spawn_creature", who, "registered", region=region) for who in (_PLAYER, rival)]
    for item in (*inputs["bags"], *inputs["cargo"]):
        events.extend([_event("spawn_item", item, "registered", region=region),
                       _event("transfer_item", item, "initial-owner", holder=rival if item == foreign else _PLAYER)])
    _step(request, events=events)

    def store(container, item):
        return _action("store_item", container=container, item=item)

    def get(container, item):
        return _action("retrieve_item", container=container, item=item)

    def hidden(frame):
        objects = [row for row in frame["entities"] if row["id"] == cargo]
        return len(objects) == 1 and not objects[0]["solid"] and objects[0]["container_id"] == bag

    responses = _step(request, store(sealed, cargo), store(bag, remote), store(bag, foreign),
                      store(bag, bag), store(bag, cargo), store(bag, overflow), store(second, cargo),
                      get(second, cargo))
    sealed_out, far_out, rival_out, self_out, stored, oversize, duplicate, wrong_get = responses["m2_results"]
    before_bypass = _relics(request)["stored"]
    retained = _saved_snapshot(request)
    throw = {"kind": "throw", "target": cargo, "source": bag, "vector": [3, 2, 0]}
    bypass = request(op="step", actions=[throw])["snapshot"]
    away = request(op="teleport", position=inputs["away"])["snapshot"]
    request(op="step", actions=[throw])
    returned = request(op="teleport", position=start["position"])["snapshot"]
    after_bypass = _relics(request)["stored"]
    retrieved = _step(request, get(bag, cargo), get(bag, cargo))
    taken, repeated = retrieved["m2_results"]
    cargo_row = _entity(retrieved, cargo)
    nested = _step(request, store(second, bag), store(bag, second))
    outer, cycle = nested["m2_results"]
    current_owner = _identity(request, cargo)["holder"]

    relics = start["m2_world"]["relics"]
    reduced_items = {**relics["items"], bag: {**relics["items"][bag], "capacity": inputs["capacity"] - 5e-10}}
    request(op="start", **{**start, "m2_world": {"relics": {**relics, "items": reduced_items}}})
    barely_over = _step(request, store(bag, cargo), events=events)

    poses = {row["id"]: row["pos"] for row in start["m2_entities"]}
    cargo_top = [poses[cargo][0], poses[cargo][1] + .375, poses[cargo][2]]
    supported = [{**row, "support_parent": cargo, "solid": True, "pos": cargo_top}
                 if row["id"] == bag else row for row in start["m2_entities"]]
    request(op="start", **{**start, "m2_entities": supported})
    mixed_cycle = _step(request, store(bag, cargo), events=events)
    return {
        "storage_checks_reach_owner_and_seal": not any(result["applied"] for result in (sealed_out, far_out, rival_out))
            and _identity(request, foreign)["holder"] == rival,
        "storage_accepts_exact_capacity_and_refuses_excess": (
            stored["applied"] and stored["occupied"] == inputs["capacity"] and not oversize["applied"]
            and _entity(responses, overflow)["container_id"] is None
            and not barely_over["m2_results"][0]["applied"] and _entity(barely_over, cargo)["container_id"] is None
        ),
        "storage_only_one_parent_no_cycles": (
            not self_out["applied"] and not duplicate["applied"] and not wrong_get["applied"]
            and outer["applied"] and not cycle["applied"] and _entity(nested, bag)["container_id"] == second
            and _entity(nested, second)["container_id"] is None
            and _entity(mixed_cycle, bag)["support_parent"] == cargo
            and not mixed_cycle["m2_results"][0]["applied"] and _entity(mixed_cycle, cargo)["container_id"] is None
        ),
        "storage_preserves_hidden_entity_until_retrieval": (
            hidden(responses) and hidden(retained) and hidden(bypass) and hidden(returned)
            and away["current_chunk"] != returned["current_chunk"]
            and cargo in before_bypass and cargo in after_bypass
            and taken["applied"] and not repeated["applied"] and cargo_row["container_id"] is None
            and cargo_row["solid"] and current_owner == _PLAYER
        ),
    }


def _attachment_trace(request, inputs):
    start = inputs["start"]
    item, carrier, rider, prop = (inputs[key] for key in ("item", "carrier", "rider", "prop"))
    entities = start["m2_entities"]
    initial = request(op="start", **start)["snapshot"]
    _register(request, inputs["region"], items=[item])

    equipped = _step(request, _action("equip_relic", item=item))
    travel = request(op="step", actions=[{"kind": "waypoint", "target": "player", "vector": [1, 0, 0], "amount": 4}])[
        "snapshot"]
    cut = _step(request, _action("detach_relic", item=item))
    settled = _step(request, ticks=18)

    def offset(frame, child, parent):
        parent_state = frame["player"] if parent == "player" else _entity(frame, parent)
        return tuple(x - y for x, y in zip(_entity(frame, child)["pos"], parent_state["pos"], strict=True))

    flight = {"kind": "fly", "target": rider, "vector": [1, 0, 0], "amount": 20}
    riding = request(op="step", ticks=8, actions=[flight])["snapshot"]
    jump = request(op="step", actions=[{"kind": "jump", "target": rider}])["snapshot"]
    free = _step(request, ticks=4)
    holder = _identity(request, item)["holder"]
    malformed = [
        [{**row, "attached_to": carrier, "container_id": rider} if row["id"] == prop else row for row in entities],
        [{**row, "attached_to": rider} if row["id"] == carrier else row for row in entities],
    ]
    invalid = [request(op="start", ok=False, **{**start, "m2_entities": rows}) for rows in malformed]
    return {
        "association_rejects_two_parents_and_cycles": all(not response["ok"] for response in invalid),
        "association_equipped_relic_follows_carrier": (
            equipped["m2_results"][0]["applied"] and _entity(travel, item)["attached_to"] == "player"
            and _entity(travel, item)["container_id"] is None and dist(travel["player"]["pos"], equipped["player"]["pos"]) > 0.
            and all(isclose(a, b) for a, b in zip(offset(equipped, item, "player"), offset(travel, item, "player")))
        ),
        "association_detached_relic_has_independent_motion": (
            cut["m2_results"][0]["applied"] and _entity(cut, item)["attached_to"] is None
            and _entity(settled, item)["solid"] and _entity(settled, item)["pos"][1] < _entity(cut, item)["pos"][1]
            and holder == _PLAYER
        ),
        "association_mount_and_payload_follow_then_rider_separates": (
            _entity(riding, carrier)["pos"][0] > _entity(initial, carrier)["pos"][0]
            and _entity(riding, rider)["attached_to"] == carrier
            and isclose(offset(riding, rider, carrier)[1], _entity(riding, rider)["half"][1] + _entity(riding, carrier)["half"][1])
            and all(isclose(a, b) for a, b in zip(offset(riding, prop, carrier), offset(free, prop, carrier)))
            and _entity(free, prop)["attached_to"] == carrier
            and _entity(jump, rider)["attached_to"] is None and _entity(free, rider)["attached_to"] is None
            and _entity(free, rider)["pos"][1] > _entity(jump, rider)["pos"][1]
        ),
    }


def _relic_equip_gate(request, inputs):
    start, region = inputs["start"], inputs["region"]
    item, costly, high, rival = (inputs[key] for key in ("item", "costly", "high", "rival"))
    request(op="start", **start)
    initial = _register(request, region, actors=(_PLAYER, rival), items=[costly, high])

    def equip(identity, actor=_PLAYER):
        return _action("equip_relic", actor=actor, item=identity)

    def give(holder, label):
        return _event("transfer_item", item, label, holder=holder)

    foreign = _step(request, equip(item), equip(costly), equip(high), events=[
        _event("spawn_item", item, "registered", region=region), give(rival, "rival-owner"),
    ])
    ledger_foreign = _identity(request, item)
    valid = _step(request, equip(item), equip(item), events=[give(_PLAYER, "player-owner")])
    restored = _saved_snapshot(request)
    detached = _step(request, _action("detach_relic", item=item))
    away = request(op="teleport", position=inputs["away"])["snapshot"]
    overseas = _step(request, equip(item))
    returned = request(op="teleport", position=start["position"])["snapshot"]
    reequipped = _step(request, equip(item))
    attached_transfer = request(op="step", m2_events=[give(rival, "rival-takes-back")], ok=False)
    detached_for_handoff = _step(request, _action("detach_relic", item=item))
    transferred = _step(request, equip(item), equip(item, rival), events=[give(rival, "rival-takes-back")])
    current_id = _identity(request, item)
    return {
        "equip_validates_owner_realm_and_mana_before_debit": (
            not any(row["applied"] for row in foreign["m2_results"]) and ledger_foreign["holder"] == rival
            and foreign["cultivation"]["mana"] == initial["cultivation"]["mana"]
            and not any(row["id"] in {item, costly, high} for row in foreign["entities"])
        ),
        "equip_debits_once_and_creates_one_anchor": (
            [row["applied"] for row in valid["m2_results"]] == [True, False]
            and foreign["cultivation"]["mana"] - valid["cultivation"]["mana"] == inputs["mana_cost"]
            and sum(row["id"] == item for row in valid["entities"]) == 1
            and _entity(valid, item)["attached_to"] == "player" and _entity(valid, item)["container_id"] is None
            and _entity(restored, item)["attached_to"] == "player"
        ),
        "equip_loses_anchor_on_transfer_without_duplication": (
            not attached_transfer["ok"] and detached_for_handoff["tick"] == reequipped["tick"] + 1
            and detached_for_handoff["m2_results"][0]["applied"]
            and not any(row["applied"] for row in transferred["m2_results"]) and current_id["holder"] == rival
            and sum(row["id"] == item for row in transferred["entities"]) == 1
            and _entity(transferred, item)["attached_to"] is None and _entity(transferred, item)["container_id"] is None
            and transferred["cultivation"]["mana"] == reequipped["cultivation"]["mana"]
        ),
        "equip_cannot_duplicate_a_relic_left_offscreen": (
            detached["m2_results"][0]["applied"] and detached["current_chunk"] != away["current_chunk"]
            and not any(row["id"] == item for row in overseas["entities"])
            and not overseas["m2_results"][0]["applied"]
            and overseas["cultivation"]["mana"] == detached["cultivation"]["mana"]
            and _entity(returned, item)["attached_to"] is None and reequipped["m2_results"][0]["applied"]
            and sum(row["id"] == item for row in reequipped["entities"]) == 1
        ),
    }


def _relic_durability(request, inputs):
    request(op="start", **inputs["start"])
    item, impact = inputs["items"]
    _register(request, inputs["region"], items=[item, impact])

    def relic_action(kind, identity=item, **data):
        return _action(kind, item=identity, **data)

    def durability(identity):
        return _relics(request)["items"][identity]["durability"]

    worn = _step(request, relic_action("equip_relic"), relic_action("damage_relic", amount=.375))
    before_nurture = worn["cultivation"]["mana"]
    nurtured = _step(request, relic_action("nurture_relic"), relic_action("nurture_relic"))
    destroyed = _step(request, relic_action("damage_relic", amount=1))
    restored = _saved_snapshot(request)
    replay = _step(request, relic_action("nurture_relic"), relic_action("damage_relic", amount=.5), relic_action("equip_relic"))

    collision = request(op="step", actions=[{"kind": "push", "target": inputs["striker"],
                                             "vector": [1, 0, 0], "amount": 1_500_000}])["snapshot"]
    hits = [row for row in collision["m2_results"] if row["kind"] == "relic_destroyed" and row["item"] == impact]
    after_collision = _saved_snapshot(request)
    retry_impact = _step(request, relic_action("nurture_relic", impact), relic_action("equip_relic", impact))
    return {
        "durability_damage_and_paid_nurture_clamp": (
            worn["m2_results"][1]["durability"] == _entity(worn, item)["integrity"] == .625
            and [row["durability"] for row in nurtured["m2_results"]] == [.875, 1.]
            and _entity(nurtured, item)["integrity"] == 1. and before_nurture - nurtured["cultivation"]["mana"] == 4
        ),
        "durability_zero_only_notifies_once_and_cannot_revive": (
            destroyed["m2_results"][0].get("event_id") == f"relic:destroyed:{item}"
            and _entity(destroyed, item)["attached_to"] is None and not _entity(destroyed, item)["solid"]
            and _entity(restored, item)["integrity"] == durability(item) == 0.
            and all(not row["applied"] and "event_id" not in row for row in replay["m2_results"])
            and restored["cultivation"]["mana"] == replay["cultivation"]["mana"]
            and _identity(request, item)["holder"] == _PLAYER
        ),
        "durability_natural_impact_keeps_one_destruction_notice": (
            len(hits) == 1 and hits[0].get("event_id") == f"relic:destroyed:{impact}"
            and durability(impact) == _entity(after_collision, impact)["integrity"] == 0.
            and _entity(after_collision, impact)["attached_to"] is None and not _entity(after_collision, impact)["solid"]
            and all(not row["applied"] and "event_id" not in row for row in retry_impact["m2_results"])
        ),
    }


SCENARIOS = {
    "moon_bottle_capacity": _moon_capacity, "ward_channels": _ward_channels, "ward_repair": _ward_repair,
    "storage_boundaries": _storage_boundaries, "attachment_trace": _attachment_trace,
    "relic_equip_gate": _relic_equip_gate, "relic_durability": _relic_durability,
}

COMPLETE_RULE_CRITERIA = {
    "R04-10": {"storage_boundaries": (
        ("storage_checks_reach_owner_and_seal", "eq", True),
        ("storage_accepts_exact_capacity_and_refuses_excess", "eq", True),
        ("storage_only_one_parent_no_cycles", "eq", True),
        ("storage_preserves_hidden_entity_until_retrieval", "eq", True),
    )},
    "R04-11": {"attachment_trace": (
        ("association_rejects_two_parents_and_cycles", "eq", True),
        ("association_equipped_relic_follows_carrier", "eq", True),
        ("association_detached_relic_has_independent_motion", "eq", True),
        ("association_mount_and_payload_follow_then_rider_separates", "eq", True),
    )},
    "R05-14": {"relic_durability": (
        ("durability_damage_and_paid_nurture_clamp", "eq", True),
        ("durability_zero_only_notifies_once_and_cannot_revive", "eq", True),
        ("durability_natural_impact_keeps_one_destruction_notice", "eq", True),
    )},
    "R15-01": {"relic_equip_gate": (
        ("equip_validates_owner_realm_and_mana_before_debit", "eq", True),
        ("equip_debits_once_and_creates_one_anchor", "eq", True),
        ("equip_loses_anchor_on_transfer_without_duplication", "eq", True),
        ("equip_cannot_duplicate_a_relic_left_offscreen", "eq", True),
    )},
    "R15-07": {"moon_bottle_capacity": (
        ("bottle_requires_holder", "eq", True),
        ("bottle_accumulates_each_lit_step", "eq", True),
        ("bottle_preserves_partial_charge_under_cover", "eq", True),
        ("bottle_waits_for_capacity", "eq", True),
        ("bottle_first_drop_at_capacity", "eq", True),
        ("bottle_does_not_duplicate_after_reload", "eq", True),
        ("bottle_requires_fresh_charge_and_allocates_new_dose", "eq", True),
        ("bottle_stays_empty_in_daylight", "eq", True),
    )},
    "R15-12": {"ward_channels": (
        ("ward_only_spends_owned_fresh_stone", "eq", True),
        ("ward_energy_decreases_with_stock_limit", "eq", True),
        ("ward_depletion_closes_once", "eq", True),
        ("ward_manual_close_preserves_charge", "eq", True),
        ("ward_channels_act_independently", "eq", True),
    )},
    "R15-15": {"ward_repair": (
        ("ward_break_without_feedback_disperses_charge", "eq", True),
        ("ward_feedback_is_bounded_by_current_charge", "eq", True),
        ("ward_break_event_and_damage_do_not_repeat_on_reload", "eq", True),
        ("ward_repair_requires_a_fresh_stone_then_new_charge", "eq", True),
        ("ward_new_break_emits_once_for_new_revision", "eq", True),
    )},
}
