"""通过服务观察几何水面光路、遮挡和潜泳换道。"""

from math import dist, hypot

from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELL_M, chunk_at


def _query(request, target, observer=None):
    probes = {} if observer is None else {"observer": observer}
    return request(op="m2_water_optics", target=target, **probes)["optics"]


def _surface_channel(row):
    return row["channel"] == "water_surface" and row["projected"] is not None


def _bounded(rows):
    return all(0 <= row["reflectance"] <= 1 and 0 <= row["transmittance"] <= 1
               and row["reflectance"] + row["transmittance"] <= 1 for row in rows)


def _shift(point, amount):
    return [value + delta for value, delta in zip(point, amount, strict=True)]


def _incidence(request, inputs):
    request(op="start", **inputs["start"])
    rows = [_query(request, sample["target"], sample["observer"]) for sample in inputs["samples"]]
    normal, intermediate, grazing = rows
    return {
        "optics_three_crossings": all(_surface_channel(row) for row in rows),
        "optics_share_bounds": _bounded(rows),
        "optics_normal_reflectance": normal["reflectance"],
        "optics_grazing_reflectance": grazing["reflectance"],
        "optics_grazing_transmission_positive": grazing["transmittance"],
        "optics_shares_follow_angle": (
            normal["cos_incidence"] > intermediate["cos_incidence"] > grazing["cos_incidence"]
            and normal["reflectance"] < intermediate["reflectance"] < grazing["reflectance"]
            and normal["transmittance"] > intermediate["transmittance"] > grazing["transmittance"]
        ),
    }


def _projection(request, inputs):
    request(op="start", **inputs["start"])
    near, steep = inputs["direct_observer"], inputs["angled_observer"]
    target = inputs["target"]
    direct, refracted, returned = (
        _query(request, target, near), _query(request, target, steep), _query(request, steep, target),
    )
    hit, reverse_hit = refracted["surface_hit"], returned["surface_hit"]
    straight = _shift(steep, [(end - start) * (-steep[1] / (target[1] - steep[1]))
                              for start, end in zip(steep, target, strict=True)])
    if any(row["projected"] is None for row in (direct, refracted, returned)):
        return {"optics_three_projections": False}
    observer_distance, target_distance = dist(steep, hit), dist(target, hit)
    sine_air = hypot(hit[0] - steep[0], hit[2] - steep[2]) / observer_distance
    sine_water = hypot(hit[0] - target[0], hit[2] - target[2]) / target_distance
    return {
        "optics_three_projections": all(_surface_channel(row) for row in (direct, refracted, returned)),
        "optics_projection_delta": refracted["projected"][1] - direct["projected"][1],
        "optics_apparent_depth_inside_water": target[1] < direct["projected"][1] < refracted["projected"][1] < 0,
        "optics_apparent_target_bearing": refracted["projected"][::2] == target[::2],
        "optics_apparent_along_view_ray": abs(refracted["projected"][1] -
                                              (-steep[1]) * sine_water * target_distance / (sine_air * observer_distance)),
        "optics_interface_differs_from_straight": dist(hit, straight),
        "optics_reciprocal_surface": dist(hit, reverse_hit),
        "optics_reciprocal_energy": abs(refracted["reflectance"] - returned["reflectance"]),
        "optics_snell_error": abs(sine_air - 1.333 * sine_water),
        "optics_media_reversed": [refracted["observer_medium"], refracted["target_medium"],
                                   returned["observer_medium"], returned["target_medium"]] == ["air", "water", "water", "air"],
    }


def _obstruction(request, inputs):
    start = inputs["start"]
    target, offset_target = inputs["target"], inputs["bypass_target"]
    baffle = {"id": "m2:optical-baffle", "material": "rock", "static": True, **inputs["baffle"]}
    request(op="start", **start)
    clear = _query(request, target)
    request(op="start", **start, m2_entities=[baffle])
    blocked, bypassed = _query(request, target), _query(request, offset_target)

    def formation(channels):
        screen = {"position": baffle["pos"], "half": inputs["screen_half"],
                  "channels": channels, "active": True, "energy": 20}
        scene = {**start["m2_world"], "relics": {"formations": {"m2:light-screen": screen}}}
        request(op="start", **dict(start, m2_world=scene))
        return _query(request, target)

    dark = formation({"visible": 1.})
    dim = formation({"visible": inputs["opacity"]})
    spirit = formation({"spirit": 1., "physical": 1.})
    return {
        "optics_rock_blocks_bent_ray": blocked["channel"] == "blocked" and _surface_channel(clear),
        "optics_bypass_keeps_transmission": bypassed["transmittance"],
        "optics_blocked_projects_nothing": all(ray["projected"] is None for ray in (blocked, dark)),
        "optics_blocked_energy": sum(ray["transmittance"] + ray["reflectance"] for ray in (blocked, dark)),
        "optics_visible_formation_blocks": dark["channel"] == "blocked",
        "optics_only_visible_formation_attenuates": _surface_channel(dim) and spirit == clear,
        "optics_partial_visible_loss_error": abs(dim["transmittance"] + dim["reflectance"] - (1. - inputs["opacity"])),
        "optics_obstruction_shares_bounded": _bounded((clear, blocked, bypassed, dark, dim, spirit)),
    }


