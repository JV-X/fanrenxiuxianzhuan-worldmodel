"""从 M2 服务观察符箓、法宝与古阵的独立正反对照。"""

from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory


_PLAYER = "m2:player"


def _step(request, *actions, ticks=1, events=()):
    return request(op="step", ticks=ticks, m2_actions=list(actions), m2_events=list(events))["snapshot"]


def _action(kind, actor=_PLAYER, **data):
    return {"kind": kind, "actor": actor, **data}


def _event(kind, identity, label, **data):
    return {"kind": kind, "identity": identity, "event_id": f"exam:{label}:{identity}", **data}


def _register(request, region, *, actors=(_PLAYER,), items=()):
    events = [_event("spawn_creature", actor, "registered", region=region) for actor in actors]
    for item in items:
        events.extend([
            _event("spawn_item", item, "registered", region=region),
            _event("transfer_item", item, "initial-owner", holder=_PLAYER),
        ])
    return _step(request, events=events)


def _identity(request, identity, **options):
    return request(op="m2_identity", identity=identity, **options)["state"]


def _entity(frame, identity):
    return next(row for row in frame["entities"] if row["id"] == identity)


def _relics(request):
    return request(op="m2_state", domain="relics")["scene"]


def _saved_snapshot(request):
    with TemporaryDirectory() as directory:
        path = str(Path(directory) / "relic-exam.json")
        request(op="save", path=path)
        return request(op="load", path=path, active_radius=0)["snapshot"]


def _talisman(request, inputs):
    request(op="start", **inputs["start"])
    items, target = inputs["items"], inputs["target"]
    _register(request, inputs["region"], items=items.values())

    def use(effect, target=target):
        return _action("use_talisman", item=items[effect], target=target)

    attack = use("attack")
    incorrect, = _step(request, use("attack", inputs["missing"]))["m2_results"]
    kept = _identity(request, items["attack"])
    attacked = _step(request, attack, attack)
    applied, duplicate = attacked["m2_results"]
    persisted = _saved_snapshot(request)
    replayed = _step(request, attack)
    replay, = replayed["m2_results"]
    used = [applied, duplicate, replay]
    metrics = {
        "relic_talisman_invalid_rejected": not incorrect["applied"],
        "relic_talisman_kept_after_invalid": kept["holder"] == _PLAYER,
        "relic_talisman_consumed_once": (
            applied["applied"] and not duplicate["applied"] and not replay["applied"]
            and _identity(request, items["attack"]).get("consumed", False)
            and sum("event_id" in result for result in used) == 1
        ),
        "relic_talisman_attack_health": _entity(attacked, target)["health"],
        "relic_talisman_after_reload_health": _entity(persisted, target)["health"],
        "relic_talisman_after_replay_health": _entity(replayed, target)["health"],
    }
    if "shield" in items:
        wrong_person, = _step(request, use("shield"))["m2_results"]
        shielded = _step(request, use("shield", _PLAYER))
        shield_state = _relics(request)["effects"]
        concealed = _step(request, use("concealment", _PLAYER))
        conceal_state = _relics(request)["effects"]
        message = _step(request, use("message"))
        escaped = _step(request, use("escape", _PLAYER))
        start = inputs["start"]
        malformed = request(op="start", ok=False, **{
            **start, "m2_world": {"relics": {"items": {
                items["attack"]: {"kind": "talisman", "effect": inputs["invalid_template"]},
            }}},
        })
        metrics.update({
            "relic_talisman_unknown_template_rejected": not malformed["ok"],
            "relic_talisman_shield_wrong_target_rejected": not wrong_person["applied"],
            "relic_talisman_shield_strength": shield_state.get("shield:player", {}).get("strength"),
            "relic_talisman_concealment_strength": conceal_state.get("concealment:player", {}).get("strength"),
            "relic_talisman_escape_speed": escaped["player"]["vel"][1],
            "relic_talisman_message_delivered": (
                message["m2_results"][0].get("effect") == "message"
                and message["m2_results"][0].get("target") == target
                and bool(message["m2_results"][0].get("event_id"))
            ),
            "relic_talisman_each_template_spent": all(
                frame["m2_results"][0]["applied"] and _identity(request, items[template]).get("consumed", False)
                for template, frame in (("shield", shielded), ("concealment", concealed),
                                        ("message", message), ("escape", escaped))
            ),
        })
    return metrics


