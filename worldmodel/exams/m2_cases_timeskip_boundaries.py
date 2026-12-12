"""经由世界服务对照在场、一次离开和分两次回访。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.exams.m2_cases_wet_seam import WET_SEAM_CRITERIA
from worldmodel.schema.units import TICK_RATE, chunk_at


_HALF_TICKS = 300 * TICK_RATE


def _step(request, ticks):
    while ticks > 0:
        count = min(ticks, 240)
        snapshot = request(op="step", ticks=count)["snapshot"]
        ticks -= count
    return snapshot


def _routes(request, inputs, begin, observe, *, midpoint_actions=()):
    home = inputs["start"]["position"]
    away = inputs["away"]
    home_chunk = list(chunk_at(home[0], home[2]))
    away_chunk = list(chunk_at(away[0], away[2]))
    streaming = home_chunk != away_chunk
    results = {}

    for mode in ("present", "away", "split"):
        supplied = begin()
        start = request(op="step")["snapshot"]
        streaming &= start["active_chunks"] == [home_chunk]
        if mode != "present":
            departure = request(op="teleport", position=away)["snapshot"]
            streaming &= departure["active_chunks"] == [away_chunk] and departure["tick"] == start["tick"]
        middle = _step(request, _HALF_TICKS)
        streaming &= middle["tick"] == start["tick"] + _HALF_TICKS
        if mode == "split":
            middle = request(op="teleport", position=home)["snapshot"]
            streaming &= middle["active_chunks"] == [home_chunk]
        if mode != "away":
            middle_value = observe(middle, home_chunk, checkpoint=True)
        else:
            middle_value = None
        if mode == "split":
            second_departure = request(op="teleport", position=away)["snapshot"]
            streaming &= second_departure["active_chunks"] == [away_chunk] and second_departure["tick"] == middle["tick"]
        request(op="step", actions=list(midpoint_actions))
        end = _step(request, _HALF_TICKS - 1)
        if mode != "present":
            streaming &= end["active_chunks"] == [away_chunk]
            end = request(op="teleport", position=home)["snapshot"]
        streaming &= end["active_chunks"] == [home_chunk] and end["tick"] == start["tick"] + 2 * _HALF_TICKS
        results[mode] = supplied, middle_value, observe(end, home_chunk, checkpoint=False)
    return results, streaming


def _cold_pond(request, inputs):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "pond.json"

        def begin():
            request(op="start", **inputs["start"])
            request(op="save", path=str(path))
            data = json.loads(path.read_bytes())
            pond, = data["world"]["chunks"]
            pond.update(
                base_temp=inputs["base_temp"],
                temp=inputs["base_temp"],
                water_temp=inputs["water_temp"],
                water_flow=0,
                ice=[
                    [inputs["initial_ice"] if depth >= inputs["minimum_depth"] else 0 for depth in row]
                    for row in pond["water_depth"]
                ],
            )
            path.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
            request(op="load", path=str(path), active_radius=0)
            return max(max(row) for row in pond["ice"])

        def observe(_snapshot, coord, *, checkpoint):
            ice = request(op="chunk_surface", coord=coord)["chunk"]["ice"]
            return tuple(depth for row in ice for depth in row)

        routes, streamed = _routes(request, inputs, begin, observe)

    initial, midpoint, present = routes["present"]
    away = routes["away"][2]
    split = routes["split"][2]
    return {
        "pond_streamed_full_600_seconds": streamed,
        "pond_freezes_then_melts": 0 < initial < max(present) < max(midpoint),
        "pond_away_ice_absolute_error_m": max(abs(value - reference) for value, reference in zip(away, present, strict=True)),
        "pond_split_ice_absolute_error_m": max(abs(value - reference) for value, reference in zip(split, present, strict=True)),
    }


def _burn_events(request, inputs):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "burn.json"

        def begin():
            request(op="start", **inputs["start"])

        def observe(snapshot, _coord, *, checkpoint):
            if checkpoint:
                return None
            request(op="save", path=str(path))
            events = json.loads(path.read_bytes())["records"]["events"]
            edges = tuple(sorted(
                (event["tick"], event["kind"], event["source"], event["target"])
                for event in events
                if event["kind"] in {"ignition", "extinguish", "burnout", "fracture"}
            ))
            return edges, {entity["id"] for entity in snapshot["entities"]}

        routes, streamed = _routes(request, inputs, begin, observe, midpoint_actions=inputs["midpoint_actions"])

    present_events, present_entities = routes["present"][2]
    away_events, away_entities = routes["away"][2]
    split_events, split_entities = routes["split"][2]
    target = inputs["fuel_id"]
    rock = inputs["rock_id"]
    fracture = [tick for tick, kind, source, target_id in present_events
                if kind == "fracture" and source == target_id == rock]
    ignition = [tick for tick, kind, source, target_id in present_events
                if kind == "ignition" and source == target_id == target]
    burnout = [tick for tick, kind, source, target_id in present_events
               if kind == "burnout" and source == target_id == target]
    genuine_events = (
        len(fracture) == len(ignition) == len(burnout) == 1
        and fracture[0] <= 1 + _HALF_TICKS < ignition[0] < burnout[0]
    )
    fragment_ids = {f"{rock}:debris:{index}" for index in range(3)}
    return {
        "burn_streamed_full_600_seconds": streamed,
        "burn_reference_ignition_burnout_and_fracture": genuine_events,
        "burn_once_event_identities_and_ticks": present_events == away_events,
        "burn_split_event_identities_and_ticks": present_events == split_events,
        "burn_fragment_identities_preserved": (
            fragment_ids <= present_entities and present_entities == away_entities == split_entities
        ),
    }


def _ventilation(request, inputs):
    chamber, fuel, tender = (inputs[name] for name in ("chamber", "fuel", "tender"))
    home, away = inputs["start"]["position"], inputs["away"]
    home_chunk = list(chunk_at(home[0], home[2]))
    away_chunk = list(chunk_at(away[0], away[2]))
    hold_steps = inputs["hold_steps"]

    def read(frame):
        entities = {entity["id"]: entity for entity in frame["entities"]}
        wood = entities[fuel]
        return entities[chamber]["sealed"], wood["burning"], wood["fire_intensity"], wood["fuel"]

    def gate(kind, source=tender):
        return request(op="step", actions=[{"kind": kind, "target": chamber, "source": source}])["snapshot"]

    def travel(position):
        return request(op="teleport", position=position)["snapshot"]

    with TemporaryDirectory() as directory:
        path = Path(directory) / "ventilation.json"

        def trial(mode, *, opener=tender, chamber_fields=None):
            start = inputs["start"]
            if chamber_fields is not None:
                start = start | {"m2_entities": [
                    entity | chamber_fields if entity["id"] == chamber else entity for entity in start["m2_entities"]
                ]}
            request(op="start", **start)
            first = request(op="step")["snapshot"]
            streamed = first["active_chunks"] == [home_chunk]
            if mode != "present":
                streamed &= travel(away)["active_chunks"] == [away_chunk]
            close = gate("close_door")
            before_open = _step(request, hold_steps)
            if mode == "split":
                before_open = travel(home)
                streamed &= before_open["active_chunks"] == [home_chunk]
                departure = travel(away)
                request(op="save", path=str(path))
                loaded = request(op="load", path=str(path), active_radius=0)["snapshot"]
                streamed &= departure["active_chunks"] == loaded["active_chunks"] == [away_chunk]
                streamed &= departure["tick"] == loaded["tick"] == before_open["tick"]
            opened = gate("open_door", opener)
            end = _step(request, hold_steps)
            if mode != "present":
                streamed &= end["active_chunks"] == [away_chunk]
                end = travel(home)
            streamed &= end["active_chunks"] == [home_chunk] and end["tick"] == opened["tick"] + hold_steps
            request(op="save", path=str(path))
            events = json.loads(path.read_bytes())["records"]["events"]
            keys = tuple(sorted(
                (event["tick"], event["kind"], event["source"], event["target"])
                for event in events if chamber in (event["source"], event["target"])
                or fuel in (event["source"], event["target"])
            ))
            return {
                "initial": read(first),
                "close": read(close) if mode == "present" else None,
                "before_open": read(before_open) if mode != "away" else None,
                "opened": read(opened) if mode == "present" else None,
                "end": read(end),
                "key_ticks": (close["tick"], opened["tick"]),
                "keys": keys,
                "streamed": streamed,
            }

        present = trial("present")
        away_trial = trial("away")
        split = trial("split")
        blocked = trial("present", opener="player")
        ordinary = trial("present", chamber_fields={"kind": "container", "sealed": True})

    _, initially_burning, _, initial_fuel = present["initial"]
    sealed = (True, False, 0., initial_fuel)
    opened_sealed, burning, flame, fuel_left = present["end"]
    close_tick, open_tick = present["key_ticks"]
    expected = tuple(sorted((
        (close_tick, "extinguish", fuel, fuel),
        (close_tick, "ventilation_close", chamber, tender),
        (open_tick, "ignition", fuel, fuel),
        (open_tick, "ventilation_open", chamber, tender),
    )))
    return {
        "oxygen_close_douses_fire_and_keeps_fuel": initially_burning and present["close"] == present["before_open"] == sealed,
        "oxygen_reopen_reignites_fuel": (
            present["before_open"] == sealed and present["opened"][:2] == (False, True)
            and not opened_sealed and burning and flame > 0 and 0 < fuel_left < initial_fuel
        ),
        "oxygen_distant_actor_cannot_restore_air": blocked["end"] == sealed
        and blocked["keys"] == tuple(key for key in expected if key[0] == close_tick),
        "oxygen_ordinary_container_keeps_legacy_behavior": (
            ordinary["end"][:2] == (True, True) and ordinary["end"][3] < fuel_left and ordinary["keys"] == ()
        ),
        "oxygen_replay_preserves_switch_and_fire_event_identities": all(
            trial["streamed"] and trial["key_ticks"] == (close_tick, open_tick)
            and trial["keys"] == expected and trial["end"] == present["end"]
            for trial in (present, away_trial, split)
        ) and split["before_open"] == sealed,
    }


SCENARIOS = {
    "timeskip_cold_pond": _cold_pond,
    "timeskip_burn_events": _burn_events,
    "timeskip_ventilation": _ventilation,
}
COMPLETE_RULE_CRITERIA = {"R11-08": {
    "timeskip_cold_pond": (
        ("pond_streamed_full_600_seconds", "eq", True),
        ("pond_freezes_then_melts", "eq", True),
        ("pond_away_ice_absolute_error_m", "le", .01),
        ("pond_split_ice_absolute_error_m", "le", .01),
    ),
    "timeskip_burn_events": tuple((name, "eq", True) for name in (
        "burn_streamed_full_600_seconds", "burn_reference_ignition_burnout_and_fracture",
        "burn_once_event_identities_and_ticks", "burn_split_event_identities_and_ticks",
        "burn_fragment_identities_preserved",
    )),
    "timeskip_ventilation": tuple((name, "eq", True) for name in (
        "oxygen_close_douses_fire_and_keeps_fuel", "oxygen_reopen_reignites_fuel",
        "oxygen_distant_actor_cannot_restore_air", "oxygen_ordinary_container_keeps_legacy_behavior",
        "oxygen_replay_preserves_switch_and_fire_event_identities",
    )),
    **WET_SEAM_CRITERIA,
}}
