"""通过游戏协议验证生物视听与神识的边界。"""

import json
from math import dist, isclose
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.schema.units import DT, TICK_RATE


def _creature(name, position, **traits):
    return {"id": f"m2:{name}", "position": position, "speed": 0., **traits}


def _start(request, setup, creatures, *, entities=(), field=None, relics=None, signals=()):
    scene = {"ecology": {"creatures": creatures, "signals": list(signals)}}
    if relics is not None:
        scene["relics"] = relics
    return request(op="start", **setup, m2_world=scene, m2_field=field or {},
                   m2_entities=list(entities))["snapshot"]


def _perception(request, name):
    return request(op="m2_state", domain="ecology", creature_id=f"m2:{name}")["perception"]


def _creatures(request):
    return {row["id"]: row for row in request(op="m2_state", domain="ecology")["scene"]["creatures"]}


def _threshold_hearing(request, inputs):
    setup, listener = inputs["start"], inputs["listener"]

    def trial(strength, **traits):
        _start(request, setup, [_creature("listener", listener, **traits),
                                _creature("bell-carrier", inputs["bell"], sound=strength)])
        return _perception(request, "listener")["hearing"]

    below = trial(.398)
    softly_heard = trial(.398, hearing_threshold=.19)
    strictly_unheard = trial(.402, hearing_threshold=.21)
    above = trial(.402)
    exact = trial(.4)
    request(op="step")
    decided = _creatures(request)["m2:listener"]
    request(op="step")
    turned = _creatures(request)["m2:listener"]

    def hidden_bell(entities):
        _start(request, setup, [_creature("listener", listener, heading=[-1, 0, 0], hearing_threshold=.03),
                                _creature("bell-carrier", inputs["hidden_bell"], sound=.4)], entities=entities)
        return _perception(request, "listener")

    uncovered = hidden_bell([])
    hidden = hidden_bell([inputs["wall"]])
    hidden_sound = hidden["hearing"]
    return {
        "hearing_default_below_threshold_absent": below == [],
        "hearing_default_threshold_is_inclusive": exact == [{"direction": [-1, 0, 0], "strength": .2}],
        "hearing_default_above_threshold_present": len(above) == 1 and .2 < above[0]["strength"] <= 1,
        "hearing_uses_observer_threshold": len(softly_heard) == 1 and .19 <= softly_heard[0]["strength"] < .2
        and strictly_unheard == [],
        "hearing_alert_plans_turn": decided["alert_until"] == 1 + TICK_RATE and decided["heading"] == [1, 0, 0]
        and decided["intent"] == {"kind": "turn", "target": None, "position": [-1, 0, 0]},
        "hearing_turn_follows_direction": turned["heading"] == [-1, 0, 0],
        "hearing_blocked_carrier_has_only_direction": "m2:bell-carrier" in uncovered["vision"] and not hidden["vision"]
        and not hidden["spirit"] and len(hidden_sound) == 1 and set(hidden_sound[0]) == {"direction", "strength"}
        and hidden_sound[0]["direction"] == [-1, 0, 0] and 0 < hidden_sound[0]["strength"] < .2,
    }


def _natural_hearing(request, inputs):
    listeners = inputs["listeners"]
    thresholds = {"walled-sensitive": .04, "far": .04}
    creatures = [_creature(name, position, **({"hearing_threshold": thresholds[name]} if name in thresholds else {}))
                 for name, position in listeners.items()]
    source = inputs["striker"]["id"]
    _start(request, inputs["start"], creatures, entities=[inputs["striker"], inputs["wall"]])
    before = {name: _perception(request, name)["hearing"] for name in listeners}
    frame = request(op="step")["snapshot"]
    events = [event for event in frame["events"] if event["kind"] == "sound" and event["source"] == source]
    after = {name: _perception(request, name)["hearing"] for name in listeners}
    state = _creatures(request)
    strengths = {name: clues[0]["strength"] if len(clues) == 1 else 0. for name, clues in after.items()}

    def matches_source(name, transmission=1.):
        if len(events) != 1 or len(after[name]) != 1:
            return False
        event, = events
        distance = dist(listeners[name], event["position"])
        expected = event["strength"] * transmission / (1. + (distance / 8.) ** 2)
        toward = [(end - start) / distance for start, end in zip(listeners[name], event["position"])]
        return isclose(strengths[name], expected) and dist(after[name][0]["direction"], toward) < 1e-9

    return {
        "sound_uses_new_m1_collision_event": not any(before.values()) and len(events) == 1
        and events[0]["tick"] == frame["tick"] and 0 < events[0]["strength"] <= 1,
        "sound_uses_distance_loss": 0 < strengths["far"] < strengths["clear"] <= 1
        and matches_source("clear") and matches_source("far"),
        "sound_uses_cave_wall_loss": matches_source("walled-sensitive", .12)
        and .04 <= strengths["walled-sensitive"] < .2 <= strengths["clear"] and after["walled"] == [],
        "sound_alert_requires_reaching_threshold": state["m2:walled"]["alert_until"] == 0
        and all(state[f"m2:{name}"]["alert_until"] == frame["tick"] + TICK_RATE
                for name in ("clear", "walled-sensitive", "far")),
    }


