"""通过 JSONL 服务检查施法透支、结算时点和存档。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.exams.m2_cases_extra import _cast, _entity, _pending, _release, _step, _target, _world


def _backlash(request):
    return request(op="m2_state", domain="magic")["scene"].get("mana_backlash", 0.)


def _immediate(request, inputs):
    position, probes, identity = inputs["position"], inputs["probes"], inputs["target_id"]
    target = _target(identity, probes["target"])
    wall = _target("m2:overdraw-wall", probes["wall"], material="rock", half=[.3, 1, 1])
    cast = _cast(identity, .5, spell="bane_lightning")
    confirm = {"allow_overdraw": True}

    def trial(mana, action, *, blocked=False, realm=3):
        initial = _world(request, position, realm=realm, mana=mana, world={"magic": {}},
                         entities=[target, *([wall] if blocked else [])])
        frame = _step(request, action)
        return (frame["m2_results"][0], frame["cultivation"]["mana"], _backlash(request),
                _entity(initial, identity)["health"] - _entity(frame, identity)["health"])

    def refused(trial, reason, mana):
        result, balance, backlash, harm = trial
        return (not result["applied"] and result["reason"] == reason
                and result["mana_spent"] == backlash == harm == 0 and balance == mana)

    ordinary = trial(5, cast | {"spell": "lightning"} | confirm)
    default = trial(5, cast)
    declined = trial(5, cast | {"allow_overdraw": False})
    release, balance, backlash, harm = trial(5, cast | confirm)
    empty, empty_balance, empty_backlash, empty_harm = trial(0, cast | confirm)
    filled, filled_balance, filled_backlash, filled_harm = trial(24, cast | confirm)
    exact, exact_balance, exact_backlash, exact_harm = trial(21, cast | confirm)
    return {
        "overdraw_default_rejected": (refused(default, "insufficient_mana", 5)
                                      and refused(declined, "insufficient_mana", 5)),
        "overdraw_unlisted_spell_rejected": refused(ordinary, "insufficient_mana", 5),
        "overdraw_realm_still_required": refused(trial(5, cast | confirm, realm=2), "realm_too_low", 5),
        "overdraw_shortfall_recorded": (
            release["applied"] and release["mana_spent"] == 5 and balance == 0
            and release["effects"].get("mana_backlash", 0.) == backlash == 16 and harm > 0
        ),
        "overdraw_zero_balance": (
            empty["applied"] and empty["mana_spent"] == empty_balance == 0
            and empty["effects"].get("mana_backlash", 0.) == empty_backlash == 21 and empty_harm == harm
        ),
        "overdraw_no_penalty_when_funded": (
            filled["applied"] and exact["applied"] and filled_harm == exact_harm == harm
            and filled["mana_spent"] == exact["mana_spent"] == 21 and filled_balance == 3 and exact_balance == 0
            and filled["effects"].get("mana_backlash", 0.) == exact["effects"].get("mana_backlash", 0.)
            == filled_backlash == exact_backlash == 0
        ),
        "overdraw_no_debit_on_obstruction": refused(trial(5, cast | confirm, blocked=True), "blocked", 5),
        "overdraw_no_debit_on_miss": refused(trial(5, cast | confirm | {"aim": probes["miss"]}), "miss", 5),
    }


def _windup(request, inputs):
    position, identity = inputs["position"], inputs["target_id"]
    target = _target(identity, inputs["probes"]["target"])
    begin = _cast(identity, .5, kind="begin_cast", spell="bane_lightning", windup_ticks=2)
    confirm = begin | {"allow_overdraw": True}
    cast = _cast(identity, .5, spell="bane_lightning", allow_overdraw=True)

    def start(mana):
        return _world(request, position, mana=mana, world={"magic": {}}, entities=[target])

    def health(frame):
        return _entity(frame, identity)["health"]

    initial = start(4)
    windup = _step(request, confirm)
    waiting = _step(request)
    started = windup["m2_results"][0]
    pending = _pending(request)
    before_release = _backlash(request)
    with TemporaryDirectory() as root:
        during, after, legacy = [Path(root, name) for name in ("during.json", "after.json", "legacy.json")]
        request(op="save", path=str(during))
        frame = request(op="load", path=str(during), active_radius=0)["snapshot"]
        restored_pending = _pending(request)
        finished = _step(request)
        released = _release(finished)
        release = next(iter(released), {})
        cleared = _pending(request) is None
        just_released = _backlash(request)
        extra_step = _step(request)
        after_extra = _backlash(request)
        request(op="save", path=str(after))
        restored = request(op="load", path=str(after), active_radius=0)["snapshot"]
        after_reload = _backlash(request)
        second = _step(request, cast, cast)
        second_result, duplicate = second["m2_results"]
        accumulated = _backlash(request)

        legacy_initial = start(21)
        _step(request, begin)
        request(op="save", path=str(legacy))
        old = json.loads(legacy.read_text(encoding="utf-8"))
        scene = old["world"]["cultivation_runtime"]
        scene["casting"]["pending"].pop("allow_overdraw", None)
        scene["magic"].pop("mana_backlash", None)
        old["world"]["cultivation_practice"]["mana"] = 4
        legacy.write_text(json.dumps(old), encoding="utf-8")
        request(op="load", path=str(legacy), active_radius=0)
        legacy_pending = _pending(request)
        _step(request)
        legacy_final = _step(request)
        legacy_backlash = _backlash(request)
        legacy_cleared = _pending(request) is None

    initial_interrupt = start(4)
    _step(request, confirm)
    _step(request)
    interrupted = _step(request, actions=[{"kind": "lightning", "target": "player", "position": position, "amount": 2}])
    after_interrupt = _step(request)
    return {
        "overdraw_windup_defers_collection": (
            started["applied"] and started["phase"] == "windup" and (pending or {}).get("allow_overdraw") is True
            and before_release == 0 and not _release(windup) and not _release(waiting)
            and waiting["cultivation"]["mana"] == windup["cultivation"]["mana"] == 4
            and health(initial) == health(windup) == health(waiting)
        ),
        "overdraw_windup_save_releases_once": (
            len(released) == 1 and restored_pending == pending and frame["tick"] == waiting["tick"]
            and finished["tick"] == started["release_tick"] and cleared and not _release(extra_step)
            and release["mana_spent"] == 4 and finished["cultivation"]["mana"] == 0
            and release["effects"].get("mana_backlash", 0.) == just_released == after_extra == 17
            and health(finished) == health(extra_step) < health(initial)
        ),
        "overdraw_accumulates_after_reload": (
            restored["cultivation"]["mana"] == 0 and after_reload == 17 and second_result["applied"]
            and second_result["effects"].get("mana_backlash", 0.) == 21 and accumulated == 38
            and second["cultivation"]["mana"] == 0 and duplicate.get("reason") == "duplicate"
        ),
        "overdraw_old_save_does_not_grant_permission": (
            legacy_pending is not None and not legacy_pending.get("allow_overdraw", False)
            and not _release(legacy_final) and legacy_cleared
            and legacy_backlash == 0 and legacy_final["cultivation"]["mana"] == 4
            and health(legacy_final) == health(legacy_initial)
        ),
        "overdraw_interrupted_windup_never_charges": (
            interrupted["player"]["health"] < initial_interrupt["player"]["health"] and _pending(request) is None
            and not _release(interrupted) and not _release(after_interrupt) and _backlash(request) == 0
            and interrupted["cultivation"]["mana"] == after_interrupt["cultivation"]["mana"] == 4
            and health(initial_interrupt) == health(interrupted) == health(after_interrupt)
        ),
    }


SCENARIOS = {"overdraw_spell_cost": _immediate, "overdraw_windup_save": _windup}


COMPLETE_RULE_CRITERIA = {"R14-07": {
    "overdraw_spell_cost": (
        ("overdraw_default_rejected", "eq", True), ("overdraw_unlisted_spell_rejected", "eq", True),
        ("overdraw_realm_still_required", "eq", True), ("overdraw_shortfall_recorded", "eq", True),
        ("overdraw_zero_balance", "eq", True), ("overdraw_no_penalty_when_funded", "eq", True),
        ("overdraw_no_debit_on_obstruction", "eq", True), ("overdraw_no_debit_on_miss", "eq", True),
    ),
    "overdraw_windup_save": (
        ("overdraw_windup_defers_collection", "eq", True), ("overdraw_windup_save_releases_once", "eq", True),
        ("overdraw_accumulates_after_reload", "eq", True), ("overdraw_old_save_does_not_grant_permission", "eq", True),
        ("overdraw_interrupted_windup_never_charges", "eq", True),
    ),
}}
