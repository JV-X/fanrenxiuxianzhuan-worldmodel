"""通过服务量测重复持续术法、独立来源与到期后的环境。"""

from math import isclose

from worldmodel.exams.m2_cases_life import _round_trip


def _start(request, position, base, *, mana=100, sources=(), scene=None):
    return request(op="start", flat_ground=0, active_radius=0, position=position,
                   m2_practice={"realm": 1, "mana": mana}, m2_field={"base_spirit": base, "sources": list(sources)},
                   m2_world={"magic": {}, "player_sense": {}} | (scene or {}))["snapshot"]


def _step(request, *actions, **fields):
    return request(op="step", m2_actions=list(actions), **fields)["snapshot"]


def _source(position, channel, strength, radius):
    return {"kind": channel, "position": position, "strength": strength, "radius": radius}


def _cast(identity, position, strength, radius, duration, *, channel="spirit"):
    return {"kind": "cast_field", "source_id": identity, "channel": channel, "position": position,
            "radius": radius, "strength": strength, "duration_ticks": duration}


def _sample(request, position):
    return request(op="m2_environment", positions=[position], signals=True)["field"][0]


def _casts(snapshot, *, field="events"):
    return {entry["target"]: entry for entry in snapshot[field] if entry["kind"] == "spell_field"}


def _continuous_cast_dedupe(request, inputs):
    origin, radius, duration = (inputs[key] for key in ("position", "radius", "duration"))
    first_id, second_id = "m2:timing-main-spring", "m2:timing-secondary-spring"
    base, weak, strong, other = (inputs[key] for key in ("base", "weak", "strong", "other"))
    weak_cast, strong_cast = [_cast(first_id, origin, power, radius, duration) for power in (weak, strong)]
    other_cast = _cast(second_id, origin, other, radius, duration)

    same_source_samples = []
    for commands in [(weak_cast, strong_cast, strong_cast), (strong_cast, strong_cast, weak_cast)]:
        before = _start(request, origin, base)
        result = _step(request, *commands)
        signal = _casts(result)
        same_source_samples.append(
            isclose(_sample(request, origin)["spirit"], base + strong, abs_tol=1e-12)
            and len(result["m2_results"]) == 1 and result["m2_results"][0]["applied"]
            and result["m2_results"][0]["mana_spent"] == strong * 10
            and isclose(before["cultivation"]["mana"] - result["cultivation"]["mana"], strong * 10, abs_tol=1e-12)
            and set(signal) == {first_id} and signal[first_id]["strength"] == strong
            and sum(event["kind"] == "spell_field" for event in result["events"]) == 1
        )

    before = _start(request, origin, base)
    combined = _step(request, weak_cast, other_cast, strong_cast, other_cast)
    reading = _sample(request, origin)
    signatures = _casts(combined)
    capped = (reading["spirit"] == reading["signals"]["spirit"]["strength"] == 1
              and set(signatures) == {first_id, second_id} and signatures[second_id]["strength"] == other
              and sum(event["kind"] == "spell_field" for event in combined["events"]) == 2
              and len(combined["m2_results"]) == 2 and all(row["applied"] for row in combined["m2_results"])
              and isclose(before["cultivation"]["mana"] - combined["cultivation"]["mana"],
                          (strong + other) * 10, abs_tol=1e-12))

    before = _start(request, origin, base, mana=(weak + strong) * 5)
    not_applied = _step(request, weak_cast, strong_cast)
    denied, = not_applied["m2_results"]
    pressure = {"kind": "exert_spirit_pressure"}
    before_pressure = _start(request, origin, base)
    pressure_result = _step(request, pressure, pressure)
    return {
        "spell_timing_same_source_merges_before_fee": all(same_source_samples),
        "spell_timing_distinct_sources_stack_to_cap": capped,
        "spell_timing_failed_merge_has_no_fallback": (
            denied.get("reason") == "insufficient_mana" and not denied["applied"] and denied["mana_spent"] == 0
            and not _casts(not_applied) and before["cultivation"] == not_applied["cultivation"]
        ),
        "spell_timing_repeat_pressure_charged_once": (
            [row["applied"] for row in pressure_result["m2_results"]] == [True, False]
            and [row["mana_spent"] for row in pressure_result["m2_results"]] == [6, 0]
            and before_pressure["cultivation"]["mana"] - pressure_result["cultivation"]["mana"] == 6
        ),
    }


