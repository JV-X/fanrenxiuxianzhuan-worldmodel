"""从正式服务读取动作、场外显和遗迹，供 M2 草卷校验。"""

import json
from math import dist, isclose
from pathlib import Path
from tempfile import TemporaryDirectory


def _signals(request):
    return request(op="m2_state", domain="signals")["scene"]


def _entity(snapshot, identity):
    return next(entity for entity in snapshot["entities"] if entity["id"] == identity)


def _player_death_controls(request, inputs):
    start = inputs["start"]
    origin = start["position"]
    target = start["m2_entities"][0]["id"]
    steering = {"kind": "waypoint", "target": "player", "vector": [1, 0, 0], "amount": 10}
    fire = {"kind": "fire", "source": "player", "position": origin, "vector": [10, 0, 0], "amount": 500}
    strike = {"kind": "lightning", "target": "player", "position": origin, "amount": inputs["strike"]}
    cast = {"kind": "cast", "spell": "fire", "target": target, "strength": .5}

    def open_world():
        initial = request(op="start", **start)["snapshot"]
        request(op="step", m2_events=[{"event_id": "player-spawn", "kind": "spawn_creature",
                                      "region": initial["current_chunk"], "identity": "m2:player"}])
        return initial

    open_world()
    live_move = request(op="step", actions=[steering])["snapshot"]
    open_world()
    live_fire = request(op="step", actions=[fire])["snapshot"]
    open_world()
    live_cast = request(op="step", m2_actions=[cast])["snapshot"]["m2_results"][0]

    def death_route(actions):
        initial = open_world()
        states = [_signals(request)["entities"]["player"]]
        health = [initial["player"]["health"]]
        for _ in range(3):
            struck = request(op="step", actions=[strike])["snapshot"]
            states.append(_signals(request)["entities"]["player"])
            health.append(struck["player"]["health"])
        after = request(op="step", actions=[*actions, strike], m2_actions=[cast])["snapshot"]
        return states, health, after

    _, _, baseline = death_route([])
    states, health, ignored = death_route([steering, fire])
    ledger = request(op="m2_identity", identity="m2:player")["state"]
    later = _signals(request)["entities"]["player"]
    return {
        "life_normal_to_death": [row["action"] for row in states] == ["normal", "hit", "dying", "death"],
        "life_health_crosses_all_states": health[0] > health[1] > 20 >= health[2] > health[3] == 0,
        "life_one_final_action": all(row["death"] == 0 for row in states[:-1]) and states[-1]["death"] == 1
        and later["action"] == "death" and later["death"] == 1,
        "life_injury_tracks_settled_loss": all(isclose(row["injury"], 1. - life / 100.)
                                               for row, life in zip(states, health, strict=True)),
        "life_movement_filtered": live_move["player"]["stance"] == "flying"
        and ignored["player"]["pos"] == baseline["player"]["pos"]
        and ignored["player"]["vel"] == baseline["player"]["vel"],
        "life_sourced_attack_filtered": _entity(live_fire, target)["temp"] > _entity(baseline, target)["temp"]
        and _entity(ignored, target)["temp"] == _entity(baseline, target)["temp"],
        "life_external_hazard_still_settles": any(row["kind"] == "lightning" and row["target"] == "player"
                                                 for row in ignored["events"]),
        "life_magic_rejected": live_cast.get("applied") is True and live_cast.get("mana_spent", 0) > 0
        and ignored["m2_results"][0].get("applied") is False
        and ignored["m2_results"][0].get("mana_spent") == 0,
        "life_ledger_keeps_dead_identity": ledger == {"kind": "creature", "region": ignored["current_chunk"],
                                                        "alive": False},
    }


