"""用世界步和信号查询验证阵讯传播、幻阵阵盘与遮挡通道。"""

from math import isclose

from worldmodel.exams.m2_cases_relics import (
    _PLAYER, _action, _entity, _event, _identity, _register, _relics, _saved_snapshot, _step,
)


def _signals(request, **fields):
    return request(op="m2_state", domain="signals", **fields)["scene"]


def _set(formation, enabled=True):
    return _action("set_formation", formation=formation, enabled=enabled)


def _channel_values(scene):
    return [tuple(path[key] for key in ("physical", "visible", "spirit"))
            for path in scene.get("formation_paths", ())]


def _formation_pulse(request, inputs):
    start, eye = inputs["start"], inputs["eye"]
    opened = _set(eye)
    closed = _set(eye, False)
    source, near, far = inputs["regions"]
    expected_offsets = inputs["arrival_offsets"]
    cues = ("light_column", "rune_tone", "shockwave")

    def pulses(frame):
        return [event for event in frame["events"] if event["kind"] == "formation_pulse"]

    request(op="start", **start)
    _register(request, source)
    quiet = _signals(request).get("formation_pulses")
    fired = _step(request, opened, opened, closed, opened)
    source_events = pulses(fired)
    start_tick = fired["tick"]
    reading = request(op="teleport", position=start["position"], active_radius=2)["snapshot"]
    loaded_regions = reading["active_chunks"]
    receipts, first_visible, extra_events = {}, {}, []
    for offset in range(inputs["observe_ticks"] + 1):
        if offset:
            frame = _step(request)
            extra_events.extend(pulses(frame))
        view = _signals(request).get("formation_pulses", [])
        for notice in view:
            key = (tuple(notice["region"]), notice["cue"])
            first_visible.setdefault(key, start_tick + offset)
            receipts.setdefault(key, notice)
    ended = _signals(request).get("formation_pulses")
    unspent = _relics(request)["formations"][eye]["energy"]
    reopened = _step(request, closed, opened)
    second_events = pulses(reopened)
    away = request(op="teleport", position=inputs["near_position"], active_radius=0)["snapshot"]
    before_arrival = _signals(request).get("formation_pulses")
    restored = _saved_snapshot(request)
    arrival = _step(request, ticks=expected_offsets[1][2])
    after_restore = _signals(request).get("formation_pulses", [])
    replayed = request(op="snapshot")["snapshot"]
    _step(request, ticks=inputs["observe_ticks"])
    after_expiry = _signals(request).get("formation_pulses")
    pulse_id = source_events[0]["target"] if source_events else None
    relay_id = second_events[0]["target"] if second_events else None
    source_budget = start["m2_world"]["relics"]["formations"][eye]["signal_energy"]
    return {
        "formation_pulse_requires_open_and_emits_once": quiet == [] and len(source_events) == 1
        and not extra_events and source_events[0]["source"] == eye and source_events[0]["tick"] == start_tick
        and source_events[0]["strength"] == source_budget and pulse_id is not None
        and len(second_events) == 1 and relay_id != pulse_id,
        "formation_pulse_has_observed_distance_delays": all(
            [first_visible.get((tuple(region), cue)) for cue in cues] == [
                start_tick + offset for offset in offsets
            ] for region, offsets in zip((source, near, far), expected_offsets, strict=True)
        ) and all(first_visible[key] == row["arrival_tick"] and row["source_tick"] == start_tick
                  and row["event_id"] == pulse_id for key, row in receipts.items()),
        "formation_pulse_partitions_energy_over_every_receiver": len(loaded_regions) == 25
        and len(receipts) == len(loaded_regions) * len(cues)
        and all(row["energy"] > 0 for row in receipts.values())
        and isclose(sum(row["energy"] for row in receipts.values()), source_budget)
        and all(receipts[tuple(source), cue]["energy"] > receipts[tuple(near), cue]["energy"]
                > receipts[tuple(far), cue]["energy"] for cue in cues),
        "formation_pulse_survives_reload_and_source_unload": away["active_chunks"] == restored["active_chunks"] == [near]
        and source not in restored["active_chunks"] and before_arrival == []
        and restored["tick"] == reopened["tick"]
        and any(row["event_id"] == relay_id and row["region"] == near and row["cue"] == "shockwave"
                and row["arrival_tick"] == arrival["tick"] for row in after_restore)
        and not pulses(arrival) and not pulses(replayed),
        "formation_pulse_expires_without_feeding_the_formation": ended == after_expiry == []
        and unspent == start["m2_world"]["relics"]["formations"][eye]["energy"] - inputs["observe_ticks"]
        and _relics(request)["formations"][eye]["energy"] < unspent,
    }