def _temporary_field_lifetimes(request, inputs):
    origin, away = inputs["position"], inputs["away"]
    radius = inputs["radius"]
    short_time, long_time = inputs["duration"]
    early_id, late_id, haze_id = "m2:cave-first-cast", "m2:cave-second-cast", "m2:cave-ghost-cast"
    base, natural_spirit, natural_ghost, early, late, haze = inputs["strengths"]
    start = _start(request, origin, base, sources=[
        _source(origin, "spirit", natural_spirit, radius), _source(origin, "ghost", natural_ghost, radius),
    ])
    baseline = _sample(request, origin)
    before = _step(request, _cast(early_id, origin, early, radius, short_time),
                   _cast(late_id, origin, late, radius, long_time),
                   _cast(haze_id, origin, haze, radius, short_time, channel="ghost"))
    overhead = _sample(request, origin)
    departed = request(op="teleport", position=away)["snapshot"]
    to_boundary = _step(request, ticks=short_time - 1)
    restored = _round_trip(request)
    first_end = _step(request)
    revisit = request(op="teleport", position=origin)["snapshot"]
    partial = _sample(request, origin)
    retry = _step(request, _cast(late_id, origin, 1., radius, long_time + 1))
    retry_field = _sample(request, origin)
    last_end = _step(request, ticks=long_time - short_time - 1)
    finished = _sample(request, origin)
    final_load = _round_trip(request)
    loaded_baseline = _sample(request, origin)
    status = request(op="m2_state", domain="magic")["scene"]
    signal_map = _casts(before)
    return {
        "spell_timing_detects_each_named_field": (
            set(signal_map) == {early_id, late_id, haze_id}
            and isclose(overhead["spirit"], min(1., base + natural_spirit + early + late), abs_tol=1e-12)
            and isclose(overhead["ghost"], min(1., natural_ghost + haze), abs_tol=1e-12)
        ),
        "spell_timing_first_end_keeps_second_field": (
            to_boundary["tick"] == before["tick"] + short_time - 1
            and set(_casts(to_boundary, field="transients")) == {early_id, late_id, haze_id}
            and first_end["tick"] == before["tick"] + short_time
            and set(_casts(first_end, field="transients")) == {late_id}
            and isclose(partial["spirit"], base + natural_spirit + late, abs_tol=1e-12)
            and partial["ghost"] == baseline["ghost"]
        ),
        "spell_timing_return_and_reload_have_no_replay": (
            start["current_chunk"] != departed["current_chunk"]
            and restored["active_chunks"] == to_boundary["active_chunks"] == departed["active_chunks"] == [departed["current_chunk"]]
            and revisit["active_chunks"] == start["active_chunks"] == [start["current_chunk"]]
            and _casts(restored, field="transients") == _casts(to_boundary, field="transients")
            and all(not _casts(frame) for frame in (restored, revisit, final_load))
        ),
        "spell_timing_active_source_retry_does_not_extend": (
            not retry["m2_results"][0]["applied"] and retry["m2_results"][0]["mana_spent"] == 0
            and retry["cultivation"] == revisit["cultivation"] and not _casts(retry)
            and retry_field["spirit"] == partial["spirit"]
        ),
        "spell_timing_final_end_restores_fixed_baseline": (
            last_end["tick"] == before["tick"] + long_time and not _casts(last_end, field="transients")
            and finished["spirit"] == loaded_baseline["spirit"] == baseline["spirit"]
            and finished["ghost"] == loaded_baseline["ghost"] == baseline["ghost"]
            and finished["signals"] == loaded_baseline["signals"] == baseline["signals"]
            and not status.get("temporary_fields")
        ),
    }


