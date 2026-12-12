"""经 JSONL 协议量测吐纳、境界、施法和突破。"""

from math import dist, hypot, isclose
from pathlib import Path
from tempfile import TemporaryDirectory


def _start(request, position, *, realm=1, mana=0., spirit=1., field=None, scene=None, entities=(), **practice):
    return request(op="start", active_radius=0, flat_ground=0, position=position,
                   m2_practice={"realm": realm, "mana": mana, **practice},
                   m2_field={"base_spirit": spirit} if field is None else field,
                   m2_world=scene or {}, m2_entities=list(entities))["snapshot"]


def _step(request, *actions, **options):
    return request(op="step", m2_actions=list(actions), **options)["snapshot"]


def _field(rich, base, radius):
    return {"base_spirit": base, "sources": [
        {"kind": "spirit", "position": rich, "radius": radius, "strength": 1 - base},
    ]}


def _spirit_at_player(request, frame):
    measured = request(op="m2_environment", positions=[frame["player"]["pos"]])["field"]
    return measured[0]["spirit"]


def _breathe_at_location(request, inputs):
    rich, poor = inputs["rich"], inputs["poor"]
    field = _field(rich, inputs["base_spirit"], inputs["radius"])
    initial = _start(request, rich, field=field)
    rich_step = _step(request, meditate=True)
    rich_spirit = _spirit_at_player(request, rich_step)
    request(op="teleport", position=poor)
    poor_step = _step(request)
    request(op="teleport", position=rich)
    hit_step = _step(request, actions=[{"kind": "lightning", "target": "player", "position": rich, "amount": 2}])
    after_hit = _step(request, ticks=3)
    before_stance = _step(request, meditate=True)
    stance = _step(request, actions=[{"kind": "crouch", "target": "player", "vector": [0, 0, 0]}])

    _start(request, rich, field=field, mana=inputs["near_cap"])
    capped = _step(request, meditate=True)["cultivation"]
    full = _step(request)["cultivation"]
    return {
        "breath_rich_one_step": (
            rich_spirit > .99 and isclose(rich_step["cultivation"]["mana"] - initial["cultivation"]["mana"],
                                          rich_spirit / 6, abs_tol=1e-12, rel_tol=0)
        ),
        "breath_poor_after_move": poor_step["cultivation"]["mana"] - rich_step["cultivation"]["mana"],
        "breath_sampled_current_chunk": (
            rich_step["current_chunk"] != poor_step["current_chunk"]
            and poor_step["active_chunks"] == [poor_step["current_chunk"]]
            and dist(poor_step["player"]["pos"], poor) < .01 and poor_step["cultivation"]["meditating"]
        ),
        "breath_no_recovery_on_hit": (
            hit_step["player"]["health"] < poor_step["player"]["health"]
            and hit_step["cultivation"]["mana"] == poor_step["cultivation"]["mana"]
            and hit_step["cultivation"]["progress"] == poor_step["cultivation"]["progress"]
        ),
        "breath_hit_requires_restart": (
            not hit_step["cultivation"]["meditating"] and after_hit["cultivation"] == hit_step["cultivation"]
            and before_stance["cultivation"]["mana"] > after_hit["cultivation"]["mana"]
        ),
        "breath_wrong_stance_no_recovery": (
            stance["player"]["stance"] == "crouching" and hypot(*stance["player"]["vel"]) < .01
            and not stance["cultivation"]["meditating"]
            and stance["cultivation"]["mana"] == before_stance["cultivation"]["mana"]
        ),
        "breath_clipped_to_capacity": capped["mana"],
        "breath_full_has_zero_mana_gain": full["mana"] - capped["mana"],
    }


