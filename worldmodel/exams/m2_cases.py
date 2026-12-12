"""从 M2 服务协议读取正式题的可观察量。"""

import json
from io import StringIO
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.exams import (
    m2_cases_element_boundaries, m2_cases_environment, m2_cases_equipment_signals, m2_cases_extra, m2_cases_flight,
    m2_cases_formation_boundaries,
    m2_cases_history_boundaries, m2_cases_life, m2_cases_optics, m2_cases_overdraw,
    m2_cases_physical_boundaries, m2_cases_player_sense,
    m2_cases_practice_boundaries, m2_cases_relic_boundaries, m2_cases_relics, m2_cases_resource_boundaries,
    m2_cases_sea_weather, m2_cases_sense_boundaries, m2_cases_signals, m2_cases_society, m2_cases_spell_timing,
    m2_cases_timeskip_boundaries, m2_cases_wet_seam, m2_cases_wings,
)
from worldmodel.runtime.service import SimulationService, serve


def _spirit_eye(request, inputs):
    request(op="start", **inputs["start"])
    west = [point["spirit"] for point in request(op="m2_environment", positions=inputs["west"])["field"]]
    request(op="teleport", position=inputs["east_position"])
    east = request(op="m2_environment", positions=inputs["east"])["field"][0]["spirit"]
    return {
        "spirit_peak": request(op="m2_environment", positions=[inputs["peak"]])["field"][0]["spirit"],
        "spirit_inner": west[0],
        "spirit_edge": west[1],
        "spirit_outside": west[2],
        "spirit_seam_delta": abs(west[3] - east),
    }


def _advance(request, ticks):
    snapshot = None
    while ticks > 0:
        count = min(ticks, 240)
        snapshot = request(op="step", ticks=count)["snapshot"]
        ticks -= count
    return snapshot


def _moonlight(request, inputs):
    request(op="start", **inputs["start"])
    positions = inputs["positions"]
    night = request(op="m2_environment", positions=positions)["field"]
    request(op="step", ticks=240, actions=[
        {"kind": "weather", "vector": [0, 1, 0], "duration": 480},
    ])
    overcast = request(op="m2_environment", positions=positions)["field"]
    request(op="start", **inputs["start"])
    _advance(request, inputs["daytime_tick"])
    day = request(op="m2_environment", positions=positions)
    return {
        "moonlight_open": night[0]["moonlight"],
        "moonlight_blocked": night[1]["moonlight"],
        "moonlight_cloudy": overcast[0]["moonlight"],
        "moonlight_day": day["field"][0]["moonlight"],
        "daytime_tick": day["tick"],
    }


def _meditation(request, inputs):
    start = inputs["start"]
    request(op="start", **start)
    before = request(op="snapshot")["snapshot"]["cultivation"]
    focused = request(op="step", ticks=24, meditate=True)["snapshot"]["cultivation"]
    request(op="teleport", position=inputs["barren"])
    barren = request(op="step", ticks=24)["snapshot"]["cultivation"]
    request(op="teleport", position=start["position"])
    moving = request(op="step", actions=[
        {"kind": "move", "target": "player", "vector": [1, 0, 0]},
    ])["snapshot"]["cultivation"]
    capped_start = {**start, "m2_practice": inputs["capped_practice"]}
    request(op="start", **capped_start)
    capped = request(op="step", ticks=24, meditate=True)["snapshot"]["cultivation"]
    return {
        "mana_gained": focused["mana"] - before["mana"],
        "practice_progress": focused["progress"] - before["progress"],
        "mana_gained_barren": barren["mana"] - focused["mana"],
        "still_meditating_while_moving": moving["meditating"],
        "mana_gained_while_moving": moving["mana"] - barren["mana"],
        "mana_capped": capped["mana"],
        "realm_capacity": capped["mana_cap"],
    }


def _identity(request, identity, **query):
    return request(op="m2_identity", identity=identity, **query)["state"]


def _event(event_id, kind, identity, **fields):
    return dict(event_id=event_id, kind=kind, identity=identity, **fields)