def _spirit_wards(request, inputs):
    creatures = [_creature("watcher", inputs["watcher"], realm=2),
                 _creature("traveller", inputs["traveller"], sound=.8)]
    cave, array, wall = inputs["cave"], inputs["array"], inputs["wall"]

    def observe(*, cave_rate=0., spirit=0., visible=0., active=False, entities=()):
        field = {"barriers": [{**cave, "attenuation": cave_rate}]} if cave_rate else {}
        relics = {"formations": {"m2:sense-screen": {
            **array, "channels": {"spirit": spirit, "visible": visible}, "active": active, "energy": 10,
        }}}
        _start(request, inputs["start"], creatures, entities=entities, field=field, relics=relics)
        return _perception(request, "watcher")

    opened = observe()
    thin = observe(entities=[wall])
    cavern = observe(cave_rate=.35)
    array_only = observe(spirit=.4, active=True)
    overlap = observe(cave_rate=.35, spirit=.4, active=True)
    full_cave = observe(cave_rate=1.)
    full_array = observe(spirit=1., active=True)
    inactive = observe(spirit=1.)
    dark_array = observe(visible=1., active=True)
    target = "m2:traveller"

    def strength(view):
        return view["spirit"][0]["strength"] if len(view["spirit"]) == 1 else 0.

    original = strength(opened)
    partial_ratios = {"cave": strength(cavern), "array": strength(array_only), "overlap": strength(overlap)}
    return {
        "ward_open_view_has_identified_target": target in opened["vision"] and len(opened["hearing"]) == 1
        and len(opened["spirit"]) == 1 and opened["spirit"][0].get("identity") == target
        and isclose(original, 1. - dist(inputs["watcher"], inputs["traveller"]) / 16.),
        "ward_thin_rock_blocks_eyes_attenuates_spirit": target not in thin["vision"]
        and 0 < strength(thin) < original and isclose(strength(thin), original * .65),
        "ward_cave_and_formation_apply_separate_ratios": 0 < partial_ratios["overlap"] < partial_ratios["array"] < original
        and isclose(partial_ratios["cave"], original * .65)
        and isclose(partial_ratios["array"], original * .6)
        and isclose(partial_ratios["overlap"], original * .65 * .6),
        "ward_full_cave_and_formation_stop_spirit": full_cave["spirit"] == full_array["spirit"] == [],
        "ward_inactive_formation_preserves_original": inactive == opened,
        "ward_full_spirit_block_preserves_sight_and_hearing": target in opened["vision"] and bool(opened["hearing"])
        and all(view["vision"] == opened["vision"] and view["hearing"] == opened["hearing"]
                for view in (full_cave, full_array)),
        "ward_visible_only_block_preserves_spirit_and_hearing": target not in dark_array["vision"]
        and original > 0 and dark_array["spirit"] == opened["spirit"]
        and bool(opened["hearing"]) and dark_array["hearing"] == opened["hearing"],
    }


