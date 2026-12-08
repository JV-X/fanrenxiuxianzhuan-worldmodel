"""从正式服务读取动作、场外显和遗迹，供 M2 草卷校验。"""

import json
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
    return {
        "life_normal_to_death": [row["action"] for row in states] == ["normal", "hit", "dying", "death"],
        "life_health_crosses_all_states": health[0] > health[1] > 20 >= health[2] > health[3] == 0,
        "life_one_final_action": all(row["death"] == 0 for row in states[:-1]) and states[-1]["death"] == 1,
        "life_movement_filtered": live_move["player"]["stance"] == "flying"
        and ignored["player"]["pos"] == baseline["player"]["pos"]
        and ignored["player"]["vel"] == baseline["player"]["vel"],
        "life_sourced_attack_filtered": _entity(live_fire, target)["temp"] > _entity(baseline, target)["temp"]
        and _entity(ignored, target)["temp"] == _entity(baseline, target)["temp"],
        "life_external_hazard_still_settles": any(row["kind"] == "lightning" and row["target"] == "player"
                                                 for row in ignored["events"]),
        "life_magic_rejected": ignored["m2_results"][0].get("applied") is False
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
    return {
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
    request(op="step", m2_actions=[{"kind": "break_formation", "actor": "m2:player", "formation": formation}])
    present = _signals(request)["remains"]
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
    return {
        "remains_no_unsettled_marks": all(not rows for rows in pre.values()),
        "remains_known_locations": all(identity in present[category] and present[category][identity]["position"]
            is not None for category, identity in (("scorch", wood), ("corpses", beast), ("relics", relic),
                                                     ("broken_formations", formation))),
        "remains_burning_left_scorch": present["scorch"].get(wood, {}).get("strength", 0) > 0,
        "remains_save_and_revisit_same": away["current_chunk"] != region and returned["current_chunk"] == region
        and all(not rows for rows in distant.values()) and revisit == present,
        "remains_unknown_position_not_fabricated": present["relics"].get(lost) == {"position": None, "region": region},
        "remains_consumed_visible_item_removed": stone in present["relics"] and stone not in after["relics"]
        and consumed.get("consumed") is True,
        "remains_repaired_formation_removed": formation in present["broken_formations"]
        and formation not in after["broken_formations"] and repaired["m2_results"][0].get("applied") is True,
        "remains_unrelated_corpse_and_relic_still_present": beast in after["corpses"] and relic in after["relics"],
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
    "shared_spirit_and_interrupt": _shared_spirit_and_interrupt,
}

COMPLETE_RULE_CRITERIA = {
    "R13-02": {"shared_spirit_and_interrupt": tuple((key, "eq", True) for key in (
        "sharing_alone_gains_mana", "sharing_same_cell_both_gain", "sharing_no_overdraw",
        "sharing_other_cell_unaffected",
    ))},
    "R12-06": {"field_visibility": tuple((name, "eq", True) for name in (
        "visibility_four_channels", "visibility_unique_fixed_colors", "visibility_strengths_bounded",
        "visibility_above_threshold", "visibility_exact_threshold_visible", "visibility_below_threshold_hidden",
        "visibility_original_field_retained", "visibility_expired_scent_clears", "visibility_thresholds_per_channel",
    ))},
}