def _identity_route(request, inputs, route):
    initial = request(op="start", **inputs["start"])["snapshot"]
    creature, item = inputs["creature"], inputs["item"]
    origin, destination = inputs["regions"]
    destination_position, away_position = inputs["positions"]
    allocated = request(op="step", m2_events=[
        _event("spawn-keeper", "spawn_creature", creature, region=origin),
        _event("spawn-object", "spawn_item", item, region=origin),
        _event("appoint-keeper", "transfer_item", item, holder=creature),
    ])["snapshot"]
    tick = allocated["tick"]

    streaming = initial["active_chunks"] == [origin]
    away = inputs["away_region"]
    expected_loaded = destination if route == "stay" else away
    if route != "stay":
        departed = request(op="teleport", position=away_position)["snapshot"]
        streaming &= departed["active_chunks"] == [away]
    move_at, half_at, death_at, end_at = inputs["ticks"]
    _advance(request, move_at - tick - 1)
    moved = request(op="step", m2_events=[
        _event("move-keeper", "move_creature", creature, region=destination),
    ])["snapshot"]
    if route == "stay":
        crossed = request(op="teleport", position=destination_position)["snapshot"]
        streaming &= crossed["active_chunks"] == [destination]
    middle = _advance(request, half_at - move_at)
    streaming &= middle["active_chunks"] == [expected_loaded] and middle["tick"] == half_at
    midpoint_chunk = middle["current_chunk"]
    if route == "split":
        halfway = request(op="teleport", position=destination_position)["snapshot"]
        midpoint_chunk = halfway["current_chunk"]
        streaming &= halfway["active_chunks"] == [destination] and halfway["tick"] == half_at
        redeparted = request(op="teleport", position=away_position)["snapshot"]
        streaming &= redeparted["active_chunks"] == [away]
    _advance(request, death_at - half_at - 1)
    dead = request(op="step", m2_events=[_event("keeper-dies", "kill_creature", creature)])["snapshot"]
    end = _advance(request, end_at - death_at)
    returned = request(op="teleport", position=destination_position)["snapshot"]
    streaming &= (
        end["active_chunks"] == [expected_loaded] and end["tick"] == end_at
        and returned["active_chunks"] == [destination] and returned["tick"] == end_at
    )

    mid_expected = inputs["away_region"] if route == "away" else destination
    return {
        "timeline": [
            _identity(request, entity, at_tick=at_tick)
            for at_tick in (1, half_at, end_at) for entity in (creature, item)
        ],
        "checkpoints": (moved["tick"], middle["tick"], dead["tick"], end["tick"]),
        "verified_streaming": streaming,
        "visited_expected_regions": (
            initial["current_chunk"] == origin and midpoint_chunk == mid_expected
            and returned["current_chunk"] == destination
        ),
    }


def _identity_migration(request, inputs):
    routes = {name: _identity_route(request, inputs, name) for name in ("stay", "away", "split")}
    expected = inputs["expected_timeline"]
    creature = inputs["creature"]
    final_tick = request(op="snapshot")["snapshot"]["tick"]
    moved_at, halfway_at, death_at, _ = routes["stay"]["checkpoints"]
    duplicate = request(op="step", ok=False, m2_events=[
        _event("second-spawn", "spawn_creature", creature, region=inputs["regions"][0]),
    ])
    dead_move = request(op="step", ok=False, m2_events=[
        _event("dead-moves", "move_creature", creature, region=inputs["regions"][0]),
    ])
    return {
        "migration_clock": final_tick,
        "route_move_tick": moved_at,
        "route_midpoint_tick": halfway_at,
        "route_death_tick": death_at,
        "route_clocks_equal": len({route["checkpoints"] for route in routes.values()}) == 1,
        "route_positions_expected": all(route["visited_expected_regions"] for route in routes.values()),
        "migration_streaming_verified": all(route["verified_streaming"] for route in routes.values()),
        "routes_match_expected": all(route["timeline"] == expected for route in routes.values()),
        "migration_before_alive": routes["stay"]["timeline"][0]["alive"],
        "migration_after_alive": routes["stay"]["timeline"][-2]["alive"],
        "migration_duplicate_allowed": duplicate["ok"],
        "migration_dead_moved": dead_move["ok"],
        "migration_invalid_steps_advanced": request(op="snapshot")["snapshot"]["tick"] - final_tick,
    }