def _field_visibility(request, inputs):
    request(op="start", **inputs["start"])
    positions = inputs["positions"]
    originals = request(op="m2_environment", positions=positions)["field"]
    bright, threshold, faint = request(op="m2_environment", positions=positions, signals=True)["field"]
    channels = {"spirit", "scent", "miasma", "ghost"}
    levels = [row["signals"] for row in (bright, threshold, faint)]
    configured = request(op="m2_environment", positions=[positions[0]], signals=True,
                         thresholds=inputs["thresholds"])["field"][0]["signals"]
    lowered = request(op="m2_environment", positions=[positions[2]], signals=True,
                      thresholds=inputs["lowered_thresholds"])["field"][0]["signals"]
    request(op="step", ticks=inputs["scent_end"])
    faded = request(op="m2_environment", positions=[positions[0]], signals=True)["field"][0]["signals"]
    return {
        "visibility_four_channels": all(set(row) == channels for row in levels),
        "visibility_unique_fixed_colors": len({row["color"] for row in levels[0].values()}) == 4
        and all(row[name]["color"] == levels[0][name]["color"] for row in levels for name in channels),
        "visibility_strengths_bounded": all(0 <= row["strength"] <= 1 for point in levels for row in point.values()),
        "visibility_above_threshold": all(levels[0][name]["strength"] > .05 for name in channels),
        "visibility_exact_threshold_visible": all(levels[1][name]["strength"] == .05 for name in channels),
        "visibility_below_threshold_hidden": all(levels[2][name]["strength"] == 0 for name in channels)
        and all(0 < faint[name] < .05 for name in channels - {"scent"}),
        "visibility_original_field_retained": [
            {name: value for name, value in row.items() if name != "signals"} for row in (bright, threshold, faint)
        ] == originals,
        "visibility_expired_scent_clears": faded["scent"]["strength"] == 0
        and faded["spirit"]["strength"] == levels[0]["spirit"]["strength"],
        "visibility_thresholds_per_channel": all(
            configured[name]["strength"] == (levels[0][name]["strength"] if can_see else 0.)
            and configured[name]["color"] == levels[0][name]["color"]
            for name, can_see in inputs["configured_visibility"].items()
        ) and {name for name, row in lowered.items() if row["strength"] > 0} == set(inputs["lowered_visibility"]),
    }


def _condition_visibility(request, inputs):
    request(op="start", **inputs["start"])
    mortal, survivor, clear = inputs["creatures"]
    onset = _signals(request)["entities"]
    request(op="step")
    settled = _signals(request)["entities"]
    request(op="step", ticks=inputs["recovery_ticks"])
    recovered = _signals(request)["entities"]
    names = ("injury", "frozen", "poison", "death")
    result = {
        "condition_strengths_bounded": all(0 <= frame[identity][name] <= 1
                                           for frame in (onset, settled, recovered)
                                           for identity in (mortal, survivor, clear) for name in names),
        "condition_overlap_preserved": all(0 < settled[survivor][name] <= 1 for name in names[:-1])
        and settled[survivor]["action"] == "frozen",
        "condition_death_takes_priority": onset[mortal]["action"] == "dying"
        and settled[mortal]["action"] == "death" and settled[mortal]["death"] == 1
        and all(settled[mortal][name] > 0 for name in names[:-1]),
        "condition_poison_reduces_then_expires": 0 < settled[survivor]["poison"] < onset[survivor]["poison"]
        and recovered[survivor]["poison"] == 0 and recovered[survivor]["death"] == 0,
        "condition_corpse_visual_poison_clears": recovered[mortal]["poison"] == 0
        and recovered[mortal]["action"] == "death",
        "condition_healthy_control_has_no_effects": all(frame[clear]["action"] == "normal"
            and all(frame[clear][name] == 0 for name in names) for frame in (onset, settled, recovered)),
    }
    if "isolated" in inputs:
        isolated = inputs["isolated"]
        result["condition_actions_match_isolated_states"] = all(
            settled[identity]["action"] == action and settled[identity][intensity] > 0
            and settled[identity]["death"] == 0
            for identity, action, intensity in isolated
        ) and all(onset[identity]["action"] == action for identity, action, _ in isolated)
        result["condition_poison_only_action_fades"] = all(
            recovered[identity]["poison"] == 0 and recovered[identity]["action"] != "poisoned"
            for identity, action, _ in isolated if action == "poisoned"
        )
    return result