def _creature_concealment(request, inputs):
    watcher = _creature("watcher", inputs["watcher"], realm=2)
    target = _creature("traveller", inputs["traveller"], realm=1, heading=[-1, 0, 0])
    target_id = target["id"]

    def read():
        return _perception(request, "watcher")["spirit"]

    def identified(clues):
        return len(clues) == 1 and clues[0].get("identity") == target_id

    def coarse(clues):
        return (len(clues) == 1 and set(clues[0]) == {"direction", "strength"}
                and clues[0]["direction"] == [1, 0, 0] and 0 < clues[0]["strength"] < .12)

    _start(request, inputs["start"], [watcher, {**target, "mana": 2 * DT, "concealment": .95}])
    hidden = read()
    request(op="step")
    maintained = read()
    remaining = _creatures(request)[target_id]["mana"]
    request(op="step")
    depleted = read()
    empty = _creatures(request)[target_id]["mana"]

    _start(request, inputs["start"], [{**watcher, "faction": "guard"},
                                    {**target, "mana": 9., "concealment": .95, "faction": "rival"}])
    request(op="step")
    before = _creatures(request)
    before_hit = read()
    request(op="step")
    struck = _creatures(request)
    exposed = read()
    request(op="step", ticks=TICK_RATE - 1)
    last_exposed = read()
    request(op="step")
    resumed = read()
    return {
        "creature_concealment_only_shares_coarse_bearing": coarse(hidden) and coarse(maintained),
        "creature_concealment_spends_mana_and_depletion_reveals": isclose(remaining, DT) and empty == 0
        and identified(depleted) and coarse(maintained) and depleted[0]["strength"] > maintained[0]["strength"],
        "creature_concealment_attack_exposes_after_hit": before[target_id]["intent"]["kind"] == "cast"
        and coarse(before_hit) and struck[watcher["id"]]["health"] < before[watcher["id"]]["health"]
        and 0 < struck[target_id]["mana"] < before[target_id]["mana"] and identified(exposed),
        "creature_concealment_recovers_at_exposure_expiry": identified(last_exposed) and coarse(resumed)
        and _creatures(request)[target_id]["mana"] < struck[target_id]["mana"],
    }


def _vision_boundaries(request, inputs):
    targets = inputs["targets"]
    creatures = [_creature("watcher", inputs["watcher"]),
                 *[_creature(name, position) for name, position in targets.items()]]
    setup = inputs["start"]

    def vision():
        return _perception(request, "watcher")["vision"]

    def light(position):
        return request(op="local_ambient", positions=[position])["ambient"][0]["light"]

    def noon():
        with TemporaryDirectory() as directory:
            path = Path(directory, "vision.json")
            request(op="save", path=str(path))
            state = json.loads(path.read_text(encoding="utf-8"))
            # 用正常的一步跨到正午，天光仍由自然模拟结算。
            state["world"]["day_ticks"] = 2
            path.write_text(json.dumps(state, allow_nan=False), encoding="utf-8")
            request(op="load", path=str(path), active_radius=setup["active_radius"])
        request(op="step")

    _start(request, setup, creatures)
    night, night_light = vision(), light(targets["near"])
    noon()
    opened, noon_light = vision(), light(targets["near"])
    _start(request, setup, creatures, entities=[inputs["wall"]])
    noon()
    screened, screened_light = vision(), light(targets["near"])
    return {
        "vision_only_records_seen_ids": set(opened) == {"m2:near", "m2:within-cone", "m2:within-range"}
        and all(0 < score <= 1 for score in opened.values()),
        "vision_light_changes_range": 0 < night_light < noon_light and "m2:near" in night
        and "m2:within-range" not in night and "m2:within-range" in opened
        and opened["m2:near"] > night["m2:near"] > 0,
        "vision_cone_rejects_side_and_behind": "m2:within-cone" in opened
        and all(f"m2:{name}" not in opened for name in ("outside-cone", "behind")),
        "vision_default_32_metres_limits_sight": dist(inputs["watcher"], targets["within-range"]) < 32
        < dist(inputs["watcher"], targets["outside-range"]) and "m2:within-range" in opened
        and "m2:outside-range" not in opened,
        "vision_opaque_rock_hides_lit_target": isclose(screened_light, noon_light)
        and "m2:near" in opened and "m2:near" not in screened and "m2:within-cone" in screened,
    }


def _wind_step(request, vector, ticks):
    return request(op="step", ticks=ticks, actions=[{
        "kind": "wind", "source": "exam-breeze", "vector": vector, "duration": 120,
    }])["snapshot"]


