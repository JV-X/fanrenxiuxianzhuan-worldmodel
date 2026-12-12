"""从世界服务读取剑气运动、五行接触和空气格灵气。"""

from math import fsum, isclose, prod

from worldmodel.exams.m2_cases_extra import _cast, _entity, _step, _target, _world
from worldmodel.schema.units import SURFACE_CELL_M, SURFACE_CELLS


def _spirit_surface_blend(request, inputs):
    start, probes = inputs["start"], inputs["probes"]

    def sample(*positions):
        fields = request(op="m2_environment", positions=list(positions))["field"]
        return [field["spirit"] for field in fields]

    def visit(position):
        return request(op="teleport", position=position)["snapshot"]

    def geography(position):
        return request(op="m2_geography", position=position)["geography"]

    request(op="start", **start)
    peak, = sample(probes["peak"])
    visit(probes["overlap"])
    overlap, = sample(probes["overlap"])
    overlap_map = geography(probes["overlap"])
    west = visit(probes["west"])
    west_spirit, = sample(probes["west"])
    east = visit(probes["east"])
    east_spirit, = sample(probes["east"])
    east_map = geography(probes["east"])
    visit(probes["west"])
    returned, = sample(probes["west"])
    visit(probes["outside"])
    no_native_source, = sample(probes["outside"])
    outside_map = geography(probes["outside"])

    custom = inputs["custom_field"]
    surface_points = probes["compare_surfaces"]

    def custom_route(field, geography_enabled=True):
        request(op="start", **(start | {"position": surface_points[0], "m2_field": field,
                                         "m2_world": {"geography": geography_enabled}}))
        values = []
        for position in surface_points:
            visit(position)
            value, = sample(position)
            values.append(value)
        return values

    custom_sources = custom_route(custom)
    custom_bare = custom_route(custom | {"sources": []})
    custom_without_geography = custom_route(custom, geography_enabled=False)
    return {
        "spirit_native_overlap_contains_both_sources": (
            overlap_map["spirit_vein"] > 0 and overlap_map["spirit_eye"] > 0
            and .1 + overlap_map["spirit_vein"] + overlap_map["spirit_eye"] < overlap < 1
        ),
        "spirit_native_map_matches_air": (
            isclose(overlap, overlap_map["spirit_background"], abs_tol=1e-9)
            and isclose(east_spirit, east_map["spirit_background"], abs_tol=1e-9)
        ),
        "spirit_native_ordinary_baseline": (
            no_native_source == outside_map["spirit_background"] == .1
            and outside_map["spirit_eye"] == outside_map["spirit_vein"] == 0
        ),
        "spirit_native_peak": peak,
        "spirit_active_seam_delta": abs(west_spirit - east_spirit),
        "spirit_active_seam_reentered": (
            west["current_chunk"] != east["current_chunk"]
            and all(frame["active_chunks"] == [frame["current_chunk"]] for frame in (west, east))
            and 0 < west_spirit < 1 and 0 < east_spirit < 1 and returned == west_spirit
        ),
        "spirit_equal_sources_different_ground": (
            all(isclose(value, custom["base_spirit"] + custom["sources"][0]["strength"], abs_tol=1e-9)
                for value in custom_without_geography)
            and all(plain < boosted < 1 for plain, boosted in zip(custom_without_geography, custom_sources, strict=True))
            and custom_sources[1] - custom_sources[0] > .01
        ),
        "spirit_custom_bare_baseline": all(value == custom["base_spirit"] for value in custom_bare),
    }


