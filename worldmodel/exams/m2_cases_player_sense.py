"""通过游戏协议核对玩家神识、灵压、敛息的草卷场景。"""

from math import dist, isclose

from worldmodel.schema.units import DT, TICK_RATE


def _offset(position, x, z):
    return [position[0] + x, position[1], position[2] + z]


def _start(request, position, *, mana=30., entities=(), **scene):
    return request(op="start", active_radius=0, flat_ground=0, position=position,
                   m2_practice={"realm": 2, "mana": mana},
                   m2_entities=list(entities), m2_world={"player_sense": {}, **scene})["snapshot"]


def _step(request, kind=None, *, ticks=1, **payload):
    actions = [{"kind": kind, **payload}] if kind is not None else []
    return request(op="step", ticks=ticks, m2_actions=actions)["snapshot"]


def _ward(position, shielding, energy=90):
    return {"formations": {"m2:ward": {"position": position, "half": [1, 1, 1],
            "channels": {"spirit": shielding}, "active": True, "energy": energy}}}


def _player_probe(request, inputs):
    origin = inputs["position"]
    target = {"id": "m2:target", "pos": _offset(origin, 6, 0), "material": "flesh", "static": True}
    ward_position = _offset(origin, 3, 0)
    initial = _start(request, origin, entities=[target], relics=_ward(ward_position, 1., 1))
    blocked = _step(request, "probe_spirit")
    clear = _step(request, "probe_spirit")
    _start(request, origin, entities=[target], relics=_ward(ward_position, .5))
    attenuated = _step(request, "probe_spirit")["m2_results"][0]
    _start(request, origin)
    empty = _step(request, "probe_spirit")
    first, second = (frame["m2_results"][0] for frame in (blocked, clear))
    clear_clues = second["clues"]
    return {
        "probe_spends_with_empty_area": empty["m2_results"][0]["applied"]
        and empty["m2_results"][0]["clues"] == []
        and empty["cultivation"]["mana"] < initial["cultivation"]["mana"],
        "probe_same_cost_shielded_open_empty": 0 < (
            initial["cultivation"]["mana"] - blocked["cultivation"]["mana"]
        ) == (blocked["cultivation"]["mana"] - clear["cultivation"]["mana"]) == (
            initial["cultivation"]["mana"] - empty["cultivation"]["mana"]
        ),
        "probe_fully_blocked": first["applied"] and not first["clues"],
        "probe_partial_clues_only": attenuated["applied"] and len(attenuated["clues"]) == 1
        and "direction" in attenuated["clues"][0] and "position" not in attenuated["clues"][0]
        and "identity" not in attenuated["clues"][0],
        "probe_open_uses_current_target": second["applied"] and len(clear_clues) == 1
        and clear_clues[0]["identity"] == target["id"] and clear_clues[0]["position"] == target["pos"],
    }