def _offscreen_field_history(request, inputs):
    origin, away = inputs["position"], inputs["away"]
    base, rain = inputs["base"], inputs["rain"]
    radius, distance = inputs["radius"], inputs["distance"]
    cycle, half_span = inputs["day_ticks"], inputs["half_span"]
    duration_short, duration_long = inputs["duration"]
    strength_short, strength_long = inputs["strength"]
    actor_id, dying_id, capped_id, plant_id, ripe_id = (
        "m2:history-meditator", "m2:history-fatal-poison", "m2:history-full-meditator",
        "m2:history-growing-herb", "m2:history-ripening-herb",
    )
    x, y, z = origin
    resources = {"plants": {
        plant_id: {"position": [x + distance, y, z], "growth_ticks": inputs["plant_growth"]},
        ripe_id: {"position": [x, y, z - distance * 2], "growth_ticks": 15, "progress": .997},
    }}
    ecology = {"creatures": [
        {"id": actor_id, "position": [x - distance, y, z], "speed": 0, "realm": 1,
         "retreating": True, "injury": .7},
        {"id": dying_id, "position": [x, y, z - distance], "speed": 0, "health": .4,
         "injury": .42, "poison": 1.},
        {"id": capped_id, "position": [x, y, z + distance * 2], "speed": 0, "realm": 1,
         "mana": 99.99, "retreating": True, "retreat_progress": .9999},
    ]}
    short = _cast("m2:history-short-spring", origin, strength_short, radius, duration_short)
    long = _cast("m2:history-long-spring", origin, strength_long, radius, duration_long)
    weather = {"kind": "weather", "vector": [rain, 0, 0], "duration": half_span * 2 + 5}
    checkpoints = [2, 3, duration_short - cycle, duration_short, duration_short + 1,
                   duration_long - cycle, duration_long, duration_long + 1, duration_long + cycle,
                   half_span + 1, half_span * 2 + 1]

    def setup(world):
        world["day_ticks"] = cycle
        world["weather"].update(rain=rain, rain_target=rain, weather_until=weather["duration"])

    def measure():
        creatures = {actor["id"]: actor for actor in request(op="m2_state", domain="ecology")["scene"]["creatures"]}
        plants = request(op="m2_state", domain="resources")["scene"]["plants"]
        return {"mana": creatures[actor_id]["mana"], "injury": creatures[actor_id]["injury"],
                "progress": creatures[actor_id]["retreat_progress"], "death": creatures[dying_id],
                "cap": (creatures[capped_id]["mana"], creatures[capped_id]["retreat_progress"]),
                "crop": plants[plant_id]["progress"], "ripe": plants[ripe_id]["progress"]}

    def route(name):
        initial = _start(request, origin, base, scene={"ecology": ecology, "resources": resources})
        _round_trip(request, configure=setup)
        first = _step(request, short, long, actions=[weather])
        previous = first["tick"]
        observations = {1: measure()}
        observed_signals = {1: set(_casts(first, field="transients"))}
        active = initial["current_chunk"]
        if name != "stay":
            left = request(op="teleport", position=away)["snapshot"]
            active = left["current_chunk"]
            assert active != initial["current_chunk"]
        streamed = True
        for target in checkpoints:
            while previous < target:
                snapshot = _step(request, ticks=min(target - previous, 240))
                previous = snapshot["tick"]
                streamed &= snapshot["active_chunks"] == [active]
            observations[target] = measure()
            observed_signals[target] = set(_casts(snapshot, field="transients"))
            if name == "split" and target == half_span + 1:
                visited = request(op="teleport", position=origin)["snapshot"]
                streamed &= visited["active_chunks"] == [initial["current_chunk"]] and visited["tick"] == target
                streamed &= measure() == observations[target]
                streamed &= request(op="teleport", position=away)["snapshot"]["active_chunks"] == [active]
        returned = request(op="teleport", position=origin)["snapshot"]
        streamed &= returned["active_chunks"] == [initial["current_chunk"]] and returned["tick"] == checkpoints[-1]
        streamed &= measure() == observations[checkpoints[-1]]
        death_before, death_at = (request(op="m2_identity", identity=dying_id, at_tick=tick)["state"] for tick in (2, 3))
        return observations, observed_signals, streamed, death_before, death_at

    routes = [route(name) for name in ("stay", "away", "split")]
    stay, signals, _, _, _ = routes[0]
    short_end, long_end = duration_short + 1, duration_long + 1
    near_fraction = 1 - distance / radius
    early_spirit = base + (strength_short + strength_long) * near_fraction
    late_spirit = base + strength_long * near_fraction
    total_spirit = (base * checkpoints[-1] + near_fraction * (
        strength_short * (duration_short - 1) + strength_long * (duration_long - 1)))

    early_growth = stay[duration_short]["crop"] - stay[duration_short - cycle]["crop"]
    late_growth = stay[duration_long]["crop"] - stay[duration_long - cycle]["crop"]
    baseline_growth = stay[duration_long + cycle]["crop"] - stay[duration_long]["crop"]

    def matches(route):
        return all(isclose(row["crop"], stay[tick]["crop"], abs_tol=1e-9)
                   and all(row[key] == stay[tick][key] for key in ("mana", "injury", "progress", "death", "cap", "ripe"))
                   for tick, row in route.items())

    return {
        "spell_history_three_routes_agree": all(streamed and matches(observations)
                                                 for observations, _, streamed, _, _ in routes),
        "spell_history_mana_reads_each_prior_field": (
            isclose(stay[2]["mana"] - stay[1]["mana"], early_spirit / 6, abs_tol=1e-12)
            and isclose(stay[short_end]["mana"] - stay[short_end - 1]["mana"], late_spirit / 6, abs_tol=1e-12)
            and isclose(stay[long_end]["mana"] - stay[long_end - 1]["mana"], base / 6, abs_tol=1e-12)
            and isclose(stay[checkpoints[-1]]["mana"], total_spirit / 6, abs_tol=1e-8)
            and isclose(stay[checkpoints[-1]]["progress"], total_spirit / 7200, abs_tol=1e-10)
            and len(signals[duration_short]) == 2 and len(signals[short_end]) == 1 and not signals[long_end]
        ),
        "spell_history_herb_uses_each_prior_field": (
            early_growth > late_growth > baseline_growth > 0
            and isclose(early_growth / late_growth, early_spirit / late_spirit, rel_tol=1e-8)
            and isclose(late_growth / baseline_growth, late_spirit / base, rel_tol=1e-8)
        ),
        "spell_history_poison_and_death_stop_recovery": (
            all(before["alive"] and not after["alive"] and before["region"] == after["region"]
                for _, _, _, before, after in routes)
            and stay[1]["death"]["injury"] < stay[2]["death"]["injury"] < stay[3]["death"]["injury"]
            and stay[3]["death"]["death_tick"] == 3 and stay[3]["death"]["health"] == 0
            and stay[3]["death"] == stay[checkpoints[-1]]["death"]
            and stay[1]["injury"] > stay[duration_short]["injury"] > stay[duration_long]["injury"]
            and stay[checkpoints[-1]]["injury"] == 0
        ),
        "spell_history_progress_and_spirit_remain_bounded": (
            all(0 <= row["crop"] <= 1 and 0 <= row["progress"] <= 1 for row in stay.values())
            and stay[checkpoints[-1]]["cap"] == (100, 1)
            and stay[checkpoints[-1]]["ripe"] == 1
        ),
    }