def _scent_transport(request, inputs):
    listeners = [_creature(name, position, scent_threshold=.01) for name, position in inputs["listeners"].items()]
    carrier = _creature("carrier", inputs["source"])

    def trial(**traits):
        _start(request, inputs["start"], [*listeners, {**carrier, **traits}])
        _wind_step(request, inputs["wind"], 24)
        first = {name: _perception(request, name) for name in inputs["listeners"]}
        request(op="step", ticks=8)
        later = {name: _perception(request, name) for name in inputs["listeners"]}
        return first, later

    open_source, later = trial(scent=.8)
    sealed, sealed_later = trial(scent=.8, sealed=True)
    noisy, _ = trial(sound=1.)

    def strength(name):
        clues = open_source[name]["smell"]
        return clues[0]["strength"] if len(clues) == 1 else 0.

    return {
        "scent_independent_of_audio": all(row["smell"] and not row["hearing"] for row in open_source.values())
        and bool(noisy["close"]["hearing"]) and not any(row["smell"] for row in noisy.values()),
        "scent_persistent_without_new_sound": all(
            open_source[name]["smell"] and later[name]["smell"] and not later[name]["hearing"]
            for name in inputs["listeners"]
        ),
        "scent_downwind_and_distance_order": 0 < strength("upwind") < strength("downwind") <= 1
        and 0 < strength("far-downwind") < strength("downwind")
        and dist(inputs["source"], inputs["listeners"]["upwind"])
        == dist(inputs["source"], inputs["listeners"]["downwind"]),
        "scent_strength_bound": strength("close") == 1
        and all(0 < strength(name) <= 1 for name in inputs["listeners"]),
        "scent_sealed_source_reads_zero_outside": bool(open_source["close"]["smell"])
        and not any(row["smell"] for row in (*sealed.values(), *sealed_later.values())),
    }


def _scent_tracking(request, inputs):
    setup, position = inputs["start"], inputs["tracker"]
    tracker = _creature("tracker", position, hunger=.8, speed=2.4)
    trail = {"id": "clear-trail", "kind": "scent", "position": inputs["scent"]}
    weak = {"id": "weak-trail", "kind": "scent", "position": inputs["weak_scent"], "strength": .1}

    def sample(strength, **traits):
        _start(request, setup, [{**tracker, **traits}], signals=[{**trail, "strength": strength}])
        return _perception(request, "tracker")["smell"]

    below = sample(.298)
    sensitive = sample(.298, scent_threshold=.14)
    edge = sample(.3)
    above = sample(.302)

    _start(request, setup, [tracker], signals=[{**trail, "strength": .8}, {**weak, "strength": .75}])
    _wind_step(request, [0, 0, 0], 1)
    gradient = _perception(request, "tracker")["smell"]
    selected = _creatures(request)["m2:tracker"]

    _start(request, setup, [tracker], signals=[{**trail, "strength": .8, "end_tick": 41}, weak])
    _wind_step(request, inputs["first_wind"], 14)
    with_wind = _creatures(request)["m2:tracker"]
    first_heading = with_wind["last_scent"]
    first_clues = _perception(request, "tracker")["smell"]
    _wind_step(request, inputs["reverse_wind"], 26)
    reversed_wind = _creatures(request)["m2:tracker"]
    later_heading = reversed_wind["last_scent"]
    last_clues = _perception(request, "tracker")["smell"]
    request(op="step")
    lost = _creatures(request)["m2:tracker"]
    lost_clues = _perception(request, "tracker")["smell"]
    request(op="step", ticks=lost["tracking_until"] - 41)
    expired = _creatures(request)["m2:tracker"]
    return {
        "scent_default_threshold_boundary": below == []
        and len(sensitive) == 1 and .14 <= sensitive[0]["strength"] < .15
        and edge == [{"direction": [1, 0, 0], "strength": .15}]
        and len(above) == 1 and above[0]["strength"] > .15,
        "scent_tracking_uses_strongest_local_sample": len(gradient) == 2 and gradient[0]["strength"] > gradient[1]["strength"]
        and gradient[0]["direction"] == selected["last_scent"] == [0, 0, 1]
        and gradient[1]["direction"] == [1, 0, 0] and selected["intent"]["kind"] == "track",
        "scent_crosswind_changes_bearing": bool(first_clues and last_clues)
        and first_heading == first_clues[0]["direction"] and later_heading == last_clues[0]["direction"]
        and first_heading[2] < 0 < later_heading[2],
        "scent_crosswind_changes_tracking_path": with_wind["intent"]["kind"] == reversed_wind["intent"]["kind"] == "track"
        and with_wind["intent"]["position"][2] < with_wind["position"][2]
        and reversed_wind["intent"]["position"][2] > reversed_wind["position"][2]
        and with_wind["position"][2] < position[2] and reversed_wind["position"][2] > with_wind["position"][2],
        "scent_weak_sample_keeps_last_bearing": lost_clues == [] and lost["last_scent"] == later_heading
        and lost["tracking_until"] == reversed_wind["tracking_until"] and lost["intent"]["kind"] == "track",
        "scent_old_track_stops_at_expiry": expired["intent"]["kind"] == "patrol"
        and expired["tracking_until"] == lost["tracking_until"],
    }


