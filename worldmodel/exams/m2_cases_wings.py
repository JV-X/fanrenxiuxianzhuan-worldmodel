"""经真实 JSONL 服务对照风雷翅的通行、扣费、冷却和挂载。"""

from math import dist, isclose, sqrt

from worldmodel.exams.m2_cases_relics import (
    _PLAYER, _action, _entity, _event, _identity, _register, _relics, _saved_snapshot, _step,
)


def _begin(request, inputs, *, position=None, mana=None, realm=None, mounted=True, obstacles=True, extra=()):
    start, item = inputs["start"], inputs["item"]
    position = position or start["position"]
    x, y, z = position
    items = tuple(extra)
    wings = [
        {"id": key, "kind": "wind_thunder_wings", "material": "metal", "solid": False,
         "half": [.13, .18, .20], "pos": [x + dx, y + dy, z + dz], "attached_to": "player" if mounted else None}
        for key, (dx, dy, dz) in ((item, inputs["anchor"]), *items)
    ]
    practice = dict(start["m2_practice"])
    if mana is not None:
        practice["mana"] = mana
    if realm is not None:
        practice["realm"] = realm
    configs = {key: {"kind": "wind_thunder_wings", "mana_cost": inputs["cost"], "realm": 2}
               for key in (item, *(key for key, _ in items))}
    formations = inputs.get("formations", {})
    if not obstacles:
        formations = {key: {**row, "channels": {"visible": 1., "spirit": 1.}} for key, row in formations.items()}
    request(op="start", **dict(start, position=position, m2_practice=practice, m2_entities=[
        *wings, *(inputs.get("obstacles", ()) if obstacles else ()), *inputs.get("other_entities", ()),
    ], m2_world={"relics": {"items": configs, "formations": formations}}))
    actors = (_PLAYER, inputs["rival"]) if "rival" in inputs else (_PLAYER,)
    return _register(request, inputs["region"], actors=actors, items=configs)


def _burst(item, direction):
    return _action("burst_wings", item=item, direction=direction)


def _mana(frame):
    return frame["cultivation"]["mana"]


def _offset(frame, item):
    return [wing - player for wing, player in zip(_entity(frame, item)["pos"], frame["player"]["pos"], strict=True)]


def _same_motion(first, second):
    return all(first["player"][name] == second["player"][name] for name in ("pos", "vel", "acc", "stance"))


def _on_heading(result, direction, distance):
    magnitude = sqrt(sum(value * value for value in direction))
    return all(isclose(end - start, distance * value / magnitude, abs_tol=1.e-7)
               for start, end, value in zip(result["start"], result["end"], direction, strict=True))


def _wings_path(request, inputs):
    direction, item = inputs["direction"], inputs["item"]
    _begin(request, inputs, obstacles=False, position=inputs.get("clear_position"))
    clear = _step(request, _burst(item, direction))
    open_result, = clear["m2_results"]
    clear_regions = (_identity(request, _PLAYER)["region"], _identity(request, item)["region"])
    before = _begin(request, inputs)
    stopped = _step(request, _burst(item, direction))
    result, = stopped["m2_results"]
    next_frame = _step(request)
    traveled = result.get("distance", 0.)
    minimum, maximum = inputs["contact_range"]
    return {
        "wings_clear_path_one_bounded_step": (
            open_result["applied"] and open_result["blocked_by"] is None
            and isclose(open_result["distance"], .5) and _on_heading(open_result, direction, .5)
            and open_result["end"] == clear["player"]["pos"] and open_result["tick"] == clear["tick"]
        ),
        "wings_stop_before_first_obstacle": (
            result["applied"] and result.get("blocked_by") == inputs["blocker"]
            and minimum < traveled < maximum <= .5 and result["end"] == stopped["player"]["pos"]
            and _on_heading(result, direction, traveled)
        ),
        "wings_shortened_step_spends_once": _mana(before) - _mana(stopped) == inputs["cost"],
        "wings_pulse_does_not_persist": dist(next_frame["player"]["pos"], stopped["player"]["pos"]) < .10,
        "wings_path_chunk_and_identity_agree": (
            stopped["current_chunk"] == inputs.get("blocked_region", inputs["region"])
            and clear_regions[0] == clear_regions[1] == clear["current_chunk"]
            == inputs.get("clear_region", inputs["region"])
            and _identity(request, _PLAYER)["region"] == _identity(request, item)["region"] == stopped["current_chunk"]
        ),
    }


