"""从真实局地天气、世界时钟与离屏回算观察星海。"""

import json
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory


def _advance(request, ticks):
    frame = None
    while ticks > 0:
        batch = min(ticks, 240)
        frame = request(op="step", ticks=batch)["snapshot"]
        ticks -= batch
    return frame


def _read(request, *positions):
    sky = request(op="m2_environment", positions=list(positions))
    air = request(op="local_ambient", positions=list(positions))
    if sky["tick"] != air["tick"]:
        raise ValueError("星象与天气采样不在同一世界步")
    return [{**reading, **field} for reading, field in zip(air["ambient"], sky["field"], strict=True)]


def _travel(request, position):
    return request(op="teleport", position=position)["snapshot"]


def _sky_cycle(request, inputs):
    start, sea, east, away = (inputs[key] for key in ("start", "sea", "east", "away"))
    request(op="start", **sea)
    first, = _read(request, sea["position"])
    departed_instant = _travel(request, east)
    same_tick_east, = _read(request, east)
    came_back = _travel(request, sea["position"])
    same_tick_west, = _read(request, sea["position"])
    _advance(request, inputs["sea_steps"])
    present_end, = _read(request, sea["position"])
    request(op="start", **sea)
    left_for_time = _travel(request, away)
    offscreen = _advance(request, inputs["sea_steps"])
    back_from_time = _travel(request, sea["position"])
    return_end, = _read(request, sea["position"])

    request(op="start", **start)
    phase_before = _read(request, start["position"])[0]["star_phase"]
    _advance(request, inputs["wrap_steps"])
    phase_after = _read(request, start["position"])[0]["star_phase"]
    _travel(request, inputs["weather_station"])
    low, high = inputs["weather_probes"]
    clear, = _read(request, high)
    weather = {"kind": "weather", "vector": [1, 0, 0], "duration": inputs["moisture_steps"]}
    calm = {"kind": "wind", "vector": [.05, 0, 0]}
    request(op="step", ticks=inputs["wet_sample_steps"], actions=[weather, calm])
    rain_without_fog, = _read(request, high)
    wet_end = inputs["moisture_steps"] + inputs["drying_steps"]
    _advance(request, wet_end - inputs["wet_sample_steps"])
    no_fog, residual_fog = _read(request, low, high)
    _advance(request, inputs["day_steps"] - wet_end - inputs["wrap_steps"])
    daylight, = _read(request, high)
    return {
        "star_moves_east_at_one_world_tick": departed_instant["tick"] == came_back["tick"] == 0
        and .0005 < (same_tick_east["star_phase"] - first["star_phase"]) % 1 < .02
        and first["star_phase"] == same_tick_west["star_phase"],
        "star_uses_one_turn_and_wraps": .99 < phase_before < 1 and 0 <= phase_after < .01
        and .00001 < (phase_after - phase_before) % 1 < .001,
        "star_revisit_keeps_world_phase": came_back["current_chunk"] not in departed_instant["active_chunks"]
        and came_back["current_chunk"] not in left_for_time["active_chunks"]
        and came_back["current_chunk"] not in offscreen["active_chunks"]
        and back_from_time["tick"] == inputs["sea_steps"]
        and abs(present_end["star_phase"] - return_end["star_phase"]) < 1e-10
        and abs(first["star_phase"] - return_end["star_phase"]) > .001,
        "star_rain_attenuates_clear_view": clear["rain"] == clear["fog"] == 0
        and rain_without_fog["rain"] > .4 and rain_without_fog["fog"] == 0
        and 0 <= rain_without_fog["star_visibility"] < .5 < clear["star_visibility"] <= 1,
        "star_fog_attenuates_without_rain": no_fog["rain"] == residual_fog["rain"] == 0
        and no_fog["star_phase"] == residual_fog["star_phase"] and no_fog["roof"] == residual_fog["roof"] == 0
        and residual_fog["fog"] > no_fog["fog"] + .05
        and residual_fog["star_visibility"] < no_fog["star_visibility"] - .05,
        "star_visibility_zero_by_day": daylight["star_visibility"] == 0,
    }