def _persistent_remains(request, inputs):
    start = inputs["start"]
    wood, beast, relic, stone, formation, lost = inputs["identities"]
    initial = request(op="start", **start)["snapshot"]
    region = initial["current_chunk"]

    def spawn(identity, kind):
        return {"event_id": f"stage:spawn:{identity}", "kind": f"spawn_{kind}", "identity": identity,
                "region": region}

    pre = _signals(request)["remains"]
    request(op="step", m2_events=[spawn("m2:player", "creature"), *[spawn(i, "item") for i in (relic, stone, lost)]])
    broken = request(op="step", m2_actions=[{"kind": "break_formation", "actor": "m2:player",
                                            "formation": formation}])["snapshot"]
    present = _signals(request)["remains"]
    body = next(row for row in request(op="m2_state", domain="ecology")["scene"]["creatures"] if row["id"] == beast)
    array = request(op="m2_state", domain="relics")["scene"]["formations"][formation]
    request(op="teleport", position=inputs["away"])
    request(op="teleport", position=start["position"])
    direct_revisit = _signals(request)["remains"]
    with TemporaryDirectory() as directory:
        path = str(Path(directory, "遗迹.json"))
        away = request(op="teleport", position=inputs["away"])["snapshot"]
        distant = _signals(request)["remains"]
        request(op="save", path=path)
        request(op="load", path=path, active_radius=0)
        returned = request(op="teleport", position=start["position"])["snapshot"]
        revisit = _signals(request)["remains"]
    repaired = request(op="step", m2_events=[{"event_id": "stage:pick-stone", "kind": "transfer_item",
                                             "identity": stone, "holder": "m2:player"}], m2_actions=[{
        "kind": "repair_formation", "actor": "m2:player", "formation": formation, "stone": stone,
    }])["snapshot"]
    after = _signals(request)["remains"]
    consumed = request(op="m2_identity", identity=stone)["state"]
    request(op="teleport", position=inputs["away"])
    request(op="teleport", position=start["position"])
    after_revisit = _signals(request)["remains"]
    return {
        "remains_no_unsettled_marks": all(not rows for rows in pre.values()),
        "remains_known_locations": all(identity in present[category] and present[category][identity]["position"]
            is not None for category, identity in (("scorch", wood), ("corpses", beast), ("relics", relic),
                                                     ("broken_formations", formation))),
        "remains_burning_left_scorch": present["scorch"].get(wood, {}).get("strength", 0) > 0,
        "remains_exact_persistent_sources": (
            present["scorch"].get(wood) == {"position": _entity(broken, wood)["pos"], "region": region,
                                           "strength": _entity(broken, wood)["char_level"]}
            and body["death_tick"] is not None
            and present["corpses"].get(beast) == {"position": body["position"], "region": region}
            and present["relics"].get(relic) == {"position": _entity(broken, relic)["pos"], "region": region}
            and array["broken"] and present["broken_formations"].get(formation) == {
                "position": array["position"], "region": region, "revision": array["revision"]}
        ),
        "remains_save_and_revisit_same": away["current_chunk"] != region and returned["current_chunk"] == region
        and all(not rows for rows in distant.values()) and direct_revisit == revisit == present,
        "remains_unknown_position_not_fabricated": present["relics"].get(lost) == {"position": None, "region": region},
        "remains_consumed_visible_item_removed": stone in present["relics"] and stone not in after["relics"]
        and stone not in after_revisit["relics"] and consumed.get("consumed") is True,
        "remains_repaired_formation_removed": formation in present["broken_formations"]
        and formation not in after["broken_formations"] and repaired["m2_results"][0].get("applied") is True,
        "remains_unrelated_corpse_and_relic_still_present": beast in after["corpses"] and relic in after["relics"],
    }