def _breathe_and_maintain(request, inputs):
    position = inputs["position"]
    fee = 1 / 24
    conceal = {"kind": "set_concealment", "enabled": True}

    def concealment_remains():
        return request(op="m2_state", domain="player_sense")["scene"]["concealing"]

    def trial(mana, spirit, *, meditate=True):
        _start(request, position, mana=mana, spirit=spirit, scene={"player_sense": {}})
        opened = _step(request, conceal)
        settled = _step(request, meditate=meditate)
        return opened, settled, concealment_remains()

    empty, covered, maintained = trial(fee, inputs["self_funding_spirit"])
    _, uncovered, failed = trial(fee, inputs["self_funding_spirit"], meditate=False)
    _, underfunded, weak_ended = trial(fee, inputs["insufficient_spirit"])
    nearly_full, saturated, cap_maintained = trial(100, 1)
    _start(request, position, mana=100)
    already_full = _step(request, meditate=True)["cultivation"]
    return {
        "breath_new_mana_pays_same_tick": (
            empty["m2_results"][0]["applied"] and empty["cultivation"]["mana"] == 0
            and maintained and covered["cultivation"]["mana"] == 0 and covered["cultivation"]["progress"] > 0
        ),
        "breath_idle_cannot_maintain_empty_reserve": (
            not failed and uncovered["cultivation"]["mana"] == 0
            and uncovered["m2_results"] == [{"kind": "concealment_depleted", "enabled": False}]
        ),
        "breath_insufficient_recovery_cannot_pay": (
            not weak_ended and 0 < underfunded["cultivation"]["mana"] < fee
            and underfunded["m2_results"] == [{"kind": "concealment_depleted", "enabled": False}]
        ),
        "breath_caps_before_maintenance": (
            cap_maintained and isclose(nearly_full["cultivation"]["mana"], 100 - fee, abs_tol=1e-12, rel_tol=0)
            and isclose(saturated["cultivation"]["mana"], 100 - fee, abs_tol=1e-12, rel_tol=0)
            and already_full["mana"] == 100
        ),
    }


def _target(identity, position):
    return {"id": identity, "pos": position, "material": "flesh", "static": True}


def _realm_defaults(request, inputs):
    position = inputs["position"]
    sensible = {"player_sense": {}}
    probe = {"kind": "probe_spirit"}

    def setting(realm, mana, positions, **practice):
        return _start(request, position, realm=realm, mana=mana, scene=sensible, **practice, entities=[
            _target("m2:realm-near", positions["near"]), _target("m2:realm-edge", positions["edge"]),
        ])

    def result(probed, realm, positions):
        reading, = probed["m2_results"]
        if realm == 0:
            return not reading["applied"] and reading.get("reason") == "realm_too_low"
        clues = reading.get("clues", [])
        expected = 1 - dist(probed["player"]["pos"], positions["near"]) / (4 * 2**realm)
        return (reading["applied"] and len(clues) == 1 and clues[0].get("identity") == "m2:realm-near"
                and isclose(clues[0]["strength"], expected, abs_tol=1e-12, rel_tol=0))

    metrics = {}
    for realm, positions in enumerate(inputs["range_probes"]):
        reserves = inputs["reserves"] if realm > 0 else [0., 0.]
        gains, caps, probes = [], [], []
        for mana in reserves:
            initial = setting(realm, mana, positions)["cultivation"]
            rested = _step(request, meditate=True, ticks=6)["cultivation"]
            caps.append(initial["mana_cap"])
            gains.append(rested["mana"] - initial["mana"])
            probes.append(result(_step(request, probe, meditate=False), realm, positions))
        metrics[f"realm_{realm}_initial_cap"] = caps[0]
        metrics[f"realm_{realm}_quarter_second_recovery"] = round(gains[0], 10)
        metrics[f"realm_{realm}_repeated_creation"] = (
            caps[0] == caps[1] and isclose(gains[0], gains[1], abs_tol=1e-12, rel_tol=0) and all(probes)
        )

    build_probes = inputs["range_probes"][2]
    setting(1, inputs["reserves"][-1], build_probes)
    lower_probe, = _step(request, probe)["m2_results"]
    starting_mana = inputs["promotion_mana"]
    setting(1, starting_mana, build_probes, progress=1)
    promoted = _step(request, {"kind": "breakthrough"})
    rested = _step(request, meditate=True, ticks=6)
    metrics.update({
        "realm_promotion_mana_cap": promoted["cultivation"]["mana_cap"],
        "realm_promotion_keeps_remaining_mana": (
            promoted["m2_results"][0]["applied"] and promoted["cultivation"]["realm"] == 2
            and promoted["cultivation"]["mana"] == starting_mana - 50
        ),
        "realm_promotion_uses_new_recovery": round(rested["cultivation"]["mana"] - promoted["cultivation"]["mana"], 10),
        "realm_promotion_uses_new_range": (
            lower_probe["applied"] and not lower_probe["clues"]
            and result(_step(request, probe, meditate=False), 2, build_probes)
        ),
    })
    return metrics