def _puppets(request, inputs):
    request(op="start", **inputs["start"])
    first, second, edge, beyond = inputs["puppets"]
    rival = inputs["rival"]
    initial = _register(request, inputs["region"], actors=(_PLAYER, rival), items=inputs["puppets"])

    def order(*puppets, kind="move", actor=_PLAYER):
        return _action("order_puppets", actor=actor, puppets=puppets, command=kind, direction=[1, 0, 0])

    failed = _step(request, order(first, second, beyond))
    failed_state = _relics(request)["puppets"]
    ordered = _step(request, order(first, second), order(edge, kind="guard"),
                    order(beyond, kind="guard"), order(first, actor=rival))
    ordered_first, ordered_edge, beyond_edge, stolen = ordered["m2_results"]
    ordered_state = _relics(request)["puppets"]
    depleted = _step(request, ticks=2)
    depleted_status = _relics(request)["puppets"]
    unpowered = _step(request, order(first))
    request(op="teleport", position=inputs["away"])
    stopped = _step(request)
    stopped_state = _relics(request)["puppets"]
    return {
        "relic_puppet_outside_batch_rejected": not failed["m2_results"][0]["applied"],
        "relic_puppet_failed_batch_atomic": all(failed_state[key]["command"] == "stop" for key in (first, second)),
        "relic_puppet_group_moved": ordered_first["applied"] and (
            _entity(depleted, first)["pos"][0] > _entity(initial, first)["pos"][0]
            and _entity(depleted, second)["pos"][0] > _entity(initial, second)["pos"][0]
        ),
        "relic_puppet_default_range_edge": ordered_edge["applied"],
        "relic_puppet_default_range_outside": not beyond_edge["applied"],
        "relic_puppet_rival_rejected": not stolen["applied"],
        "relic_puppet_one_owner": (
            ordered_state[first]["owner"] == _PLAYER and _identity(request, first)["holder"] == _PLAYER
        ),
        "relic_puppet_depleted_stopped": (
            depleted_status[first]["energy"] == 0 and depleted_status[first]["command"] == "stop"
            and depleted_status[first]["owner"] is None and _entity(depleted, first)["vel"] == [0, 0, 0]
        ),
        "relic_puppet_other_kept_working": (
            depleted_status[second]["energy"] > 0 and depleted_status[second]["command"] == "move"
        ),
        "relic_puppet_out_of_control_stopped": (
            stopped_state[second]["energy"] > 0 and stopped_state[second]["command"] == "stop"
            and stopped_state[second]["owner"] is None and _entity(stopped, second)["vel"] == [0, 0, 0]
        ),
        "relic_puppet_unpowered_rejected": not unpowered["m2_results"][0]["applied"],
    }


def _swarm(request, inputs):
    request(op="start", **inputs["start"])
    swarm, target = inputs["swarm"], inputs["target"]
    _register(request, inputs["region"], items=(swarm,))

    def act(kind, group, **data):
        frame = _step(request, _action(kind, swarm=swarm, group=group, **data))
        return frame["m2_results"][0]

    def groups():
        return _relics(request)["swarms"][swarm]["groups"]

    split = act("split_swarm", "home", new_group="scout", count=7)
    split_groups = groups()
    attached = act("attach_swarm", "scout", target=target)
    attached_groups = groups()
    bad_merge = act("merge_swarm", "scout", into="home")
    excess_loss = act("recall_swarm", "scout", losses=8)
    refused_groups = groups()
    recalled = act("recall_swarm", "scout", losses=3)
    recalled_groups = groups()
    replay = act("recall_swarm", "scout", losses=3)
    act("split_swarm", "home", new_group="guard", count=9)
    merged = act("merge_swarm", "guard", into="home")
    final_groups = groups()
    return {
        "relic_swarm_split_total": split["total"],
        "relic_swarm_split_exact": split_groups == {"home": {"count": 24, "target": None},
                                                   "scout": {"count": 7, "target": None}},
        "relic_swarm_attach_total": attached["total"],
        "relic_swarm_attached_target": attached_groups["scout"]["target"] == target,
        "relic_swarm_invalid_changes_rejected": (
            not bad_merge["applied"] and not excess_loss["applied"] and refused_groups == attached_groups
        ),
        "relic_swarm_recalled_total": recalled["total"],
        "relic_swarm_losses_once": not replay["applied"] and recalled_groups == {"home": {"count": 28, "target": None}},
        "relic_swarm_merge_total": merged["total"],
        "relic_swarm_merge_exact": final_groups == {"home": {"count": 28, "target": None}},
    }