def _qianyin_formation(request, inputs):
    start, eye, region = (inputs[key] for key in ("start", "eye", "region"))
    disc, spare, stone, rival = (inputs[key] for key in ("disc", "spare", "stone", "rival"))
    opened, closed = _set(eye), _set(eye, False)

    def sample():
        return _signals(request, formation_paths=inputs["paths"])

    def transfer(to, label):
        return _event("transfer_item", disc, label, holder=to)

    def formation():
        return _relics(request)["formations"][eye]

    def front(scene):
        return scene.get("formation_fronts", {}).get(eye)

    def illusions(scene):
        return scene.get("formation_illusions", {})

    request(op="start", **start)
    _register(request, region, actors=(_PLAYER, rival), items=(disc, spare, stone))
    empty_request = _step(request, opened)
    empty_view = sample()
    feed = _action("feed_formation", formation=eye, stone=stone)
    wrong_disc = _step(request, feed, opened, events=[transfer(rival, "rival-controls-disc")])
    wrong_view = sample()
    held_wrong = _identity(request, spare)["holder"] == _PLAYER and _identity(request, disc)["holder"] == rival
    bright = _step(request, opened, events=[transfer(_PLAYER, "disc-returned")])
    bright_view = sample()
    projections = illusions(bright_view)
    projected_id = next(iter(projections), inputs["fallback_illusion"])
    at_huanglong = request(op="m2_geography", position=start["position"])["geography"]

    restored = _saved_snapshot(request)
    restored_view = sample()
    struck = _step(request, {"kind": "cast", "spell": "fire", "target": projected_id, "strength": .5})
    manually_closed = _step(request, closed)
    closed_view = sample()
    closed_state = formation()
    _step(request, opened)
    lost = _step(request, events=[transfer(rival, "disc-lost-during-operation")])
    lost_view = sample()
    lost_state = formation()
    _step(request, opened, events=[transfer(_PLAYER, "disc-recovered-after-loss")])
    depletion = _step(request, ticks=inputs["depletion_ticks"])
    drained_view = sample()
    drained_state = formation()
    used_stone = _identity(request, stone)["consumed"]
    clear, powered = [(0., 0., 0.), (1., 1., 0.)], [(0., .625, 1.), (1., 1., 0.)]

    world = start["m2_world"]
    relics = world["relics"]
    damaged_items = {**relics["items"], disc: {**relics["items"][disc], "durability": 0.}}
    damaged_world = {**world, "relics": {**relics, "items": damaged_items}}
    request(op="start", **{**start, "m2_world": damaged_world})
    _register(request, region, items=(stone,))
    no_identity = _step(request, feed, opened)["m2_results"]
    broken_disc = _step(request, opened, events=[
        _event("spawn_item", disc, "damaged-disc", region=region),
        transfer(_PLAYER, "hold-damaged-disc"),
    ])["m2_results"][0]
    damaged_view = sample()

    return {
        "qianyin_is_at_huanglong_defense": any(row["id"] == "huanglong-defense"
                                                for row in at_huanglong["landmarks"]),
        "qianyin_requires_correct_registered_disc_and_power": (
            not empty_request["m2_results"][0]["applied"] and wrong_disc["m2_results"][0]["energy"] == 20
            and not wrong_disc["m2_results"][1]["applied"] and held_wrong and bright["m2_results"][0]["applied"]
            and used_stone and no_identity[0]["energy"] == 20 and not no_identity[1]["applied"]
            and not broken_disc["applied"] and _identity(request, disc)["holder"] == _PLAYER
            and all(not front(view) and not illusions(view) for view in (empty_view, wrong_view, damaged_view))
        ),
        "qianyin_writes_front_and_separate_illusion": (
            front(bright_view) == {"position": inputs["formation_position"], "region": region,
                                   "channels": {"physical": 0., "visible": .625, "spirit": 1.},
                                   "disc": disc}
            and len(projections) == 1 and projections[projected_id]["formation"] == eye
            and projections[projected_id]["position"] == inputs["formation_position"]
            and _channel_values(bright_view) == powered
        ),
        "qianyin_illusion_has_no_entity_identity_or_hitbox": (
            all(projected_id not in {row["id"] for row in frame["entities"]} for frame in (bright, restored, struck))
            and projected_id not in bright_view["entities"]
            and not request(op="m2_identity", ok=False, identity=projected_id)["ok"]
            and not struck["m2_results"][0]["applied"] and struck["m2_results"][0]["reason"] == "invalid_target"
            and struck["cultivation"]["mana"] == bright["cultivation"]["mana"]
        ),
        "qianyin_restores_only_powered_signal_and_preserves_real_geometry": (
            bright["tick"] == restored["tick"] and front(restored_view) == front(bright_view)
            and illusions(restored_view) == projections
            and manually_closed["m2_results"][0]["applied"] and not closed_state["active"] and closed_state["energy"] > 0
            and all(not front(view) and not illusions(view) and _channel_values(view) == clear
                    for view in (closed_view, lost_view, drained_view))
        ),
        "qianyin_losing_disc_or_running_out_closes_the_front": (
            any(row["kind"] == "formation_disc_lost" and row["formation"] == eye for row in lost["m2_results"])
            and not lost_state["active"] and lost_state["energy"] == closed_state["energy"]
            and not drained_state["active"] and drained_state["energy"] == 0
            and sum(row["kind"] == "formation_depleted" and row["formation"] == eye
                    for row in depletion["m2_results"]) == 1
        ),
    }