SCENARIOS = {
    "continuous_cast_dedupe": _continuous_cast_dedupe,
    "temporary_field_lifetimes": _temporary_field_lifetimes,
    "offscreen_field_history": _offscreen_field_history,
}

COMPLETE_RULE_CRITERIA = {
    "R10-05": {"continuous_cast_dedupe": tuple((metric, "eq", True) for metric in (
        "spell_timing_same_source_merges_before_fee", "spell_timing_distinct_sources_stack_to_cap",
        "spell_timing_failed_merge_has_no_fallback", "spell_timing_repeat_pressure_charged_once",
    ))},
    "R10-08": {"temporary_field_lifetimes": tuple((metric, "eq", True) for metric in (
        "spell_timing_detects_each_named_field", "spell_timing_first_end_keeps_second_field",
        "spell_timing_return_and_reload_have_no_replay", "spell_timing_active_source_retry_does_not_extend",
        "spell_timing_final_end_restores_fixed_baseline",
    ))},
    "R11-07": {"offscreen_field_history": tuple((metric, "eq", True) for metric in (
        "spell_history_three_routes_agree", "spell_history_mana_reads_each_prior_field",
        "spell_history_herb_uses_each_prior_field", "spell_history_poison_and_death_stop_recovery",
        "spell_history_progress_and_spirit_remain_bounded",
    ))},
}