def _cry_soul(request, inputs):
    request(op="start", **inputs["start"])
    soul, rival, ordinary, ghost = (inputs[key] for key in ("soul", "rival", "ordinary", "ghost"))
    _register(request, inputs["region"], actors=(_PLAYER, rival), items=(soul,))

    def command(actor=_PLAYER, target=ghost):
        return _action("command_soul", actor=actor, item=soul, target=target)

    protected = inputs.get("protected", {})
    first = _step(request, command(target=ordinary),
                  *(command(target=target) for target in protected.values()), command(), command())
    mundane, *extra = first["m2_results"]
    attack, retry = extra[-2:]
    diplomacy = {
        f"relic_soul_{relation}_protected": not result["applied"] and _entity(first, target)["health"] == 100
        for (relation, target), result in zip(protected.items(), extra[:-2], strict=True)
    }
    handoff = _event("transfer_item", soul, "handoff", holder=rival)
    new_owner = _step(request, command(), command(rival), command(rival), events=(handoff,))
    former, valid, duplicate = new_owner["m2_results"]
    record = _identity(request, soul)
    after_replay = _step(request, events=(handoff,))
    if protected:
        previous_ally = protected["ally"]
        changed_allegiance = _step(request, command(rival, previous_ally))
        diplomacy["relic_soul_rechecks_new_owner_treaty"] = (
            changed_allegiance["m2_results"][0]["applied"]
            and _entity(changed_allegiance, previous_ally)["health"] == 80
            and _entity(changed_allegiance, ghost)["health"] == 60
        )
    duplicate_spawn = request(op="step", ok=False, m2_events=[
        _event("spawn_item", soul, "copy", region=inputs["region"]),
    ])
    return {
        **diplomacy,
        "relic_soul_plain_rejected": not mundane["applied"] and _entity(first, ordinary)["health"] == 100,
        "relic_soul_first_health": _entity(first, ghost)["health"],
        "relic_soul_first_once": attack["applied"] and not retry["applied"],
        "relic_soul_old_owner_rejected": not former["applied"],
        "relic_soul_new_owner_controls": valid["applied"] and not duplicate["applied"] and record["holder"] == rival,
        "relic_soul_after_handoff_health": _entity(new_owner, ghost)["health"],
        "relic_soul_retry_preserves_identity": (
            not duplicate_spawn["ok"] and _identity(request, soul) == record
            and _entity(after_replay, ghost)["health"] == _entity(new_owner, ghost)["health"]
        ),
    }