def _ice_fire_media(request, inputs):
    position, target_point = inputs["position"], inputs["target"]
    identity = "m2:ice-fire-medium"
    cold, fire = inputs["cold"], inputs["fire"]

    def open_target(**fields):
        return _world(request, position, world={"magic": {}},
                      entities=[_target(identity, target_point, **fields)])

    def frozen_then_fire(spell, fire_strength, *, wetness=0.):
        before = open_target(wetness=wetness)
        after = _step(request, _cast(identity, cold, spell=spell), _cast(identity, fire_strength))
        ice, flame = after["m2_results"]
        state = request(op="m2_state", domain="magic")["scene"]["targets"][identity]
        return before, after, ice, flame, state

    before, after, plain, counter, plain_status = frozen_then_fire("ice", cold)
    _, blue_after, blue, blue_counter, blue_status = frozen_then_fire("blue_ice_flame", cold)
    _, _, _, dry_fire, dry_status = frozen_then_fire("ice", fire)
    _, _, _, wet_fire, wet_status = frozen_then_fire("ice", fire, wetness=inputs["wetness"])

    burning = {"material": "dry_wood", "temp": inputs["burning_temp"],
               "burning": True, "fire_intensity": inputs["burning_intensity"]}
    open_target(**burning)
    fire_alone = _entity(_step(request), identity)
    equal = fire_alone["fire_intensity"]

    def put_out(spell):
        open_target(**burning)
        outcome = _step(request, _cast(identity, equal, spell=spell))
        status = request(op="m2_state", domain="magic")["scene"]["targets"][identity]
        return _entity(outcome, identity), outcome["m2_results"][0], status

    ordinary_quench, quench_result, q_status = put_out("ice")
    special_quench, special_result, s_status = put_out("blue_ice_flame")
    return {
        "elements_plain_ice_neutralized_by_fire": (
            plain["applied"] and counter["applied"] and plain["effects"]["cold_flux"] < 0
            and plain["effects"]["erosion"] == plain_status["erosion"] == plain_status["frozen"] == 0
            and counter["effects"]["fire_remaining"] == counter["damage"] == counter["effects"]["heat_input"] == 0
            and _entity(after, identity)["temp"] < _entity(before, identity)["temp"]
        ),
        "elements_plain_fire_neutralized_by_ice": (
            quench_result["applied"] and fire_alone["burning"] and equal > 0
            and not ordinary_quench["burning"] and ordinary_quench["fire_intensity"] == 0
            and quench_result["effects"]["cold_flux"] == q_status["frozen"] == q_status["erosion"] == 0
        ),
        "elements_wet_medium_spends_fire_before_frost": (
            dry_fire["applied"] and wet_fire["applied"]
            and dry_fire["effects"]["steam"] == dry_status["frozen"] == 0
            and dry_fire["effects"]["fire_remaining"] > 0
            and wet_fire["effects"]["steam"] > 0 and wet_fire["effects"]["fire_remaining"] == 0
            and 0 < wet_status["frozen"] < cold
        ),
        "elements_ice_flame_erosion_survives_matching_fire": (
            blue["applied"] and blue_counter["applied"] and blue["effects"]["cold_flux"] == plain["effects"]["cold_flux"]
            and blue_counter["effects"]["fire_remaining"] == blue_counter["effects"]["heat_input"] == 0
            and blue_status["frozen"] == 0 and blue_status["erosion"] == blue["effects"]["erosion"] > 0
            and _entity(blue_after, identity)["temp"] == _entity(after, identity)["temp"]
        ),
        "elements_ice_flame_erosion_survives_zero_cold": (
            special_result["applied"] and not special_quench["burning"]
            and special_quench["fire_intensity"] == special_result["effects"]["cold_flux"] == s_status["frozen"] == 0
            and s_status["erosion"] == special_result["effects"]["erosion"] > 0
        ),
    }


