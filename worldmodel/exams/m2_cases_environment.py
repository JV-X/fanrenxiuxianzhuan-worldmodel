"""借助服务协议观察 M2 草卷的地理、天气和异种场。"""

import json
from math import fsum, hypot
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.schema.units import AIR_CELL_M, SURFACE_CELL_M, SURFACE_CELLS, chunk_at


_BIOMES = {
    "pine-valley", "yue-town", "forbidden-swamp", "ancient-battlefield", "star-sea",
    "holy-mountain", "ice-fire-palace", "nether-wastes",
}


def _offset(position, axis, distance):
    point = list(position)
    point[axis] += distance
    return point


def _geography(request, position):
    return request(op="m2_geography", position=position)["geography"]


def _environment(request, *positions):
    return request(op="m2_environment", positions=list(positions))["field"]


def _ambient(request, position):
    return request(op="local_ambient", positions=[position])["ambient"][0]


def _cells(request):
    return request(op="m2_state", domain="atmosphere")["scene"]["cells"]


def _total(cells, kind):
    return fsum(row["amount"] for row in cells if row["kind"] == kind)


def _span(cells):
    values = [row["amount"] for row in cells]
    return min(values, default=0), max(values, default=0)


def _start_atmosphere(request, start, atmosphere):
    scene = dict(start.get("m2_world", {}), atmosphere=atmosphere)
    return request(op="start", **dict(start, m2_world=scene))


def _pulse(dose, position, tick):
    return [dict(kind=kind, position=position, amount=amount, tick=tick) for kind, amount in dose.items()]


def _set_weather(rain, *, duration):
    return {"kind": "weather", "vector": [rain, 0, 0], "duration": duration}


def _set_wind(axis, speed, *, duration):
    return {"kind": "wind", "vector": _offset([0, 0, 0], axis, speed), "duration": duration}


def _seam_pairs(west, east, south, north):
    return (*zip((row[-1] for row in west), (row[0] for row in east), strict=True),
            *zip(south[-1], north[0], strict=True))


def _geography_seam(request, inputs):
    start = inputs["start"]
    request(op="start", **start)
    point, west, east, south, north = inputs["stations"]
    grids, routes = [], []
    for station in (west, east, south, north):
        before = request(op="teleport", position=station)["snapshot"]
        grids.append(request(op="chunk_data", coord=before["current_chunk"])["chunk"])
        after = request(op="teleport", position=point)["snapshot"]
        routes.append((before["current_chunk"], after, _geography(request, point)))
    samples = [_geography(request, position) for position in inputs["blend_probes"]]
    weights = [sample["biome_weights"] for sample in samples]
    blueprints = inputs["blueprints"]
    height_edges = _seam_pairs(*(grid["height"] for grid in grids))
    weight_edges = _seam_pairs(*(grid["biome_weights"] for grid in grids))
    return {
        "geo_eight_biomes": all(sample.keys() == _BIOMES for sample in weights),
        "geo_weight_minimum": min(min(sample.values()) for sample in weights),
        "geo_weight_maximum": max(max(sample.values()) for sample in weights),
        "geo_sum_error": max(abs(fsum(sample.values()) - 1) for sample in weights),
        "geo_grid_sum_error": max(abs(fsum(point) - 1) for grid in grids for row in grid["biome_weights"] for point in row),
        "geo_grid_eight_biomes": all(len(point) == 8 for pair in weight_edges for point in pair),
        "geo_interpolated": all(samples[i]["biome"] == max(sample, key=sample.get)
                                for i, sample in enumerate(weights)) and len({tuple(x.values()) for x in weights}) > 1,
        "geo_neighbor_weight_delta": max(abs(first[biome] - second[biome]) for biome in _BIOMES
                                         for first, second in ((weights[0], weights[1]), (weights[3], weights[4]))),
        "geo_blueprint_classifications": bool(blueprints) and all(
            _geography(request, position)["biome"] == biome for biome, position in blueprints.items()
        ),
        "geo_seam_height_delta": max(abs(a - b) for a, b in height_edges),
        "geo_seam_weight_delta": max(abs(a - b) for p, q in weight_edges for a, b in zip(p, q, strict=True)),
        "geo_reverse_entry": (
            len({tuple(origin) for origin, _, _ in routes}) >= 3
            and all(after["active_chunks"] == [after["current_chunk"]] and tuple(after["player"]["pos"]) == tuple(point)
                    for _, after, _ in routes)
            and all((after["base_collision_height"], sample) == (routes[0][1]["base_collision_height"], routes[0][2])
                    for _, after, sample in routes)
        ),
    }