def _injury_recovery(request, inputs):
    request(op="start", **inputs["start"])

    def actors():
        return {row["id"].split(":", 1)[1]: row for row in
                request(op="m2_state", domain="ecology")["scene"]["creatures"]}

    before = actors()
    request(op="step")
    first = actors()
    request(op="step", ticks=inputs["comparison_ticks"])
    early = actors()
    request(op="step", ticks=inputs["recovery_ticks"])
    resting = actors()
    request(op="step", ticks=inputs["comparison_ticks"])
    late = actors()

    def matches_net_damage(initial, final):
        wounds = min(1., initial["injury"] + (initial["health"] - final["health"]) / 100.)
        return final["health"] < initial["health"] and isclose(final["injury"], wounds, abs_tol=1e-12)

    def moved(first_frame, last_frame, actor):
        return dist(first_frame[actor]["position"], last_frame[actor]["position"])

    return {
        "injury_net_damage_carries_over": matches_net_damage(before["poisoned"], first["poisoned"])
        and matches_net_damage(first["poisoned"], late["poisoned"]),
        "injury_overkill_counts_remaining_health": first["struck"]["health"] == 0
        and matches_net_damage(before["struck"], first["struck"]),
        "injury_active_poison_blocks_recovery": late["poisoned"]["poison"] > 0
        and late["poisoned"]["injury"] > first["poisoned"]["injury"]
        and late["resting"]["injury"] < first["resting"]["injury"],
        "injury_saturates_and_stays_bounded": late["saturated"]["injury"] == 1
        and all(0 <= row["injury"] <= 1 for frame in (before, first, early, resting, late) for row in frame.values()),
        "injury_after_death_does_not_heal": first["struck"]["health"] == late["struck"]["health"] == 0
        and first["struck"]["injury"] == late["struck"]["injury"]
        and first["struck"]["death_tick"] == late["struck"]["death_tick"],
        "injury_recovery_restores_pace": 0 < moved(first, early, "resting")
        < moved(resting, late, "resting") < moved(resting, late, "healthy"),
        "injury_unhurt_control_unchanged": late["healthy"]["injury"] == 0 and late["healthy"]["health"] == 100,
    }