def _storm_path(request, inputs, mode):
    start, points, storm, weaker = (inputs[key] for key in ("start", "points", "storm", "weaker"))
    settings = {"storms": [] if mode == "control" else [storm, weaker]}
    request(op="start", **start, m2_world={"sea_weather": settings})
    depart = _advance(request, 1)
    origin, target = depart["current_chunk"], inputs["away"]
    elapsed = inputs["half_steps"]
    verified = True
    if mode in ("away", "split"):
        leave = _travel(request, target)
        verified &= origin not in leave["active_chunks"]
        if mode == "away":
            with TemporaryDirectory() as folder:
                path = Path(folder, "sea.json")
                request(op="save", path=str(path))
                data = json.loads(path.read_text(encoding="utf-8"))
                verified &= any(coord == origin and record["tick"] == depart["tick"]
                                for coord, record in data["records"]["offscreen"])
                restored = request(op="load", path=str(path))["snapshot"]
                verified &= origin not in restored["active_chunks"] and restored["tick"] == depart["tick"]
        halfway = _advance(request, elapsed)
        verified &= origin not in halfway["active_chunks"]
        if mode == "split":
            midway = _travel(request, start["position"])
            left_again = _travel(request, target)
            verified &= origin in midway["active_chunks"] and origin not in left_again["active_chunks"]
            verified &= midway["tick"] == left_again["tick"] == halfway["tick"]
        final_away = _advance(request, elapsed)
        returned = _travel(request, start["position"])
        verified &= origin not in final_away["active_chunks"] and origin in returned["active_chunks"]
        verified &= returned["tick"] == final_away["tick"] == 2 * elapsed + 1
        return _read(request, *points), verified

    if mode == "control":
        _advance(request, 2 * elapsed)
        return _read(request, *points)
    _advance(request, storm["start_tick"] - 2)
    before = _read(request, *points)
    _advance(request, 1)
    opens = _read(request, *points)
    _advance(request, weaker["start_tick"] - storm["start_tick"] - 1)
    before_overlap = _read(request, *points)
    _advance(request, 1)
    after_overlap = _read(request, *points)
    _advance(request, 2 * elapsed + 1 - weaker["start_tick"])
    active = _read(request, *points)
    _advance(request, 1)
    expiry = _read(request, *points)
    return before, opens, before_overlap, after_overlap, active, expiry


def _sea_storm(request, inputs):
    before, opens, before_overlap, after_overlap, active, expiry = _storm_path(request, inputs, "stay")
    control = _storm_path(request, inputs, "control")
    away, away_verified = _storm_path(request, inputs, "away")
    split, split_verified = _storm_path(request, inputs, "split")
    heart, inner, near_edge, edge, outside = active

    def weather_error(first, second):
        keys = "rain", "storm", "humidity", "fog", "star_phase", "sea_storm_intensity"
        return max(dist(first["wind"], second["wind"]), *(abs(first[key] - second[key]) for key in keys))

    return {
        "sea_storm_has_half_open_window": all(sample["rain"] == sample["storm"] == sample["sea_storm_intensity"] == 0
                                              for sample in (*before, *expiry))
        and opens[0]["sea_storm_intensity"] == inputs["storm"]["peak"] and opens[0]["rain"] > .5
        and heart["sea_storm_intensity"] == opens[0]["sea_storm_intensity"],
        "sea_storm_bounded_and_zero_at_edge": 0 < near_edge["sea_storm_intensity"] < inner["sea_storm_intensity"]
        < heart["sea_storm_intensity"] <= 1 and edge["sea_storm_intensity"] == outside["sea_storm_intensity"] == 0,
        "sea_storm_overlap_increases_only_the_weaker_area":
        before_overlap[0]["sea_storm_intensity"] == after_overlap[0]["sea_storm_intensity"]
        and before_overlap[2]["rain"] + .1 < after_overlap[2]["rain"]
        and before_overlap[2]["sea_storm_intensity"] + .1 < after_overlap[2]["sea_storm_intensity"],
        "sea_storm_changes_actual_rain_and_wind": 0 < near_edge["rain"] < inner["rain"] < heart["rain"] <= 1
        and dist(heart["wind"], control[0]["wind"]) > 8 and dist(near_edge["wind"], control[2]["wind"]) > .03
        and edge["rain"] == outside["rain"] == control[3]["rain"] == control[4]["rain"] == 0
        and dist(edge["wind"], control[3]["wind"]) < 1e-6 and dist(outside["wind"], control[4]["wind"]) < 1e-6
        and heart["humidity"] > control[0]["humidity"] + .02,
        "sea_storm_three_routes_really_unload": away_verified and split_verified,
        "sea_storm_same_time_replay_error": max(weather_error(first, second)
                                                for path in (away, split) for first, second in zip(active, path, strict=True)),
    }


SCENARIOS = {"sea_sky_cycle": _sky_cycle, "sea_local_storm": _sea_storm}

COMPLETE_RULE_CRITERIA = {
    "R02-10": {"sea_sky_cycle": (
        ("star_moves_east_at_one_world_tick", "eq", True),
        ("star_uses_one_turn_and_wraps", "eq", True),
        ("star_revisit_keeps_world_phase", "eq", True),
        ("star_rain_attenuates_clear_view", "eq", True),
        ("star_fog_attenuates_without_rain", "eq", True),
        ("star_visibility_zero_by_day", "eq", True),
    )},
    "R02-11": {"sea_local_storm": (
        ("sea_storm_has_half_open_window", "eq", True),
        ("sea_storm_bounded_and_zero_at_edge", "eq", True),
        ("sea_storm_overlap_increases_only_the_weaker_area", "eq", True),
        ("sea_storm_changes_actual_rain_and_wind", "eq", True),
        ("sea_storm_three_routes_really_unload", "eq", True),
        ("sea_storm_same_time_replay_error", "lt", 1e-6),
    )},
}