def _realm_damage(request, inputs):
    position, target = inputs["position"], _target("m2:realm-damage-target", inputs["target"])

    def cast(realm, mana, spell, *, queued=False):
        initial = _start(request, position, realm=realm, mana=mana, scene={"magic": {}}, entities=[target])
        action = {"kind": "begin_cast" if queued else "cast", "spell": spell, "target": target["id"], "strength": 1}
        requested = _step(request, action)
        final = _step(request, ticks=2) if queued and requested["m2_results"][0]["applied"] else requested
        report, = final["m2_results"]
        health = next(entity["health"] for entity in final["entities"] if entity["id"] == target["id"])
        return report, 100 - health, initial["cultivation"]["mana"] - final["cultivation"]["mana"]

    def refused(outcome):
        report, damage, mana = outcome
        return (not report["applied"] and report.get("reason") == "realm_too_low"
                and report["damage"] == report["mana_spent"] == damage == mana == 0)

    metrics = {"realm_spell_mortal_rejected": refused(cast(0, 0, "wood"))}
    for realm in range(1, 5):
        report, damage, paid = cast(realm, inputs["mana"], "wood")
        metrics[f"realm_spell_wood_damage_at_{realm}"] = damage
        metrics[f"realm_spell_wood_settled_at_{realm}"] = (
            report["applied"] and report["damage"] == damage and report["mana_spent"] == paid == 8
        )

    metrics["realm_spell_blue_ice_flame_rejected"] = (
        refused(cast(2, inputs["mana"], "blue_ice_flame"))
        and refused(cast(2, inputs["mana"], "blue_ice_flame", queued=True))
    )
    report, damage, paid = cast(3, inputs["mana"], "blue_ice_flame", queued=True)
    metrics["realm_spell_blue_ice_flame_at_minimum"] = report["phase"] == "released" and report["applied"] and paid == 48
    metrics["realm_spell_blue_ice_flame_damage_at_minimum"] = damage
    return metrics


def _retreat_steps(request, inputs):
    place, dry = inputs["position"], inputs["dry"]
    _start(request, place, mana=inputs["mana"], progress=inputs["progress"],
           field=_field(place, 0, inputs["radius"]))
    first = _step(request, meditate=True)
    effective_spirit = [_spirit_at_player(request, first)]
    for _ in range(2):
        first = _step(request)
        effective_spirit.append(_spirit_at_player(request, first))
    hit = _step(request, actions=[{"kind": "lightning", "target": "player", "position": place, "amount": 2}])
    paused = _step(request, ticks=2)
    request(op="teleport", position=dry)
    dry_steps = _step(request, meditate=True, ticks=3)
    dry_spirit = _spirit_at_player(request, dry_steps)
    request(op="teleport", position=place)
    completed = _step(request)
    breakthrough = {"kind": "breakthrough"}
    advanced = _step(request, breakthrough, breakthrough, meditate=False)
    identity = "m2:player-breakthrough:2"
    record = request(op="m2_identity", identity=identity)["state"]
    previous = request(op="m2_identity", identity=identity, at_tick=advanced["tick"] - 1)["state"]
    with TemporaryDirectory() as directory:
        path = str(Path(directory, "retreat.json"))
        request(op="save", path=path)
        loaded = request(op="load", path=path, active_radius=0)["snapshot"]
    retried = _step(request, breakthrough)
    later_record = request(op="m2_identity", identity=identity)["state"]
    applied, duplicate = advanced["m2_results"]
    return {
        "retreat_only_effective_ticks_advance": (
            first["cultivation"]["progress"] < 1 and first["tick"] == 3
            and all(spirit > .99 for spirit in effective_spirit)
            and isclose(first["cultivation"]["progress"], inputs["progress"] + sum(effective_spirit) / 7200,
                        abs_tol=1e-12, rel_tol=0)
            and completed["tick"] == 10 and completed["cultivation"]["progress"] == 1
        ),
        "retreat_hit_and_no_spirit_pause": (
            hit["player"]["health"] < first["player"]["health"] and not hit["cultivation"]["meditating"]
            and dry_steps["cultivation"]["meditating"] and dry_spirit == 0
            and dist(dry_steps["player"]["pos"], dry) < .01
            and all(frame["cultivation"]["progress"] == first["cultivation"]["progress"]
                    for frame in (hit, paused, dry_steps))
        ),
        "retreat_breakthrough_paid_once": (
            applied["applied"] and not duplicate["applied"] and not retried["m2_results"][0]["applied"]
            and advanced["cultivation"]["mana"] == completed["cultivation"]["mana"] - 50
            and advanced["cultivation"]["realm"] == 2 and advanced["cultivation"]["progress"] == 0
            and loaded["cultivation"] == retried["cultivation"] == advanced["cultivation"]
        ),
        "retreat_breakthrough_ledger_idempotent": (
            previous is None and record is not None and record["kind"] == "milestone"
            and record["tick"] == advanced["tick"] and record == later_record
        ),
    }