def _world_notifications(request, inputs):
    start = inputs["start"]
    player, formation = "m2:player", inputs["formation"]
    eligible, unqualified = inputs["creatures"]
    source, destination = inputs["portals"]
    portal_command = {"kind": "teleport", "actor": player, "portal": source, "event_id": "notice-span"}
    break_command = {"kind": "break_formation", "actor": player, "formation": formation}
    promotion = {"kind": "breakthrough"}
    cues = {"formation_break", "portal_travel", "nascent_soul_omen", "nascent_soul_escape"}

    def notices():
        return _signals(request).get("notifications", [])

    def scene_events(frame):
        return [event for event in frame["events"] if event["kind"] in cues]

    def state(identity):
        return request(op="m2_identity", identity=identity)["state"]

    origin = request(op="start", **start)["snapshot"]["current_chunk"]
    opening = notices()
    permits = inputs["permits"]
    first = request(op="step", m2_events=[
        {"kind": "spawn_creature", "event_id": "register-player", "identity": player, "region": origin},
        *[{"kind": "spawn_item", "event_id": f"spawn:{item}", "identity": item, "region": origin}
          for item in permits],
    ], m2_actions=[portal_command])["snapshot"]
    escape = notices()
    at_home = request(op="step", m2_events=[
        {"kind": "transfer_item", "event_id": f"take:{item}", "identity": item, "holder": player}
        for item in permits
    ], m2_actions=[break_command, break_command, promotion, promotion])["snapshot"]
    home = {notice["kind"]: notice for notice in notices()}
    crossed = request(op="step", m2_actions=[portal_command])["snapshot"]
    arrival = notices()
    duplicate = request(op="step", m2_actions=[{**portal_command, "portal": destination}])["snapshot"]
    expected = {
        "formation_break": f"relic:break:{formation}:0",
        "portal_travel": "relic:teleport:notice-span",
        "nascent_soul_omen": "practice:breakthrough:4",
        "nascent_soul_escape": f"ecology:spawn:{eligible}:nascent_soul",
    }
    with TemporaryDirectory() as directory:
        path = str(Path(directory, "notices.json"))
        request(op="save", path=path)
        fresh_load = request(op="load", path=path, active_radius=0)["snapshot"]
        loaded_while_fresh = notices()
        request(op="step", ticks=inputs["ttl"] - 2)
        before_expiry = notices()
        expired = request(op="step")["snapshot"]
        after_expiry = notices()
        crossed_identity = state(player)
        request(op="save", path=path)
        expired_load = request(op="load", path=path, active_radius=0)["snapshot"]
        request(op="teleport", position=start["position"])
        after_revisit = notices()
    first_kind = [row["kind"] for row in scene_events(first)]
    pulse = scene_events(first) + scene_events(at_home) + scene_events(crossed)
    visible = [*home.values(), *arrival]
    verified = {notice["kind"]: notice["event_id"] for notice in visible}
    lasting = {"formation": state(f"m2:{expected['formation_break']}"),
               "promotion": state("m2:player-breakthrough:4"), "soul": state(f"{eligible}:nascent_soul"),
               "body": state(eligible)}
    return {
        "notice_stable_after_success": len(pulse) == len(visible) == 4 and verified == expected
        and {event["kind"]: event["target"] for event in pulse} == expected,
        "notice_both_channels_and_position": len({notice["visual"] for notice in visible}) == 4
        and len({notice["sound"] for notice in visible}) == 4 and all(
            notice["position"] == event["position"] and notice["tick"] == event["tick"]
            and notice["expires_tick"] == event["tick"] + event["ttl"] == event["tick"] + inputs["ttl"]
            for notice in visible for event in pulse if notice["event_id"] == event["target"]
        ) and bool(arrival) and arrival[0]["position"] == crossed["player"]["pos"],
        "notice_disallowed_causes_silent": not opening and first["m2_results"][0]["applied"] is False
        and first_kind == ["nascent_soul_escape"] and len(escape) == 1 and state(f"{unqualified}:nascent_soul") is None,
        "notice_no_duplicate_or_reload_pulse": [result["applied"] for result in at_home["m2_results"]]
        == [True, False, True, False] and duplicate["m2_results"][0]["applied"] is False
        and not scene_events(duplicate) and not scene_events(fresh_load) and loaded_while_fresh == arrival,
        "notice_expires_at_boundary_and_stays_clear": bool(arrival) and before_expiry == arrival
        and not after_expiry and not after_revisit and not scene_events(expired_load) and not scene_events(expired),
        "notice_does_not_replace_permanent_state": lasting["formation"] is not None and lasting["promotion"] is not None
        and lasting["soul"] is not None and lasting["soul"]["alive"] and not lasting["body"]["alive"]
        and crossed_identity["region"] == crossed["current_chunk"] != origin
        and formation in _signals(request)["remains"]["broken_formations"],
    }



def _shared_spirit_and_interrupt(request, inputs):
    start = inputs["start"]
    local = inputs["local"]
    remote = inputs["remote"]

    def read_pair(with_local):
        plants = {remote: {"position": [91, 1, 62], "growth_ticks": 1}}
        if with_local:
            plants[local] = {"position": [84, 1, 61], "growth_ticks": 1}
        request(op="start", **dict(start, m2_world={"resources": {"plants": plants}}))
        with TemporaryDirectory() as directory:
            path = Path(directory, "wet-court.json")
            request(op="save", path=str(path))
            fixture = json.loads(path.read_text(encoding="utf-8"))
            fixture["world"]["day_ticks"] = 2
            chunk, = fixture["world"]["chunks"]
            chunk.update(base_temp=16, base_humidity=.8, soil_wetness=.8)
            path.write_text(json.dumps(fixture, allow_nan=False), encoding="utf-8")
            request(op="load", path=str(path), active_radius=0)
        first = request(op="step", meditate=True)["snapshot"]
        herbs = request(op="m2_state", domain="resources")["scene"]["plants"]
        return first["cultivation"]["mana"], herbs

    alone, single = read_pair(False)
    shared, herbs = read_pair(True)
    local_progress = herbs[local]["progress"]
    # 独处实际吸收量是供给基准，独立的满供灵草应在一拍进度内成熟。
    excess = shared / alone + local_progress if alone else 2.
    interrupted = request(op="step", actions=[{
        "kind": "lightning", "target": "player", "position": start["position"], "amount": 2,
    }])["snapshot"]
    return {
        "sharing_alone_gains_mana": alone > 0.,
        "sharing_same_cell_both_gain": 0. < shared < alone and 0. < local_progress < 1.,
        "sharing_no_overdraw": abs(excess - 1.) < 1e-9,
        "sharing_other_cell_unaffected": 0. < single[remote]["progress"] == herbs[remote]["progress"],
        "sharing_hit_detected": interrupted["player"]["health"] < 100.,
        "sharing_hit_cancels_recovery": interrupted["cultivation"]["meditating"] is False
        and interrupted["cultivation"]["mana"] == shared,
    }

