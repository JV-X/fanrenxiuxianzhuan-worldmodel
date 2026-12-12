"""从同一份服务回包观察洞府边界、支撑断裂和基础移动。"""


def _step(request, *actions, ticks=1):
    return request(op="step", ticks=ticks, actions=list(actions))["snapshot"]


def _repeat(request, action, count):
    for _ in range(count):
        snapshot = _step(request, action)
    return snapshot


def _motion(kind, direction=(0., 0., 0.)):
    return {"kind": kind, "target": "player", "vector": direction}


def _cave_boundary(request, inputs):
    x, y, z = inputs["corner"]
    identity = "m2:frozen-cavern"
    width, height, depth = inputs["size"]
    center = z + depth / 2
    start = {"active_radius": 0, "flat_ground": y, "position": [x - .72, y + .875, center],
             "m2_world": {"caves": {"caves": [
                 {"id": identity, "minimum": [x, y, z], "maximum": [x + width, y + height, z + depth]},
             ]}}}
    open_gate = {"kind": "open_door", "target": identity, "source": "player"}
    close_gate = dict(open_gate, kind="close_door")
    run_in = _motion("run", [1., 0., 0.])
    run_out = _motion("run", [-1., 0., 0.])
    points = [[x - .001, y + 1., center], [x, y + 1., center], [x + width / 2, y + 1., center],
              [x + width, y + 1., center], [x + width / 2, y + height, center]]

    def observe():
        return request(op="m2_state", domain="caves", positions=points)["scene"]

    def cue(snapshot, kind):
        return sum(event["kind"] == kind and event["source"] == identity for event in snapshot["events"])

    request(op="start", **start)
    initial = observe()
    collisions = 0
    for _ in range(14):
        blocked = _step(request, run_in)
        collisions += cue(blocked, "cave_door_collision")
    opened = _step(request, open_gate, open_gate, run_in)
    open_state = observe()
    entered = _repeat(request, run_in, 8)
    reclosed = _step(request, close_gate, close_gate)
    closed_state = observe()
    return_collisions = 0
    for _ in range(25):
        held_inside = _step(request, run_out)
        return_collisions += cue(held_inside, "cave_door_collision")
    request(op="teleport", position=[x - .72, y + .875, z + .5], active_radius=0)
    # 门开时，人仍会撞在门侧的岩壁上。
    _step(request, open_gate)
    missed_gate = _repeat(request, run_in, 14)
    request(op="teleport", position=[x + 150., y + .875, center], active_radius=0)
    returned = request(op="teleport", position=start["position"], active_radius=0)["snapshot"]
    offscreen_open = observe()
    doors = [entity for entity in returned["entities"] if entity["kind"] == "cave_door"]
    seam = inputs["seam"]
    request(op="start", **dict(start, position=[seam + .8, y + .875, center], m2_world={"caves": {"caves": [
        {"id": identity, "minimum": [seam, y, z], "maximum": [seam + width, y + height, z + depth]},
    ]}}))
    blocked_seam = _repeat(request, run_out, 12)
    _step(request, open_gate, run_out)
    crossed_seam = _repeat(request, run_out, 12)
    return {
        "cave_initial_closed": initial["caves"][0]["open"] is False,
        "cave_closed_blocks_with_contact": blocked["player"]["pos"][0] < x and collisions > 0,
        "cave_open_crosses_once": (cue(opened, "cave_door_open") == 1 and open_state["caves"][0]["open"]
                                  and x + .4 < entered["player"]["pos"][0] < x + width),
        "cave_close_blocks_return": (cue(reclosed, "cave_door_close") == 1 and not closed_state["caves"][0]["open"]
                                     and return_collisions > 0 and held_inside["player"]["pos"][0] >= x + .31),
        "cave_open_side_wall_still_blocks": missed_gate["player"]["pos"][0] < x and offscreen_open["caves"][0]["open"],
        "cave_membership_is_half_open": all([row["cave"] for row in scene["positions"]]
                                            == [None, identity, identity, None, None]
                                            for scene in (initial, open_state, closed_state, offscreen_open)),
        "cave_single_on_return": (len(offscreen_open["caves"]) == len(doors) == 1 and not doors[0]["solid"]),
        "cave_gate_blocks_at_chunk_boundary": (blocked_seam["player"]["pos"][0] >= seam + .319
                                               and cue(blocked_seam, "cave_door_collision") == 1
                                               and crossed_seam["player"]["pos"][0] < seam - .5),
    }