def _swim_transition(request, inputs):
    start = request(op="start", **inputs["start"])["snapshot"]
    upper, lower = inputs["upper"], inputs["lower"]

    def read(target):
        return request(op="m2_water_optics", target=target)

    def move(direction, steps):
        action = {"kind": "move", "target": "player", "vector": [0., direction, 0.]}
        return [request(op="step", actions=[action])["snapshot"] for _ in range(steps)][-1]

    below_up, below_down = read(upper), read(lower)
    above = move(1., inputs["ascent_steps"])
    above_up, above_down = read(upper), read(lower)
    under_again = move(-1., inputs["descent_steps"])
    back_up, back_down = read(upper), read(lower)
    return {
        "optics_real_player_crosses_both_ways": start["player"]["pos"][1] < 0. < above["player"]["pos"][1]
            and under_again["player"]["pos"][1] < 0.,
        "optics_upward_channel_changes_with_medium": [row["optics"]["channel"] for row in (below_up, above_up, back_up)]
            == ["water_surface", "air_direct", "water_surface"],
        "optics_downward_channel_changes_with_medium": [row["optics"]["channel"] for row in (below_down, above_down, back_down)]
            == ["water_direct", "water_surface", "water_direct"],
        "optics_air_projection_true_position": above_up["optics"]["projected"] == upper
            and above_up["optics"]["transmittance"] == 1. and above_up["optics"]["reflectance"] == 0.,
        "optics_query_reads_without_advancing": all(up["tick"] == down["tick"] == frame["tick"]
            for up, down, frame in ((below_up, below_down, start), (above_up, above_down, above),
                                    (back_up, back_down, under_again)))
            and request(op="snapshot")["snapshot"] == under_again,
    }


def _local_water(request, inputs):
    x, z = inputs["river_cell"]
    cx, cz = chunk_at(x, z)
    request(op="start", active_radius=0, position=[x, inputs["start_y"], z])
    data = request(op="chunk_surface", coord=[cx, cz])["chunk"]
    col = int((x - cx * CHUNK_SIZE_M) // SURFACE_CELL_M)
    row = int((z - cz * CHUNK_SIZE_M) // SURFACE_CELL_M)
    bed = sum(data["height"][row + dz][col + dx] for dx in range(2) for dz in range(2)) / 4
    depth = data["water_depth"][row][col]
    level, observed_depth = bed + depth, depth * inputs["depth_fraction"]
    observer, target = [x, level + 2., z], [x, level - observed_depth, z]
    view = _query(request, target, observer)
    buried = _query(request, [x, bed - .01, z], observer)
    at_waterline = _query(request, [x, level, z], observer)

    coast = inputs["dry_control"]
    request(op="start", active_radius=0, position=coast, m2_world={"geography": True}, flat_ground=2.)
    dry = _query(request, _shift(coast, [2, -1, 0]))
    return {
        "optics_real_river_depth": depth,
        "optics_uses_local_river_waterline": _surface_channel(view) and abs(view["surface_hit"][1] - level) < 1e-8,
        "optics_river_normal_projection": _surface_channel(view)
            and abs(view["projected"][1] - (level - observed_depth / 1.333)) < 1e-8,
        "optics_river_bed_blocks": buried["channel"] == "blocked" and buried["projected"] is None,
        "optics_waterline_belongs_to_air": at_waterline["channel"] == "air_direct",
        "optics_dry_ground_over_ocean_is_air": dry["channel"] == "air_direct" and dry["surface_hit"] is None,
    }


SCENARIOS = {
    "optics_incidence": _incidence,
    "optics_projection": _projection,
    "optics_obstruction": _obstruction,
    "optics_swim_transition": _swim_transition,
    "optics_local_water": _local_water,
}

COMPLETE_RULE_CRITERIA = {
    "R06-12": {
        "optics_incidence": (
            ("optics_three_crossings", "eq", True), ("optics_share_bounds", "eq", True),
            ("optics_normal_reflectance", "ge", .02), ("optics_normal_reflectance", "le", .021),
            ("optics_grazing_reflectance", "gt", .75), ("optics_grazing_transmission_positive", "gt", 0.),
            ("optics_shares_follow_angle", "eq", True),
        ),
        "optics_projection": (
            ("optics_three_projections", "eq", True), ("optics_projection_delta", "gt", .3),
            ("optics_apparent_depth_inside_water", "eq", True), ("optics_apparent_target_bearing", "eq", True),
            ("optics_apparent_along_view_ray", "le", 1e-8),
            ("optics_interface_differs_from_straight", "gt", .5),
            ("optics_reciprocal_surface", "le", 1e-8), ("optics_reciprocal_energy", "le", 1e-8),
            ("optics_snell_error", "le", 1e-8), ("optics_media_reversed", "eq", True),
        ),
        "optics_obstruction": (
            ("optics_rock_blocks_bent_ray", "eq", True), ("optics_bypass_keeps_transmission", "gt", .9),
            ("optics_blocked_projects_nothing", "eq", True), ("optics_blocked_energy", "eq", 0.),
            ("optics_visible_formation_blocks", "eq", True), ("optics_only_visible_formation_attenuates", "eq", True),
            ("optics_partial_visible_loss_error", "le", 1e-8), ("optics_obstruction_shares_bounded", "eq", True),
        ),
        "optics_swim_transition": (
            ("optics_real_player_crosses_both_ways", "eq", True),
            ("optics_upward_channel_changes_with_medium", "eq", True),
            ("optics_downward_channel_changes_with_medium", "eq", True),
            ("optics_air_projection_true_position", "eq", True), ("optics_query_reads_without_advancing", "eq", True),
        ),
        "optics_local_water": (
            ("optics_real_river_depth", "gt", .8), ("optics_uses_local_river_waterline", "eq", True),
            ("optics_river_normal_projection", "eq", True), ("optics_river_bed_blocks", "eq", True),
            ("optics_waterline_belongs_to_air", "eq", True), ("optics_dry_ground_over_ocean_is_air", "eq", True),
        ),
    },
}