def _sword_mass_and_collision(request, inputs):
    position, probes = inputs["position"], inputs["probes"]
    identity = "m2:kinetic-target"
    wall = _target("m2:kinetic-wall", probes["wall"], material="rock", half=[.2, 1, 1])

    def trial(mass, *, obstacle=False, aim=None):
        target = _target(identity, probes["target"], mass=mass, static=False, half=[.32, .875, .32])
        before = _world(request, position, world={"magic": {}}, realm=4, entities=[target, *([wall] if obstacle else [])])
        cast = _cast(identity, 1., spell="metal", **({"aim": aim} if aim is not None else {}))
        hit = _step(request, cast)
        after = _step(request)
        return hit["m2_results"][0], _entity(before, identity), _entity(hit, identity), _entity(after, identity)

    light_mass, heavy_mass = inputs["masses"]
    light, origin, light_hit, light_later = trial(light_mass)
    heavy, _, heavy_hit, heavy_later = trial(heavy_mass)
    blocked, _, blocked_hit, blocked_later = trial(light_mass, obstacle=True)
    missed, _, missed_hit, missed_later = trial(light_mass, aim=probes["miss"])
    impulse = light["effects"]["impulse"]
    wall_face = wall["pos"][0] - wall["half"][0]
    return {
        "sword_motion_equal_impulse_uses_mass": (
            light["applied"] and heavy["applied"] and impulse == heavy["effects"]["impulse"]
            and isclose(impulse, light_hit["vel"][0] * light_mass, abs_tol=1e-8)
            and isclose(impulse, heavy_hit["vel"][0] * heavy_mass, abs_tol=1e-8)
            and 0 < heavy_later["pos"][0] - origin["pos"][0] < light_later["pos"][0] - origin["pos"][0]
        ),
        "sword_motion_impulse_at_max_cast": impulse,
        "sword_motion_missing_target_keeps_still": (
            not missed["applied"] and missed.get("reason") == "miss" and missed["damage"] == missed["mana_spent"] == 0
            and missed_hit["vel"][0] == missed_later["vel"][0] == 0 and missed_later["pos"] == origin["pos"]
        ),
        "sword_motion_uses_real_collision": (
            blocked["applied"] and blocked["effects"]["impulse"] == impulse
            and light_later["pos"][0] + light_later["half"][0] > wall_face
            and blocked_later["pos"][0] + blocked_later["half"][0] <= wall_face + 1e-6
            and blocked_later["pos"][0] > blocked_hit["pos"][0]
            and blocked_later["vel"][0] < blocked_hit["vel"][0]
        ),
    }


def _fire_metal_contact(request, inputs):
    position, probes, powers = (inputs[key] for key in ("position", "probes", "powers"))
    identity = "m2:alloy-target"
    shape = [.5, .5, .5]

    def trial(temperature, power=None, *, aim=None):
        target = _target(identity, probes["metal"], material="metal", temp=temperature, half=shape)
        _world(request, position, world={"magic": {}}, entities=[target])
        cast = _cast(identity, power, **({"aim": aim} if aim is not None else {}))
        snapshot = _step(request, *([cast] if power is not None else []))
        return snapshot, _entity(snapshot, identity)

    melting_point = inputs["melting_point"]
    _, no_fire = trial(inputs["hot_temp"])
    missed, missed_target = trial(inputs["hot_temp"], powers["normal"], aim=probes["miss"])
    weak, still_solid = trial(inputs["cool_temp"], powers["weak"])
    hot, molten = trial(inputs["hot_temp"], powers["normal"])
    report = hot["m2_results"][0]
    effects = report["effects"]
    cooled_snapshot = _step(request, _cast(identity, powers["cooling"], spell="ice"))
    cooled = _entity(cooled_snapshot, identity)
    solid_snapshot = _step(request)
    solid = _entity(solid_snapshot, identity)
    solid_status = request(op="m2_state", domain="magic")["scene"]["targets"][identity]
    saturated, _ = trial(inputs["overheat_temp"], powers["saturating"])
    saturation = saturated["m2_results"][0]["effects"]
    return {
        "alloy_no_fire_or_miss_no_melt": (
            missed["m2_results"][0].get("reason") == "miss" and no_fire == missed_target
            and no_fire["half"] == shape and no_fire["integrity"] == 1
        ),
        "alloy_subthreshold_heats_without_melt": (
            weak["m2_results"][0]["applied"] and weak["m2_results"][0]["effects"]["melt_energy"] == 0
            and inputs["cool_temp"] < still_solid["temp"] < melting_point and still_solid["half"] == shape
        ),
        "alloy_phase_change_uses_energy": (
            report["applied"] and no_fire["temp"] < melting_point and molten["temp"] >= melting_point - 1e-8
            and 0 < effects["melted"] < 1
            and 0 < effects["melt_energy"] <= effects["heat_input"] + no_fire["heat_energy"]
            and isclose(effects["temp_delta"] + effects["melt_energy"], effects["heat_input"], abs_tol=1e-8)
        ),
        "alloy_melted_shape_and_integrity": (
            molten["half"][1] < shape[1] and molten["half"][0] > shape[0] and molten["half"][2] > shape[2]
            and isclose(prod(molten["half"]), prod(shape), abs_tol=1e-8)
            and 0 < molten["integrity"] < still_solid["integrity"]
        ),
        "alloy_retains_deformation_after_cooling": (
            cooled_snapshot["m2_results"][0]["applied"] and cooled["temp"] < melting_point
            and solid["temp"] < melting_point and solid_status["melted"] == 0
            and solid["half"] == cooled["half"] == molten["half"]
        ),
        "alloy_melt_fraction_capped": saturation["melted"],
    }