def _ledger_round_trip(request, inputs):
    request(op="start", **inputs["start"])
    creature, item, rival = inputs["creature"], inputs["item"], inputs["rival"]
    origin, destination = inputs["regions"]
    request(op="step", m2_events=[
        _event("register-keeper", "spawn_creature", creature, region=origin),
        _event("register-item", "spawn_item", item, region=origin),
        _event("first-transfer", "transfer_item", item, holder=creature),
        _event("register-rival", "spawn_creature", rival, region=destination),
    ])
    before = request(op="snapshot")["snapshot"]["tick"]
    failed = request(op="step", ok=False, m2_events=[
        _event("walk-aborted", "move_creature", creature, region=destination),
        _event("invalid-transfer", "transfer_item", item, holder=inputs["missing"]),
    ])
    aborted_tick = request(op="snapshot")["snapshot"]["tick"]
    aborted_item = _identity(request, item)
    cross_region = request(op="step", ok=False, m2_events=[
        _event("transfer-too-far", "transfer_item", item, holder=rival),
    ])
    request(op="step", m2_events=[
        _event("keeper-crosses", "move_creature", creature, region=destination),
        _event("rival-takes", "transfer_item", item, holder=rival),
    ])
    request(op="step", m2_events=[_event("rival-dies", "kill_creature", rival)])
    request(op="teleport", position=inputs["away_position"])
    with TemporaryDirectory() as root:
        legacy_path = str(Path(root, "m1.json"))
        current_path = str(Path(root, "m2.json"))
        saved = request(op="save", path=current_path)["snapshot"]
        legacy_start = request(op="start", ruleset="m1", active_radius=0, flat_ground=0)["snapshot"]
        request(op="save", path=legacy_path)
        loaded = request(op="load", path=current_path, active_radius=0)["snapshot"]
        request(op="teleport", position=inputs["destination_position"])
        states = [_identity(request, item, at_tick=tick) for tick in (0, 1, 2, 3)]
        states.append(_identity(request, rival))
        legacy_loaded = request(op="load", path=legacy_path, active_radius=0)["snapshot"]
    return {
        "ledger_invalid_transfer_allowed": failed["ok"],
        "ledger_rejected_tick_change": aborted_tick - before,
        "ledger_rejected_batch_has_no_side_effect": aborted_item == inputs["expected_states"][1],
        "ledger_cross_region_handoff_allowed": cross_region["ok"],
        "ledger_loaded_tick_equal": loaded["tick"] == saved["tick"],
        "ledger_loaded_state_matches": states == inputs["expected_states"],
        "ledger_m1_preserved": legacy_loaded == legacy_start and "ruleset" not in legacy_loaded,
    }


def _milestone(request, inputs):
    request(op="start", **inputs["start"])
    mark = inputs["milestone"]
    event = _event("milestone-commits", "milestone", mark, region=inputs["region"])
    unknown = _identity(request, mark)
    request(op="step", ticks=3, m2_events=[event])
    request(op="teleport", position=inputs["away_position"])
    request(op="step", m2_events=[event])
    before = request(op="snapshot")["snapshot"]["tick"]
    retry_new = request(op="step", ok=False, m2_events=[dict(event, event_id="second-milestone")])
    retry_changed = request(op="step", ok=False, m2_events=[dict(event, region=inputs["other_region"])])
    after = request(op="snapshot")["snapshot"]["tick"]
    with TemporaryDirectory() as root:
        path = str(Path(root, "milestone.json"))
        request(op="save", path=path)
        request(op="start", **inputs["start"])
        request(op="load", path=path, active_radius=0)
    request(op="teleport", position=inputs["return_position"])
    state = _identity(request, mark)
    return {
        "milestone_existed_before": unknown is not None,
        "milestone_tick": state["tick"],
        "milestone_original_region": state["region"] == inputs["region"],
        "milestone_reissue_allowed": retry_new["ok"],
        "milestone_payload_change_allowed": retry_changed["ok"],
        "milestone_rejected_tick_change": after - before,
        "milestone_absent_in_past": _identity(request, mark, at_tick=0) is None,
    }


def _cast(spell, target, strength):
    return {"kind": "cast", "spell": spell, "target": target, "strength": strength}