def _predation_boundaries(request, inputs):
    setup = inputs["start"]
    hunter = _creature("hunter", inputs["hunter"], predator=True, hunger=.85, size=2.)
    prey = _creature("prey", inputs["prey"], heading=[-1, 0, 0])
    hunter_id, prey_id = hunter["id"], prey["id"]

    def trial(hunter_traits=None, prey_traits=None):
        _start(request, setup, [{**hunter, **(hunter_traits or {})}, {**prey, **(prey_traits or {})}])
        request(op="step")
        first = _creatures(request)
        first_view = _perception(request, "hunter")["vision"]
        request(op="step")
        return first, _creatures(request), first_view, _perception(request, "hunter")["vision"]

    ready, hit, visible, _ = trial()
    sated, unharmed_sated, seen_sated, _ = trial({"hunger": .5})
    large, unharmed_large, seen_large, _ = trial(prey_traits={"size": 2.4})
    moderate, spared, seen_moderate, _ = trial({"hunger": .65}, {"size": 1.8})
    hungry, caught, seen_hungry, _ = trial({"hunger": .85}, {"size": 1.8})
    chase, escape, _, still_visible = trial(prey_traits={"speed": 24.})
    aim, misses, seen_aim, vanished = trial({"vision_angle": 20.}, {
        "heading": [1, 0, 0], "speed": 12., "waypoints": [inputs["side_path"]],
    })
    before_death, dead, _, _ = trial(prey_traits={"health": .25, "poison": 1.})

    def chose(frame, kind, target=None):
        intent = frame[hunter_id]["intent"]
        return intent["kind"] == kind and intent["target"] == target

    def no_hit(first, after):
        return after[prey_id]["health"] == first[prey_id]["health"] and after[hunter_id]["cooldown"] == 0

    return {
        "predation_hunger_gates_visible_prey": prey_id in visible and prey_id in seen_sated
        and chose(ready, "strike", prey_id) and chose(sated, "patrol") and no_hit(sated, unharmed_sated),
        "predation_compares_size_against_hunger": all(prey_id in view for view in (seen_large, seen_moderate, seen_hungry))
        and chose(large, "patrol") and no_hit(large, unharmed_large)
        and chose(moderate, "patrol") and no_hit(moderate, spared)
        and chose(hungry, "strike", prey_id) and caught[prey_id]["health"] < hungry[prey_id]["health"],
        "predation_prey_flees_and_strike_is_deferred": ready[prey_id]["health"] == 100
        and ready[prey_id]["intent"]["kind"] == "flee" and ready[prey_id]["intent"]["target"] == hunter_id
        and hit[prey_id]["health"] < ready[prey_id]["health"] and hit[hunter_id]["cooldown"] > 0,
        "predation_rechecks_range_after_actual_escape": chose(chase, "strike", prey_id)
        and prey_id in still_visible and dist(escape[prey_id]["position"], escape[hunter_id]["position"]) > 1.5
        and no_hit(chase, escape),
        "predation_rechecks_vision_within_melee_range": chose(aim, "strike", prey_id)
        and prey_id in seen_aim and prey_id not in vanished
        and 0 < dist(misses[prey_id]["position"], misses[hunter_id]["position"]) <= 1.5
        and no_hit(aim, misses),
        "predation_does_not_hit_newly_dead_target": chose(before_death, "strike", prey_id)
        and 0 < before_death[prey_id]["health"] < .25 and dead[prey_id]["death_tick"] == 2
        and dead[prey_id]["health"] == 0 and dead[hunter_id]["cooldown"] == 0
        and chose(dead, "patrol"),
    }


