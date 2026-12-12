"""通过公开协议测量坊市、阵营追捕、秘境和战报。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory


def _start(request, position, *, actors=None, relations=(), windows=None, entities=(), magic=False):
    scene = {"society": {"actors": actors or {}, "relations": list(relations), "windows": windows or {}}}
    if magic:
        scene["magic"] = {}
    return request(op="start", position=position, flat_ground=0, active_radius=0,
                   m2_world=scene, m2_entities=list(entities),
                   m2_practice={"realm": 3, "mana": 400})["snapshot"]


def _actor(identity, position, **fields):
    return {"id": identity, "pos": position, "kind": "character", "material": "flesh", "static": True, **fields}


def _at(position, dx=0, dy=0, dz=0):
    x, y, z = position
    return [x + dx, y + dy, z + dz]


def _step(request, *actions, natural=(), ticks=1):
    return request(op="step", ticks=ticks, m2_actions=list(actions), actions=list(natural))["snapshot"]


def _result(frame, kind):
    return next((row for row in frame["m2_results"] if row.get("kind") == kind), {})


def _notices(*frames):
    return [row for frame in frames for row in frame["m2_results"] if row.get("event_id") and "tick" in row]


def _state(request):
    return request(op="m2_state", domain="society")["scene"]["state"]


def _history(request, identity, **fields):
    return request(op="m2_identity", identity=identity, **fields)["state"]


def _health(frame, identity):
    return next(row["health"] for row in frame["entities"] if row["id"] == identity)


def _flash(position):
    return {"kind": "lightning", "position": _at(position, dy=6, dz=-1), "amount": 1}


def _hit(identity, strength=1):
    return {"kind": "cast", "spell": "blue_ice_flame", "target": identity, "strength": strength}


def _market_boundary(request, inputs):
    inside, outside = inputs["inside"], inputs["outside"]
    guard = "m2:market-sentinel"
    guards = {guard: {"faction": "market", "enforces": ["tainan_market"]}}
    entities = [_actor(guard, _at(inside, dx=-5))]
    trade = {"kind": "market_trade"}
    flight = {"kind": "fly", "target": "player", "vector": [0, 1, 0]}
    outward_flight = {"kind": "waypoint", "target": "player", "vector": [1, 0, 0], "amount": 12}

    _start(request, inside, actors={**guards, "player": {"trader": True}}, entities=entities)
    licensed = _result(_step(request, trade, natural=[_flash(inside)]), "market_trade")
    legal_state = _state(request)

    _start(request, inside, actors=guards, entities=entities)
    first = _result(_step(request, trade, natural=[_flash(inside)]), "market_trade")
    repeat = _result(_step(request, trade, natural=[_flash(inside)]), "market_trade")
    case = first.get("case", {})
    recorded = _state(request)
    request(op="teleport", position=outside)
    leaving = _step(request, trade, natural=[outward_flight])
    exterior = _result(leaving, "market_trade")
    _step(request, natural=[{"kind": "land", "target": "player"}])
    request(op="teleport", position=inside)
    visited = _result(_step(request, trade, natural=[_flash(inside)]), "market_trade")
    new_case = visited.get("case", {})

    _start(request, inside)
    interior_flight = _step(request, natural=[flight])
    return {
        "market_boundary_respects_trader_status": licensed.get("accepted") is True and not legal_state["cases"]
        and first.get("accepted") is False and case.get("reporter") == guard,
        "market_boundary_first_offense_once": first.get("new_case") is True and repeat.get("new_case") is False
        and repeat.get("case") == case and recorded["violations"].get("player") == len(recorded["cases"]) == 1,
        "market_boundary_exact_edge_lifts_restrictions": exterior.get("accepted") is True
        and exterior.get("zone") is None and "case" not in exterior and leaving["player"]["stance"] == "flying",
        "market_boundary_return_can_register_new_case": visited.get("new_case") is True and new_case.get("count") == 2
        and new_case.get("event_id") != case.get("event_id"),
        "market_boundary_rejects_flight_inside": interior_flight["player"]["stance"] != "flying"
        and _result(interior_flight, "flight_permission").get("reason") == "market_flight_restricted",
    }


def _report(request, witness, target, *, light=None, spells=()):
    action = {"kind": "report_hostility", "witness": witness, "target": target}
    return _step(request, *spells, action, natural=[_flash(light)] if light is not None else [])


def _treaties(request, inputs):
    origin = inputs["position"]
    rival, unrelated = "m2:northern-scout", "m2:merchant"
    rival_position = _at(origin, dx=6)
    actors = {"player": {"faction": "tiannan"}, rival: {"faction": "mulan"}, unrelated: {"faction": "market"}}
    cast = [_actor(rival, rival_position), _actor(unrelated, _at(origin, dz=6))]

    def probe():
        pairs = ((rival, "player", origin), ("player", rival, rival_position), (unrelated, "player", origin))
        return tuple(_result(_report(request, first, second, light=position), "report_hostility").get("accepted")
                     for first, second, position in pairs)

    _start(request, origin, actors=actors, entities=cast)
    initial = probe()
    _start(request, origin, actors=actors, entities=cast, relations=[["tiannan", "mulan", 1]])
    alliance = probe()
    neutral_untouched = unrelated not in _state(request)["pursuits"]
    _start(request, origin, actors=actors, entities=cast, relations=[["tiannan", "market", -1]])
    changed_neutral = probe()
    rejected = [request(op="start", ok=False, flat_ground=0, active_radius=0, position=origin,
                        m2_world={"society": {"relations": [["tiannan", "mulan", invalid]]}})
                for invalid in (-1.01, 1.01)]
    return {
        "treaty_default_opponents_mutually_hostile": initial[:2] == (True, True),
        "treaty_replaces_relationship_in_both_directions": alliance[:2] == (False, False),
        "treaty_does_not_change_unrelated_observer": initial[2] is alliance[2] is False and neutral_untouched,
        "treaty_explicit_enemy_does_not_remove_other_enemy": changed_neutral == (True, True, True),
        "treaty_values_outside_contract_rejected": all(not reply["ok"] for reply in rejected),
    }


def _witness_pursuit(request, inputs):
    origin, far = inputs["position"], inputs["far"]
    witness, ally, neutral = "m2:lookout", "m2:responder", "m2:innkeeper"
    crew = {"player": {"faction": "mulan"}, witness: {"faction": "tiannan"},
            ally: {"faction": "tiannan"}, neutral: {"faction": "market"}}
    witnesses = [_actor(witness, _at(origin, dx=8), health=10), _actor(ally, _at(origin, dx=7, dz=5)),
                 _actor(neutral, _at(origin, dx=8, dz=8))]
    barrier = _actor("m2:lit-opaque-wall", _at(origin, dx=4), kind="object", material="rock", half=[.5, 2, 2])

    _start(request, origin, actors=crew, entities=[*witnesses, barrier])
    blocked = _result(_report(request, witness, "player", light=origin), "report_hostility")
    blocked_state = _state(request)["pursuits"]

    _start(request, origin, actors=crew, entities=witnesses, magic=True)
    dark = _result(_report(request, witness, "player"), "report_hostility")
    lit_frame = _report(request, witness, "player", light=origin)
    lit = _result(lit_frame, "report_hostility")
    known = _state(request)["pursuits"]
    entry = known.get(witness, {}).get("player", {})
    aid = known.get(ally, {}).get("player", {})
    request(op="teleport", position=far)
    moved = _result(_report(request, witness, "player", light=far), "report_hostility")
    retained = _state(request)["pursuits"]
    request(op="teleport", position=origin)
    fallen = _report(request, witness, "player", light=origin, spells=[_hit(witness)])
    dead_report = _result(fallen, "report_hostility")
    after = _state(request)["pursuits"]
    return {
        "pursuit_blocked_sight_has_no_evidence": blocked.get("accepted") is False and not blocked_state,
        "pursuit_light_raises_reliable_evidence": dark.get("accepted") is False and lit.get("accepted") is True
        and 0 < lit.get("confidence", 0) <= 1,
        "pursuit_reports_last_seen_position_to_allies_only": entry.get("position") == lit_frame["player"]["pos"]
        and entry == aid and aid.get("reporter") == witness and neutral not in known,
        "pursuit_hatred_in_range": 0 < entry.get("hatred", 0) <= 1,
        "pursuit_denial_preserves_last_reliable_position": moved.get("accepted") is False and retained == known,
        "pursuit_dead_witness_cannot_continue": _health(fallen, witness) == 0
        and dead_report.get("accepted") is False and witness not in after and ally in after,
    }


def _xutian_appearance(request, inputs):
    door, far = inputs["door"], inputs["away"]
    window = inputs["window"]
    attempt = {"kind": "enter_event", "event": "xutian"}
    opening, closing = "m2:xutian-appearance:0", "m2:xutian-close:0"
    admission = "m2:xutian-admission:0:player"
    _start(request, door, windows={"xutian": window})
    early = _step(request, attempt)
    early_state = _history(request, opening)
    request(op="teleport", position=far)
    announced = _step(request, attempt)
    request(op="teleport", position=door)
    entered = _step(request, attempt)
    with TemporaryDirectory() as folder:
        path = str(Path(folder) / "xutian.json")
        request(op="save", path=path)
        request(op="load", path=path, active_radius=0)
        duplicate = _step(request, attempt)
    closed = _step(request, attempt)
    next_round = _step(request, ticks=window["opens"] + window["period"] - window["closes"])
    notices = _notices(early, announced, entered, duplicate, closed, next_round)
    admission_state = _history(request, admission)
    return {
        "xutian_refuses_early_and_remote_entrants": not _result(early, "enter_event").get("accepted", True)
        and early_state is None and not _result(announced, "enter_event").get("accepted", True),
        "xutian_opens_globally_at_window_start": announced["tick"] == window["opens"]
        and _result(announced, "xutian_appearance").get("event_id") == opening,
        "xutian_once_per_round_with_a_later_distinct_appearance": [row["event_id"] for row in notices
            if row["kind"] == "xutian_appearance"] == [opening, "m2:xutian-appearance:1"],
        "xutian_admission_is_unique_and_historical": _result(entered, "enter_event").get("event_id") == admission
        and _result(entered, "enter_event").get("new_admission") is True
        and _result(duplicate, "enter_event").get("new_admission") is False
        and admission in _state(request)["admissions"] and admission_state is not None
        and admission_state["tick"] == entered["tick"],
        "xutian_close_is_exclusive": _result(closed, "xutian_close").get("event_id") == closing
        and closed["tick"] == window["closes"] and not _result(closed, "enter_event").get("accepted", True),
    }


def _demonic_border(request, inputs):
    player, start_attacker, start_defender, outside = (inputs[key] for key in ("player", "attacker", "defender", "outside"))
    away, region = inputs["away"], inputs["region"]
    attacker, defender = "m2:demonic-vanguard", "m2:seven-sects-guard"
    contact, finished = "m2:demonic-invasion-contact", "m2:demonic-invasion-resolved"
    attacker_fallen, defender_fallen = "m2:demonic-vanguard-fallen", "m2:demonic-defender-fallen"
    battlefield = "ancient-battlefield-ruins"
    participants = [_actor(attacker, start_attacker, health=12), _actor(defender, start_defender, health=12)]

    _start(request, player, entities=[_actor(attacker, outside), participants[1]], magic=True)
    early = _step(request, _hit(defender))
    early_result = _notices(early)
    treaties = []
    for relation in (.75, 0):
        _start(request, player, entities=participants, magic=True, relations=[["seven_sects", "demonic_path", relation]])
        treaty = _step(request, _hit(defender))
        treaties.append(_health(treaty, defender) == 0 and not _notices(treaty)
                        and _history(request, contact) is None and _history(request, finished) is None)
    _start(request, player, entities=participants, magic=True)
    _step(request)
    repelled = _step(request, _hit(attacker))
    _start(request, player, entities=participants, magic=True)
    touch = _step(request)
    before = _history(request, finished) is None and battlefield not in _state(request)["battles"]
    killed = _step(request, _hit(defender), natural=[_flash(player)])
    flash = next((row for row in killed["transients"] if row["kind"] == "lightning"), None)
    held = _step(request, _hit(attacker))
    ledger = _history(request, finished)
    report = _result(killed, "demonic_invasion_resolved")
    held_control = _state(request)["battles"].get(battlefield)
    away_frame = request(op="teleport", position=away)["snapshot"]
    expired = _step(request, ticks=8)
    with TemporaryDirectory() as folder:
        path = str(Path(folder) / "invasion.json")
        request(op="save", path=path)
        restored = request(op="load", path=path, active_radius=0)["snapshot"]
        request(op="teleport", position=player)
        revisit = _step(request, _hit(defender))
    persisted = _history(request, finished)
    revisited_control = _state(request)["battles"].get(battlefield)
    ordered = [row["event_id"] for row in _notices(killed)]

    _start(request, player, entities=participants, magic=True)
    identities = [attacker, defender]
    started = request(op="step", m2_events=[
        {"event_id": f"border-arrival:{identity}", "kind": "spawn_creature", "identity": identity, "region": region}
        for identity in identities
    ])["snapshot"]
    request(op="teleport", position=away)
    deaths = [{"event_id": f"border-death:{identity}", "kind": "kill_creature", "identity": identity}
              for identity in identities]
    remote = request(op="step", m2_events=deaths)["snapshot"]
    before_replay = request(op="step", m2_events=deaths)["snapshot"]
    with TemporaryDirectory() as folder:
        path = Path(folder) / "remote-invasion.json"
        request(op="save", path=str(path))
        entries = json.loads(path.read_text(encoding="utf-8"))["records"]["cultivation"]
        request(op="load", path=str(path), active_radius=0)
    remote_tick = remote["tick"]
    remote_events = [row["event_id"] for row in _notices(remote)]
    recorded_order = [event["event_id"] for tick, event in entries if tick == remote_tick]
    remote_record = {"kind": "milestone", "region": region, "tick": remote_tick}
    past = {"kind": "creature", "region": region, "alive": True}
    deaths_preserved = all(_history(request, identity, at_tick=started["tick"]) == past
                           and _history(request, identity) == {**past, "alive": False} for identity in identities)
    return {
        "demonic_fall_before_contact_cannot_start_invasion": _health(early, defender) == 0 and not early_result,
        "demonic_accord_blocks_invasion_even_if_guard_falls": all(treaties),
        "demonic_hostility_and_border_contact_precede_control_change": before
        and [row["event_id"] for row in _notices(touch)] == [contact]
        and _health(touch, attacker) > 0 and _health(touch, defender) > 0,
        "demonic_defender_death_precedes_report": _health(killed, defender) == 0 and _health(killed, attacker) > 0
        and ordered == [defender_fallen, finished]
        and report.get("controller") == "demonic_path",
        "demonic_control_stays_terminal_after_later_death": _health(held, attacker) == 0 and not _notices(held)
        and ledger is not None and ledger["tick"] == killed["tick"]
        and held_control == report and revisited_control == report and ledger == persisted
        and region not in away_frame["active_chunks"] and region not in restored["active_chunks"]
        and revisit["active_chunks"] == [region] and not _notices(expired, restored, revisit),
        "demonic_repulse_preserves_defender_control": _health(repelled, attacker) == 0
        and _health(repelled, defender) > 0
        and [row["event_id"] for row in _notices(repelled)] == [attacker_fallen, finished]
        and _result(repelled, "demonic_invasion_resolved").get("controller") == "seven_sects",
        "demonic_prior_contact_resolves_remote_dual_death_in_order": [row["event_id"] for row in _notices(started)] == [contact]
        and region not in remote["active_chunks"] and all(row["id"] not in identities for row in remote["entities"])
        and remote_events == [defender_fallen, attacker_fallen, finished]
        and _result(remote, "demonic_invasion_resolved").get("controller") == "seven_sects",
        "history_important_deaths_written_before_one_story_report": recorded_order == [
            *(death["event_id"] for death in deaths), defender_fallen, attacker_fallen, finished,
        ] and not _notices(before_replay) and deaths_preserved and _history(request, finished) == remote_record
        and _history(request, finished, at_tick=started["tick"]) is None
        and sum(event["identity"] == finished for _, event in entries) == 1,
        "history_battle_flash_expires_without_replaying_battle": flash is not None
        and all(flash not in frame["transients"] for frame in (expired, restored, revisit))
        and persisted == {"kind": "milestone", "region": region, "tick": killed["tick"]}
        and not _notices(restored, revisit),
    }


def _huanglong_report(request, inputs):
    player, start_vanguard, start_eye, outside, away = (inputs[key] for key in
        ("player", "vanguard", "eye", "outside", "away"))
    vanguard, eye = "m2:mulan-vanguard", "m2:qianyin-array-eye"
    contact, resolved = "m2:huanglong-vanguard-entered", "m2:huanglong-battle-resolved"
    participants = [
        _actor(vanguard, start_vanguard, health=12, static=False),
        _actor(eye, start_eye, health=12, kind="object", material="rock"),
    ]
    cross_line = {"kind": "waypoint", "target": vanguard, "vector": [-1, 0, 0], "amount": 55}

    def forge(field):
        prior = request(op="snapshot")["snapshot"]["tick"]
        event = {"kind": "milestone", "identity": resolved, "event_id": "forge-battle", "region": [26, 20]}
        if field == "event_id":
            event = {**event, "event_id": resolved, "identity": "m2:fake-result"}
        refused = request(op="step", ok=False, m2_events=[event])
        return not refused["ok"] and request(op="snapshot")["snapshot"]["tick"] == prior

    _start(request, player, entities=[_actor(vanguard, outside), participants[1]], magic=True)
    premature = _step(request, _hit(eye))
    premature_clear = not _notices(premature) and _history(request, resolved) is None
    _start(request, player, entities=participants, magic=True)
    _step(request, natural=[cross_line])
    breached = _step(request, _hit(eye))
    _start(request, player, entities=participants, magic=True)
    forged = forge("identity") and forge("event_id")
    before_entry = _step(request)
    entered = _step(request, natural=[cross_line])
    bleeding = _step(request, _hit(eye, .1))
    still_pending = _history(request, resolved) is None
    loss = _step(request, _hit(vanguard), _hit(eye))
    report = _result(loss, "huanglong_battle_resolved")
    records = _notices(loss)
    book = _history(request, resolved)
    request(op="teleport", position=away)
    out = _step(request)
    with TemporaryDirectory() as folder:
        path = str(Path(folder) / "huanglong.json")
        request(op="save", path=path)
        request(op="load", path=path, active_radius=0)
        request(op="teleport", position=player)
        revisit = _step(request, _hit(eye))
    return {
        "huanglong_damaged_eye_without_vanguard_does_not_trigger": _health(premature, eye) == 0 and premature_clear,
        "huanglong_vanguard_starts_battle_before_report": not _notices(before_entry)
        and [row["event_id"] for row in _notices(entered)] == [contact]
        and still_pending and 0 < _health(bleeding, eye) < 12 and not _notices(bleeding),
        "huanglong_eye_destruction_with_live_vanguard_hands_over_border": _health(breached, eye) == 0
        and _health(breached, vanguard) > 0 and _result(breached, "huanglong_battle_resolved").get("controller") == "mulan",
        "huanglong_deaths_and_battle_report_are_ordered": _health(loss, vanguard) == _health(loss, eye) == 0
        and [row["event_id"] for row in records] == ["m2:huanglong-eye-destroyed", "m2:huanglong-vanguard-fallen", resolved]
        and [row.get("target") for row in records[:2]] == [eye, vanguard]
        and all(row["tick"] == loss["tick"] for row in records) and report.get("array_breached") is True
        and report.get("controller") == "tiannan",
        "huanglong_report_is_once_across_reentry_and_reload": not _notices(out, revisit) and book is not None
        and book["tick"] == loss["tick"] and book == _history(request, resolved)
        and _state(request)["battles"].get("huanglong-defense") == report,
        "story_history_requires_validated_prerequisites": forged and premature_clear
        and _history(request, resolved, at_tick=loss["tick"] - 1) is None,
        "story_historical_record_has_stable_id_and_region": book is not None and book["kind"] == "milestone"
        and book["region"] == [26, 20] and report.get("event_id") == resolved,
        "story_replaying_action_after_reentry_is_inert": not _notices(out, revisit) and book is not None
        and _history(request, resolved) == book and _state(request)["battles"].get("huanglong-defense") == report,
    }


SCENARIOS = {
    "market_boundary": _market_boundary,
    "faction_treaties": _treaties,
    "witness_pursuit": _witness_pursuit,
    "xutian_appearance": _xutian_appearance,
    "demonic_border_invasion": _demonic_border,
    "huanglong_battle_report": _huanglong_report,
}

COMPLETE_RULE_CRITERIA = {
    "R16-01": {"market_boundary": (
        ("market_boundary_respects_trader_status", "eq", True),
        ("market_boundary_first_offense_once", "eq", True),
        ("market_boundary_exact_edge_lifts_restrictions", "eq", True),
        ("market_boundary_return_can_register_new_case", "eq", True),
        ("market_boundary_rejects_flight_inside", "eq", True),
    )},
    "R16-04": {"faction_treaties": (
        ("treaty_default_opponents_mutually_hostile", "eq", True),
        ("treaty_replaces_relationship_in_both_directions", "eq", True),
        ("treaty_does_not_change_unrelated_observer", "eq", True),
        ("treaty_explicit_enemy_does_not_remove_other_enemy", "eq", True),
        ("treaty_values_outside_contract_rejected", "eq", True),
    )},
    "R16-05": {"witness_pursuit": (
        ("pursuit_blocked_sight_has_no_evidence", "eq", True),
        ("pursuit_light_raises_reliable_evidence", "eq", True),
        ("pursuit_reports_last_seen_position_to_allies_only", "eq", True),
        ("pursuit_hatred_in_range", "eq", True),
        ("pursuit_denial_preserves_last_reliable_position", "eq", True),
        ("pursuit_dead_witness_cannot_continue", "eq", True),
    )},
    "R16-07": {"demonic_border_invasion": (
        ("demonic_fall_before_contact_cannot_start_invasion", "eq", True),
        ("demonic_accord_blocks_invasion_even_if_guard_falls", "eq", True),
        ("demonic_hostility_and_border_contact_precede_control_change", "eq", True),
        ("demonic_defender_death_precedes_report", "eq", True),
        ("demonic_control_stays_terminal_after_later_death", "eq", True),
        ("demonic_repulse_preserves_defender_control", "eq", True),
        ("demonic_prior_contact_resolves_remote_dual_death_in_order", "eq", True),
    )},
    "R16-09": {"huanglong_battle_report": (
        ("huanglong_damaged_eye_without_vanguard_does_not_trigger", "eq", True),
        ("huanglong_vanguard_starts_battle_before_report", "eq", True),
        ("huanglong_eye_destruction_with_live_vanguard_hands_over_border", "eq", True),
        ("huanglong_deaths_and_battle_report_are_ordered", "eq", True),
        ("huanglong_report_is_once_across_reentry_and_reload", "eq", True),
    )},
    "R16-10": {"huanglong_battle_report": (
        ("story_history_requires_validated_prerequisites", "eq", True),
        ("story_historical_record_has_stable_id_and_region", "eq", True),
        ("story_replaying_action_after_reentry_is_inert", "eq", True),
    )},
}