def _water_fire(request, inputs):
    request(op="start", **inputs["start"])
    snapshot = request(op="step", m2_actions=inputs["casts"])["snapshot"]
    prepared, equal, weak, excess = snapshot["m2_results"]
    return {
        "water_casts_applied": all(cast["applied"] for cast in (prepared, equal, weak, excess)),
        "balanced_fire_remaining": equal["effects"]["fire_remaining"],
        "balanced_fire_steam": equal["effects"]["steam"],
        "balanced_fire_heat": equal["effects"]["heat_input"],
        "weak_fire_remaining": weak["effects"]["fire_remaining"],
        "weak_water_remaining": weak["effects"]["water_remaining"],
        "excess_water_remaining": excess["effects"]["water_remaining"],
        "excess_fire_remaining": excess["effects"]["fire_remaining"],
    }


def _advanced_elements(request, inputs):
    request(op="start", **inputs["start"])
    blue_id, ordinary_id, evil_id, plain_id = inputs["targets"]
    state = request(op="step", m2_actions=[
        _cast("blue_ice_flame", blue_id, .6),
        _cast("ice", ordinary_id, .6),
        _cast("fire", blue_id, .6),
        _cast("fire", ordinary_id, .6),
        _cast("bane_lightning", evil_id, .65),
        _cast("bane_lightning", plain_id, .65),
    ])["snapshot"]
    blue, ice, blue_counter, ice_counter, bane, plain = state["m2_results"]
    targets = request(op="m2_state", domain="magic")["scene"]["targets"]
    return {
        "advanced_casts_applied": all(result["applied"] for result in state["m2_results"]),
        "blue_flame_cold_flux": blue["effects"]["cold_flux"],
        "blue_flame_erosion": blue["effects"]["erosion"],
        "plain_ice_erosion": ice["effects"]["erosion"],
        "blue_flame_fire_left": blue_counter["effects"]["fire_remaining"],
        "plain_ice_fire_left": ice_counter["effects"]["fire_remaining"],
        "blue_flame_erosion_left": targets[blue_id]["erosion"],
        "bane_demonic_removed": bane["effects"]["demonic_removed"],
        "bane_ghost_removed": bane["effects"]["ghost_removed"],
        "bane_damage_gain": bane["damage"] - plain["damage"],
        "bane_ordinary_lightning_delta": bane["effects"]["ordinary_lightning"] - plain["effects"]["ordinary_lightning"],
        "bane_plain_demonic_removed": plain["effects"]["demonic_removed"],
        "bane_plain_ghost_removed": plain["effects"]["ghost_removed"],
    }


def _herd(request, inputs):
    request(op="start", **inputs["start"])
    first = request(op="step")["snapshot"]
    before = {entity["id"]: entity for entity in request(op="m2_state", domain="ecology")["scene"]["creatures"]}
    request(op="step", ticks=2)
    after = {entity["id"]: entity for entity in request(op="m2_state", domain="ecology")["scene"]["creatures"]}
    dead, leader, follower, distant_follower, alone = inputs["creatures"]
    close_gap = dist(after[follower]["position"], after[leader]["position"])
    far_start = dist(before[distant_follower]["position"], before[leader]["position"])
    far_end = dist(after[distant_follower]["position"], after[leader]["position"])
    return {
        "herd_first_tick": first["tick"],
        "herd_dead_not_selected": before[dead]["intent"]["kind"] == "dead",
        "leader_after_death": (
            before[follower]["intent"]["kind"] == "follow"
            and before[follower]["intent"]["target"] == leader
        ),
        "herd_lonely_patrols": before[alone]["intent"]["kind"] == "patrol",
        "herd_distant_follower_approaches": (
            after[distant_follower]["position"][0] < before[distant_follower]["position"][0]
            and far_end < far_start
        ),
        "herd_close_follower_stays_separate": (
            close_gap > 1 and before[follower]["position"] == after[follower]["position"]
        ),
        "herd_leader_patrol_move": after[leader]["position"][0] - before[leader]["position"][0],
        "herd_dead_position_unchanged": before[dead]["position"] == after[dead]["position"],
        "herd_death_persisted": not _identity(request, dead)["alive"],
    }


def _give_owner(request, owner, items, region):
    events = [_event("register-owner", "spawn_creature", owner, region=region)]
    for index, item in enumerate(items):
        events.extend([
            _event(f"register-item-{index}", "spawn_item", item, region=region),
            _event(f"give-item-{index}", "transfer_item", item, holder=owner),
        ])
    request(op="step", m2_events=events)


