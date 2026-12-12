"""由施法、物理接触、修炼和城规协议获取考题判据。"""

from math import isclose


def _world(request, position, *, realm=3, mana=500, world=None, entities=(), practice=None, **options):
    return request(
        op="start", active_radius=0, flat_ground=0, position=position,
        m2_practice={"realm": realm, "mana": mana, **(practice or {})},
        m2_world={} if world is None else world, m2_entities=list(entities), **options,
    )["snapshot"]


def _step(request, *magic, actions=()):
    return request(op="step", m2_actions=list(magic), actions=list(actions))["snapshot"]


def _entity(snapshot, identity):
    return next(entity for entity in snapshot["entities"] if entity["id"] == identity)


def _target(identity, position, **fields):
    return {"id": identity, "material": "flesh", "pos": position, "static": True, **fields}


def _cast(target, strength, *, kind="cast", spell="fire", **fields):
    return {"kind": kind, "spell": spell, "target": target, "strength": strength, **fields}


def _release(snapshot):
    return [result for result in snapshot["m2_results"] if result.get("phase") == "released"]


def _pending(request):
    return request(op="m2_state", domain="casting")["scene"].get("pending")


def _cast_windup_contact(request, inputs):
    position, identity, power = (inputs[key] for key in ("position", "target_id", "strength"))
    x, y, z = position
    limit = inputs["range_limit"]
    begin = _cast(identity, power, kind="begin_cast", spell="ice")
    target = _target(identity, [x + limit - .001, y, z])
    wall = {"id": "m2:cast-wall", "material": "rock", "pos": [x + 6, y, z],
            "half": [.2, 1, 1], "static": True}

    initial = _world(request, position, world={"magic": {}}, entities=[target])
    windup = _step(request, begin)
    result = windup["m2_results"][0]
    pending = _pending(request)
    waiting = _step(request)
    finished = _step(request)
    again = _step(request)
    health_before = _entity(initial, identity)["health"]
    metrics = {
        "windup_delay": result.get("release_tick", 0) - windup["tick"],
        "windup_tracks_aim": bool(pending and pending["aim"] == target["pos"]),
        "windup_reaches_range_boundary": result["applied"] and result.get("phase") == "windup",
        "windup_no_early_effect": (
            not _release(windup) and not _release(waiting)
            and all(_entity(frame, identity)["health"] == health_before
                    and frame["cultivation"]["mana"] == initial["cultivation"]["mana"]
                    for frame in (windup, waiting))
        ),
        "windup_release_count": len(_release(finished)) + len(_release(again)),
        "windup_released_on_time": (
            bool(_release(finished)) and finished["tick"] == result.get("release_tick")
            and _pending(request) is None
        ),
        "windup_hit_damage": health_before - _entity(finished, identity)["health"],
        "windup_hit_mana_spent": initial["cultivation"]["mana"] - finished["cultivation"]["mana"],
    }
    for name, rejection, operand, overwritten in (
        ("missing", "invalid_target", [], {}),
        ("dead", "invalid_target", [target | {"health": 0}], {}),
        ("outside", "out_of_range", [target | {"pos": [x + limit + .01, y, z]}], {}),
        ("realm", "realm_too_low", [target], {"realm": 1, "mana": 100}),
    ):
        _world(request, position, world={"magic": {}}, entities=operand, **overwritten)
        refused = _step(request, begin)["m2_results"][0]
        metrics[f"windup_{name}_rejected"] = (
            not refused["applied"] and refused.get("reason") == rejection and _pending(request) is None
        )

    for name, obstacles, aim in (
        ("miss", [], [x + limit // 2, y, z + 5]),
        ("wall", [wall], target["pos"]),
    ):
        before = _world(request, position, world={"magic": {}}, entities=[target, *obstacles])
        started = _step(request, begin | {"aim": aim})["m2_results"][0]
        _step(request)
        after = _step(request)
        health_loss = _entity(before, identity)["health"] - _entity(after, identity)["health"]
        metrics[f"windup_{name}_damage"] = health_loss
        metrics[f"windup_{name}_blocked"] = (
            started["applied"] and started.get("phase") == "windup" and not _release(after)
            and _pending(request) is None
            and before["cultivation"]["mana"] == after["cultivation"]["mana"]
        )
    def moved_wall(offset, direction):
        wall_id = "m2:sliding-wall"
        sliding = _target(wall_id, [x + 7, 1.2, z + offset], static=False,
                          material="metal", mass=80, half=[.2, 1.2, .15])
        _world(request, position, world={"magic": {}}, entities=[target, sliding])
        _step(request, begin)
        before = _step(request)
        push = {"kind": "push", "target": wall_id, "vector": [0, 0, direction], "amount": inputs["obstacle_push"]}
        after = _step(request, actions=[push])
        return before, after, _entity(before, wall_id), _entity(after, wall_id)

    before, after, old_wall, new_wall = moved_wall(.4, -1)
    metrics["windup_new_wall_blocks_release"] = (
        abs(old_wall["pos"][2] - z) > old_wall["half"][2]
        and abs(new_wall["pos"][2] - z) < new_wall["half"][2] / 2
        and not _release(after) and _pending(request) is None
        and _entity(after, identity)["health"] == _entity(before, identity)["health"]
        and after["cultivation"]["mana"] == before["cultivation"]["mana"]
    )
    before, after, old_wall, new_wall = moved_wall(0, 1)
    metrics["windup_moved_wall_allows_release"] = (
        abs(old_wall["pos"][2] - z) < old_wall["half"][2] / 2
        and abs(new_wall["pos"][2] - z) > new_wall["half"][2]
        and len(_release(after)) == 1 and _pending(request) is None
        and _entity(after, identity)["health"] < _entity(before, identity)["health"]
    )
    return metrics


def _cast_windup_interrupt(request, inputs):
    position, identity, power = (inputs[key] for key in ("position", "target_id", "strength"))
    x, y, z = position
    contact_height, free_height = inputs["drop_heights"]
    low_force, high_force = inputs["upward_forces"]
    target = _target(identity, [x + 6, y, z], half=[.5, 1, .5])
    begin = _cast(identity, power, kind="begin_cast", windup_ticks=5)

    def route(height, *, force=None, disable=False):
        start = _world(request, [x, y + height, z], world={"magic": {}}, entities=[target])
        frames = [_step(request, begin)]
        pending = [_pending(request)]
        for tick in range(2, 8):
            actions = []
            if tick == 4:
                if disable:
                    actions.extend({"kind": "lightning", "position": position, "amount": 1,
                                    "target": "player", "source": f"m2:test-strike:{number}"}
                                   for number in (1, 2))
                if force is not None:
                    actions.append({"kind": "push", "target": "player", "vector": [0, 1, 0], "amount": force})
            frames.append(_step(request, actions=actions))
            pending.append(_pending(request))
        return start, frames, pending

    def landing(progression):
        _, frames, _ = progression
        return next(frame for previous, frame in zip(frames, frames[1:])
                    if previous["player"]["vel"][1] < 0 and frame["player"]["vel"][1] == 0)

    def no_release(progression):
        start, frames, _ = progression
        initial_ids = {entity["id"] for entity in start["entities"]}
        return all(
            not _release(frame) and frame["cultivation"]["mana"] == start["cultivation"]["mana"]
            and _entity(frame, identity)["health"] == _entity(start, identity)["health"]
            and {entity["id"] for entity in frame["entities"]} <= initial_ids
            and not any(event["source"] == "player" for event in frame["events"])
            for frame in frames
        )

    low, high = route(contact_height, force=low_force), route(contact_height, force=high_force)
    free_low, free_high = route(free_height, force=low_force), route(free_height, force=high_force)
    disabled = route(0, disable=True)
    low_landing, high_landing = landing(low), landing(high)
    low_tick, high_tick = low_landing["tick"], high_landing["tick"]
    disabled_frame = disabled[1][3]
    release_count = sum(len(_release(frame)) for frame in low[1])
    return {
        "interrupt_low_impulse": -free_low[1][low_tick - 1]["player"]["vel"][1] * low_landing["player"]["mass"],
        "interrupt_high_impulse": -free_high[1][high_tick - 1]["player"]["vel"][1] * high_landing["player"]["mass"],
        "interrupt_high_health_unchanged": high_landing["player"]["health"] == high[0]["player"]["health"],
        "interrupt_low_released": (
            release_count == 1 and low[2][low_tick - 1] is not None and bool(_release(low[1][5]))
            and _entity(low[1][5], identity)["health"] < _entity(low[0], identity)["health"]
        ),
        "interrupt_high_cancelled": high[2][high_tick - 2] is not None and high[2][high_tick - 1] is None,
        "interrupt_high_no_release": no_release(high),
        "interrupt_disabled_health": disabled_frame["player"]["health"],
        "interrupt_disabled_cancelled": (
            disabled[2][2] is not None and disabled[2][3] is None
            and disabled_frame["player"]["pos"][1] == disabled[0]["player"]["pos"][1]
            and any(event["kind"] == "electric_shock" and event["target"] == "player"
                    for event in disabled_frame["events"])
        ),
        "interrupt_disabled_no_release": no_release(disabled),
    }


def _negative_temperature_ice_flame(request, inputs):
    position, temperature, power = (inputs[key] for key in ("position", "temperature", "strength"))
    x, y, z = position
    blue_id, ice_id = "m2:ice-flame-sample", "m2:ordinary-ice-sample"
    targets = [_target(blue_id, [x + 7, y, z + 3], temp=temperature),
               _target(ice_id, [x + 7, y, z - 3], temp=temperature)]
    initial = _world(request, position, world={"magic": {}}, entities=targets)
    blue = _cast(blue_id, power, spell="blue_ice_flame")
    cold = _cast(ice_id, power, spell="ice")
    first = _step(request, blue, cold)
    blue_result, cold_result = first["m2_results"]
    memory = request(op="m2_state", domain="magic")["scene"]["targets"]
    second = _step(request, blue)
    accumulated = request(op="m2_state", domain="magic")["scene"]["targets"]
    return {
        "ice_flame_casts_applied": all(row["applied"] for row in (*first["m2_results"], *second["m2_results"])),
        "ice_flame_temp_before": _entity(initial, blue_id)["temp"],
        "ice_flame_temp_after": _entity(first, blue_id)["temp"],
        "ice_flame_cold_flux": blue_result["effects"]["cold_flux"],
        "ice_flame_erosion_output": blue_result["effects"]["erosion"],
        "ice_flame_erosion_first": memory[blue_id]["erosion"],
        "ice_flame_erosion_cap": accumulated[blue_id]["erosion"],
        "ice_control_cold_flux": cold_result["effects"]["cold_flux"],
        "ice_control_erosion": memory[ice_id]["erosion"],
    }


def _tianxing_city_permissions(request, inputs):
    position, layers = inputs["position"], inputs["maximum_layers"]
    ascension = {"kind": "fly", "target": "player", "vector": [0, 1, 0]}
    maxima, residences, denials, flight = [], [], [], []
    for realm, layer in enumerate(layers):
        _world(request, position, realm=realm, mana=int(realm != 0), world={"society": {}})
        grounded = _step(request, {"kind": "city_reside", "layer": layer})["m2_results"][0]
        flown = _step(request, actions=[ascension])
        flight.append(flown["player"]["stance"] == "flying")
        maxima.append(grounded.get("max_layer"))
        denied = request(op="step", ok=False, m2_actions=[{"kind": "city_reside", "layer": layer + 1}])
        denials.append(
            not denied["ok"] if realm == len(layers) - 1
            else not denied["snapshot"]["m2_results"][0]["accepted"]
        )
        record = request(op="m2_state", domain="society")["scene"]["state"]["residences"]
        residences.append(grounded["accepted"] and record.get("player") == layer)

    _world(request, position, realm=1, mana=0, world={"society": {}})
    empty = _step(request, actions=[ascension])
    return {
        "city_mortal_foot_allowed": residences[0] and maxima[0] == 0,
        "city_mortal_flight": flight[0],
        "city_without_mana_denied": (
            empty["player"]["stance"] != "flying"
            and any(result.get("reason") == "city_flight_restricted" and not result["accepted"]
                    for result in empty["m2_results"])
        ),
        "city_cultivator_flight": all(flight[1:]),
        "city_residence_saved": all(residences),
        "city_max_layers_match": maxima == layers,
        "city_upper_layer_rejected": all(denials),
    }


def _metal_penetration_budget(request, inputs):
    position, points = inputs["position"], inputs["probes"]
    identity = "m2:sword-practice-target"
    target = _target(identity, points["target"], static=False, mass=70)
    cast = _cast(identity, inputs["strength"], spell="metal")

    def panel(identity, probe, half, material):
        return _target(identity, points[probe], material=material, half=[half, 1, 1])

    def trial(*boards):
        before = _world(request, position, world={"magic": {}}, entities=[target, *boards])
        after = _step(request, cast)
        cast_report = after["m2_results"][0]
        return {
            "applied": cast_report["applied"], "reason": cast_report.get("reason"),
            "damage": _entity(before, identity)["health"] - _entity(after, identity)["health"],
            "impulse": cast_report["effects"].get("impulse", 0),
            "mana": before["cultivation"]["mana"] - after["cultivation"]["mana"],
            "penetration": cast_report["effects"]["penetration"],
        }

    thin = inputs["wood_half"]
    near = panel("m2:board-z", "near", thin, "dry_wood")
    middle = panel("m2:board-a", "middle", thin, "dry_wood")
    far = panel("m2:board-b", "far", thin, "dry_wood")
    unobstructed = trial()
    one = trial(middle)
    both = trial(middle, near)
    thick = trial(panel(middle["id"], "middle", inputs["thick_wood_half"], "dry_wood"))
    metal_board = panel(middle["id"], "middle", thin, "metal")
    metal = trial(metal_board)
    depleted = trial(panel(middle["id"], "middle", inputs["exhausting_half"], "dry_wood"))
    beyond_target = trial(panel(middle["id"], "behind_target", thin, "metal"))
    overdrawn = trial(far, metal_board, near)

    def stopped(outcome):
        return (not outcome["applied"] and outcome["reason"] == "blocked"
                and outcome["damage"] == outcome["impulse"] == outcome["mana"] == 0)

    def weakened(outcome, stronger):
        return (outcome["applied"] and 0 < outcome["damage"] < stronger["damage"]
                and 0 < outcome["impulse"] < stronger["impulse"])

    ordered = overdrawn["penetration"]["contacts"]
    thin_contact = one["penetration"]["contacts"][0]
    thick_contact = thick["penetration"]["contacts"][0]
    metal_contact = metal["penetration"]["contacts"][0]
    receipts = [outcome["penetration"] for outcome in (unobstructed, one, both, thick, metal, depleted, overdrawn)]
    return {
        "sword_wood_penetrated": weakened(one, unobstructed),
        "sword_metal_stopped": stopped(metal),
        "sword_insufficient_stopped": stopped(depleted) and depleted["penetration"]["remaining"] == 0,
        "sword_second_panel_reduces_impulse": weakened(both, one),
        "sword_thickness_reduces_impulse": weakened(thick, one),
        "sword_beyond_target_unchanged": beyond_target == unobstructed,
        "sword_contacts_follow_distance": (
            len(ordered) == 2 and [entry["target"] for entry in ordered] == [near["id"], middle["id"]]
            and all(isclose(entry["distance"], points[probe][0] - position[0] - thin, abs_tol=1e-4)
                    for entry, probe in zip(ordered, ("near", "middle"), strict=True))
            and stopped(overdrawn) and ordered[-1]["remaining"] == 0
        ),
        "sword_material_and_thickness_charge": (
            isclose(thin_contact["thickness"], 2 * thin, abs_tol=1e-4)
            and isclose(thick_contact["thickness"], 2 * inputs["thick_wood_half"], abs_tol=1e-4)
            and isclose(metal_contact["thickness"], thin_contact["thickness"], abs_tol=1e-4)
            and metal_contact["cost"] > thin_contact["cost"] > 0
            and thick_contact["cost"] > thin_contact["cost"]
        ),
        "sword_budget_debits_and_never_negative": all(
            0 <= receipt["remaining"] <= inputs["strength"]
            and isclose(receipt["remaining"], max(0., inputs["strength"] - sum(
                contact["cost"] for contact in receipt["contacts"])), abs_tol=1e-8)
            and all(0 <= contact["remaining"] <= inputs["strength"] for contact in receipt["contacts"])
            for receipt in receipts
        ),
    }


def _nascent_soul_breakthrough(request, inputs):
    position, spirit, mana = (inputs[key] for key in ("position", "spirit", "mana"))
    ritual = {"kind": "breakthrough"}
    identity = "m2:player-breakthrough:4"

    def milestone(**fields):
        return request(op="m2_identity", identity=identity, **fields)["state"]

    def omens(frame, channel="events"):
        return [event for event in frame[channel] if event["kind"] == "nascent_soul_omen"]

    def at_story_cave(place):
        response = request(op="m2_geography", position=place)["geography"]
        return any(landmark["id"] == inputs["landmark"] for landmark in response["landmarks"])

    failures = []
    failed_omens = []
    for progress, power, ambient_spirit, flying, expected in (
        (.99, mana, spirit, False, "requirements_not_met"),
        (1, 100, spirit, False, "insufficient_mana"),
        (1, mana, .01, False, "spirit_too_low"),
        (1, mana, spirit, True, "requirements_not_met"),
    ):
        start = _world(request, position, mana=power, practice={"progress": progress},
                       m2_field={"base_spirit": ambient_spirit})
        flight = [{"kind": "fly", "target": "player", "vector": [0, 1, 0]}] if flying else []
        fail = _step(request, ritual, actions=flight)
        result = fail["m2_results"][0]
        failures.append(
            not result["applied"] and result.get("reason") == expected and milestone() is None
            and fail["cultivation"] == start["cultivation"]
            and (not flying or fail["player"]["stance"] == "flying")
        )
        failed_omens.extend(omens(fail) + omens(fail, "transients"))

    _world(request, position, realm=2, mana=200, practice={"progress": 1}, m2_field={"base_spirit": spirit})
    lower_promotion = _step(request, ritual)
    lower_recorded = (
        milestone() is None and lower_promotion["cultivation"]["realm"] == 3
        and not omens(lower_promotion) and not omens(lower_promotion, "transients")
    )
    initial = _world(request, position, mana=mana, practice={"progress": 1}, m2_field={"base_spirit": spirit})
    promoted = _step(request, ritual, ritual)
    retry = _step(request, ritual)
    ledger = milestone()
    successful = [result for frame in (promoted, retry) for result in frame["m2_results"]
                  if result.get("kind") == "breakthrough" and result["applied"]]
    current_omens = omens(promoted)
    omen = current_omens[0] if len(current_omens) == 1 else None
    ttl = inputs["omen_ttl"]
    before_expiry = request(op="step", ticks=ttl - 2)["snapshot"]
    expired = _step(request, ritual)
    frozen_ledger = milestone()
    invalid_progress = [
        request(op="start", ok=False, m2_practice={"realm": 3, "progress": value})["ok"]
        for value in (-.01, 1.01)
    ]
    return {
        "nascent_prerequisites_rejected": all(failures),
        "nascent_lower_realm_not_eligible": lower_recorded,
        "nascent_progress_bounds": not any(invalid_progress),
        "nascent_initial_progress": initial["cultivation"]["progress"],
        "nascent_realm": retry["cultivation"]["realm"],
        "nascent_progress_reset": retry["cultivation"]["progress"],
        "nascent_exactly_one_promotion": (
            len(successful) == 1 and successful[0].get("realm") == 4
            and milestone(at_tick=0) is None and ledger is not None and ledger["kind"] == "milestone"
        ),
        "nascent_milestone_tick": ledger["tick"] if ledger else -1,
        "nascent_no_repeated_cost": (
            0 <= promoted["cultivation"]["mana"] < initial["cultivation"]["mana"]
            and retry["cultivation"]["mana"] == promoted["cultivation"]["mana"]
        ),
        "nascent_at_story_cave": (
            at_story_cave(initial["player"]["pos"]) and omen is not None and at_story_cave(omen["position"])
        ),
        "nascent_failed_no_omen": not failed_omens,
        "nascent_omen_matches_promotion": (
            not omens(initial) and not omens(initial, "transients") and omen is not None
            and len(successful) == 1 and omen["target"] == successful[0]["event_id"]
            and omen["source"] == "player" and omen["tick"] == promoted["tick"]
            and omen["position"] == promoted["player"]["pos"] and omen["ttl"] == ttl
            and omen["strength"] > 0
        ),
        "nascent_omen_expires_without_replay": (
            omen is not None and all(omens(frame, "transients") == [omen]
                                     for frame in (promoted, retry, before_expiry))
            and before_expiry["tick"] == omen["tick"] + ttl - 1
            and expired["tick"] == omen["tick"] + ttl
            and not omens(expired, "transients")
            and not any(omens(frame) for frame in (retry, before_expiry, expired))
        ),
        "nascent_ledger_after_omen_expires": frozen_ledger is not None and frozen_ledger == ledger,
    }


def _cold_material_collision(request, inputs):
    position, sample_position, mass = (inputs[key] for key in ("position", "sample", "mass"))
    sample, ram = "m2:ice-path-sample", "m2:ice-path-ram"
    sample_x, sample_y, sample_z = sample_position
    intermediate, extreme = inputs["delta_celsius"]

    def trial(temperature, speed):
        objects = [
            _target(sample, sample_position, material="metal", mass=mass),
            _target(ram, [sample_x - 1.25, sample_y, sample_z], material="metal", static=False,
                    mass=mass, vel=[speed, 0, 0]),
        ]
        temperature_zones = [] if temperature == 0 else [
            {"center": sample_position, "half": [1, 1, 1], "delta_c": temperature},
        ]
        before = _world(request, position, entities=objects, world={
            "materials": {}, "atmosphere": {"temperature_zones": temperature_zones},
        })
        after = _step(request)
        ram_start, ram_final = _entity(before, ram), _entity(after, ram)
        impulse = ram_start["mass"] * (ram_start["vel"][0] - ram_final["vel"][0])
        brittle = request(op="m2_state", domain="materials")["scene"]["targets"]
        fractures = [event for event in after["events"] if event["kind"] == "fracture" and event["target"] == sample]
        return {
            "impulse": impulse, "brittleness": brittle.get(sample, {}).get("brittleness", 0),
            "sample": _entity(after, sample), "fractures": fractures,
        }

    warm = trial(0, inputs["impact_speed"])
    cold = trial(extreme, inputs["impact_speed"])
    still = trial(extreme, 0)
    mild = trial(intermediate, 0)
    geography = request(op="m2_geography", position=cold["sample"]["pos"])["geography"]
    return {
        "cold_sample_in_ice_path": any(landmark["id"] == inputs["landmark"] for landmark in geography["landmarks"]),
        "cold_pair_matches_impact": min(warm["impulse"], cold["impulse"]) > 1000
                                   and abs(warm["impulse"] - cold["impulse"]) < .001,
        "cold_warm_brittleness": warm["brittleness"],
        "cold_intermediate_brittleness": mild["brittleness"],
        "cold_extreme_brittleness": cold["brittleness"],
        "cold_extreme_intact_at_rest": (
            still["brittleness"] == cold["brittleness"] and still["sample"]["integrity"] == 1
            and still["sample"]["solid"] and not still["fractures"]
        ),
        "cold_impacted_warm_intact": warm["sample"]["integrity"] == 1 and warm["sample"]["solid"]
                                    and not warm["fractures"],
        "cold_impacted_sample_fractured": (
            cold["sample"]["integrity"] == 0 and not cold["sample"]["solid"] and len(cold["fractures"]) == 1
        ),
    }


def _miasma_material_exposure(request, inputs):
    exposure = inputs["exposure"]
    identities = {}

    def group(name, position, **fields):
        metal, actor = f"m2:miasma-{name}-metal", f"m2:miasma-{name}-actor"
        identities[name] = (metal, actor)
        return [_target(metal, position, material="metal", solid=False, **fields),
                _target(actor, position, kind="character", solid=False, **fields)]

    sealed, open_box = "m2:miasma-closed-box", "m2:miasma-open-box"
    entities = [
        _target(sealed, exposure, material="metal", solid=False, sealed=True),
        _target(open_box, exposure, material="metal", solid=False, sealed=False),
        *group("exposed", exposure),
        *group("resistant", exposure),
        *group("immune", exposure),
        *group("sealed", exposure, container_id=sealed),
        *group("unsealed", exposure, container_id=open_box),
        *group("clear", inputs["clear"]),
        *group("saturated", exposure),
    ]
    preloaded = inputs["preloaded"]
    worn, ill = identities["saturated"]
    materials = {"resistances": {
        **dict.fromkeys(identities["resistant"], inputs["partial_resistance"]),
        **dict.fromkeys(identities["immune"], 1),
    }, "targets": {worn: {"corrosion": preloaded}, ill: {"toxin": preloaded}}}
    atmosphere = {"pulses": [{"kind": "miasma", "position": exposure, "tick": 1, "amount": inputs["dose"]}],
                  "settling": {"miasma": [0, 0]}}
    _world(request, inputs["position"], world={"materials": materials, "atmosphere": atmosphere}, entities=entities)
    _step(request)
    initial = request(op="m2_state", domain="materials")["scene"]["targets"]
    _step(request)
    continued = request(op="m2_state", domain="materials")["scene"]["targets"]

    def dose(name, state=initial):
        metal, actor = identities[name]
        return state.get(metal, {}).get("corrosion", 0), state.get(actor, {}).get("toxin", 0)

    metal, actor = identities["exposed"]
    corrosion, toxin = dose("exposed")
    partial_corrosion, partial_toxin = dose("resistant")
    return {
        "miasma_routes_to_distinct_material_states": (
            corrosion > 0 and toxin > 0 and initial[metal]["toxin"] == 0 and initial[actor]["corrosion"] == 0
        ),
        "miasma_continues_accumulating": all(0 < prior < later <= 1
                                            for prior, later in zip(dose("exposed"), dose("exposed", continued))),
        "miasma_resistant_corrosion_ratio": partial_corrosion / corrosion if corrosion else -1,
        "miasma_resistant_toxin_ratio": partial_toxin / toxin if toxin else -1,
        "miasma_full_resistance_zero": dose("immune") == (0, 0),
        "miasma_sealed_zero": dose("sealed") == (0, 0),
        "miasma_unsealed_positive": dose("unsealed") == (corrosion, toxin) and min(corrosion, toxin) > 0,
        "miasma_clear_air_zero": dose("clear") == (0, 0),
        "miasma_capped_corrosion": continued[worn]["corrosion"],
        "miasma_capped_toxin": continued[ill]["toxin"],
    }


def _huanglong_formation_column(request, inputs):
    position, cost, energy = (inputs[key] for key in ("position", "cost", "stored_energy"))
    x, _, z = position
    load_limit, failure_tick = inputs["load_limit"], inputs["failure_tick"]
    bad, good = "m2:huanglong-overloaded", "m2:huanglong-rated"
    repair_stone, owner = "m2:huanglong-repair-stone", "m2:player"
    formations, columns, entities = {}, {}, []
    for identity, dx, rating in ((bad, 2, load_limit), (good, -2, cost)):
        column_position, pillar = [x + dx, 1, z], identity + ":column"
        formations[identity] = {"position": column_position, "half": [.5, 1, .5], "channels": {"spirit": 1},
                                "active": True, "cost": cost, "energy": energy}
        columns[identity] = {"entity": pillar, "rated_cost": rating}
        entities.append(_target(pillar, column_position, material="rock", mass=200))

    initial = _world(request, position, entities=entities, world={
        "materials": {"columns": columns},
        "relics": {"formations": formations, "items": {repair_stone: {"kind": "spirit_stone"}}},
    })
    region = initial["current_chunk"]
    registration = [
        {"event_id": "huanglong-actor", "kind": "spawn_creature", "identity": owner, "region": region},
        {"event_id": "huanglong-stone", "kind": "spawn_item", "identity": repair_stone, "region": region},
        {"event_id": "huanglong-stone-held", "kind": "transfer_item", "identity": repair_stone, "holder": owner},
    ]

    def material_columns():
        return request(op="m2_state", domain="materials")["scene"]["columns"]

    def formation_state():
        return request(op="m2_state", domain="relics")["scene"]["formations"]

    def fracture_notices(frame):
        return [event for event in frame["events"] if event["kind"] in {"formation_overload", "fracture"}]

    first = request(op="step", m2_events=registration)["snapshot"]
    samples = [(first, material_columns(), formation_state())]
    for _ in range(1, failure_tick):
        frame = _step(request)
        samples.append((frame, material_columns(), formation_state()))
    failed, cracked, no_power = samples[-1]
    pillar, rated_pillar = columns[bad]["entity"], columns[good]["entity"]

    repair = {"kind": "repair_formation", "actor": owner, "formation": bad, "stone": repair_stone}
    bad_request = _step(request, repair | {"stone": "m2:huanglong-missing-stone"})
    failed_repair_state = (material_columns(), formation_state(), _entity(bad_request, pillar))
    success = _step(request, repair)
    repaired_state = material_columns()[bad]
    restored_formation = formation_state()[bad]
    stone = request(op="m2_identity", identity=repair_stone)["state"]
    replay = _step(request, repair)
    repairs = [result for result in success["m2_results"] if result["kind"] == "formation_column_repaired"]

    growth = [0.] + [state[bad]["cracks"] for _, state, _ in samples]
    failure_signals = fracture_notices(failed)
    visible_fracture = [(event["kind"], event["target"], event["tick"]) for event in failure_signals]
    geography = request(op="m2_geography", position=_entity(failed, pillar)["pos"])["geography"]
    return {
        "column_in_huanglong": any(landmark["id"] == inputs["landmark"] for landmark in geography["landmarks"]),
        "column_load_accumulates_cracks": (
            len(growth) >= 3 and all(0 <= previous < current < 1
                                     for previous, current in zip(growth[:-2], growth[1:-1], strict=True))
            and all(_entity(frame, pillar)["integrity"] == 1 and state[bad]["active"]
                    for frame, _, state in samples[:-1])
        ),
        "column_cracks_at_failure": cracked[bad]["cracks"],
        "column_overload_cuts_energy": (
            failed["tick"] == failure_tick and no_power[bad]["broken"] and not no_power[bad]["active"]
            and no_power[bad]["energy"] == 0
            and _entity(failed, pillar)["integrity"] == 0 and not _entity(failed, pillar)["solid"]
        ),
        "column_normal_remains_intact": (
            all(state[good]["cracks"] == 0 and _entity(frame, rated_pillar)["integrity"] == 1
                and formation[good]["active"] for frame, state, formation in samples)
            and 0 < no_power[good]["energy"] < energy
        ),
        "column_break_notices_once": (
            sorted(visible_fracture) == [("formation_overload", bad, failure_tick),
                                         ("fracture", pillar, failure_tick)]
            and not any(fracture_notices(frame) for frame, _, _ in samples[:-1])
            and not fracture_notices(bad_request) and not fracture_notices(success) and not fracture_notices(replay)
        ),
        "column_invalid_repair_preserves_damage": (
            not bad_request["m2_results"][0]["applied"] and failed_repair_state[0][bad] == cracked[bad]
            and failed_repair_state[1][bad] == no_power[bad] and failed_repair_state[2]["integrity"] == 0
        ),
        "column_independent_repair_event": (
            success["m2_results"][0]["applied"] and len(repairs) == 1 and repairs[0]["formation"] == bad
            and repairs[0]["target"] == pillar and bool(repairs[0]["event_id"])
            and not replay["m2_results"][0]["applied"]
            and not any(result["kind"] == "formation_column_repaired" for result in replay["m2_results"])
            and stone["consumed"]
        ),
        "column_repaired_but_unpowered": (
            repaired_state["cracks"] == 0 and _entity(success, pillar)["integrity"] == 1
            and _entity(success, pillar)["solid"] and not restored_formation["broken"]
            and not restored_formation["active"] and restored_formation["energy"] == 0
        ),
    }


def _law_evidence(request, inputs):
    guard, visitor, ward = "m2:patrol-guard", "m2:inn-guest", "m2:tianxing-ward"
    market, city = inputs["market"], inputs["city"]
    trade = {"kind": "market_trade"}

    def venue(position, permission_zone, *, occluded=False, trader=False):
        x, y, z = position
        entities = [_target(guard, [x + 12, y, z]), _target(visitor, [x + 12, y, z + 3])]
        if occluded:
            entities.append(_target("m2:law-screen", [x + 6, y, z], material="rock", half=[1, 2, 2]))
        _world(request, position, realm=0, mana=0, entities=entities, world={"society": {"actors": {
            guard: {"faction": "market", "enforces": [permission_zone]},
            visitor: {"faction": "mulan"},
            "player": {"trader": trader},
        }}})

    def state():
        return request(op="m2_state", domain="society")["scene"]["state"]

    def report(result):
        case = result.get("case", {})
        identity = case.get("event_id")
        if identity is None:
            return False
        entry = request(op="m2_identity", identity=identity)["state"]
        return bool(entry and entry["kind"] == "milestone" and state()["cases"].get(identity) == case)

    venue(market, "tainan_market", occluded=True)
    concealed = _step(request, trade)["m2_results"][0]
    no_evidence = not concealed["accepted"] and not state()["cases"] and not state()["pursuits"]
    venue(market, "tainan_market", trader=True)
    licensed = _step(request, trade)["m2_results"][0]
    license_allowed = licensed["accepted"] and not state()["cases"]
    venue(market, "tainan_market")
    first = _step(request, trade)["m2_results"][0]
    same = _step(request, trade)["m2_results"][0]
    book = state()
    reporter = report(first) and first["case"]["reporter"] == guard
    pursuit = book["pursuits"].get(guard, {}).get("player", {})
    request(op="teleport", position=inputs["outside"])
    outside = _step(request, trade)["m2_results"][0]
    market_offenses_after_exit = state()["violations"].get("player", 0)

    venue(city, "tianxing_city", occluded=True)
    city_result = _step(request, {"kind": "city_reside", "layer": 1})["m2_results"][0]
    city_guard = state()["pursuits"]
    record = city_guard.get(guard, {}).get("player", {})
    return {
        "law_market_unseen_no_case": no_evidence,
        "law_market_trader_accepted": license_allowed,
        "law_market_witness_reported": not first["accepted"] and first.get("new_case") is True and reporter,
        "law_market_guard_pursues": pursuit.get("reporter") == guard and "position" in pursuit,
        "law_market_only_one_penalty": (
            first.get("case") == same.get("case") and not same.get("new_case", True)
            and book["violations"].get("player") == 1 and len(book["cases"]) == 1
        ),
        "law_market_outside_accepted": outside["accepted"] and "case" not in outside
                                        and market_offenses_after_exit == 1,
        "law_city_ward_reported": report(city_result) and city_result["case"]["reporter"] == ward,
        "law_city_guard_pursues": record.get("reporter") == ward and "position" in record and visitor not in city_guard,
    }


SCENARIOS = {
    "metal_penetration_budget": _metal_penetration_budget,
    "nascent_soul_breakthrough": _nascent_soul_breakthrough,
    "cold_material_collision": _cold_material_collision,
    "law_evidence": _law_evidence,
    "huanglong_formation_column": _huanglong_formation_column,
    "miasma_material_exposure": _miasma_material_exposure,
    "cast_windup_contact": _cast_windup_contact,
    "cast_windup_interrupt": _cast_windup_interrupt,
    "negative_temperature_ice_flame": _negative_temperature_ice_flame,
    "tianxing_city_permissions": _tianxing_city_permissions,
}


COMPLETE_RULE_CRITERIA = {
    "R04-09": {"metal_penetration_budget": (
        ("sword_wood_penetrated", "eq", True), ("sword_metal_stopped", "eq", True),
        ("sword_insufficient_stopped", "eq", True), ("sword_second_panel_reduces_impulse", "eq", True),
        ("sword_thickness_reduces_impulse", "eq", True), ("sword_beyond_target_unchanged", "eq", True),
        ("sword_contacts_follow_distance", "eq", True), ("sword_material_and_thickness_charge", "eq", True),
        ("sword_budget_debits_and_never_negative", "eq", True),
    )},
    "R08-10": {"cast_windup_contact": (
        ("windup_delay", "eq", 2), ("windup_tracks_aim", "eq", True),
        ("windup_reaches_range_boundary", "eq", True), ("windup_no_early_effect", "eq", True),
        ("windup_release_count", "eq", 1), ("windup_released_on_time", "eq", True),
        ("windup_hit_damage", "gt", 0), ("windup_hit_mana_spent", "gt", 0),
        ("windup_missing_rejected", "eq", True), ("windup_dead_rejected", "eq", True),
        ("windup_outside_rejected", "eq", True), ("windup_realm_rejected", "eq", True),
        ("windup_miss_damage", "eq", 0), ("windup_miss_blocked", "eq", True),
        ("windup_wall_damage", "eq", 0), ("windup_wall_blocked", "eq", True),
        ("windup_new_wall_blocks_release", "eq", True), ("windup_moved_wall_allows_release", "eq", True),
    )},
    "R08-11": {"cast_windup_interrupt": (
        ("interrupt_low_impulse", "gt", 99.8), ("interrupt_low_impulse", "lt", 100),
        ("interrupt_high_impulse", "gt", 100), ("interrupt_high_impulse", "lt", 100.2),
        ("interrupt_high_health_unchanged", "eq", True), ("interrupt_low_released", "eq", True),
        ("interrupt_high_cancelled", "eq", True), ("interrupt_high_no_release", "eq", True),
        ("interrupt_disabled_health", "eq", 0), ("interrupt_disabled_cancelled", "eq", True),
        ("interrupt_disabled_no_release", "eq", True),
    )},
    "R05-10": {"cold_material_collision": (
        ("cold_sample_in_ice_path", "eq", True), ("cold_pair_matches_impact", "eq", True),
        ("cold_warm_brittleness", "eq", 0), ("cold_intermediate_brittleness", "gt", 0),
        ("cold_intermediate_brittleness", "lt", 1), ("cold_extreme_brittleness", "eq", 1),
        ("cold_extreme_intact_at_rest", "eq", True), ("cold_impacted_warm_intact", "eq", True),
        ("cold_impacted_sample_fractured", "eq", True),
    )},
    "R05-11": {"miasma_material_exposure": (
        ("miasma_routes_to_distinct_material_states", "eq", True), ("miasma_continues_accumulating", "eq", True),
        ("miasma_resistant_corrosion_ratio", "gt", .30), ("miasma_resistant_corrosion_ratio", "lt", .37),
        ("miasma_resistant_toxin_ratio", "gt", .30), ("miasma_resistant_toxin_ratio", "lt", .37),
        ("miasma_full_resistance_zero", "eq", True), ("miasma_sealed_zero", "eq", True),
        ("miasma_unsealed_positive", "eq", True), ("miasma_clear_air_zero", "eq", True),
        ("miasma_capped_corrosion", "eq", 1), ("miasma_capped_toxin", "eq", 1),
    )},
    "R05-13": {"negative_temperature_ice_flame": (
        ("ice_flame_casts_applied", "eq", True), ("ice_flame_temp_before", "lt", 0),
        ("ice_flame_temp_after", "lt", -60), ("ice_flame_cold_flux", "lt", 0),
        ("ice_flame_erosion_output", "gt", 0), ("ice_flame_erosion_first", "gt", 0),
        ("ice_flame_erosion_cap", "eq", 1), ("ice_control_cold_flux", "lt", 0),
        ("ice_control_erosion", "eq", 0),
    )},
    "R05-15": {"huanglong_formation_column": (
        ("column_in_huanglong", "eq", True), ("column_load_accumulates_cracks", "eq", True),
        ("column_cracks_at_failure", "eq", 1), ("column_overload_cuts_energy", "eq", True),
        ("column_normal_remains_intact", "eq", True), ("column_break_notices_once", "eq", True),
        ("column_invalid_repair_preserves_damage", "eq", True), ("column_independent_repair_event", "eq", True),
        ("column_repaired_but_unpowered", "eq", True),
    )},
    "R14-10": {"nascent_soul_breakthrough": (
        ("nascent_prerequisites_rejected", "eq", True), ("nascent_lower_realm_not_eligible", "eq", True),
        ("nascent_progress_bounds", "eq", True), ("nascent_initial_progress", "eq", 1),
        ("nascent_realm", "eq", 4), ("nascent_progress_reset", "eq", 0),
        ("nascent_exactly_one_promotion", "eq", True), ("nascent_milestone_tick", "eq", 1),
        ("nascent_no_repeated_cost", "eq", True), ("nascent_at_story_cave", "eq", True),
        ("nascent_failed_no_omen", "eq", True), ("nascent_omen_matches_promotion", "eq", True),
        ("nascent_omen_expires_without_replay", "eq", True), ("nascent_ledger_after_omen_expires", "eq", True),
    )},
    "R16-03": {"law_evidence": (
        ("law_market_unseen_no_case", "eq", True), ("law_market_witness_reported", "eq", True),
        ("law_market_guard_pursues", "eq", True), ("law_market_only_one_penalty", "eq", True),
        ("law_city_ward_reported", "eq", True), ("law_city_guard_pursues", "eq", True),
    )},
    "R16-02": {"tianxing_city_permissions": (
        ("city_mortal_foot_allowed", "eq", True), ("city_mortal_flight", "eq", False),
        ("city_without_mana_denied", "eq", True), ("city_cultivator_flight", "eq", True),
        ("city_residence_saved", "eq", True), ("city_max_layers_match", "eq", True),
        ("city_upper_layer_rejected", "eq", True),
    )},
}