def _wind_crossing(request, inputs):
    source, dose, first_tick = inputs["source"], inputs["dose"], inputs["first_tick"]
    start = inputs["start"]
    first_frames, inventory_error, weather = {}, [], []
    for name, sign, ward in (("north", 1, False), ("south", -1, False), ("ward", 1, True)):
        atmosphere = {
            "pulses": _pulse(dose, source, first_tick),
            "settling": {kind: [0, 0] for kind in dose},
        }
        if ward:
            atmosphere["barriers"] = [{"center": _offset(source, 2, AIR_CELL_M / 2), "half": [4, 6, 1],
                                       "attenuation": {"ghost": 1}}]
        _start_atmosphere(request, start, atmosphere)
        request(op="step", ticks=first_tick - 1, actions=[_set_wind(2, sign * 24, duration=first_tick + 5)])
        pre_release = _cells(request)
        snapshot = request(op="step")["snapshot"]
        cells = _cells(request)
        weather.append(_ambient(request, source)["wind"][2] * sign)
        target = _offset(source, 2, sign * AIR_CELL_M)
        origin_chunk, target_chunk = chunk_at(source[0], source[2]), chunk_at(target[0], target[2])
        source_x, source_z = (int(source[i] // AIR_CELL_M) for i in (0, 2))
        first_frames[name] = {
            "out": {row["kind"]: row["amount"] for row in cells if row["cell"] == [source_x, 1, source_z + sign]},
            "back": max((row["amount"] for row in cells if row["cell"] == [source_x, 1, source_z - sign]), default=0),
            "across_offscreen": (not pre_release and origin_chunk != target_chunk
                                 and snapshot["tick"] == first_tick and snapshot["active_chunks"] == [list(origin_chunk)]),
        }
        for _ in range(4):
            inventory_error.extend(abs(_total(cells, kind) - amount) for kind, amount in dose.items())
            request(op="step")
            cells = _cells(request)
    north, south, warded = (first_frames[name] for name in ("north", "south", "ward"))
    return {
        "wind_north_miasma": north["out"].get("miasma", 0),
        "wind_north_ghost": north["out"].get("ghost", 0),
        "wind_south_miasma": south["out"].get("miasma", 0),
        "wind_south_ghost": south["out"].get("ghost", 0),
        "wind_upwind_max": max(north["back"], south["back"]),
        "wind_inventory_error": max(inventory_error),
        "wind_offscreen_flux": north["across_offscreen"],
        "wind_requested_direction": min(weather),
        "wind_ghost_behind_ward": warded["out"].get("ghost", 0),
        "wind_miasma_behind_ward": warded["out"].get("miasma", 0),
    }


def _air_ridge(request, inputs):
    start, origin, dose = (inputs[key] for key in ("start", "origin", "dose"))
    tick, ridge_height = inputs["first_tick"], inputs["ridge_height"]
    origin_high = _offset(origin, 1, 38)
    receiver, receiver_high = (_offset(point, 0, AIR_CELL_M) for point in (origin, origin_high))
    atmosphere = {"pulses": _pulse(dose, origin, tick) + _pulse(dose, origin_high, tick),
                  "settling": {kind: [0, 0] for kind in dose}}
    readings, winds, heights = [], [], []
    for modified in (False, True):
        _start_atmosphere(request, start, atmosphere)
        cx, cz = chunk_at(origin[0], origin[2])
        edge_column = (int(origin[0]) + AIR_CELL_M // 2) // SURFACE_CELL_M % SURFACE_CELLS
        if modified:
            # 使用真实存档提供有明确定义的山脊，随后从同一个服务读回并步进。
            with TemporaryDirectory() as directory:
                path = Path(directory, "ridge.json")
                request(op="save", path=str(path))
                saved = json.loads(path.read_text(encoding="utf-8"))
                chunk, = saved["world"]["chunks"]
                chunk["height"] = [[ridge_height if col == edge_column else start["flat_ground"]
                                    for col in range(SURFACE_CELLS + 1)] for _ in range(SURFACE_CELLS + 1)]
                path.write_text(json.dumps(saved, allow_nan=False), encoding="utf-8")
                request(op="load", path=str(path), active_radius=0)
        heights.append(request(op="chunk_surface", coord=[cx, cz])["chunk"]["height"][0][edge_column])
        request(op="step", ticks=tick, actions=[_set_wind(0, 24, duration=tick + 2)])
        readings.append(_environment(request, receiver, receiver_high))
        winds.append(_ambient(request, origin)["wind"][0])
    (near_open, high_open), (near_ridge, high_ridge) = readings
    return {
        "ridge_actual_height_gain": heights[1] - heights[0],
        "ridge_open_surface_arrival": min(near_open[kind] for kind in dose),
        "ridge_blocked_surface_arrival": max(near_ridge[kind] for kind in dose),
        "ridge_open_upper_arrival": min(high_open[kind] for kind in dose),
        "ridge_clear_upper_arrival": min(high_ridge[kind] for kind in dose),
        "ridge_low_wind_still_crosses": min(winds),
    }


def _rain_settling(request, inputs):
    start, source, dose = (inputs[key] for key in ("start", "source", "dose"))
    first_tick, last_tick = inputs["first_tick"], inputs["last_tick"]
    initial_cell = [int(source[0] // AIR_CELL_M), 1, int(source[2] // AIR_CELL_M)]
    totals, rain, clean, before_rows = [], [], [], []
    for wet in (0, 1):
        atmosphere = {"cells": [dict(kind=kind, cell=initial_cell, amount=amount) for kind, amount in dose.items()],
                      "settling": {"miasma": [.05, 1.8], "ghost": [.025, .9]}}
        _start_atmosphere(request, start, atmosphere)
        before = _cells(request)
        before_rows.append(before)
        totals.append({kind: [_total(before, kind)] for kind in dose})
        for step in range(1, last_tick + 1):
            actions = [_set_weather(wet, duration=last_tick + 1)] if step == 1 else []
            request(op="step", actions=actions)
            after = _cells(request)
            for kind in dose:
                totals[-1][kind].append(_total(after, kind))
            clean.append(_environment(request, inputs["clean"])[0])
            if step == first_tick:
                rain.append(_ambient(request, source)["rain"])
    dry, wet = totals
    drops = [prior - next_ for trial in totals for values in trial.values()
             for prior, next_ in zip(values, values[1:])]
    within_inventory = all(0 <= next_ <= prior + 1e-12 for trial in totals for values in trial.values()
                           for prior, next_ in zip(values, values[1:]))
    return {
        "rain_same_initial_cells": before_rows[0] == before_rows[1],
        "rain_initial_dose_error": max(abs(trial[kind][0] - amount) for trial in totals for kind, amount in dose.items()),
        "rain_measured_difference": rain[1] - rain[0],
        "rain_miasma_added_loss": dry["miasma"][-1] - wet["miasma"][-1],
        "rain_ghost_added_loss": dry["ghost"][-1] - wet["ghost"][-1],
        "rain_settling_in_bounds": within_inventory and max(drops) > 0,
        "rain_clean_channel": max(row[kind] for row in clean for kind in dose),
    }


def _drive(request, kind, vector, ticks):
    actions = [{"kind": kind, "target": "player", "vector": vector}]
    return [request(op="step", actions=actions)["snapshot"]["player"] for _ in range(ticks)]


def _natural_sea(request, position, depth, ticks):
    def start(y):
        return request(op="start", position=_offset(position, 1, y), active_radius=0,
                       m2_world={"geography": True})["snapshot"]

    initial = start(depth)
    reference = _geography(request, initial["player"]["pos"])
    track = [request(op="step")["snapshot"] for _ in range(ticks)]
    first_chunk, last_chunk = initial["current_chunk"], track[-1]["current_chunk"]
    east_flow, north_flow = reference["deep_current_mps"]
    end = track[-1]["player"]
    cell_center = [((coordinate // SURFACE_CELL_M) + .5) * SURFACE_CELL_M if axis != 1 else depth
                   for axis, coordinate in enumerate(position)]
    water = request(op="teleport", position=cell_center)["snapshot"]["surface"]

    start(-.02)
    ascent = _drive(request, "move", [0, 1, 0], 2)
    air = request(op="step")["snapshot"]["player"]
    descent = _drive(request, "move", [0, -1, 0], 12)

    return {
        "sea_native_bed": initial["base_collision_height"],
        "sea_native_bed_map_error": abs(initial["base_collision_height"] - reference["seabed_m"]),
        "sea_native_waterline_error": abs(water["height"] + water["water_depth"] - reference["sea_surface_m"]),
        "sea_native_current_drift": hypot(end["pos"][0] - position[0], end["pos"][2] - position[2]),
        "sea_native_current_crosses_chunk": (
            last_chunk == [first_chunk[0] + 1, first_chunk[1]]
            and all(frame["player"]["stance"] == "swimming" and frame["collision_prefetched"]
                    and frame["player"]["vel"][0] * east_flow + frame["player"]["vel"][2] * north_flow > 0
                    for frame in track)
        ),
        "sea_native_air_then_resubmerges": (
            ascent[0]["stance"] == "swimming" and ascent[-1]["pos"][1] > 0
            and air["stance"] == "airborne" and air["pos"][1] > 0 and air["acc"][1] < 0
            and descent[0]["stance"] == "airborne" and descent[-1]["stance"] == "swimming"
            and descent[-1]["pos"][1] < -.2
        ),
    }


def _sea_water(request, inputs):
    position = inputs["position"]
    low, high = inputs["low_floor"], inputs["high_floor"]
    ticks = inputs["ticks"]

    def start(y, floor_height=low):
        return request(op="start", position=_offset(position, 1, y), flat_ground=floor_height,
                       active_radius=0, m2_world={"geography": True})["snapshot"]

    def drift(player):
        return hypot(player["pos"][0] - position[0], player["pos"][2] - position[2])

    def study(y):
        return _geography(request, _offset(position, 1, y))

    start(inputs["deep_y"])
    deep = request(op="step", ticks=ticks)["snapshot"]["player"]
    above, below = study(0), study(inputs["deep_y"])
    on_bed, under_bed = study(above["seabed_m"]), study(above["seabed_m"] - .01)
    dry = _geography(request, inputs.get("land", [-3340, -72, -1988]))
    start(inputs["air_y"])
    air = request(op="step", ticks=ticks)["snapshot"]["player"]
    start(.01)
    dive = _drive(request, "move", [0, -1, 0], 3)
    start(-.028)
    surface = _drive(request, "move", [0, 1, 0], 4)
    high_start = start(high + .876, high)
    blocked = _drive(request, "move", [0, -1, 0], ticks)[-1]
    start(low + 1)
    bottom = _drive(request, "move", [0, -1, 0], ticks)[-1]
    natural = _natural_sea(request, inputs["natural_position"], inputs["deep_y"], ticks) if "natural_position" in inputs else {}
    return {
        **natural,
        "sea_depth_minimum": min(above["sea_depth_m"], below["sea_depth_m"], dry["sea_depth_m"]),
        "sea_depth_matches_column": (above["sea_surface_m"] == 0 and above["sea_depth_m"] == -above["seabed_m"]
                                     and above["sea_depth_m"] > abs(inputs["deep_y"]) and dry["sea_depth_m"] == 0),
        "sea_current_water_only": (
            below["submerged"] and on_bed["submerged"] and hypot(*below["deep_current_mps"]) > 0
            and all(not query["submerged"] and not any(query["deep_current_mps"]) for query in (above, under_bed, dry))
        ),
        "sea_open_drift": drift(deep) if deep["stance"] == "swimming" else 0,
        "sea_air_drift": drift(air),
        "sea_airborne": air["stance"] == "airborne" and air["pos"][1] > 0,
        "sea_crossed_down": dive[0]["stance"] == "airborne" and dive[-1]["stance"] == "swimming" and dive[-1]["pos"][1] < 0,
        "sea_crossed_up": any(first["pos"][1] > 0 and first["stance"] == "swimming" and second["stance"] == "airborne"
                             and second["acc"][1] < 0 for first, second in zip(surface, surface[1:])),
        "sea_false_depth_grounded": (high_start["surface"]["height"] == high and blocked["stance"] == "ground"
                                     and abs(blocked["pos"][1] - blocked["half"][1] - high) < 1e-9 and drift(blocked) < .02),
        "sea_bed_collision_error": abs(bottom["pos"][1] - bottom["half"][1] - low),
    }


def _flight_gale(request, inputs):
    anchor, ground = inputs["position"], inputs["ground"]

    def start(altitude):
        return request(op="start", active_radius=0, position=_offset(anchor, 1, ground + altitude),
                       flat_ground=ground, m2_world={"geography": True},
                       m2_practice={"realm": 1, "mana": 90})["snapshot"]["player"]

    def climb(ticks=1):
        return _drive(request, "fly", [0, 1, 0], ticks)

    start(299.999)
    below = climb()[0]
    start(300)
    at = climb()[0]
    start(1899)
    normal = climb()[0]
    start(1998)
    middling = climb()[0]
    start(1998.9)
    soft = climb(inputs["ceiling_ticks"])
    over = start(1999.13)
    ceiling = climb(inputs["ceiling_ticks"])
    drop = _drive(request, "fly", [0, -1, 0], 20)[-1]
    climbed_again = next((player for player in climb(75) if player["vel"][1] > .2), None)
    clamp_player = ceiling[0]
    return {
        "gale_threshold_x_velocity_gain": at["vel"][0] - below["vel"][0],
        "gale_normal_rise": normal["vel"][1],
        "gale_soft_less_lift": 0 < soft[0]["vel"][1] < middling["vel"][1] < normal["vel"][1],
        "gale_ceiling_height": max(player["pos"][1] + player["half"][1] - ground for player in ceiling),
        "gale_clamped_from_above": (over["pos"][1] + over["half"][1] > ground + 2000
                                     and abs(clamp_player["pos"][1] + clamp_player["half"][1] - ground - 2000) < 1e-9),
        "gale_descent_recovered": (drop["pos"][1] < clamp_player["pos"][1] - 1
                                    and climbed_again is not None and climbed_again["stance"] == "flying"),
    }


def _landmark_gate(request, inputs):
    start, left, right = (inputs[key] for key in ("start", "left", "right"))
    request(op="start", **start)
    expected, gate = inputs["landmark"], inputs["gate"]
    entrance = [gate[0], gate[2]]
    gate_chunk = list(chunk_at(*entrance))
    parts, tile_grids = [], []
    for tile in inputs["tiles"]:
        active = request(op="teleport", position=tile["station"])["snapshot"]
        chunk = request(op="chunk_data", coord=active["current_chunk"])["chunk"]
        tile_grids.append(chunk["height"])
        matching = [part for part in chunk["landmarks"] if part["id"] == expected]
        if len(matching) == 1:
            parts.append((active["current_chunk"], matching[0], tile["bounds"]))

    south_west, south_east, north_west, north_east = tile_grids
    height_pairs = (*_seam_pairs(south_west, south_east, south_west, north_west),
                    *_seam_pairs(north_west, north_east, south_east, north_east))
    sites, visits, approach_chunks = [], [], []
    for approach in (left, right):
        caller = request(op="teleport", position=approach)["snapshot"]
        approach_chunks.append(caller["current_chunk"])
        sites.append(next((site for site in _geography(request, approach)["landmarks"] if site["id"] == expected), None))
        arrival = request(op="teleport", position=gate)["snapshot"]
        visits.append((arrival, _geography(request, gate)["landmarks"]))
    in_gate = [site for site in visits[0][1] if site["id"] == expected]
    outside = inputs["outside"]
    outside_arrival = request(op="teleport", position=outside)["snapshot"]
    outside_chunk = request(op="chunk_data", coord=outside_arrival["current_chunk"])["chunk"]
    return {
        "landmark_same_entrance": (len(in_gate) == 1 and all(site == in_gate[0] for site in sites)
                                    and in_gate[0]["entrance_xz"] == entrance
                                    and approach_chunks[0] != approach_chunks[1]
                                    and visits[0][1] == visits[1][1]
                                    and all(snapshot["player"]["pos"] == gate and snapshot["current_chunk"] == gate_chunk
                                            for snapshot, _ in visits)),
        "landmark_expected_story_ids": len(in_gate) == 1 and in_gate[0]["story_ids"] == inputs["story_ids"],
        "landmark_absent_outside": all(
            site["id"] != expected for position in (outside, inputs["outside_same_chunk"])
            for site in _geography(request, position)["landmarks"]
        ),
        "landmark_footprint_crops_match": (len({tuple(coord) for coord, _, _ in parts}) == 4
                                          and all(part["bounds_xz"] == bounds for _, part, bounds in parts)),
        "landmark_exact_entrance_owner": ([coord for coord, part, _ in parts if part["owns_entrance"]] == [gate_chunk]
                                          and all((part["entrance_xz"], part["story_ids"]) == (
                                              (entrance, inputs["story_ids"]) if coord == gate_chunk else (None, [])
                                          ) for coord, part, _ in parts)),
        "landmark_tile_outside_absent": all(part["id"] != expected for part in outside_chunk["landmarks"]),
        "landmark_four_tile_seam_delta": max(abs(a - b) for a, b in height_pairs),
    }


def _temperature_zones(request, inputs):
    positions = inputs["positions"]
    _start_atmosphere(request, inputs["start"], {"temperature_zones": inputs["zones"]})
    actual, background = {}, {}
    for label, point in positions.items():
        request(op="teleport", position=point)
        actual[label] = _environment(request, point)[0]["temperature_c"]
        background[label] = _ambient(request, point)["temp"]
    return {
        "temperature_cold_bias_error": abs(actual["cold"] - background["cold"] - inputs["cold_bias"]),
        "temperature_hot_bias_error": abs(actual["hot"] - background["hot"] - inputs["hot_bias"]),
        "temperature_colder_clamp": actual["colder"],
        "temperature_hotter_clamp": actual["hotter"],
        "temperature_outside_error": max(abs(actual[label] - background[label]) for label in ("west", "east", "above")),
        "temperature_clamped_ordering": actual["colder"] < actual["cold"] < actual["west"] < actual["hot"] < actual["hotter"],
    }


def _miasma_swamp(request, inputs):
    start, source = inputs["start"], inputs["source"]
    release, end, last = (inputs[key] for key in ("release_tick", "end_tick", "last_tick"))
    readings, moisture, limits = [], [], []
    strength = inputs["strength"]
    for rain, dose in ((0, strength), (1, strength), (1, strength / 2)):
        atmosphere = {"sources": [dict(kind="miasma", position=source, strength=dose,
                                       start_tick=release, end_tick=end)],
                      "settling": {"miasma": [.35, 0]}}
        _start_atmosphere(request, start, atmosphere)
        readings.append([])
        request(op="step", ticks=release - 1, actions=[_set_weather(rain, duration=last + 1)])
        for _ in range(release, last + 1):
            frame = request(op="step")["snapshot"]
            cells = _cells(request)
            if frame["tick"] == release:
                moisture.append(_ambient(request, source)["humidity"])
            readings[-1].append(_total(cells, "miasma"))
            limits.extend(_span(cells))
    dry, wet, weaker = readings
    end_index = end - release - 1
    max_growth_after_stop = max(b - a for run in readings for a, b in zip(run[end_index:], run[end_index + 1:]))
    return {
        "swamp_biome_verified": _geography(request, source)["biome"] == "forbidden-swamp",
        "swamp_wetter": moisture[1] - moisture[0],
        "swamp_dry_emitted": dry[0],
        "swamp_wetter_accumulation": wet[end_index] - dry[end_index],
        "swamp_strength_effect": wet[end_index] - weaker[end_index],
        "swamp_minimum_cell": min(limits),
        "swamp_maximum_cell": max(limits),
        "swamp_after_source_max_growth": max_growth_after_stop,
        "swamp_after_source_loss": min(run[end_index] - run[-1] for run in readings),
    }


def _independent_haze(request, inputs):
    start, origin, dose = (inputs[key] for key in ("start", "origin", "dose"))
    first_tick, last_tick = inputs["first_tick"], inputs["last_tick"]
    receiver = _offset(origin, 0, AIR_CELL_M)
    ward = {"center": _offset(origin, 0, AIR_CELL_M / 2), "half": [1, 6, 4]}
    ward_readings = {}
    for blocked in ("yin_soul", "yao"):
        _start_atmosphere(request, start, {"pulses": _pulse(dose, origin, first_tick),
                                          "barriers": [dict(ward, attenuation={blocked: 1})]})
        request(op="step", ticks=first_tick, actions=[_set_wind(0, 24, duration=last_tick + 1)])
        ward_readings[blocked] = _environment(request, receiver)[0]

    wall = {
        "id": "m2:haze-wall", "kind": "wall", "material": "rock", "static": True,
        "pos": ward["center"], "half": [1, 10, 16],
    }
    behind_wall = dict(start, m2_entities=[*start["m2_entities"], wall])
    _start_atmosphere(request, behind_wall, {})
    request(op="step", ticks=first_tick, actions=[_set_wind(0, 24, duration=last_tick + 1)])
    wall_upwind, wall_downwind = _environment(request, origin, receiver)

    fire_id = inputs["fire_id"]
    final = []
    for clear in (False, True):
        _start_atmosphere(request, start, {"pulses": _pulse(dose, origin, 1)})
        request(op="step", ticks=first_tick)
        smoky, before_cells = _environment(request, origin)[0], _cells(request)
        actions = ([{"kind": "water", "target": fire_id, "position": origin, "amount": 15},
                    _set_weather(1, duration=last_tick + 1)] if clear else [])
        snapshot = request(op="step", ticks=last_tick - first_tick, actions=actions)["snapshot"]
        after, cells = _environment(request, origin)[0], _cells(request)
        burning = next(entity["burning"] for entity in snapshot["entities"] if entity["id"] == fire_id)
        final.append((burning, after))
    (still_burning, control), (burning_after_cleanup, clean) = final
    return {
        "haze_smoke_present": smoky["smoke"],
        "haze_yin_present": smoky["yin_soul"],
        "haze_yao_present": smoky["yao"],
        "haze_yin_stopped_by_own_ward": ward_readings["yin_soul"]["yin_soul"],
        "haze_yao_passes_yin_ward": ward_readings["yin_soul"]["yao"],
        "haze_yao_stopped_by_own_ward": ward_readings["yao"]["yao"],
        "haze_yin_passes_yao_ward": ward_readings["yao"]["yin_soul"],
        "haze_smoke_crosses_spirit_wards": min(sample["smoke"] for sample in ward_readings.values()),
        "haze_smoke_wall_source_still_active": wall_upwind["smoke"],
        "haze_smoke_behind_wall": wall_downwind["smoke"],
        "haze_fire_extinguished": still_burning and not burning_after_cleanup,
        "haze_smoke_after_extinguishing": clean["smoke"],
        "haze_smoke_reduction": control["smoke"] - clean["smoke"],
        "haze_yin_after_cleanup": clean["yin_soul"],
        "haze_yao_after_cleanup": clean["yao"],
        "haze_gas_inventory_error_after_cleanup": max(abs(_total(cells, kind) - _total(before_cells, kind)) for kind in dose),
    }


SCENARIOS = {
    "environment_seam": _geography_seam,
    "environment_wind": _wind_crossing,
    "environment_ridge": _air_ridge,
    "environment_rain": _rain_settling,
    "environment_sea": _sea_water,
    "environment_gale": _flight_gale,
    "environment_landmark": _landmark_gate,
    "environment_temperature": _temperature_zones,
    "environment_swamp": _miasma_swamp,
    "environment_haze": _independent_haze,
}

COMPLETE_RULE_CRITERIA = {
    "R01-09": {"environment_seam": (
        ("geo_eight_biomes", "eq", True), ("geo_weight_minimum", "ge", 0), ("geo_weight_maximum", "le", 1),
        ("geo_sum_error", "lt", 1e-9), ("geo_grid_sum_error", "lt", 1e-9), ("geo_grid_eight_biomes", "eq", True),
        ("geo_interpolated", "eq", True), ("geo_neighbor_weight_delta", "lt", 1e-5),
        ("geo_blueprint_classifications", "eq", True),
        ("geo_seam_height_delta", "lt", .01), ("geo_seam_weight_delta", "lt", 1e-9),
        ("geo_reverse_entry", "eq", True),
    )},
    "R01-12": {"environment_sea": (
        ("sea_depth_minimum", "ge", 0), ("sea_depth_matches_column", "eq", True),
        ("sea_current_water_only", "eq", True), ("sea_open_drift", "gt", .1), ("sea_air_drift", "lt", .02),
        ("sea_airborne", "eq", True), ("sea_crossed_down", "eq", True), ("sea_crossed_up", "eq", True),
        ("sea_false_depth_grounded", "eq", True), ("sea_bed_collision_error", "lt", .01),
        ("sea_native_bed", "lt", -75), ("sea_native_bed_map_error", "lt", .01),
        ("sea_native_waterline_error", "lt", .1), ("sea_native_current_drift", "gt", .1),
        ("sea_native_current_crosses_chunk", "eq", True), ("sea_native_air_then_resubmerges", "eq", True),
    )},
    "R01-13": {"environment_gale": (
        ("gale_threshold_x_velocity_gain", "gt", .01), ("gale_normal_rise", "gt", .3),
        ("gale_soft_less_lift", "eq", True), ("gale_ceiling_height", "le", 2000),
        ("gale_clamped_from_above", "eq", True), ("gale_descent_recovered", "eq", True),
    )},
    "R01-14": {"environment_landmark": (
        ("landmark_same_entrance", "eq", True), ("landmark_expected_story_ids", "eq", True),
        ("landmark_absent_outside", "eq", True), ("landmark_footprint_crops_match", "eq", True),
        ("landmark_exact_entrance_owner", "eq", True), ("landmark_tile_outside_absent", "eq", True),
        ("landmark_four_tile_seam_delta", "lt", .01),
    )},
    "R02-12": {"environment_temperature": (
        ("temperature_cold_bias_error", "lt", 1e-9), ("temperature_hot_bias_error", "lt", 1e-9),
        ("temperature_colder_clamp", "eq", -100), ("temperature_hotter_clamp", "eq", 1200),
        ("temperature_outside_error", "lt", 1e-9), ("temperature_clamped_ordering", "eq", True),
    )},
    "R02-13": {"environment_swamp": (
        ("swamp_biome_verified", "eq", True), ("swamp_wetter", "gt", .005), ("swamp_dry_emitted", "gt", 0),
        ("swamp_wetter_accumulation", "gt", .001), ("swamp_strength_effect", "gt", .02),
        ("swamp_minimum_cell", "ge", 0), ("swamp_maximum_cell", "le", 1),
        ("swamp_after_source_max_growth", "le", 1e-12), ("swamp_after_source_loss", "gt", .005),
    )},
    "R06-08": {
        "environment_wind": (
            ("wind_requested_direction", "gt", 1), ("wind_offscreen_flux", "eq", True),
            ("wind_north_miasma", "gt", .01), ("wind_north_ghost", "gt", .01),
            ("wind_south_miasma", "gt", .01), ("wind_south_ghost", "gt", .01), ("wind_upwind_max", "eq", 0),
            ("wind_inventory_error", "lt", 1e-12), ("wind_ghost_behind_ward", "eq", 0),
            ("wind_miasma_behind_ward", "gt", .01),
        ),
        "environment_ridge": (
            ("ridge_actual_height_gain", "gt", 10), ("ridge_open_surface_arrival", "gt", .01),
            ("ridge_blocked_surface_arrival", "eq", 0), ("ridge_open_upper_arrival", "gt", .01),
            ("ridge_clear_upper_arrival", "gt", .01), ("ridge_low_wind_still_crosses", "gt", 1),
        ),
    },
    "R06-09": {"environment_rain": (
        ("rain_same_initial_cells", "eq", True), ("rain_initial_dose_error", "lt", 1e-12),
        ("rain_measured_difference", "gt", .1), ("rain_miasma_added_loss", "gt", .005),
        ("rain_ghost_added_loss", "gt", .001), ("rain_settling_in_bounds", "eq", True),
        ("rain_clean_channel", "eq", 0),
    )},
    "R13-09": {"environment_haze": (
        ("haze_smoke_present", "gt", .1), ("haze_yin_present", "gt", .1), ("haze_yao_present", "gt", .1),
        ("haze_yin_stopped_by_own_ward", "eq", 0), ("haze_yao_passes_yin_ward", "gt", .001),
        ("haze_yao_stopped_by_own_ward", "eq", 0), ("haze_yin_passes_yao_ward", "gt", .001),
        ("haze_smoke_crosses_spirit_wards", "gt", .001), ("haze_smoke_wall_source_still_active", "gt", .1),
        ("haze_smoke_behind_wall", "lt", .0001), ("haze_fire_extinguished", "eq", True),
        ("haze_smoke_after_extinguishing", "lt", .5), ("haze_smoke_reduction", "gt", .3),
        ("haze_yin_after_cleanup", "gt", .1), ("haze_yao_after_cleanup", "gt", .1),
        ("haze_gas_inventory_error_after_cleanup", "lt", 1e-12),
    )},
}