def _sword_array(request, inputs):
    owner, sword_set = inputs["owner"], inputs["sword_set"]
    blades = [f"{inputs['blade_prefix']}{number:02d}" for number in range(inputs["blade_count"])]
    projection = inputs["projection"]
    start = inputs["start"]
    items = {blade: {"kind": "sword", "set": sword_set} for blade in blades}
    items[projection] = {"kind": "sword", "set": sword_set, "projection": True}
    items[sword_set] = inputs["set_spec"]
    request(op="start", **start, m2_world={"relics": {"items": items}})
    _give_owner(request, owner, [sword_set, *blades, projection], inputs["region"])

    def relic_action(kind, item=sword_set, **fields):
        return {"kind": kind, "actor": owner, "item": item, **fields}

    full = request(op="step", m2_actions=[
        relic_action("equip_relic"), relic_action("form_sword_array"),
    ])["snapshot"]
    equipped, formed = full["m2_results"]
    lost = request(op="step", m2_actions=[
        relic_action("damage_relic", item=blades[0], amount=1), relic_action("form_sword_array"),
    ])["snapshot"]
    damaged, reduced = lost["m2_results"]
    return {
        "array_equipped": equipped["applied"],
        "array_blades": formed["available"],
        "array_complete": formed["complete"],
        "array_blade_ids_match": formed["swords"] == blades,
        "array_destroyed_durability": damaged["durability"],
        "array_after_damage": reduced["available"],
        "array_after_damage_complete": reduced["complete"],
        "array_after_damage_exact_blades": reduced["swords"] == blades[1:],
        "array_projection_counted": projection in formed["swords"] or projection in reduced["swords"],
    }


def _formation(request, inputs):
    request(op="start", **inputs["start"])
    owner, formation, stone = inputs["owner"], inputs["formation"], inputs["stone"]
    _give_owner(request, owner, [stone], inputs["region"])

    def action(kind, **fields):
        return {"kind": kind, "actor": owner, "formation": formation, **fields}

    before = request(op="step", m2_actions=[action("set_formation", enabled=True)])["snapshot"]
    broken = request(op="step", m2_actions=[
        action("feed_formation", stone=stone),
        action("set_formation", enabled=True),
        action("break_formation"),
    ])["snapshot"]
    once, enabled, damage = broken["m2_results"]
    replay = request(op="step", m2_actions=[
        action("break_formation"), action("set_formation", enabled=True),
    ])["snapshot"]
    broken_state = request(op="m2_state", domain="relics")["scene"]["formations"][formation]
    return {
        "unfed_formation_allowed": before["m2_results"][0]["applied"],
        "fed_formation_energy": once["energy"],
        "fed_formation_enabled": enabled["active"],
        "fed_stone_consumed": _identity(request, stone)["consumed"],
        "broken_formation_feedback": damage["feedback"],
        "broken_formation_health": broken["player"]["health"],
        "broken_formation_active": broken_state["active"],
        "broken_formation_energy": broken_state["energy"],
        "broken_formation_emissions": sum("event_id" in result for result in (*broken["m2_results"], *replay["m2_results"])),
        "broken_formation_rebreak": replay["m2_results"][0]["applied"],
        "broken_formation_reopen": replay["m2_results"][1]["applied"],
    }


def _perception(request, inputs):
    ecology = inputs["ecology"]
    request(op="start", **inputs["start"], m2_world={"ecology": ecology})

    def perceive(creature):
        return request(op="m2_state", domain="ecology", creature_id=creature)["perception"]

    def identities(observation):
        return {clue.get("identity") for clue in observation["spirit"]}

    observer = inputs["observer"]
    target = inputs["target"]
    open_sight = perceive(observer)
    mortal = perceive(inputs["mortal"])
    probe_ids = inputs["threshold_probes"]
    threshold_clues = {}
    for probe in probe_ids:
        visible = [creature for creature in ecology["creatures"]
                   if creature["id"] in (probe, observer)]
        request(op="start", **inputs["start"], m2_world={
            "ecology": {**ecology, "creatures": visible},
        })
        threshold_clues[probe] = len(perceive(observer)["spirit"])
    request(op="start", **inputs["start"], m2_world={
        "ecology": {**ecology, "barriers": inputs["barriers"]},
    })
    screened = perceive(observer)
    return {
        "spirit_open_find_target": target in identities(open_sight),
        "spirit_open_has_coarse_clue": None in identities(open_sight),
        "spirit_open_clues": len(open_sight["spirit"]),
        "spirit_boundary_inside": threshold_clues[probe_ids[0]],
        "spirit_boundary_exact": threshold_clues[probe_ids[1]],
        "spirit_boundary_outside": threshold_clues[probe_ids[2]],
        "spirit_mortal_clues": len(mortal["spirit"]),
        "spirit_screened_find_target": target in identities(screened),
        "spirit_screened_clues": len(screened["spirit"]),
        "spirit_screened_vision_preserved": target in screened["vision"] and open_sight["vision"] == screened["vision"],
        "spirit_screened_hearing_preserved": bool(screened["hearing"]) and screened["hearing"] == open_sight["hearing"],
        "perception_hearing_no_identity": all("identity" not in clue for clue in open_sight["hearing"]),
    }


