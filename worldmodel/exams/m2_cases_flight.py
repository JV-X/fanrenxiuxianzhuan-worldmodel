"""用服务的玩家快照校验御剑载重、受风和灵力扣费。"""


def _step(request, *actions, ticks=1):
    return request(op="step", ticks=ticks, actions=list(actions))["snapshot"]


def _flight(direction):
    return {"kind": "fly", "target": "player", "vector": direction}


def _sword_load_and_wind(request, inputs):
    start = inputs["start"]
    x, y, z = start["position"]
    sword = {
        "id": "m2:flight-sword", "material": "metal", "mass": 2., "pos": [x, y - 1, z],
        "half": [.4, .05, .1], "attached_to": "player",
    }
    cargo = {
        "id": "m2:flight-cargo", "material": "rock", "pos": [x, y, z], "mass": inputs["cargo_kg"],
        "container_id": "player", "solid": False,
    }

    def run(kind, *, loaded, crosswind=0., mana=None):
        entities = [dict(sword, kind=kind), *([cargo] if loaded else [])]
        practice = dict(start["m2_practice"])
        if mana is not None:
            practice["mana"] = mana
        request(op="start", **dict(start, m2_entities=entities, m2_practice=practice))
        wind = {"kind": "wind", "vector": [0., 0., crosswind], "duration": 24}
        point = _step(request, wind, _flight([1., 1., 0.]))
        for _ in range(inputs["turn_ticks"]):
            point = _step(request, _flight([1., 1., 0.]))
        drift = _step(request, ticks=4)
        return point, drift

    light, _ = run("sword", loaded=False)
    overloaded, _ = run("sword", loaded=True)
    rated, _ = run("flying_sword", loaded=True)
    north, _ = run("sword", loaded=False, crosswind=24.)
    south, _ = run("sword", loaded=False, crosswind=-24.)
    low, drifting = run("sword", loaded=False, mana=inputs["low_mana"])
    return {
        "sword_light_can_climb_and_turn": (light["player"]["stance"] == "flying"
                                           and light["player"]["vel"][0] > .2 and light["player"]["vel"][1] > .2),
        "sword_overloaded_cannot_hover": (overloaded["player"]["stance"] == "airborne"
                                         and overloaded["player"]["pos"][1] < y),
        "sword_rated_equipment_carries_same_load": (rated["player"]["stance"] == "flying"
                                                  and rated["player"]["pos"][1] > y),
        "sword_payload_increases_mana_cost": light["cultivation"]["mana"] - rated["cultivation"]["mana"],
        "sword_crosswind_changes_turn": north["player"]["vel"][2] - south["player"]["vel"][2],
        "sword_exhaustion_falls": (low["player"]["stance"] == "airborne" and low["player"]["vel"][1] < 0
                                  and drifting["player"]["pos"][1] < low["player"]["pos"][1]),
        "sword_exhaustion_keeps_forward_motion": drifting["player"]["pos"][0] - low["player"]["pos"][0],
        "sword_exhaustion_mana": drifting["cultivation"]["mana"],
    }


def _takeoff_and_land(request, inputs):
    start = inputs["start"]
    flight = _flight([0., 1., 0.])
    initial = request(op="start", **start)["snapshot"]
    launched = _step(request, flight)
    cruising = _step(request, ticks=inputs["cruise_ticks"])
    landed = _step(request, {"kind": "land", "target": "player"}, ticks=inputs["landing_ticks"])
    standing = _step(request, ticks=8)
    request(op="start", **dict(start, m2_practice={"realm": 1, "mana": inputs["insufficient_mana"]}))
    denied = _step(request, flight)
    return {
        "sword_takeoff_reached_flying": launched["player"]["stance"] == "flying",
        "sword_takeoff_fee": initial["cultivation"]["mana"] - launched["cultivation"]["mana"],
        "sword_cruise_fee": launched["cultivation"]["mana"] - cruising["cultivation"]["mana"],
        "sword_low_mana_does_not_leave_ground": denied["player"]["stance"] == "ground",
        "sword_denied_takeoff_no_fee": denied["cultivation"]["mana"] == inputs["insufficient_mana"],
        "sword_disengaged_after_landing": (landed["player"]["stance"] == standing["player"]["stance"] == "ground"
                                           and abs(standing["player"]["pos"][1] - initial["player"]["pos"][1]) < .01),
        "sword_standing_mana_change": standing["cultivation"]["mana"] - landed["cultivation"]["mana"],
    }


SCENARIOS = {
    "sword_load_and_wind": _sword_load_and_wind,
    "sword_takeoff_and_land": _takeoff_and_land,
}

COMPLETE_RULE_CRITERIA = {
    "R03-11": {"sword_load_and_wind": (
        ("sword_light_can_climb_and_turn", "eq", True), ("sword_overloaded_cannot_hover", "eq", True),
        ("sword_rated_equipment_carries_same_load", "eq", True), ("sword_payload_increases_mana_cost", "gt", .1),
        ("sword_crosswind_changes_turn", "gt", .05), ("sword_exhaustion_falls", "eq", True),
        ("sword_exhaustion_keeps_forward_motion", "gt", .001), ("sword_exhaustion_mana", "eq", 0),
    )},
    "R08-08": {"sword_takeoff_and_land": (
        ("sword_takeoff_reached_flying", "eq", True), ("sword_takeoff_fee", "gt", 2),
        ("sword_cruise_fee", "gt", 0), ("sword_low_mana_does_not_leave_ground", "eq", True),
        ("sword_denied_takeoff_no_fee", "eq", True), ("sword_disengaged_after_landing", "eq", True),
        ("sword_standing_mana_change", "eq", 0),
    )},
}