def _support_failure(request, inputs):
    x, z = inputs["anchor"]
    masses = inputs["masses"]
    stacks = []
    for index, (name, mass) in enumerate(masses.items()):
        # 所有支座成分和尺寸相同，仅上层总重量跨过木材承载上限。
        position = x + 3. * index
        stacks.extend([
            {"id": f"m2:{name}-foot", "material": "rock", "pos": [position, .5, z], "static": True},
            {"id": f"m2:{name}-beam", "material": "dry_wood", "pos": [position, 1.5, z], "mass": 30.,
             "support_parent": f"m2:{name}-foot"},
            {"id": f"m2:{name}-load", "material": "metal", "pos": [position, 2.5, z], "mass": mass,
             "support_parent": f"m2:{name}-beam"},
        ])
    before = request(op="start", flat_ground=0, active_radius=0, position=[x - 6., .875, z],
                     m2_entities=stacks)["snapshot"]
    first = _step(request)
    second = _step(request)
    later = _step(request, ticks=5)

    def entity(snapshot, name):
        return next(row for row in snapshot["entities"] if row["id"] == "m2:" + name)

    original = entity(before, "over-load")
    falling = entity(first, "over-load")
    following = entity(second, "over-load")
    failures = [event["tick"] for snap in (first, second, later) for event in snap["events"]
                if event["kind"] == "fracture" and event["source"] == "m2:over-beam"]
    stable = {label: all(entity(snap, f"{label}-beam")["integrity"] == 1.
                         and entity(snap, f"{label}-load")["pos"][1] == 2.5
                         and entity(snap, f"{label}-load")["vel"][1] == 0.
                         and entity(snap, f"{label}-load")["support_parent"] == f"m2:{label}-beam"
                         for snap in (first, second, later)) for label in ("below", "at")}
    return {
        "support_below_load_breaks_in_first_step": (original["support_parent"] == "m2:over-beam"
                                                    and falling["support_parent"] is None and falling["vel"][1] < 0.
                                                    and falling["pos"][1] < original["pos"][1]),
        "support_breaks_once": (failures == [first["tick"]] and following["support_parent"] is None
                                and following["pos"][1] < falling["pos"][1]),
        "support_neighbor_with_margin_retained": stable["below"],
        "support_at_exact_load_retained": stable["at"],
    }


def _ground_motion(request, inputs):
    x, z = inputs["anchor"]
    start = {"flat_ground": 0, "active_radius": 0, "position": [x - 1.8, .875, z]}
    roof = {"id": "m2:frozen-roof", "material": "rock", "pos": [x, 1.45, z],
            "half": [1., .15, 1.], "static": True}
    wall = {"id": "m2:frozen-wall", "material": "rock", "pos": [x, 1., z],
            "half": [.5, 1., 1.], "static": True}
    move = _motion("move", [1., 0., 0.])
    crouch = _motion("crouch", [1., 0., 0.])
    stand = _motion("stand")
    climb = _motion("climb", [1., 1., 0.])
    roll = _motion("roll", [0., 0., 1.])
    dive = _motion("dive", [0., -1., 0.])

    request(op="start", **start, m2_entities=[roof])
    blocked = _repeat(request, move, 20)["player"]
    crouched = _repeat(request, crouch, 15)["player"]
    compressed = _step(request, stand)["player"]
    request(op="teleport", position=[x - 2., crouched["pos"][1], z])
    stood = _step(request, stand)["player"]

    wall_start = dict(start, position=[x - .84, .875, z])
    request(op="start", **wall_start, m2_entities=[wall])
    climbed = _step(request, climb)["player"]
    request(op="start", **wall_start, m2_entities=[dict(wall, solid=False)])
    without_grip = _step(request, climb)["player"]
    request(op="start", **wall_start, m2_entities=[wall])
    rolling = _step(request, crouch, climb, roll)["player"]
    request(op="start", **dict(start, position=[x, 2., z]))
    aired = _step(request, roll)["player"]
    request(op="start", **start)
    dry = _step(request, dive)["player"]
    sea = {"flat_ground": -145., "active_radius": 0, "position": inputs["dive_start"], "m2_world": {"geography": True}}
    request(op="start", **sea)
    drift = _step(request, ticks=6)["player"]
    request(op="start", **sea)
    submerged = _repeat(request, dive, 6)["player"]
    return {
        "posture_crouch_passes_only_with_clearance": (blocked["pos"][0] < x - 1.3 and crouched["pos"][0] > x - 1.
                                                      and abs(crouched["pos"][1] - crouched["half"][1]) < .001),
        "posture_low_roof_blocks_standing": (compressed["stance"] == "crouching"
                                             and compressed["pos"][1] + compressed["half"][1] < 1.3),
        "posture_stands_in_clear_space": stood["stance"] == "ground" and stood["half"][1] == .875,
        "posture_climb_needs_real_grip": (climbed["stance"] == "climbing" and climbed["pos"][1] > .92
                                         and without_grip["stance"] == "ground" and without_grip["pos"][1] == .875),
        "posture_roll_once_on_support": (rolling["stance"] == "rolling" and rolling["vel"][2] > 3.
                                          and abs(rolling["vel"][1]) < .001),
        "posture_roll_rejected_in_air": aired["stance"] == "airborne" and aired["pos"][1] < 2.,
        "posture_dive_requires_water": (dry["stance"] == "ground" and dry["pos"][1] == .875
                                        and submerged["stance"] == "swimming" and submerged["pos"][1] < drift["pos"][1] - .12),
    }


SCENARIOS = {
    "cave_boundary": _cave_boundary,
    "support_failure": _support_failure,
    "ground_motion": _ground_motion,
}

COMPLETE_RULE_CRITERIA = {
    "R01-11": {"cave_boundary": tuple((metric, "eq", True) for metric in (
        "cave_initial_closed", "cave_closed_blocks_with_contact", "cave_open_crosses_once", "cave_close_blocks_return",
        "cave_open_side_wall_still_blocks", "cave_membership_is_half_open", "cave_single_on_return",
        "cave_gate_blocks_at_chunk_boundary",
    ))},
    "R03-14": {"support_failure": tuple((metric, "eq", True) for metric in (
        "support_below_load_breaks_in_first_step", "support_breaks_once", "support_neighbor_with_margin_retained",
        "support_at_exact_load_retained",
    ))},
    "R08-05": {"ground_motion": tuple((metric, "eq", True) for metric in (
        "posture_crouch_passes_only_with_clearance", "posture_low_roof_blocks_standing", "posture_stands_in_clear_space",
        "posture_climb_needs_real_grip", "posture_roll_once_on_support", "posture_roll_rejected_in_air",
        "posture_dive_requires_water",
    ))},
}