def _moon_bottle(request, inputs):
    request(op="start", **inputs["start"])
    bottle = inputs["bottle"]
    herb, second_herb = inputs["herbs"]
    _give_owner(request, inputs["owner"], [bottle], inputs["region"])

    def resources():
        return request(op="m2_state", domain="resources")["scene"]

    request(op="step", ticks=5)
    shielded = resources()["bottle"]
    request(op="teleport", position=inputs["clearing"])
    request(op="step", ticks=12)
    charged = resources()["bottle"]
    unheld = request(op="step", m2_events=[
        _event("drop-gourd", "transfer_item", bottle, region=inputs["region"]),
    ], m2_actions=[
        {"kind": "apply_green_liquid", "target": herb},
    ])["snapshot"]["m2_results"][0]
    unheld_drops = resources()["bottle"]["drops"]
    result = request(op="step", m2_actions=[
        {"kind": "apply_green_liquid", "target": inputs["missing_herb"]},
        {"kind": "apply_green_liquid", "target": herb},
        {"kind": "apply_green_liquid", "target": second_herb},
    ], m2_events=[
        _event("recover-gourd", "transfer_item", bottle, holder=inputs["owner"]),
    ])["snapshot"]["m2_results"]
    missed, applied, empty = result
    state = resources()
    return {
        "moon_bottle_shielded_drops": shielded["drops"],
        "moon_bottle_shielded_charge": shielded["charge"],
        "moon_bottle_clearing_charge": charged["charge"],
        "moon_bottle_clearing_drops": charged["drops"],
        "moon_bottle_total_drops_generated": charged["drops_generated"],
        "green_liquid_without_holder_accepted": unheld["ok"],
        "green_liquid_without_holder_drops": unheld_drops,
        "green_liquid_invalid_accepted": missed["ok"],
        "green_liquid_herb_accepted": applied["ok"],
        "green_liquid_mature_progress": state["plants"][herb]["progress"],
        "green_liquid_empty_accepted": empty["ok"],
        "green_liquid_remaining_drops": state["bottle"]["drops"],
        "green_liquid_untreated_progress": state["plants"][second_herb]["progress"],
    }


def _blood_trial(request, inputs):
    request(op="start", **inputs["start"])
    entrance = inputs["start"]["position"]
    action = {"kind": "enter_event", "event": "blood_trial"}

    def enter(*, ticks=1):
        return request(op="step", ticks=ticks, m2_actions=[action])["snapshot"]["m2_results"]

    early, = enter()
    opened, entered = enter()
    duplicate, = enter()
    departed = request(op="teleport", position=inputs["away"])["snapshot"]
    request(op="step")
    closed, closure_decision = enter()
    with TemporaryDirectory() as root:
        path = str(Path(root, "blood-trial.json"))
        request(op="save", path=path)
        request(op="load", path=path, active_radius=0)
    visited = request(op="teleport", position=entrance)["snapshot"]
    returned, = enter()
    return {
        "blood_trial_early_allowed": early["accepted"],
        "blood_trial_open_tick": _identity(request, opened["event_id"])["tick"],
        "blood_trial_open_notice": opened["kind"] == "blood_trial_open",
        "blood_trial_entered": entered["accepted"],
        "blood_trial_duplicate_admission": duplicate["new_admission"],
        "blood_trial_close_tick": _identity(request, closed["event_id"])["tick"],
        "blood_trial_close_notice": closed["kind"] == "blood_trial_close",
        "blood_trial_offscreen_verified": (
            departed["active_chunks"] == [inputs["away_region"]]
            and visited["active_chunks"] == [inputs["entrance_region"]]
        ),
        "blood_trial_at_closing_allowed": closure_decision["accepted"] or closure_decision["reason"] != "event_closed",
        "blood_trial_closed_after_reload": not returned["accepted"] and returned["reason"] == "event_closed",
        "blood_trial_original_admission_kept": _identity(request, entered["event_id"])["tick"] == 2,
    }