def _wet_wood_ignition(request, inputs):
    position, point = inputs["position"], inputs["target"]
    identity = "m2:wood-ignition-target"

    def trial(initial_temperature, strength, wetness):
        target = _target(identity, point, material="dry_wood", temp=initial_temperature, wetness=wetness)
        before = _world(request, position, world={"magic": {}}, entities=[target])
        after = _step(request, _cast(identity, strength))
        return _entity(before, identity), _entity(after, identity), after["m2_results"][0]

    low, medium, high = inputs["powers"]
    initial = inputs["temperature"]
    ignition = inputs["ignition_celsius"]
    wetness = inputs["wetness"]
    _, below, low_result = trial(initial, low, 0)
    _, dry, medium_result = trial(initial, medium, 0)
    damp_before, damp, damp_result = trial(initial, medium, wetness)
    _, wet_high, high_result = trial(initial, high, wetness)
    _, maximum, max_result = trial(ignition - 20, 1, 0)
    return {
        "wood_only_reaches_ignition_above_threshold": (
            low_result["applied"] and medium_result["applied"] and below["temp"] < ignition <= dry["temp"]
            and not below["burning"] and below["fire_intensity"] == 0 and dry["burning"] and dry["fire_intensity"] > 0
        ),
        "wood_wetness_delays_ignition": (
            damp_result["applied"] and damp_before["wetness"] == wetness and damp["wetness"] > 0
            and damp_result["effects"]["steam"] > 0 and damp_result["effects"]["heat_input"] > 0
            and not damp["burning"] and damp["fire_intensity"] == 0 and damp["temp"] < dry["temp"]
        ),
        "wood_stronger_fire_can_ignite_damp_sample": (
            high_result["applied"] and high_result["effects"]["steam"] > 0
            and wet_high["burning"] and wet_high["temp"] >= ignition and 0 < wet_high["fire_intensity"] <= 1
        ),
        "wood_flame_intensity_capped": maximum["fire_intensity"] if max_result["applied"] and maximum["burning"] else 0,
    }