def _combat_selection(request, inputs):
    setup, position = inputs["start"], inputs["fighter"]
    fighter = _creature("fighter", position, realm=2, mana=16., faction="guard")
    fighter_id, rival_id = fighter["id"], "m2:rival"

    def trial(target_position, talents=None, opponent=None, *, steps=2):
        rival = _creature("rival", target_position, faction="raider", predator=True, **(opponent or {}))
        _start(request, setup, [{**fighter, **(talents or {})}, rival])
        frames = []
        for _ in range(steps):
            request(op="step")
            state = _creatures(request)
            frames.append((state[fighter_id], state[rival_id]))
        return frames

    near_first, near_hit = trial(inputs["near"])
    far_first, far_hit = trial(inputs["far"], {"mana": 8.}, {"resistance": .25})
    beyond, beyond_next = trial(inputs["beyond_range"])
    weak, weak_next = trial(inputs["far"], {"mana": 7.99})
    resistant, resistant_next = trial(inputs["far"], opponent={"resistance": .85})
    ready_again = trial(inputs["far"], {"cooldown": 2}, steps=3)
    injured, retreat = trial(inputs["near"], {"health": 25., "speed": 4.})
    rim, rim_hit = trial(inputs["outside_melee"], opponent={"resistance": .849})
    beast_ready, beast_hit = trial(inputs["inside_cast"], {"mana": 0., "resistance": .4}, {
        "realm": 1, "mana": 10., "heading": [-1, 0, 0],
    })

    def intended(frame, kind):
        intent = frame[0]["intent"]
        return intent["kind"] == kind and intent["target"] == rival_id

    return {
        "combat_near_hit_uses_no_mana_and_waits_one_tick": intended(near_first, "strike")
        and near_first[1]["health"] == 100 > near_hit[1]["health"] and near_hit[0]["mana"] == near_first[0]["mana"],
        "combat_range_selects_cast_or_pursuit": intended(far_first, "cast") and intended(beyond, "pursue")
        and beyond_next[1]["health"] == 100 and beyond_next[0]["mana"] == 16.
        and intended(rim, "cast") and rim_hit[1]["health"] < 100,
        "combat_cast_spends_exact_cost_and_applies_resistance": far_first[0]["mana"] == 8.
        and far_first[1]["health"] == 100 and far_hit[0]["mana"] == 0
        and isclose(100. - far_hit[1]["health"], 14 * 1.5 * .75) and far_hit[0]["cooldown"] == TICK_RATE,
        "combat_low_mana_or_high_resistance_denies_cast": intended(weak, "pursue") and intended(resistant, "pursue")
        and weak_next[0]["mana"] == 7.99 and resistant_next[0]["mana"] == 16.
        and weak_next[1]["health"] == resistant_next[1]["health"] == 100,
        "combat_cooldown_blocks_choice_until_ready": intended(ready_again[0], "pursue")
        and intended(ready_again[1], "cast") and ready_again[0][0]["cooldown"] == 1
        and ready_again[1][0]["cooldown"] == 0 and ready_again[0][1]["health"] == ready_again[1][1]["health"] == 100
        and ready_again[2][1]["health"] < 100,
        "combat_low_health_flees_before_attacking": intended(injured, "flee") and injured[0]["position"] == position
        and dist(retreat[0]["position"], retreat[1]["position"]) > dist(injured[0]["position"], injured[1]["position"])
        and retreat[0]["mana"] == injured[0]["mana"] and retreat[1]["health"] == injured[1]["health"] == 100,
        "combat_cultivated_beast_uses_own_mana": intended(beast_ready, "pursue")
        and beast_ready[1]["intent"] == {"kind": "cast", "target": fighter_id, "position": None}
        and beast_ready[0]["health"] == 100 and beast_ready[1]["mana"] == 10.
        and isclose(100. - beast_hit[0]["health"], 14 * 1.25 * .6) and beast_hit[1]["mana"] == 2.
        and beast_hit[0]["mana"] == 0. and beast_hit[1]["health"] == 100,
    }


SCENARIOS = {
    "sense_threshold_hearing": _threshold_hearing,
    "sense_natural_hearing": _natural_hearing,
    "sense_spirit_wards": _spirit_wards,
    "sense_creature_concealment": _creature_concealment,
    "sense_vision_boundaries": _vision_boundaries,
    "sense_scent_transport": _scent_transport,
    "sense_scent_tracking": _scent_tracking,
    "sense_predation_boundaries": _predation_boundaries,
    "sense_combat_selection": _combat_selection,
}