SCENARIOS = {
    "spirit_eye": _spirit_eye,
    "moonlight": _moonlight,
    "meditation": _meditation,
    "identity_migration": _identity_migration,
    "ledger_round_trip": _ledger_round_trip,
    "milestone": _milestone,
    "water_fire": _water_fire,
    "advanced_elements": _advanced_elements,
    "herd": _herd,
    "sword_array": _sword_array,
    "formation": _formation,
    "perception": _perception,
    "moon_bottle": _moon_bottle,
    "blood_trial": _blood_trial,
}

# 每条完整规则的必需场景及判据。判分清单的标签必须与这份登记吻合。
COMPLETE_RULE_CRITERIA = {
    "R01-10": {"spirit_eye": (
        ("spirit_peak", "eq", 1),
        ("spirit_inner", "gt", .64), ("spirit_inner", "lt", .66),
        ("spirit_edge", "eq", .2), ("spirit_outside", "eq", .2),
    )},
    "R02-09": {
        "moonlight": (
            ("moonlight_open", "eq", 1), ("moonlight_blocked", "eq", 0),
            ("moonlight_cloudy", "eq", 0), ("moonlight_day", "eq", 0),
            ("daytime_tick", "eq", 8641),
        ),
        "moon_bottle": (("moon_bottle_shielded_drops", "eq", 0), ("moon_bottle_shielded_charge", "eq", 0)),
    },
    "R02-14": {"blood_trial": (
        ("blood_trial_early_allowed", "eq", False), ("blood_trial_open_tick", "eq", 2),
        ("blood_trial_duplicate_admission", "eq", False), ("blood_trial_close_tick", "eq", 5),
        ("blood_trial_at_closing_allowed", "eq", False), ("blood_trial_offscreen_verified", "eq", True),
    )},
    "R07-06": {"herd": (
        ("herd_first_tick", "eq", 1), ("herd_dead_not_selected", "eq", True),
        ("leader_after_death", "eq", True), ("herd_lonely_patrols", "eq", True),
        ("herd_leader_patrol_move", "gt", .07), ("herd_dead_position_unchanged", "eq", True),
        ("herd_death_persisted", "eq", True), ("herd_distant_follower_approaches", "eq", True),
        ("herd_close_follower_stays_separate", "eq", True),
    )},
    "R11-05": {
        "identity_migration": (
            ("routes_match_expected", "eq", True), ("migration_streaming_verified", "eq", True),
            ("migration_clock", "eq", 14401), ("route_clocks_equal", "eq", True),
            ("route_move_tick", "eq", 3601), ("route_midpoint_tick", "eq", 7201),
            ("route_death_tick", "eq", 10801),
        ),
        "ledger_round_trip": (
            ("ledger_invalid_transfer_allowed", "eq", False), ("ledger_rejected_tick_change", "eq", 0),
            ("ledger_rejected_batch_has_no_side_effect", "eq", True),
            ("ledger_cross_region_handoff_allowed", "eq", False),
        ),
    },
    "R11-09": {"ledger_round_trip": (
        ("ledger_loaded_tick_equal", "eq", True), ("ledger_loaded_state_matches", "eq", True),
        ("ledger_m1_preserved", "eq", True),
    )},
    "R13-03": {"water_fire": (
        ("water_casts_applied", "eq", True), ("balanced_fire_remaining", "eq", 0),
        ("balanced_fire_steam", "gt", 0), ("balanced_fire_heat", "gt", 0),
        ("weak_fire_remaining", "gt", 0), ("weak_water_remaining", "eq", 0),
        ("excess_water_remaining", "gt", 0), ("excess_fire_remaining", "eq", 0),
    )},
    "R13-10": {"advanced_elements": (
        ("bane_demonic_removed", "eq", .4), ("bane_ghost_removed", "eq", .2),
        ("bane_damage_gain", "gt", 0), ("bane_ordinary_lightning_delta", "lt", 0),
        ("bane_plain_demonic_removed", "eq", 0), ("bane_plain_ghost_removed", "eq", 0),
    )},
    "R13-12": {"advanced_elements": (
        ("advanced_casts_applied", "eq", True),
        ("blue_flame_cold_flux", "lt", 0), ("blue_flame_cold_flux", "ge", -.6),
        ("blue_flame_erosion", "gt", 0), ("blue_flame_erosion", "le", 1),
    )},
    "R14-04": {"perception": (
        ("spirit_open_find_target", "eq", True), ("spirit_open_has_coarse_clue", "eq", True),
        ("spirit_open_clues", "eq", 2), ("spirit_mortal_clues", "eq", 0),
        ("spirit_boundary_inside", "eq", 1), ("spirit_boundary_exact", "eq", 0),
        ("spirit_boundary_outside", "eq", 0),
    )},
    "R15-02": {"sword_array": (
        ("array_equipped", "eq", True), ("array_blades", "eq", 72), ("array_complete", "eq", True),
        ("array_blade_ids_match", "eq", True), ("array_destroyed_durability", "eq", 0),
        ("array_after_damage", "eq", 71), ("array_after_damage_complete", "eq", False),
        ("array_after_damage_exact_blades", "eq", True), ("array_projection_counted", "eq", False),
    )},
    "R15-08": {"moon_bottle": (
        ("green_liquid_invalid_accepted", "eq", False), ("green_liquid_herb_accepted", "eq", True),
        ("green_liquid_mature_progress", "eq", 1), ("green_liquid_empty_accepted", "eq", False),
        ("green_liquid_remaining_drops", "eq", 0), ("green_liquid_untreated_progress", "eq", .15),
        ("green_liquid_without_holder_accepted", "eq", False), ("green_liquid_without_holder_drops", "eq", 1),
    )},
    "R16-06": {"blood_trial": (
        ("blood_trial_open_notice", "eq", True), ("blood_trial_entered", "eq", True),
        ("blood_trial_close_notice", "eq", True), ("blood_trial_closed_after_reload", "eq", True),
        ("blood_trial_original_admission_kept", "eq", True),
    )},
}