def _npc_states(request):
    return {row["id"]: row for row in request(op="m2_state", domain="ecology")["scene"]["creatures"]}


def _retreat_routes(request, inputs):
    place, away = inputs["position"], inputs["away"]
    actor = "m2:cave-cultivator"
    milestone = "m2:retreat-breakthrough:cave-cultivator:2"
    enter = {"kind": "set_retreat", "actor": actor, "enabled": True}
    breakthrough = {"kind": "breakthrough", "actor": actor, "realm": 2}

    def inspect(identity, **query):
        return request(op="m2_identity", identity=identity, **query)["state"]

    def transfer(position):
        return request(op="teleport", position=position)["snapshot"]

    def checkpoint(directory, label):
        file = Path(directory, f"{label}.json")
        request(op="save", path=str(file))
        return request(op="load", path=str(file), active_radius=0)["snapshot"]

    records, route_checks, clock_checks = [], [], []
    for route in ("continuous", "one_departure", "two_departures"):
        actor_config = {"id": actor, "position": place, "realm": 1, "mana": inputs["mana"],
                        "retreat_progress": inputs["progress"]}
        marker = {"id": "m2:retreat-marker", "pos": inputs["marker"], "material": "rock", "static": True}
        start = _start(request, place, scene={"ecology": {"creatures": [actor_config]}}, entities=[marker])
        region = start["current_chunk"]
        began = _step(request, enter)
        if route != "continuous":
            transfer(away)
        early = _step(request, breakthrough, ticks=2)
        partial = _npc_states(request)[actor]
        absent_before = inspect(milestone)
        actual_region = inspect(actor)
        old_chunk_query = request(op="chunk_data", coord=region, ok=False)
        with TemporaryDirectory() as directory:
            if route == "two_departures":
                returned = transfer(place)
                left_again = transfer(away)
                saved_half = checkpoint(directory, "while-retreating")
                route_checks.append(
                    region in returned["active_chunks"] and region not in left_again["active_chunks"]
                    and region not in saved_half["active_chunks"] and _npc_states(request)[actor] == partial
                )
            reached = _step(request, ticks=2)
            full = _npc_states(request)[actor]
            promoted = _step(request, breakthrough, breakthrough)
            changed = _npc_states(request)[actor]
            first, duplicate = promoted["m2_results"]
            first_record = inspect(milestone)
            stored = checkpoint(directory, "after-breakthrough")
            again = _step(request, breakthrough)
            replay, = again["m2_results"]
            after_retry = _npc_states(request)[actor]
            retry_record = inspect(milestone)

        records.append((partial, full, changed, after_retry, first_record))
        route_checks.append(
            (region in early["active_chunks"]) == (route == "continuous") == old_chunk_query["ok"]
            and (region in reached["active_chunks"]) == (route == "continuous")
            and (region in promoted["active_chunks"]) == (route == "continuous")
            and actual_region == {"kind": "creature", "alive": True, "region": region}
        )
        clock_checks.append(
            began["m2_results"][0]["applied"] and early["m2_results"][0].get("reason") == "requirements_not_met"
            and reached["tick"] == 5 and partial["retreating"] and partial["position"] == place
            and isclose(partial["retreat_progress"], inputs["progress"] + 2 / 7200, abs_tol=1e-12, rel_tol=0)
            and full["retreat_progress"] == 1 and full["position"] == place
            and promoted["tick"] == stored["tick"] == 6 and again["tick"] == 7
            and first["applied"] and duplicate.get("reason") == replay.get("reason") == "already_recorded"
            and absent_before is None and first_record == retry_record == {
                "kind": "milestone", "tick": 6, "region": region,
            }
        )

    _, full, changed, after_retry, _ = records[0]
    return {
        "retreat_really_leaves_and_returns": all(route_checks),
        "retreat_routes_follow_the_same_clock": all(clock_checks),
        "retreat_routes_have_identical_state_and_event": records[0] == records[1] == records[2],
        "retreat_first_breakthrough_exact_cost": (
            changed["mana"] == full["mana"] + 1 / 6 - 50 and changed["mana"] == after_retry["mana"]
            and not changed["retreating"] and changed["retreat_progress"] == 0 and changed["realm"] == 2
        ),
    }