def _formation_channels(request, inputs):
    start = inputs["start"]
    thin, veil, wall = inputs["formations"]
    target = inputs["target"]

    def path_samples():
        return _channel_values(_signals(request, formation_paths=inputs["paths"]))

    def attack():
        return {"kind": "cast", "spell": "fire", "target": target, "strength": .25}

    request(op="start", **start)
    _register(request, inputs["region"])
    before = path_samples()
    thin_on = _step(request, _set(thin))
    thin_paths = path_samples()
    overlay = _step(request, _set(veil), attack())
    overlay_paths = path_samples()
    solid_on = _step(request, _set(wall), attack())
    solid_paths = path_samples()
    closed = _step(request, _set(thin, False), _set(veil, False), _set(wall, False), attack())
    after = path_samples()
    geom = [(1., 1., 0.), (1., 1., 0.), (0., 0., 0.)]
    return {
        "formation_thin_ward_can_be_seen_through_but_stops_spirit": (
            before == [(0., 0., 0.), *geom] and thin_on["m2_results"][0]["applied"]
            and thin_paths == [(0., .25, 1.), *geom]
        ),
        "formation_occlusion_compounds_only_the_intersected_channel": (
            [row["applied"] for row in overlay["m2_results"]] == [True, True]
            and overlay_paths == [(0., .625, 1.), *geom]
            and [row["applied"] for row in solid_on["m2_results"]] == [True, False]
            and solid_on["m2_results"][1]["reason"] == "blocked" and solid_paths == [(1., .625, 1.), *geom]
            and _entity(solid_on, target)["health"] == _entity(overlay, target)["health"]
        ),
        "formation_disable_leaves_world_wall_and_ground": (
            all(row["applied"] for row in closed["m2_results"]) and after == before == [(0., 0., 0.), *geom]
            and _entity(closed, target)["health"] < _entity(solid_on, target)["health"]
        ),
    }


SCENARIOS = {
    "formation_pulse": _formation_pulse,
    "qianyin_formation": _qianyin_formation,
    "formation_channels": _formation_channels,
}

COMPLETE_RULE_CRITERIA = {
    "R04-12": {"formation_channels": (
        ("formation_thin_ward_can_be_seen_through_but_stops_spirit", "eq", True),
        ("formation_occlusion_compounds_only_the_intersected_channel", "eq", True),
        ("formation_disable_leaves_world_wall_and_ground", "eq", True),
    )},
    "R06-14": {"formation_pulse": (
        ("formation_pulse_requires_open_and_emits_once", "eq", True),
        ("formation_pulse_has_observed_distance_delays", "eq", True),
        ("formation_pulse_partitions_energy_over_every_receiver", "eq", True),
        ("formation_pulse_survives_reload_and_source_unload", "eq", True),
        ("formation_pulse_expires_without_feeding_the_formation", "eq", True),
    )},
    "R15-13": {"qianyin_formation": (
        ("qianyin_is_at_huanglong_defense", "eq", True),
        ("qianyin_requires_correct_registered_disc_and_power", "eq", True),
        ("qianyin_writes_front_and_separate_illusion", "eq", True),
        ("qianyin_illusion_has_no_entity_identity_or_hitbox", "eq", True),
        ("qianyin_restores_only_powered_signal_and_preserves_real_geometry", "eq", True),
        ("qianyin_losing_disc_or_running_out_closes_the_front", "eq", True),
    )},
}