SCENARIOS = {
    "player_death_controls": _player_death_controls,
    "field_visibility": _field_visibility,
    "condition_visibility": _condition_visibility,
    "persistent_remains": _persistent_remains,
    "injury_recovery": _injury_recovery,
    "world_notifications": _world_notifications,
    "shared_spirit_and_interrupt": _shared_spirit_and_interrupt,
}

COMPLETE_RULE_CRITERIA = {
    "R05-12": {"injury_recovery": tuple((name, "eq", True) for name in (
        "injury_net_damage_carries_over", "injury_overkill_counts_remaining_health",
        "injury_active_poison_blocks_recovery", "injury_saturates_and_stays_bounded",
        "injury_after_death_does_not_heal", "injury_recovery_restores_pace", "injury_unhurt_control_unchanged",
    ))},
    "R08-06": {"player_death_controls": tuple((name, "eq", True) for name in (
        "life_normal_to_death", "life_health_crosses_all_states", "life_one_final_action",
        "life_injury_tracks_settled_loss", "life_movement_filtered", "life_sourced_attack_filtered",
        "life_external_hazard_still_settles", "life_magic_rejected", "life_ledger_keeps_dead_identity",
    ))},
    "R13-02": {"shared_spirit_and_interrupt": tuple((key, "eq", True) for key in (
        "sharing_alone_gains_mana", "sharing_same_cell_both_gain", "sharing_no_overdraw",
        "sharing_other_cell_unaffected",
    ))},
    "R12-06": {"field_visibility": tuple((name, "eq", True) for name in (
        "visibility_four_channels", "visibility_unique_fixed_colors", "visibility_strengths_bounded",
        "visibility_above_threshold", "visibility_exact_threshold_visible", "visibility_below_threshold_hidden",
        "visibility_original_field_retained", "visibility_expired_scent_clears", "visibility_thresholds_per_channel",
    ))},
    "R12-07": {"condition_visibility": tuple((name, "eq", True) for name in (
        "condition_strengths_bounded", "condition_overlap_preserved", "condition_death_takes_priority",
        "condition_poison_reduces_then_expires", "condition_corpse_visual_poison_clears",
        "condition_healthy_control_has_no_effects", "condition_actions_match_isolated_states",
        "condition_poison_only_action_fades",
    ))},
    "R12-09": {"world_notifications": tuple((name, "eq", True) for name in (
        "notice_stable_after_success", "notice_both_channels_and_position", "notice_disallowed_causes_silent",
        "notice_no_duplicate_or_reload_pulse", "notice_expires_at_boundary_and_stays_clear",
        "notice_does_not_replace_permanent_state",
    ))},
    "R12-10": {"persistent_remains": tuple((name, "eq", True) for name in (
        "remains_no_unsettled_marks", "remains_known_locations", "remains_burning_left_scorch",
        "remains_exact_persistent_sources", "remains_save_and_revisit_same", "remains_unknown_position_not_fabricated",
        "remains_consumed_visible_item_removed", "remains_repaired_formation_removed",
        "remains_unrelated_corpse_and_relic_still_present",
    ))},
}