def _wings_validation(request, inputs):
    item, direction, cost = inputs["item"], inputs["direction"], inputs["cost"]
    ground = [inputs["start"]["position"][0], .875, inputs["start"]["position"][2]]
    rejected = {}
    for name, settings, heading in (
        ("ground", {"position": ground}, direction),
        ("unmounted", {"mounted": False}, direction),
        ("not_enough_mana", {"mana": cost - .25}, direction),
        ("realm", {"realm": 1}, direction),
        ("zero_direction", {}, [0, 0, 0]),
    ):
        _begin(request, inputs, **settings)
        baseline = _step(request)
        before = _begin(request, inputs, **settings)
        denied = _step(request, _burst(item, heading))
        rejected[name] = (
            not denied["m2_results"][0]["applied"] and _same_motion(denied, baseline)
            and _mana(denied) == _mana(before) and _relics(request)["items"][item]["ready_at"] == 0
        )
    before = _begin(request, inputs, mana=cost)
    accepted = _step(request, _burst(item, direction), _burst(item, direction))
    first, repeat = accepted["m2_results"]
    return {
        **{f"wings_denied_{name}_is_atomic": value for name, value in rejected.items()},
        "wings_exact_mana_spent_only_once": (
            first["applied"] and not repeat["applied"] and _mana(before) == cost and _mana(accepted) == 0.
            and isclose(first["distance"], .5)
        ),
    }


def _wings_blocked_start(request, inputs):
    item, direction = inputs["item"], inputs["direction"]
    _begin(request, inputs)
    baseline = _step(request)
    before = _begin(request, inputs)
    denied = _step(request, _burst(item, direction))
    blocked, = denied["m2_results"]
    untouched = _relics(request)["items"][item]["ready_at"] == 0
    request(op="teleport", position=inputs["retry_position"])
    cleared = _step(request, _burst(item, [-part for part in direction]))
    reverse, = cleared["m2_results"]
    return {
        "wings_immediate_collision_rejected_atomically": (
            not blocked["applied"] and blocked.get("blocked_by") == inputs["blocker"] and _same_motion(denied, baseline)
            and _mana(denied) == _mana(before) and untouched
        ),
        "wings_waiting_beside_rock_can_burst_away": (
            reverse["applied"] and reverse["blocked_by"] is None and isclose(reverse["distance"], .5)
            and _mana(denied) - _mana(cleared) == inputs["cost"]
        ),
    }


def _wings_cooldown(request, inputs):
    item = inputs["item"]
    action = _burst(item, inputs["direction"])
    before = _begin(request, inputs)
    launched = _step(request, action)
    first, = launched["m2_results"]
    restored = _saved_snapshot(request)
    ready = first["ready_at"]
    restored_ready = _relics(request)["items"][item]["ready_at"]
    first_wait = _step(request, ticks=ready - restored["tick"] - 2)
    baseline = _step(request)
    _begin(request, inputs)
    _step(request, action)
    _saved_snapshot(request)
    _step(request, ticks=ready - restored["tick"] - 2)
    last_denied = _step(request, action)
    allowed = _step(request, action)
    denied, = last_denied["m2_results"]
    second, = allowed["m2_results"]
    return {
        "wings_cooldown_persists_on_save_and_load": (
            first["applied"] and ready == launched["tick"] + 24 and restored_ready == ready
            and restored["tick"] == launched["tick"] and _same_motion(restored, launched)
            and _entity(restored, item)["attached_to"] == "player"
        ),
        "wings_rejected_on_last_cooling_tick": (
            last_denied["tick"] == ready - 1 and not denied["applied"] and _same_motion(last_denied, baseline)
            and _mana(last_denied) == _mana(first_wait) == _mana(launched)
        ),
        "wings_can_burst_on_first_ready_tick": (
            allowed["tick"] == ready and second["applied"] and isclose(second["distance"], .5)
            and second["ready_at"] == ready + 24 and _mana(before) - _mana(allowed) == 2 * inputs["cost"]
        ),
    }