def _portal(request, inputs):
    start = inputs["start"]
    place = start["position"]
    cargo, source, destination = (inputs[key] for key in ("cargo", "source", "destination"))
    home_pass, away_pass = inputs["permits"]
    endpoint = inputs["endpoint"]
    origin = inputs["origin_region"]
    command = _action("teleport", portal=source, event_id="jade-span")
    return_with_same_id = _action("teleport", portal=destination, event_id="jade-span")
    metrics = {}
    for failure in ("no_source_permit", "no_destination_permit", "inactive", "unsafe", "blocked", None):
        trial = start
        if failure == "inactive":
            portals = start["m2_world"]["relics"]["portals"]
            disabled = {**portals, destination: {**portals[destination], "enabled": False}}
            trial = {**start, "m2_world": {"relics": {"portals": disabled}}}
        if failure == "unsafe":
            portals = start["m2_world"]["relics"]["portals"]
            invalid = {**portals, destination: {**portals[destination], "position": inputs["unsafe_endpoint"]}}
            trial = {**start, "m2_world": {"relics": {"portals": invalid}}}
        if failure == "blocked":
            trial = {**start, "m2_entities": [*start["m2_entities"], inputs["obstruction"]]}
        request(op="start", **trial)
        owned_items = [cargo]
        if failure != "no_source_permit":
            owned_items.append(home_pass)
        if failure != "no_destination_permit":
            owned_items.append(away_pass)
        _register(request, origin, items=owned_items)
        frame = _step(request, command)
        result, = frame["m2_results"]
        if failure is not None:
            metrics[f"relic_portal_{failure}_atomic"] = (
                not result["applied"] and dist(frame["player"]["pos"], place) < .001
                and frame["cultivation"]["mana"] == 47
                and _identity(request, cargo) == {"kind": "item", "region": origin, "holder": _PLAYER}
                and _identity(request, _PLAYER)["region"] == origin
            )
            continue
        new_region = inputs["destination_region"]
        past = _identity(request, cargo, at_tick=1)
        owned = _identity(request, cargo)
        arrived = _entity(frame, cargo)
        carried = [row for row in frame["entities"] if row["id"] == cargo]
        replayed = _step(request, return_with_same_id)
        metrics.update({
            "relic_portal_player_arrived": (
                result["applied"] and frame["player"]["pos"] == endpoint and frame["active_chunks"] == [new_region]
                and _identity(request, _PLAYER)["region"] == new_region
            ),
            "relic_portal_cost_paid_once": frame["cultivation"]["mana"] == 38,
            "relic_portal_unique_cargo": (
                len(carried) == 1 and arrived["pos"] == inputs["cargo_destination"]
                and arrived["attached_to"] == "player"
                and owned == {"kind": "item", "region": new_region, "holder": _PLAYER}
                and past == {"kind": "item", "region": origin, "holder": _PLAYER}
            ),
            "relic_portal_replay_preserves_landing": (
                not replayed["m2_results"][0]["applied"] and dist(replayed["player"]["pos"], endpoint) < .001
                and replayed["cultivation"]["mana"] == 38 and _identity(request, cargo) == owned
            ),
        })
    return metrics


def _ruin(request, inputs):
    start = inputs["start"]
    request(op="start", **start)
    ruin, core, artifact = (inputs[key] for key in ("ruin", "core", "artifact"))
    _register(request, inputs["region"])
    claim = _action("claim_ruin", ruin=ruin)

    def at(position):
        return request(op="teleport", position=position)["snapshot"]

    def act(kind, **data):
        return _step(request, _action(kind, **data))["m2_results"][0]

    def pass_gates():
        accepted = []
        for number, position in enumerate(inputs["gates"], start=1):
            at(position)
            accepted.append(act("pass_ruin_gate", ruin=ruin, gate=number).get("gate"))
        return accepted

    origin, middle, last = inputs["gates"]
    early = _step(request, claim)["m2_results"][0]
    at(middle)
    jumped = act("pass_ruin_gate", ruin=ruin, gate=2)
    wrong_position = act("pass_ruin_gate", ruin=ruin, gate=1)
    first_pass = pass_gates()
    guarded = _step(request, claim)["m2_results"][0]
    act("break_formation", formation=core)
    at(origin)
    too_far = _step(request, claim)["m2_results"][0]
    at(last)
    before = _identity(request, artifact)
    claimed = _step(request, claim)
    accepted = claimed["m2_results"][0]
    original = _identity(request, artifact)
    reset = act("reset_ruin", ruin=ruin)
    _saved_snapshot(request)
    second_pass = pass_gates()
    repeated = _step(request, claim)["m2_results"][0]
    copy = request(op="step", ok=False, m2_events=[
        _event("spawn_item", artifact, "copy", region=inputs["region"]),
    ])
    return {
        "relic_ruin_early_claim_rejected": not early["applied"],
        "relic_ruin_skipped_gate_rejected": not jumped["applied"],
        "relic_ruin_wrong_position_rejected": not wrong_position["applied"],
        "relic_ruin_gates_in_order": first_pass == [1, 2, 3],
        "relic_ruin_intact_core_rejected": not guarded["applied"],
        "relic_ruin_distant_claim_rejected": not too_far["applied"],
        "relic_ruin_claim_created_unique": (
            before is None and accepted["applied"] and accepted.get("item") == artifact
            and original == {"kind": "item", "region": inputs["region"], "holder": _PLAYER}
            and _identity(request, artifact, at_tick=claimed["tick"] - 1) is None
        ),
        "relic_ruin_mechanism_reset": reset["applied"] and second_pass == [1, 2, 3],
        "relic_ruin_duplicate_after_reset_rejected": (
            not repeated["applied"] and not copy["ok"] and _identity(request, artifact) == original
        ),
    }