for extra in (
    m2_cases_element_boundaries, m2_cases_environment, m2_cases_equipment_signals, m2_cases_extra, m2_cases_flight,
    m2_cases_formation_boundaries,
    m2_cases_history_boundaries, m2_cases_life, m2_cases_optics, m2_cases_overdraw,
    m2_cases_physical_boundaries, m2_cases_player_sense,
    m2_cases_practice_boundaries, m2_cases_relic_boundaries, m2_cases_relics, m2_cases_resource_boundaries,
    m2_cases_sea_weather, m2_cases_sense_boundaries, m2_cases_signals, m2_cases_society, m2_cases_spell_timing,
    m2_cases_timeskip_boundaries, m2_cases_wet_seam, m2_cases_wings,
):
    if SCENARIOS.keys() & extra.SCENARIOS.keys() or COMPLETE_RULE_CRITERIA.keys() & extra.COMPLETE_RULE_CRITERIA.keys():
        raise ValueError("重复登记的 M2 场景或完整规则判据")
    SCENARIOS.update(extra.SCENARIOS)
    COMPLETE_RULE_CRITERIA.update(extra.COMPLETE_RULE_CRITERIA)


def run_case(case, *, service_factory=SimulationService):
    service = service_factory()

    def request(*, op, ok=True, **payload):
        if op == "start":
            payload = {**payload, "seed": case["seed"], "ruleset": payload.get("ruleset", "m2")}
        reply = StringIO()
        serve(service, StringIO(json.dumps({"op": op, **payload}, allow_nan=False)), reply)
        result = json.loads(reply.getvalue())
        if ok and not result["ok"]:
            raise ValueError(f"{op} 请求失败：{result.get('error')}")
        if op in ("start", "load") and result["ok"] and result["snapshot"]["seed"] != case["seed"]:
            raise ValueError(f"{op} 的实际世界种子与考题种子不一致")
        return result

    try:
        return SCENARIOS[case["scenario"]](request, case["inputs"])
    finally:
        service.close()