def _wings_mounts(request, inputs):
    item, spare = inputs["item"], inputs["spare"]
    initial = _begin(request, inputs, extra=((spare, inputs["spare_anchor"]),))
    action = _burst(item, inputs["direction"])
    spare_action = _burst(spare, inputs["direction"])
    launched = _step(request, action, action, spare_action)
    first, repeat, swap = launched["m2_results"]
    restored = _saved_snapshot(request)
    rest = _step(request)
    return {
        "wings_mount_expands_and_folds_once": (
            first["applied"] and first["item"] == item and first.get("wing_states") == ["extended", "folded"]
            and not repeat["applied"] and not swap["applied"] and _relics(request)["items"][spare]["ready_at"] == 0
            and _mana(initial) - _mana(rest) == inputs["cost"]
        ),
        "wings_mount_anchor_stable_after_completion_and_reload": all(
            _entity(frame, gear)["attached_to"] == "player" and all(
                isclose(offset, expected, abs_tol=1.e-7)
                for offset, expected in zip(_offset(frame, gear), anchor, strict=True)
            )
            for gear, anchor in ((item, inputs["anchor"]), (spare, inputs["spare_anchor"]))
            for frame in (initial, launched, restored, rest)
        ),
    }


def _wings_handoff(request, inputs):
    item, rival, direction = (inputs[key] for key in ("item", "rival", "direction"))
    action = _burst(item, direction)
    _begin(request, inputs)
    baseline = _step(request)
    initial = _begin(request, inputs)
    detached = _step(request, _action("detach_relic", item=item), action)
    detach, rejected = detached["m2_results"]
    equipped = _step(request, _action("equip_relic", item=item))
    handoff = _event("transfer_item", item, "handoff", holder=rival)
    invalid = request(op="step", m2_events=[handoff], ok=False)
    detached_for_handoff = _step(request, _action("detach_relic", item=item))
    handed = _step(request, action, events=[handoff])
    old_owner, = handed["m2_results"]
    restored = _saved_snapshot(request)
    return {
        "wings_detachment_disables_burst": (
            detach["applied"] and not rejected["applied"] and _same_motion(detached, baseline)
            and _mana(detached) == _mana(initial) and _entity(detached, item)["attached_to"] is None
        ),
        "wings_handoff_revokes_mount_without_burst": (
            equipped["m2_results"][0]["applied"] and _entity(equipped, item)["attached_to"] == "player"
            and not invalid["ok"] and detached_for_handoff["tick"] == equipped["tick"] + 1
            and detached_for_handoff["m2_results"][0]["applied"]
            and not old_owner["applied"] and _mana(equipped) == _mana(handed) == _mana(restored)
            and _entity(handed, item)["attached_to"] is None and _entity(restored, item)["attached_to"] is None
            and _identity(request, item)["holder"] == rival and _relics(request)["items"][item]["ready_at"] == 0
        ),
    }


SCENARIOS = {
    "wings_path": _wings_path,
    "wings_validation": _wings_validation,
    "wings_blocked_start": _wings_blocked_start,
    "wings_cooldown": _wings_cooldown,
    "wings_mounts": _wings_mounts,
    "wings_handoff": _wings_handoff,
}

COMPLETE_RULE_CRITERIA = {
    "R03-12": {"wings_path": (
        ("wings_clear_path_one_bounded_step", "eq", True),
        ("wings_stop_before_first_obstacle", "eq", True),
        ("wings_pulse_does_not_persist", "eq", True),
        ("wings_path_chunk_and_identity_agree", "eq", True),
    )},
    "R08-09": {
        "wings_path": (("wings_shortened_step_spends_once", "eq", True),),
        "wings_validation": (
            ("wings_denied_ground_is_atomic", "eq", True),
            ("wings_denied_unmounted_is_atomic", "eq", True),
            ("wings_denied_not_enough_mana_is_atomic", "eq", True),
            ("wings_denied_realm_is_atomic", "eq", True),
            ("wings_denied_zero_direction_is_atomic", "eq", True),
            ("wings_exact_mana_spent_only_once", "eq", True),
        ),
        "wings_blocked_start": (
            ("wings_immediate_collision_rejected_atomically", "eq", True),
            ("wings_waiting_beside_rock_can_burst_away", "eq", True),
        ),
        "wings_cooldown": (
            ("wings_cooldown_persists_on_save_and_load", "eq", True),
            ("wings_rejected_on_last_cooling_tick", "eq", True),
            ("wings_can_burst_on_first_ready_tick", "eq", True),
        ),
    },
    "R15-03": {
        "wings_mounts": (
            ("wings_mount_expands_and_folds_once", "eq", True),
            ("wings_mount_anchor_stable_after_completion_and_reload", "eq", True),
        ),
        "wings_handoff": (
            ("wings_detachment_disables_burst", "eq", True),
            ("wings_handoff_revokes_mount_without_burst", "eq", True),
        ),
    },
}