def _xutian_window(request, inputs):
    start = inputs["start"]
    request(op="start", **start)
    ruin, core, artifact = (inputs[key] for key in ("ruin", "core", "artifact"))
    _register(request, inputs["region"])
    first, middle, last = inputs["gates"]
    admission = {"kind": "enter_event", "event": "xutian"}
    claim = _action("claim_ruin", ruin=ruin)
    break_core = _action("break_formation", formation=core)

    def gate(number):
        return _action("pass_ruin_gate", ruin=ruin, gate=number)

    def result(frame, kind):
        return next(row for row in frame["m2_results"] if row.get("kind") == kind)

    early = _step(request, gate(1), admission)
    opening = _step(request, ticks=2)
    before_admission = _step(request, gate(1))
    admitted = _step(request, admission)
    at_first = _step(request, gate(1))
    request(op="teleport", position=middle)
    at_second = _step(request, gate(2))
    request(op="teleport", position=last)
    at_third = _step(request, gate(3))
    completed = _step(request)
    at_closing = _step(request, break_core, claim)
    untouched = not _relics(request)["formations"][core]["broken"] and _identity(request, artifact) is None
    _saved_snapshot(request)
    next_opening = _step(request, ticks=9)
    old_admission = _step(request, break_core, claim)
    request(op="teleport", position=first)
    readmitted = _step(request, admission)
    request(op="teleport", position=last)
    acquired = _step(request, break_core, claim)
    decision = result(admitted, "enter_event")
    renewed = result(readmitted, "enter_event")
    previous = _identity(request, decision["event_id"])
    latest = _identity(request, renewed["event_id"])
    return {
        "relic_xutian_early_gate_and_entry_refused": (
            not result(early, "pass_ruin_gate")["applied"] and not result(early, "enter_event")["accepted"]
        ),
        "relic_xutian_open_gate_requires_admission": (
            opening["tick"] == 4 and not result(before_admission, "pass_ruin_gate")["applied"]
        ),
        "relic_xutian_admitted_gates_pass": [
            result(frame, "pass_ruin_gate").get("gate") for frame in (at_first, at_second, at_third)
        ] == [1, 2, 3],
        "relic_xutian_closed_core_inert": (
            completed["tick"] == 10 and at_closing["tick"] == 11 and untouched
            and not result(at_closing, "break_formation")["applied"]
            and not result(at_closing, "claim_ruin")["applied"]
        ),
        "relic_xutian_new_round_needs_new_admission": (
            next_opening["tick"] == 20
            and not result(old_admission, "break_formation")["applied"]
            and not result(old_admission, "claim_ruin")["applied"]
        ),
        "relic_xutian_two_rounds_remain_historical": (
            decision["accepted"] and renewed["accepted"] and decision["new_admission"] and renewed["new_admission"]
            and decision["event_id"] != renewed["event_id"] and previous["tick"] == 6 and latest["tick"] == 22
        ),
        "relic_xutian_claims_with_renewed_admission": (
            result(acquired, "break_formation")["applied"] and result(acquired, "claim_ruin")["applied"]
            and _identity(request, artifact) == {"kind": "item", "region": inputs["region"], "holder": _PLAYER}
        ),
    }


SCENARIOS = {
    "relic_talismans": _talisman,
    "relic_puppets": _puppets,
    "relic_swarm": _swarm,
    "relic_cry_soul": _cry_soul,
    "relic_ancient_portal": _portal,
    "relic_xutian_ruin": _ruin,
    "relic_xutian_window": _xutian_window,
}