def _retreat_refusals(request, inputs):
    place, away = inputs["position"], inputs["away"]
    hurt, dry, dry_full = "m2:retreat-wounded", "m2:retreat-dry", "m2:retreat-dry-full"
    broke, mortal = "m2:retreat-low-mana", "m2:retreat-mortal"
    spirit = {"base_spirit": 0, "sources": [
        {"kind": "spirit", "position": place, "radius": inputs["radius"], "strength": 1},
    ]}
    starts = {hurt: (inputs["hurt"], 1, 70, .2, .35), dry: (inputs["dry"], 1, 70, 0, .45),
              dry_full: (inputs["dry_full"], 1, 70, 0, 1),
              broke: (inputs["broke"], 1, 10, 0, 1), mortal: (inputs["mortal"], 0, 0, 0, 0)}
    creatures = [{"id": key, "position": position, "realm": realm, "mana": mana, "poison": poison,
                  "retreat_progress": progress}
                 for key, (position, realm, mana, poison, progress) in starts.items()]
    start = _start(request, place, field=spirit, scene={"ecology": {"creatures": creatures}})
    begin = _step(request, *({"kind": "set_retreat", "actor": actor, "enabled": True} for actor in starts))
    before = _npc_states(request)
    request(op="teleport", position=away)
    paused = _step(request, *({"kind": "breakthrough", "actor": actor, "realm": 2} for actor in starts), ticks=3)
    after = _npc_states(request)
    rejections = {result["actor"]: result.get("reason") for result in paused["m2_results"] if not result["applied"]}
    empty = [request(op="m2_identity", identity=f"m2:retreat-breakthrough:{actor.removeprefix('m2:')}:2")["state"]
             for actor in starts]
    return {
        "retreat_offscreen_wound_cancels_and_pauses": (
            start["current_chunk"] not in paused["active_chunks"] and before[hurt]["retreating"]
            and not after[hurt]["retreating"] and after[hurt]["health"] < before[hurt]["health"]
            and after[hurt]["mana"] == before[hurt]["mana"] and rejections.get(hurt) == "requirements_not_met"
            and after[hurt]["retreat_progress"] == before[hurt]["retreat_progress"] == .35
        ),
        "retreat_offscreen_no_spirit_pauses": (
            before[dry]["retreating"] and after[dry]["retreating"] and after[dry]["mana"] == before[dry]["mana"]
            and after[dry]["retreat_progress"] == before[dry]["retreat_progress"] == .45
            and rejections.get(dry_full) == "spirit_too_low" and after[dry_full]["mana"] == before[dry_full]["mana"]
        ),
        "retreat_invalid_breakthrough_has_no_cost_or_event": (
            not any(empty) and rejections.get(broke) == "insufficient_mana" and before[broke]["retreating"]
            and before[broke]["mana"] < after[broke]["mana"] < 11 and after[broke]["realm"] == 1
            and all(after[actor]["realm"] == realm for actor, (_, realm, _, _, _) in starts.items())
            and not begin["m2_results"][-1]["applied"] and not after[mortal]["retreating"]
        ),
    }