COMPLETE_RULE_CRITERIA = {
    "R06-10": {"sense_natural_hearing": (
        ("sound_uses_new_m1_collision_event", "eq", True), ("sound_uses_distance_loss", "eq", True),
        ("sound_uses_cave_wall_loss", "eq", True), ("sound_alert_requires_reaching_threshold", "eq", True),
    )},
    "R06-11": {"sense_scent_transport": (
        ("scent_independent_of_audio", "eq", True), ("scent_persistent_without_new_sound", "eq", True),
        ("scent_downwind_and_distance_order", "eq", True), ("scent_strength_bound", "eq", True),
        ("scent_sealed_source_reads_zero_outside", "eq", True),
    )},
    "R07-01": {"sense_vision_boundaries": (
        ("vision_only_records_seen_ids", "eq", True), ("vision_light_changes_range", "eq", True),
        ("vision_cone_rejects_side_and_behind", "eq", True), ("vision_default_32_metres_limits_sight", "eq", True),
        ("vision_opaque_rock_hides_lit_target", "eq", True),
    )},
    "R07-02": {"sense_threshold_hearing": (
        ("hearing_default_below_threshold_absent", "eq", True), ("hearing_default_threshold_is_inclusive", "eq", True),
        ("hearing_default_above_threshold_present", "eq", True), ("hearing_uses_observer_threshold", "eq", True),
        ("hearing_alert_plans_turn", "eq", True), ("hearing_turn_follows_direction", "eq", True),
        ("hearing_blocked_carrier_has_only_direction", "eq", True),
    )},
    "R07-03": {"sense_scent_tracking": (
        ("scent_default_threshold_boundary", "eq", True), ("scent_tracking_uses_strongest_local_sample", "eq", True),
        ("scent_crosswind_changes_bearing", "eq", True),
        ("scent_crosswind_changes_tracking_path", "eq", True), ("scent_weak_sample_keeps_last_bearing", "eq", True),
        ("scent_old_track_stops_at_expiry", "eq", True),
    )},
    "R07-04": {
        "sense_spirit_wards": (
            ("ward_open_view_has_identified_target", "eq", True), ("ward_full_cave_and_formation_stop_spirit", "eq", True),
            ("ward_full_spirit_block_preserves_sight_and_hearing", "eq", True),
            ("ward_visible_only_block_preserves_spirit_and_hearing", "eq", True),
        ),
        "sense_creature_concealment": (
            ("creature_concealment_only_shares_coarse_bearing", "eq", True),
            ("creature_concealment_spends_mana_and_depletion_reveals", "eq", True),
            ("creature_concealment_attack_exposes_after_hit", "eq", True),
            ("creature_concealment_recovers_at_exposure_expiry", "eq", True),
        ),
    },
    "R07-09": {"sense_predation_boundaries": (
        ("predation_hunger_gates_visible_prey", "eq", True), ("predation_compares_size_against_hunger", "eq", True),
        ("predation_prey_flees_and_strike_is_deferred", "eq", True),
        ("predation_rechecks_range_after_actual_escape", "eq", True),
        ("predation_rechecks_vision_within_melee_range", "eq", True),
        ("predation_does_not_hit_newly_dead_target", "eq", True),
    )},
    "R07-10": {"sense_combat_selection": (
        ("combat_near_hit_uses_no_mana_and_waits_one_tick", "eq", True),
        ("combat_range_selects_cast_or_pursuit", "eq", True),
        ("combat_cast_spends_exact_cost_and_applies_resistance", "eq", True),
        ("combat_low_mana_or_high_resistance_denies_cast", "eq", True),
        ("combat_cooldown_blocks_choice_until_ready", "eq", True),
        ("combat_low_health_flees_before_attacking", "eq", True),
        ("combat_cultivated_beast_uses_own_mana", "eq", True),
    )},
    "R14-05": {"sense_spirit_wards": (
        ("ward_thin_rock_blocks_eyes_attenuates_spirit", "eq", True),
        ("ward_cave_and_formation_apply_separate_ratios", "eq", True),
        ("ward_full_cave_and_formation_stop_spirit", "eq", True),
        ("ward_inactive_formation_preserves_original", "eq", True),
        ("ward_full_spirit_block_preserves_sight_and_hearing", "eq", True),
    )},
}