def _player_pressure(request, inputs):
    origin = inputs["position"]
    placements = {
        "m2:weak": (6, 0, 0, 12, 0),
        "m2:near": (6, 0, 1, 12, 0),
        "m2:peer": (0, 6, 2, 0, 12),
        "m2:far": (26, 0, 1, 12, 0),
        "m2:outside": (36, 0, 1, 12, 0),
        "m2:shielded": (-6, 0, 1, -12, 0),
    }
    creatures = [
        {"id": identity, "position": _offset(origin, x, z), "realm": realm, "speed": 4.,
         "waypoints": [_offset(origin, x + travel_x, z + travel_z)]}
        for identity, (x, z, realm, travel_x, travel_z) in placements.items()
    ]

    def positions():
        return {row["id"]: row["position"] for row in
                request(op="m2_state", domain="ecology")["scene"]["creatures"]}

    # 低一阶和低两阶用独立同布局开局，以免重叠的生态角色干扰对照。
    _start(request, origin, ecology={"creatures": [creatures[0]]})
    _step(request, "exert_spirit_pressure")
    _step(request)
    weak = dist(creatures[0]["position"], positions()["m2:weak"])

    _start(request, origin, ecology={"creatures": creatures[1:]}, relics=_ward(_offset(origin, -3, 0), 1.))
    started = _step(request, "exert_spirit_pressure")
    _step(request)
    current = positions()
    travelled = {creature["id"]: dist(creature["position"], current[creature["id"]])
                 for creature in creatures[1:]}
    _step(request, ticks=TICK_RATE // 2)
    before = positions()
    _step(request)
    after = positions()
    return {
        "pressure_activated": started["m2_results"][0]["applied"],
        "pressure_weak_lower_realm_slower": 0 < weak < travelled["m2:near"] < travelled["m2:peer"],
        "pressure_attenuates_over_distance": travelled["m2:near"] < travelled["m2:far"] < travelled["m2:outside"],
        "pressure_no_same_realm_effect": isclose(travelled["m2:peer"], 4 * DT),
        "pressure_no_effect_beyond_32_metres": isclose(travelled["m2:outside"], 4 * DT),
        "pressure_full_ward_blocks_effect": isclose(travelled["m2:shielded"], 4 * DT),
        "pressure_expiry_restores_full_stride": isclose(dist(before["m2:near"], after["m2:near"]), 4 * DT),
    }


def _player_concealment(request, inputs):
    origin = inputs["position"]
    observers = [
        {"id": "m2:near-watcher", "position": _offset(origin, 1, 0), "realm": 2, "speed": 0.},
        {"id": "m2:far-watcher", "position": _offset(origin, 14, 0), "realm": 2, "speed": 0.},
    ]
    ecology = {"creatures": observers}
    target = {"id": "m2:target", "pos": _offset(origin, 0, 5), "material": "rock", "static": True}

    def seen(distance):
        view = request(op="m2_state", domain="ecology", creature_id=f"m2:{distance}-watcher")["perception"]
        return any(clue.get("identity") == "player" for clue in view["spirit"])

    initial = _start(request, origin, entities=[target], ecology=ecology, magic={})
    exposed = seen("near") and seen("far")
    enabled = _step(request, "set_concealment", enabled=True)
    hidden = seen("near") and not seen("far")
    maintained = _step(request)
    windup = _step(request, "begin_cast", spell="fire", target=target["id"], strength=1.)
    hidden_in_windup = not seen("far")
    release = _step(request, ticks=2)
    released = seen("far")
    _step(request, ticks=TICK_RATE)
    resumed = not seen("far")

    _start(request, origin, mana=DT, ecology=ecology)
    _step(request, "set_concealment", enabled=True)
    no_reserve_hidden = not seen("far")
    depleted = _step(request)
    return {
        "concealment_shortens_identification_distance": exposed and hidden,
        "concealment_consumes_and_maintains": initial["cultivation"]["mana"]
        > enabled["cultivation"]["mana"] > maintained["cultivation"]["mana"],
        "concealment_held_during_windup": windup["m2_results"][0]["phase"] == "windup" and hidden_in_windup,
        "concealment_released_spell_exposes": release["m2_results"][0]["phase"] == "released" and released,
        "concealment_returns_after_attack": resumed,
        "concealment_loss_of_mana_restores_aura": no_reserve_hidden and seen("far")
        and depleted["cultivation"]["mana"] == 0,
    }


SCENARIOS = {"player_probe": _player_probe, "player_pressure": _player_pressure,
             "player_concealment": _player_concealment}

COMPLETE_RULE_CRITERIA = {
    "R08-13": {"player_probe": (
        ("probe_open_uses_current_target", "eq", True), ("probe_partial_clues_only", "eq", True),
        ("probe_fully_blocked", "eq", True), ("probe_same_cost_shielded_open_empty", "eq", True),
        ("probe_spends_with_empty_area", "eq", True),
    )},
    "R14-03": {"player_pressure": (
        ("pressure_activated", "eq", True), ("pressure_weak_lower_realm_slower", "eq", True),
        ("pressure_attenuates_over_distance", "eq", True), ("pressure_no_same_realm_effect", "eq", True),
        ("pressure_no_effect_beyond_32_metres", "eq", True), ("pressure_full_ward_blocks_effect", "eq", True),
        ("pressure_expiry_restores_full_stride", "eq", True),
    )},
    "R14-06": {"player_concealment": (
        ("concealment_shortens_identification_distance", "eq", True), ("concealment_consumes_and_maintains", "eq", True),
        ("concealment_held_during_windup", "eq", True), ("concealment_released_spell_exposes", "eq", True),
        ("concealment_returns_after_attack", "eq", True), ("concealment_loss_of_mana_restores_aura", "eq", True),
    )},
}