def _soil_conduction_bypass(request, inputs):
    position, probes = inputs["position"], inputs["probes"]
    source_id, target_id = "m2:lightning-rod", "m2:lightning-observer"
    source = _target(source_id, probes["rod"], material="metal", half=[.4, .3, .35])
    target = _target(target_id, probes["target"], half=[.4, .3, .35])
    wall = _target("m2:soil-barrier", probes["wall"], material="soil", half=[.18, .65, 2.2])
    metal = [_target(f"m2:lightning-joint-{index}", point, material="metal", half=[.51, .3, .35])
             for index, point in enumerate(probes["wire"])]
    power = inputs["strength"]

    def trial(*, barrier=False, cable=(), water=()):
        entities = [source, target, *cable, *([wall] if barrier else [])]
        before = _world(request, position, world={"magic": {}}, entities=entities)
        cast = _cast(source_id, power, spell="lightning")
        wetting = [{"kind": "water", "position": point, "amount": inputs["water_amount"]} for point in water]
        after = _step(request, cast, actions=wetting)
        result = after["m2_results"][0]
        loss = _entity(before, target_id)["health"] - _entity(after, target_id)["health"]
        return result, loss, after["current_chunk"]

    dry = trial()
    wire = trial(cable=metal)
    interrupted = trial(barrier=True, cable=metal)
    bridged = trial(water=probes["water_direct"])
    blocked_bridge = trial(barrier=True, water=probes["water_direct"])
    bypass = trial(barrier=True, water=probes["water_bypass"])
    connected = request(op="chunk_surface", coord=bypass[2])["chunk"]["water_depth"]
    broken_bypass = trial(barrier=True, water=probes["water_disconnected"])
    disconnected = request(op="chunk_surface", coord=broken_bypass[2])["chunk"]["water_depth"]

    def reaches(outcome):
        cast, loss, _ = outcome
        return (cast["applied"] and loss > 0 and cast["effects"]["charges"].get(target_id, 0) > 0
                and isclose(loss, cast["effects"]["shock_damage"][target_id], abs_tol=1e-8))

    def isolated(outcome):
        cast, loss, _ = outcome
        return cast["applied"] and loss == 0 and target_id not in cast["effects"]["charges"]

    def depth(surface, point):
        x, _, z = point
        return surface[int(z // SURFACE_CELL_M) % SURFACE_CELLS][int(x // SURFACE_CELL_M) % SURFACE_CELLS]

    omitted = [point for point in probes["water_bypass"] if point not in probes["water_disconnected"]]
    return {
        "conduction_wire_without_contact_does_not_reach": isolated(dry),
        "conduction_metal_wire_reaches": reaches(wire) and all(
            joint["id"] in wire[0]["effects"]["charges"] for joint in metal
        ),
        "conduction_soil_breaks_metal_edge": isolated(interrupted),
        "conduction_wet_direct_bridge_reaches": reaches(bridged),
        "conduction_soil_breaks_wet_edge": isolated(blocked_bridge),
        "conduction_connected_wet_bypass_reaches": (
            reaches(bypass) and all(depth(connected, point) >= .025 for point in probes["water_bypass"])
        ),
        "conduction_disconnected_wet_bypass_stops": (
            bool(omitted) and isolated(broken_bypass) and all(depth(disconnected, point) < .025 for point in omitted)
            and all(depth(disconnected, point) >= .025 for point in probes["water_disconnected"])
        ),
        "conduction_branch_budget": all(
            all(amount >= 0 for amount in result["effects"]["charges"].values())
            and fsum(result["effects"]["charges"].values()) <= power + 1e-9
            for result, _, _ in (dry, wire, interrupted, bridged, blocked_bridge, bypass, broken_bypass)
        ),
    }


def _golden_light_ghost(request, inputs):
    position, probes = inputs["position"], inputs["probes"]
    identity = "m2:exorcism-target"
    target = _target(identity, probes["target"])
    doses, wards, spirit = (inputs[key] for key in ("strengths", "wards", "ghost"))

    def trial(strength, *, ghost=spirit, ward=0., demonic=0., aim=None):
        initial = _world(request, position, entities=[target], world={"magic": {"targets": {
            identity: {"ghost": ghost, "ward": ward, "demonic": demonic},
        }}})
        cast = _cast(identity, strength, spell="golden_light", **({"aim": aim} if aim is not None else {}))
        after = _step(request, cast)
        state = request(op="m2_state", domain="magic")["scene"]["targets"][identity]
        return after["m2_results"][0], state, (
            _entity(initial, identity)["health"] - _entity(after, identity)["health"]
        )

    weaker = trial(doses["low"])
    stronger = trial(doses["high"])
    warded = trial(doses["high"], ward=wards["partial"])
    sealed = trial(doses["high"], ward=wards["full"])
    exhausted = trial(doses["full"])
    missed = trial(doses["high"], aim=probes["miss"])
    ordinary = trial(doses["high"], ghost=0., demonic=inputs["demonic"])

    def balances(outcome, removed):
        cast, state, health_delta = outcome
        return (cast["applied"] and isclose(cast["effects"]["ghost_removed"], removed, abs_tol=1e-9)
                and isclose(state["ghost"], spirit - removed, abs_tol=1e-9) and health_delta == 0)

    return {
        "gold_light_strength_controls_removal": (
            doses["low"] < doses["high"] < spirit
            and balances(weaker, doses["low"]) and balances(stronger, doses["high"])
        ),
        "gold_light_ward_controls_removal": (
            balances(warded, doses["high"] * (1. - wards["partial"])) and balances(sealed, 0)
            and warded[1]["ward"] == wards["partial"] and sealed[1]["ward"] == wards["full"]
        ),
        "gold_light_ghost_balance_never_negative": (
            doses["full"] > spirit and balances(exhausted, spirit) and exhausted[1]["ghost"] == 0
        ),
        "gold_light_miss_leaves_ghost_unchanged": (
            not missed[0]["applied"] and missed[0].get("reason") == "miss"
            and missed[0]["effects"].get("ghost_removed", 0) == missed[0]["mana_spent"] == missed[2] == 0
            and missed[1]["ghost"] == spirit
        ),
        "gold_light_live_target_has_no_exorcism": (
            ordinary[0]["applied"] and ordinary[0]["effects"]["ghost_removed"] == ordinary[1]["ghost"] == ordinary[2] == 0
            and ordinary[1]["demonic"] == inputs["demonic"]
        ),
    }


_ALLOY_CONTACT = (
    ("alloy_no_fire_or_miss_no_melt", "eq", True), ("alloy_subthreshold_heats_without_melt", "eq", True),
    ("alloy_phase_change_uses_energy", "eq", True),
)
_LIGHTNING_CONTACT = (
    ("conduction_wire_without_contact_does_not_reach", "eq", True), ("conduction_metal_wire_reaches", "eq", True),
    ("conduction_soil_breaks_metal_edge", "eq", True), ("conduction_wet_direct_bridge_reaches", "eq", True),
    ("conduction_soil_breaks_wet_edge", "eq", True), ("conduction_connected_wet_bypass_reaches", "eq", True),
    ("conduction_disconnected_wet_bypass_stops", "eq", True), ("conduction_branch_budget", "eq", True),
)


SCENARIOS = {
    "spirit_surface_blend": _spirit_surface_blend,
    "ice_fire_media": _ice_fire_media,
    "sword_mass_and_collision": _sword_mass_and_collision,
    "fire_metal_contact": _fire_metal_contact,
    "wet_wood_ignition": _wet_wood_ignition,
    "soil_conduction_bypass": _soil_conduction_bypass,
    "golden_light_ghost": _golden_light_ghost,
}


COMPLETE_RULE_CRITERIA = {
    "R03-13": {"sword_mass_and_collision": (
        ("sword_motion_equal_impulse_uses_mass", "eq", True), ("sword_motion_impulse_at_max_cast", "gt", 0),
        ("sword_motion_impulse_at_max_cast", "le", 4000), ("sword_motion_missing_target_keeps_still", "eq", True),
        ("sword_motion_uses_real_collision", "eq", True),
    )},
    "R05-09": {"fire_metal_contact": (
        *_ALLOY_CONTACT, ("alloy_melted_shape_and_integrity", "eq", True),
        ("alloy_retains_deformation_after_cooling", "eq", True), ("alloy_melt_fraction_capped", "eq", 1),
    )},
    "R06-13": {"soil_conduction_bypass": _LIGHTNING_CONTACT},
    "R10-06": {"ice_fire_media": (
        ("elements_plain_ice_neutralized_by_fire", "eq", True), ("elements_plain_fire_neutralized_by_ice", "eq", True),
        ("elements_wet_medium_spends_fire_before_frost", "eq", True),
        ("elements_ice_flame_erosion_survives_matching_fire", "eq", True),
        ("elements_ice_flame_erosion_survives_zero_cold", "eq", True),
    )},
    "R13-01": {"spirit_surface_blend": (
        ("spirit_native_overlap_contains_both_sources", "eq", True), ("spirit_native_map_matches_air", "eq", True),
        ("spirit_native_ordinary_baseline", "eq", True), ("spirit_native_peak", "eq", 1),
        ("spirit_active_seam_delta", "le", .01), ("spirit_active_seam_reentered", "eq", True),
        ("spirit_equal_sources_different_ground", "eq", True), ("spirit_custom_bare_baseline", "eq", True),
    )},
    "R13-04": {"fire_metal_contact": _ALLOY_CONTACT},
    "R13-05": {"wet_wood_ignition": (
        ("wood_only_reaches_ignition_above_threshold", "eq", True), ("wood_wetness_delays_ignition", "eq", True),
        ("wood_stronger_fire_can_ignite_damp_sample", "eq", True), ("wood_flame_intensity_capped", "eq", 1),
    )},
    "R13-06": {"soil_conduction_bypass": _LIGHTNING_CONTACT},
    "R13-11": {"golden_light_ghost": (
        ("gold_light_strength_controls_removal", "eq", True), ("gold_light_ward_controls_removal", "eq", True),
        ("gold_light_ghost_balance_never_negative", "eq", True),
        ("gold_light_miss_leaves_ghost_unchanged", "eq", True),
        ("gold_light_live_target_has_no_exorcism", "eq", True),
    )},
}