COMPLETE_RULE_CRITERIA = {
    "R15-04": {"relic_talismans": (
        ("relic_talisman_unknown_template_rejected", "eq", True),
        ("relic_talisman_invalid_rejected", "eq", True),
        ("relic_talisman_kept_after_invalid", "eq", True),
        ("relic_talisman_consumed_once", "eq", True),
        ("relic_talisman_attack_health", "eq", 83),
        ("relic_talisman_after_reload_health", "eq", 83),
        ("relic_talisman_after_replay_health", "eq", 83),
        ("relic_talisman_shield_wrong_target_rejected", "eq", True),
        ("relic_talisman_shield_strength", "eq", 12),
        ("relic_talisman_concealment_strength", "eq", .7),
        ("relic_talisman_escape_speed", "eq", 8),
        ("relic_talisman_message_delivered", "eq", True),
        ("relic_talisman_each_template_spent", "eq", True),
    )},
    "R15-09": {"relic_puppets": (
        ("relic_puppet_outside_batch_rejected", "eq", True),
        ("relic_puppet_failed_batch_atomic", "eq", True),
        ("relic_puppet_group_moved", "eq", True),
        ("relic_puppet_default_range_edge", "eq", True),
        ("relic_puppet_default_range_outside", "eq", True),
        ("relic_puppet_rival_rejected", "eq", True),
        ("relic_puppet_one_owner", "eq", True),
        ("relic_puppet_depleted_stopped", "eq", True),
        ("relic_puppet_other_kept_working", "eq", True),
        ("relic_puppet_out_of_control_stopped", "eq", True),
        ("relic_puppet_unpowered_rejected", "eq", True),
    )},
    "R15-10": {"relic_swarm": (
        ("relic_swarm_split_total", "eq", 31),
        ("relic_swarm_split_exact", "eq", True),
        ("relic_swarm_attach_total", "eq", 31),
        ("relic_swarm_attached_target", "eq", True),
        ("relic_swarm_invalid_changes_rejected", "eq", True),
        ("relic_swarm_recalled_total", "eq", 28),
        ("relic_swarm_losses_once", "eq", True),
        ("relic_swarm_merge_total", "eq", 28),
        ("relic_swarm_merge_exact", "eq", True),
    )},
    "R15-11": {"relic_cry_soul": (
        ("relic_soul_plain_rejected", "eq", True),
        ("relic_soul_ally_protected", "eq", True),
        ("relic_soul_truce_protected", "eq", True),
        ("relic_soul_friendly_protected", "eq", True),
        ("relic_soul_rechecks_new_owner_treaty", "eq", True),
        ("relic_soul_first_health", "eq", 80), ("relic_soul_first_once", "eq", True),
        ("relic_soul_old_owner_rejected", "eq", True),
        ("relic_soul_new_owner_controls", "eq", True),
        ("relic_soul_after_handoff_health", "eq", 60),
        ("relic_soul_retry_preserves_identity", "eq", True),
    )},
    "R15-14": {"relic_ancient_portal": (
        ("relic_portal_no_source_permit_atomic", "eq", True),
        ("relic_portal_no_destination_permit_atomic", "eq", True),
        ("relic_portal_inactive_atomic", "eq", True),
        ("relic_portal_unsafe_atomic", "eq", True),
        ("relic_portal_blocked_atomic", "eq", True),
        ("relic_portal_player_arrived", "eq", True),
        ("relic_portal_cost_paid_once", "eq", True),
        ("relic_portal_unique_cargo", "eq", True),
        ("relic_portal_replay_preserves_landing", "eq", True),
    )},
    "R15-16": {"relic_xutian_ruin": (
        ("relic_ruin_early_claim_rejected", "eq", True),
        ("relic_ruin_skipped_gate_rejected", "eq", True),
        ("relic_ruin_wrong_position_rejected", "eq", True),
        ("relic_ruin_gates_in_order", "eq", True),
        ("relic_ruin_intact_core_rejected", "eq", True),
        ("relic_ruin_distant_claim_rejected", "eq", True),
        ("relic_ruin_claim_created_unique", "eq", True),
        ("relic_ruin_mechanism_reset", "eq", True),
        ("relic_ruin_duplicate_after_reset_rejected", "eq", True),
    )},
    "R16-08": {
        "xutian_appearance": (
            ("xutian_refuses_early_and_remote_entrants", "eq", True),
            ("xutian_opens_globally_at_window_start", "eq", True),
            ("xutian_once_per_round_with_a_later_distinct_appearance", "eq", True),
            ("xutian_admission_is_unique_and_historical", "eq", True),
            ("xutian_close_is_exclusive", "eq", True),
        ),
        "relic_xutian_window": (
            ("relic_xutian_early_gate_and_entry_refused", "eq", True),
            ("relic_xutian_open_gate_requires_admission", "eq", True),
            ("relic_xutian_admitted_gates_pass", "eq", True),
            ("relic_xutian_closed_core_inert", "eq", True),
            ("relic_xutian_new_round_needs_new_admission", "eq", True),
            ("relic_xutian_two_rounds_remain_historical", "eq", True),
            ("relic_xutian_claims_with_renewed_admission", "eq", True),
        ),
    },
}