SCENARIOS = {
    "breathe_at_location": _breathe_at_location,
    "breathe_and_maintain": _breathe_and_maintain,
    "realm_defaults": _realm_defaults,
    "realm_damage": _realm_damage,
    "retreat_steps": _retreat_steps,
    "retreat_routes": _retreat_routes,
    "retreat_refusals": _retreat_refusals,
}

COMPLETE_RULE_CRITERIA = {
    "R08-12": {"breathe_at_location": (
        ("breath_rich_one_step", "eq", True),
        ("breath_poor_after_move", "gt", .0416666666), ("breath_poor_after_move", "lt", .0416666667),
        ("breath_sampled_current_chunk", "eq", True), ("breath_no_recovery_on_hit", "eq", True),
        ("breath_hit_requires_restart", "eq", True), ("breath_wrong_stance_no_recovery", "eq", True),
        ("breath_clipped_to_capacity", "eq", 100), ("breath_full_has_zero_mana_gain", "eq", 0),
    )},
    "R14-01": {"realm_defaults": tuple(
        criterion
        for realm, (cap, gain) in enumerate(zip((0, 100, 250, 600, 1200), (0., 1., 1.75, 2.5, 3.5), strict=True))
        for criterion in ((f"realm_{realm}_initial_cap", "eq", cap),
                          (f"realm_{realm}_quarter_second_recovery", "eq", gain),
                          (f"realm_{realm}_repeated_creation", "eq", True))
    ) + (
        ("realm_promotion_mana_cap", "eq", 250), ("realm_promotion_keeps_remaining_mana", "eq", True),
        ("realm_promotion_uses_new_recovery", "eq", 1.75), ("realm_promotion_uses_new_range", "eq", True),
    )},
    "R14-02": {"realm_damage": tuple(
        criterion for realm, damage in enumerate((15, 18, 21, 24), 1)
        for criterion in ((f"realm_spell_wood_damage_at_{realm}", "eq", damage),
                          (f"realm_spell_wood_settled_at_{realm}", "eq", True))
    ) + (
        ("realm_spell_mortal_rejected", "eq", True), ("realm_spell_blue_ice_flame_rejected", "eq", True),
        ("realm_spell_blue_ice_flame_at_minimum", "eq", True),
        ("realm_spell_blue_ice_flame_damage_at_minimum", "eq", 56),
    )},
    "R14-08": {
        "breathe_at_location": (("breath_no_recovery_on_hit", "eq", True),
                                ("breath_wrong_stance_no_recovery", "eq", True),
                                ("breath_clipped_to_capacity", "eq", 100),
                                ("breath_full_has_zero_mana_gain", "eq", 0)),
        "breathe_and_maintain": tuple((metric, "eq", True) for metric in (
            "breath_new_mana_pays_same_tick", "breath_idle_cannot_maintain_empty_reserve",
            "breath_insufficient_recovery_cannot_pay", "breath_caps_before_maintenance",
        )),
    },
    "R14-09": {
        "retreat_steps": tuple((metric, "eq", True) for metric in (
            "retreat_only_effective_ticks_advance", "retreat_hit_and_no_spirit_pause",
            "retreat_breakthrough_paid_once", "retreat_breakthrough_ledger_idempotent",
        )),
        "retreat_routes": tuple((metric, "eq", True) for metric in (
            "retreat_really_leaves_and_returns", "retreat_routes_have_identical_state_and_event",
            "retreat_routes_follow_the_same_clock", "retreat_first_breakthrough_exact_cost",
        )),
        "retreat_refusals": tuple((metric, "eq", True) for metric in (
            "retreat_offscreen_wound_cancels_and_pauses", "retreat_offscreen_no_spirit_pauses",
            "retreat_invalid_breakthrough_has_no_cost_or_event",
        )),
    },
}
