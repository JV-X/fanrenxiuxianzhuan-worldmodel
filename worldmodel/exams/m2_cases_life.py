"""通过模拟服务检查 M2 生物、采集及交易的可见结果。"""

import json
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.schema.units import CHUNK_SIZE_M, chunk_at


def _offset(position, distance):
    return [position[0] + distance, position[1], position[2]]


def _start(request, position, *, radius=0, **scene):
    return request(op="start", position=position, active_radius=radius, flat_ground=0,
                   m2_world=scene)["snapshot"]


def _start_resources(request, position, data, *, spirit=None, practice=None):
    options = {}
    if spirit is not None:
        options["m2_field"] = {"base_spirit": spirit}
    if practice is not None:
        options["m2_practice"] = practice
    return request(op="start", position=position, active_radius=0, flat_ground=0,
                   m2_world={"resources": data}, **options)["snapshot"]


def _step(request, ticks=1, **options):
    return request(op="step", ticks=ticks, **options)["snapshot"]


def _resource(request):
    return request(op="m2_state", domain="resources")["scene"]


def _creatures(request):
    return {row["id"]: row for row in request(op="m2_state", domain="ecology")["scene"]["creatures"]}


def _creature(name, position, **options):
    return {"id": "m2:" + name, "position": position, "speed": 0, **options}


def _action(request, kind, target, **data):
    frame = _step(request, m2_actions=[{"kind": kind, "target": target, **data}])
    result, = frame["m2_results"]
    return result, frame


def _save(request, path):
    request(op="save", path=str(path))
    return json.loads(path.read_text(encoding="utf-8"))


def _round_trip(request, *, radius=0, configure=None):
    with TemporaryDirectory() as directory:
        path = Path(directory) / "world.json"
        data = _save(request, path)
        if configure is not None:
            configure(data["world"])
            path.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")
        return request(op="load", path=str(path), active_radius=radius)["snapshot"]


def _air_value(request, kind, position):
    return request(op="m2_environment", positions=[position])["field"][0][kind]


def _still_air(world):
    world["weather"]["wind"] = [0, 0, 0]
    world["weather"]["wind_sources"] = {"source:still": [[0, 0, 0], 0]}


def _life_demonic_guard(request, inputs):
    position = inputs["position"]
    clean = _offset(position, 16)
    ecology = {"creatures": [
        _creature("open", position), _creature("protected", position, demonic_guard=.5),
        _creature("sealed", position, demonic_guard=1), _creature("clean", clean),
    ]}
    atmosphere = {"pulses": [{"kind": "demonic", "amount": 1, "position": position, "tick": 1}]}
    _start(request, _offset(position, -12), ecology=ecology, atmosphere=atmosphere)
    _round_trip(request, configure=_still_air)
    initial = _creatures(request)
    _step(request, 8)
    early = _creatures(request)
    open_air = _air_value(request, "demonic", position)
    clean_air = _air_value(request, "demonic", clean)
    _step(request, 4)
    first_damage = _creatures(request)
    _step(request, 20)
    later = _creatures(request)
    _step(request, 24)
    end = _creatures(request)
    protection = [early[f"m2:{name}"]["demonic_erosion"] for name in ("open", "protected", "sealed")]
    health = lambda rows, name: rows[f"m2:{name}"]["health"]
    return {
        "demonic_field_verified": open_air > .9 and clean_air == 0,
        "demonic_guard_before_erosion": protection[0] > protection[1] > protection[2] == 0,
        "demonic_prethreshold_health_loss": max(health(initial, name) - health(early, name)
                                               for name in ("open", "protected", "sealed", "clean")),
        "demonic_delayed_guard_damage": health(first_damage, "open") < 100
        and health(first_damage, "protected") == 100
        and health(later, "protected") < health(first_damage, "protected"),
        "demonic_damage_continues": all(health(later, name) > health(end, name) for name in ("open", "protected")),
        "demonic_unguarded_health_loss": 100 - health(end, "open"),
        "demonic_guarded_health_loss": 100 - health(end, "protected"),
        "demonic_sealed_untouched": all(
            end[f"m2:{name}"]["demonic_erosion"] == 0 and health(end, name) == 100
            for name in ("sealed", "clean")
        ),
    }


def _life_malice_exposure(request, inputs):
    position = inputs["position"]
    readings, alerts = [], []
    for dose in (0, .35, 1):
        signal = _offset(position, 4)
        ecology = {"creatures": [_creature("observer", position, realm=2), _creature("target", signal)],
                   "signals": [{"id": kind, "kind": kind, "position": signal, "strength": 1}
                               for kind in ("sound", "scent")]}
        atmosphere = {"pulses": [{"kind": "malice", "amount": dose, "position": position, "tick": 1}]}
        _start(request, _offset(position, -12), ecology=ecology, atmosphere=atmosphere)
        _round_trip(request, configure=_still_air)
        _step(request)
        view = request(op="m2_state", domain="ecology", creature_id="m2:observer")["perception"]
        readings.append({channel: view[channel][0]["direction"] for channel in ("hearing", "smell", "spirit")})
        _step(request, 35)
        alerts.append(_creatures(request)["m2:observer"]["malice_alert"])

    safe = _offset(position, 12)
    ecology = {"creatures": [_creature("walker", position, speed=3, waypoints=[safe])]}
    atmosphere = {"pulses": [{"kind": "malice", "amount": 1, "position": position, "tick": 1}]}
    _start(request, _offset(position, -12), ecology=ecology, atmosphere=atmosphere)
    _round_trip(request, configure=_still_air)
    _step(request, 24)
    exposed = _creatures(request)["m2:walker"]
    exposed_field = _air_value(request, "malice", exposed["position"])
    _step(request, 24)
    exited = _creatures(request)["m2:walker"]
    exited_field = _air_value(request, "malice", exited["position"])
    _round_trip(request)
    _step(request, 140)
    recovered = _creatures(request)["m2:walker"]
    return {
        "malice_neutral_bearings_correct": all(direction == [1, 0, 0] for direction in readings[0].values()),
        "malice_dose_bearing_order": all(
            0 < dist(readings[1][channel], expected) < dist(readings[2][channel], expected) <= 1
            for channel, expected in readings[0].items()
        ),
        "malice_alert_dose_and_cap": alerts[0] == 0 < alerts[1] < alerts[2] == 1,
        "malice_exit_and_recovery": (exposed_field > .9 and exited_field == 0
                                     and 0 == recovered["malice_alert"] < exited["malice_alert"]
                                     < 1 and exposed["malice_alert"] > 0
                                     and recovered["position"][0] > exited["position"][0] > exposed["position"][0]),
    }


def _climate(world, *, temperature=20, humidity=.8, wetness=.8, day_ticks=None):
    chunk, = world["chunks"]
    chunk.update(base_temp=temperature, base_humidity=humidity, temp=temperature,
                 humidity=humidity, soil_wetness=wetness)
    if day_ticks is not None:
        world["day_ticks"] = day_ticks


def _ambient(request, position):
    return request(op="local_ambient", positions=[position])["ambient"][0]


def _life_herb_growth(request, inputs):
    position = inputs["position"]
    results, environments = {}, {}
    trials = (
        ("good", 20, .8, 1., 1., 48),
        ("dark", 20, .8, 1., 1., 86400),
        ("dry", 20, 0., 1., 1., 48),
        ("cold", -20, .8, 1., 1., 48),
        ("spiritless", 20, .8, 0., 1., 48),
        ("unsuited", 20, .8, 1., .15, 48),
    )
    for name, temperature, wetness, spirit, suitability, day_ticks in trials:
        data = {"plants": {"m2:herb": {"position": position, "growth_ticks": 4, "site_suitability": suitability}}}
        _start_resources(request, position, data, spirit=spirit)
        _round_trip(request, configure=lambda world: _climate(
            world, temperature=temperature, wetness=wetness, day_ticks=day_ticks))
        _step(request, 16)
        mid = _resource(request)["plants"]["m2:herb"]["progress"]
        frame = _step(request, 8)
        ambient = _ambient(request, position)
        environments[name] = (ambient["light"], frame["surface"]["wetness"], ambient["temp"],
                              request(op="m2_environment", positions=[position])["field"][0]["spirit"])
        noon = _resource(request)["plants"]["m2:herb"]["progress"]
        _step(request, 10)
        end = _resource(request)["plants"]["m2:herb"]["progress"]
        results[name] = (mid, noon, end)
    good = results["good"]
    light, water, temp, spirit = environments["good"]
    return {
        "growth_measured_environment": (light > environments["dark"][0] and water > environments["dry"][1]
                                        and temp > environments["cold"][2] and spirit > environments["spiritless"][3]),
        "growth_controls_lag": all(rows[1] < good[1] for name, rows in results.items() if name != "good"),
        "growth_suitable_plant_matures": 0 < good[0] < good[1] == good[2] == 1,
        "growth_progress_in_bounds": all(0 <= mid <= noon <= end <= 1 for mid, noon, end in results.values()),
    }


def _life_herb_harvest(request, inputs):
    position = inputs["position"]
    ready, young = "m2:ready", "m2:young"
    regrow_ticks = inputs.get("regrow_ticks", 8)
    data = {"plants": {
        ready: {"position": position, "progress": 1, "regrow_ticks": regrow_ticks},
        young: {"position": position, "progress": .4},
    }}
    _start_resources(request, position, data, spirit=0)
    not_ready, _ = _action(request, "harvest_herb", young)
    harvested, frame = _action(request, "harvest_herb", ready)
    immediate = _resource(request)
    repeated, _ = _action(request, "harvest_herb", ready)
    far = _offset(position, CHUNK_SIZE_M * 2)
    away = request(op="teleport", position=far)["snapshot"]
    _step(request, regrow_ticks - 2)
    request(op="teleport", position=position)
    _round_trip(request)
    pending = _resource(request)
    _step(request)
    regenerated = _resource(request)["plants"][ready]
    stale, _ = _action(request, "harvest_herb", ready)
    current, _ = _action(request, "harvest_herb", regenerated["identity"])
    return {
        "harvest_maturity_gate": not not_ready["ok"] and harvested["ok"] and harvested["quantity"] == 1,
        "harvest_scheduled_regrowth": harvested["regrow_at"] == frame["tick"] + regrow_ticks,
        "harvest_empty_until_regrowth": not repeated["ok"] and all(
            reading["plants"][ready]["progress"] == 0
            and reading["plants"][ready]["regrow_at"] == harvested["regrow_at"]
            and reading["inventory"]["spirit_herb"] == 1
            for reading in (immediate, pending)
        ),
        "harvest_new_identity": (list(chunk_at(position[0], position[2])) not in away["active_chunks"]
                                 and regenerated["identity"] != ready and regenerated["regrow_at"] is None
                                 and not stale["ok"] and not current["ok"]),
        "harvest_total_after_retries": _resource(request)["inventory"]["spirit_herb"],
    }


def _life_ore_inventory(request, inputs):
    position = inputs["position"]
    rich, poor = "m2:rich", "m2:poor"
    data = {"veins": {
        rich: {"position": position, "stock": 7, "quality": .9, "minimum_strength": 3},
        poor: {"position": position, "stock": 7, "quality": .4, "minimum_strength": 3},
    }, "tools": {
        "m2:weak": {"strength": 2, "durability": 3},
        "m2:broken": {"strength": 7, "durability": 0},
        "m2:pick": {"strength": 7, "durability": 4},
    }}
    _start_resources(request, position, data)

    def mine(vein, tool="m2:pick"):
        return _action(request, "mine_vein", vein, tool=tool, amount=20)[0]

    def stocks():
        state = _resource(request)
        return tuple(state[key] for key in ("veins", "tools", "inventory"))

    initial = stocks()
    weak, broken = mine(rich, "m2:weak"), mine(rich, "m2:broken")
    rejected = stocks()
    lower, higher = mine(poor), mine(rich)
    leftover = stocks()
    last = mine(rich)
    exhausted = stocks()
    _round_trip(request)
    empty = mine(rich)
    return {
        "ore_rejected_tools_no_side_effect": not weak["ok"] and not broken["ok"] and rejected == initial,
        "ore_quality_yield_order": (lower["ok"] and higher["ok"] and lower["quality"] < higher["quality"]
                                    and 0 < lower["quantity"] < higher["quantity"] < initial[0][rich]["stock"]),
        "ore_depletion_persists": (last["ok"] and last["quantity"] == leftover[0][rich]["stock"]
                                   and not empty["ok"] and stocks() == exhausted and exhausted[0][rich]["stock"] == 0),
        "ore_conservation": (exhausted[2]["spirit_ore"] == lower["quantity"] + higher["quantity"] + last["quantity"]
                             == 14 - sum(row["stock"] for row in exhausted[0].values())
                             and exhausted[1]["m2:pick"]["durability"] == 1),
    }


def _life_goods_spoilage(request, inputs):
    position = inputs["position"]
    decay_ticks = inputs.get("decay_ticks", 26)
    data = {"perishables": {
        f"m2:{name}": {"position": position, "decay_ticks": decay_ticks, "sealed": sealed}
        for name, sealed in (("exposed", False), ("sealed", True))
    }}

    def samples():
        return _resource(request)["perishables"]

    temperatures, qualities, colors, humidity = {}, {}, {}, {}
    for name, heat, wet in (("cool_dry", 4, .10), ("cool_wet", 4, .9),
                            ("hot_dry", 36, .10), ("hot_wet", 36, .9)):
        _start_resources(request, position, data)
        _round_trip(request, configure=lambda world: _climate(world, temperature=heat, humidity=wet))
        _step(request, 12)
        air = _ambient(request, position)
        first = samples()
        _step(request, 8)
        second = samples()
        qualities[name] = [(row["m2:exposed"]["quality"], row["m2:sealed"]["quality"])
                           for row in (first, second)]
        colors[name] = [row["m2:exposed"]["color"] for row in (first, second)]
        temperatures[name], humidity[name] = air["temp"], air["humidity"]

    before = samples()
    far = _offset(position, CHUNK_SIZE_M * 2)
    away = request(op="teleport", position=far)["snapshot"]
    _round_trip(request)
    reloaded = samples()
    _step(request, 60)
    request(op="teleport", position=position)
    after = samples()
    exposed = "m2:exposed"
    return {
        "spoilage_temperature_and_humidity": all(
            temperatures[hot] > temperatures[cool] and qualities[hot][-1][0] < qualities[cool][-1][0]
            for hot, cool in (("hot_dry", "cool_dry"), ("hot_wet", "cool_wet"))
        ) and all(
            humidity[wet] > humidity[dry] and qualities[wet][-1][0] < qualities[dry][-1][0]
            for wet, dry in (("cool_wet", "cool_dry"), ("hot_wet", "hot_dry"))
        ),
        "spoilage_sealed_slower": all(0 <= opened < sealed < 1 for rows in qualities.values() for opened, sealed in rows),
        "spoilage_color_changes": colors["cool_dry"][-1] == "fresh" and colors["hot_wet"][-1] != "fresh"
        and after[exposed]["color"] == "spoiled",
        "spoilage_progress_and_bounds": all(0 <= rows[1][i] < rows[0][i] < 1
                                            for rows in qualities.values() for i in range(2)),
        "spoilage_no_restore": (before == reloaded and list(chunk_at(position[0], position[2])) not in away["active_chunks"]
                                and after[exposed]["quality"] == 0
                                and all(0 <= row["quality"] <= before[name]["quality"] for name, row in after.items())),
    }


def _life_pill_recovery(request, inputs):
    position = inputs["position"]
    mana, healing = "mana_pill", "healing_pill"
    practice = {"realm": 1, "mana": 96}
    data = {"inventory": {mana: 1, healing: 1}}
    _start_resources(request, position, data, practice=practice)

    def hurt(world):
        player = next(row for row in world["entities"] if row["id"] == "player")
        player["health"] = 91

    before = _round_trip(request, configure=hurt)
    first, supplemented = _action(request, "use_pill", mana)
    rejected, blocked = _action(request, "use_pill", healing)
    after_block = _resource(request)
    reloaded = _round_trip(request)
    _step(request, first["cooldown_until"] - reloaded["tick"])
    empty, retry = _action(request, "use_pill", mana)
    healed, recovered = _action(request, "use_pill", healing)
    after_healing = _resource(request)
    _start_resources(request, position, {**data, "disabled_pills": [healing]}, practice=practice)
    _round_trip(request, configure=hurt)
    disabled, unchanged = _action(request, "use_pill", healing)
    return {
        "pill_mana_capped": first["ok"] and supplemented["cultivation"]["mana"] == supplemented["cultivation"]["mana_cap"]
        and first["recovered"] == supplemented["cultivation"]["mana"] - before["cultivation"]["mana"] > 0,
        "pill_health_capped": healed["ok"] and healed["recovered"] == recovered["player"]["health"] - retry["player"]["health"] > 0
        and recovered["player"]["health"] == 100,
        "pill_cooldown_and_empty": (not rejected["ok"] and rejected["reason"] == "pill_cooldown"
                                    and blocked["player"]["health"] == before["player"]["health"]
                                    and after_block["inventory"][healing] == 1
                                    and after_block["pill_cooldown_until"] == first["cooldown_until"]
                                    and not empty["ok"] and empty["reason"] == "pill_unavailable"
                                    and retry["cultivation"]["mana"] == supplemented["cultivation"]["mana"]),
        "pill_stock_debited_once": after_block["inventory"].get(mana, 0) == 0
        and after_healing["inventory"].get(mana, 0) == after_healing["inventory"].get(healing, 0) == 0,
        "pill_disabled_unchanged": not disabled["ok"] and unchanged["player"]["health"] == before["player"]["health"]
        and _resource(request)["inventory"] == data["inventory"],
    }


def _life_furnace_window(request, inputs):
    position = inputs["position"]
    identity = "m2:furnace"
    duration = inputs.get("duration", 48)
    _start_resources(request, position, {
        "inventory": {"spirit_herb": 3},
        "furnaces": {identity: {"position": position, "temperature": 100}},
    })
    batches, timing, accounts = [], [], []
    for first_temp, second_temp in ((230, 230), (230, 100), (100, 100)):
        prior = _resource(request)
        _action(request, "set_furnace_heat", identity, temperature=first_temp)
        started, frame = _action(request, "start_alchemy", identity, recipe="mana_pill")
        duplicate, _ = _action(request, "start_alchemy", identity, recipe="mana_pill")
        _step(request, duration // 2 - 1)
        outcome, _ = _action(request, "set_furnace_heat", identity, temperature=second_temp)
        saved = _resource(request)
        _round_trip(request)
        loaded = _resource(request)
        _step(request, duration // 2 - 2)
        unfinished = _resource(request)
        last_frame = _step(request)
        final = _resource(request)
        batch = final["furnaces"][identity]["last_batch"]
        batches.append(batch)
        old_pills = prior["inventory"].get("mana_pill", 0)
        timing.append(started["ok"] and started["duration_ticks"] == duration and outcome["ok"]
                      and saved == loaded and unfinished["furnaces"][identity]["batch"] is not None
                      and unfinished["inventory"].get("mana_pill", 0) == old_pills
                      and last_frame["tick"] - frame["tick"] == duration
                      and final["furnaces"][identity]["batch"] is None)
        accounts.append(not duplicate["ok"] and started["ingredients"] == batch["ingredients"] == {"spirit_herb": 1}
                        and prior["inventory"]["spirit_herb"] - final["inventory"]["spirit_herb"] == 1
                        and final["inventory"].get("mana_pill", 0) - old_pills == batch["quantity"]
                        and batch["recipe"] == "mana_pill")
    full, partial, cold = batches
    return {
        "furnace_duration_preserved": all(timing),
        "furnace_quality_order": 1 == full["quality"] > partial["quality"] > cold["quality"] == 0,
        "furnace_failed_batch_no_result": full["quantity"] > 0 and partial["quantity"] > 0 and cold["quantity"] == 0,
        "furnace_batch_accounts": all(accounts) and _resource(request)["inventory"]["spirit_herb"] == 0,
    }


def _life_market_trade(request, inputs):
    position = inputs["position"]
    stall, item = "m2:stall", "ore"
    _start_resources(request, position, {
        "coins": 18, "inventory": {item: 3}, "markets": {
            stall: {"position": position, "coins": 30, "stock": {item: 10}, "prices": {item: 3}},
        },
    })

    def trade(side, amount, selected=item):
        return _action(request, "exchange_goods", stall, item=selected, amount=amount, side=side)[0]

    def balance():
        resources = _resource(request)
        market = resources["markets"][stall]
        return (resources["coins"], market["coins"], resources["inventory"].get(item, 0),
                market["stock"].get(item, 0), market["prices"][item], market["trades"])

    start = balance()
    failures = []
    for side, amount, selected in (("buy", 7, item), ("sell", 4, item), ("buy", 1, "unknown")):
        prior = balance()
        result = trade(side, amount, selected)
        failures.append(not result["ok"] and balance() == prior)
    buy = trade("buy", 2)
    purchased = balance()
    _round_trip(request)
    unchanged = balance()
    sell = trade("sell", 5)
    sold = balance()

    def transferred(prior, later, result, sign):
        deltas = tuple(b - a for a, b in zip(prior, later))
        return result["ok"] and result["price"] == prior[4] and result["total"] == result["price"] * result["quantity"] and (
            deltas[:4] == (-sign * result["total"], sign * result["total"],
                           sign * result["quantity"], -sign * result["quantity"])
            and later[5] == prior[5] + 1
        )

    return {
        "market_bilateral_deltas": transferred(start, purchased, buy, 1) and transferred(purchased, sold, sell, -1),
        "market_failures_unchanged": all(failures),
        "market_fills_update_price": purchased == unchanged and purchased[4] > start[4] > sold[4],
        "market_floor_price": sold[4],
    }


def _life_ecology_migration(request, inputs):
    position = inputs["position"]
    identity = "m2:migrant"
    destination = _offset(position, 3.2)
    away = _offset(position, -CHUNK_SIZE_M * 3)
    source_region, destination_region = (list(chunk_at(p[0], p[2])) for p in (position, destination))
    routes, streaming, snapshots = [], [], []
    for variant, radius in (("active", 1), ("offscreen", 0), ("split", 0)):
        _start(request, _offset(position, -20), radius=radius, ecology={
            "creatures": [_creature("migrant", position, thirst=.9, health=3., poison=1., speed=6)],
            "resources": [{"id": "m2:pond", "kind": "water", "position": destination}],
        })
        _step(request)
        if variant != "active":
            request(op="teleport", position=away)
        migrated = _step(request)
        streaming.append(all((region in migrated["active_chunks"]) == (variant == "active")
                             for region in (source_region, destination_region)))
        if variant == "split":
            _step(request, 5)
            _round_trip(request)
            _step(request, 17)
        else:
            _step(request, 22)
        if variant != "active":
            request(op="teleport", position=destination)
            request(op="teleport", position=away)
        latest = _step(request)
        snapshots.append(_creatures(request)[identity])
        queried = [request(op="m2_identity", identity=identity, at_tick=tick)["state"]
                   for tick in (0, 1, 2, latest["tick"])]
        with TemporaryDirectory() as directory:
            saved = _save(request, Path(directory) / "migration.json")
        events = [(tick, event) for tick, event in saved["records"]["cultivation"] if event["identity"] == identity]
        routes.append((queried, events))

    queried, events = routes[0]
    first, born, moved, dead = queried
    same_lifecycle = (first is None and born == {"kind": "creature", "region": source_region, "alive": True}
                      and moved == {"kind": "creature", "region": destination_region, "alive": True}
                      and dead == {"kind": "creature", "region": destination_region, "alive": False})
    expected_events = [(1, "spawn_creature"), (2, "move_creature"),
                       (snapshots[0]["death_tick"], "kill_creature")]

    def invalid(kind, region, event_id):
        return request(op="step", ok=False,
                       m2_events=[{"event_id": event_id, "kind": kind, "identity": "m2:ledger-control",
                                   **({"region": region} if region is not None else {})}])

    _step(request, m2_events=[{"event_id": "life-control-born", "kind": "spawn_creature",
                              "identity": "m2:ledger-control", "region": source_region}])
    same_region = invalid("move_creature", source_region, "life-control-same")
    _step(request, m2_events=[{"event_id": "life-control-death", "kind": "kill_creature",
                              "identity": "m2:ledger-control"}])
    dead_move = invalid("move_creature", destination_region, "life-control-dead-move")
    return {
        "migration_three_routes_equal": routes[0] == routes[1] == routes[2]
        and all(snapshots[0]["death_tick"] == row["death_tick"] and snapshots[0]["position"] == row["position"]
                for row in snapshots[1:]),
        "migration_exact_lifecycle": same_lifecycle and [(tick, event["kind"]) for tick, event in events] == expected_events
        and events[1][1]["region"] == destination_region,
        "migration_actual_streaming": all(streaming),
        "migration_invalid_moves_rejected": not same_region["ok"] and not dead_move["ok"],
    }


def _life_patrol_response(request, inputs):
    position = inputs["position"]
    second = [position[0], position[1], position[2] + 2]
    points = [_offset(position, 2), second]

    def simulate(*, needs=None, threat=False):
        creatures = [_creature("walker", position, speed=6, waypoints=points, **(needs or {}))]
        if threat:
            creatures.append(_creature("predator", _offset(position, 2), predator=True, hunger=.9, size=2))
        _start(request, _offset(position, -12), ecology={
            "creatures": creatures,
            "resources": [{"id": "food", "kind": "food", "position": _offset(position, 2.5)},
                          {"id": "water", "kind": "water", "position": second}],
        })
        _step(request)
        first = _creatures(request)["m2:walker"]
        trail = []
        for _ in range(4):
            _step(request, 8)
            trail.append(_creatures(request)["m2:walker"])
        return first, trail

    idle, trail = simulate()
    hungry, _ = simulate(needs={"hunger": .8})
    thirsty, _ = simulate(needs={"thirst": .8})
    fearful, _ = simulate(threat=True)
    bad = request(op="start", ok=False, position=position, active_radius=0, flat_ground=0,
                  m2_world={"ecology": {"creatures": [_creature("invalid", position, territory_radius=0)]}})
    return {
        "patrol_valid_local_territory": idle["territory_radius"] == 64 and not bad["ok"]
        and all(dist(row["position"], position) <= idle["territory_radius"]
                and chunk_at(row["position"][0], row["position"][2]) == chunk_at(position[0], position[2])
                for row in trail),
        "patrol_visits_multiple_points": idle["intent"]["kind"] == "patrol" and idle["intent"]["position"] == points[0]
        and any(row["intent"]["position"] == second for row in trail)
        and any(row["position"] != position for row in trail),
        "patrol_need_and_threat_switch_intent": (hungry["intent"]["kind"], hungry["intent"]["target"]) == ("eat", "food")
        and (thirsty["intent"]["kind"], thirsty["intent"]["target"]) == ("drink", "water")
        and (fearful["intent"]["kind"], fearful["intent"]["target"]) == ("flee", "m2:predator"),
    }


def _life_resource_contact(request, inputs):
    position = inputs["position"]
    food, water = _offset(position, 2), _offset(position, -2)
    resources = [{"id": "food", "kind": "food", "position": food}, {"id": "water", "kind": "water", "position": water}]
    wall = {"id": "m2:wall", "material": "rock", "pos": _offset(position, 1),
            "half": [.15, 2, 3], "static": True}
    trials = {}

    def measure():
        state = request(op="m2_state", domain="ecology")["scene"]
        return state["creatures"][0], {item["id"]: item["stock"] for item in state["resources"]}

    for name, hunger, thirst, blocked in (("food", .8, .2, False), ("water", .8, .85, True),
                                          ("blocked", .8, .2, True), ("below", .58, .58, False)):
        request(op="start", position=_offset(position, -12), active_radius=0, flat_ground=0,
                m2_entities=[wall] if blocked else [], m2_world={"ecology": {
                    "creatures": [_creature("browser", position, speed=6, hunger=hunger, thirst=thirst)],
                    "resources": resources,
                }})
        _step(request)
        first = measure()
        _step(request, 3)
        early = measure()
        _step(request, 12)
        final = measure()
        trials[name] = first, early, final

    result = {}
    for item, need, intent in (("food", "hunger", "eat"), ("water", "thirst", "drink")):
        (first, opening), (_, early), (final, ending) = trials[item]
        other = "water" if item == "food" else "food"
        result["resource_" + item + "_consumed_on_contact"] = (
            (first["intent"]["kind"], first["intent"]["target"]) == (intent, item)
            and opening[item] == early[item] == 1 > ending[item] >= 0
            and first[need] > .6 > final[need]
            and ending[other] == 1
        )
    result["resource_threshold_and_wall"] = all(
        first["intent"]["kind"] not in {"eat", "drink"} and ending == {"food": 1., "water": 1.}
        for (first, _), _, (_, ending) in (trials["blocked"], trials["below"])
    )
    result["resource_needs_in_bounds"] = all(
        0 <= row[need] <= 1 for stages in trials.values() for row, _ in stages for need in ("hunger", "thirst")
    )
    return result


def _life_nest_capacity(request, inputs):
    position = inputs["position"]
    near, alternate, outside = (_offset(position, step) for step in (2, 4, 12))
    nests = [{"id": name, "kind": "nest", "position": point, "capacity": 1}
             for name, point in (("near", near), ("alternate", alternate), ("outside", outside))]
    observations = {}
    for name, day, alert in (("dark", 86400, 0), ("bright", 4, 0), ("alert", 86400, 20)):
        _start(request, _offset(position, -12), ecology={
            "creatures": [_creature(f"seeker-{num}", position, territory_radius=6, alert_until=alert)
                          for num in range(3)],
            "resources": nests,
        })
        _round_trip(request, configure=lambda world: _climate(world, day_ticks=day))
        _step(request, 2)
        observations[name] = (_ambient(request, position)["light"], list(_creatures(request).values()))
    dark, bright, alert = (observations[name] for name in ("dark", "bright", "alert"))
    rest = [row["intent"]["target"] for row in dark[1] if row["intent"]["kind"] == "rest"]
    return {
        "nest_light_verified": dark[0] == alert[0] < bright[0],
        "nest_only_dark_and_calm": bool(rest) and all(row["intent"]["kind"] != "rest"
                                                     for _, actors in (bright, alert) for row in actors),
        "nest_capacity_and_alternate": rest == ["near", "alternate"] and len(dark[1]) == 3,
    }


def _life_creature_incapacity(request, inputs):
    position = inputs["position"]
    starts = {name: [position[0], position[1], position[2] + 6 * index]
              for index, name in enumerate(("healthy", "injured", "frozen", "poisoned"))}
    conditions = {"healthy": {}, "injured": {"injury": .7}, "frozen": {"frozen": .81},
                  "poisoned": {"poison": 1, "health": 3}}
    _start(request, _offset(position, -12), ecology={
        "creatures": [_creature(name, point, speed=6, waypoints=[_offset(point, 40)], **conditions[name])
                      for name, point in starts.items()],
    })
    checkpoints = []
    for steps in (4, 8, 10, 35):
        _step(request, steps)
        checkpoints.append(_creatures(request))
    early, midway, dead, late = checkpoints

    def moved(state, name):
        return dist(state["m2:" + name]["position"], starts[name])

    return {
        "incapacity_injury_slows": 0 < moved(midway, "injured") < moved(midway, "healthy"),
        "incapacity_frozen_then_thaws": (midway["m2:frozen"]["frozen"] >= .8 and moved(midway, "frozen") == 0
                                        and late["m2:frozen"]["frozen"] < .8 and moved(late, "frozen") > 0),
        "incapacity_poison_damage_and_death": 3 > early["m2:poisoned"]["health"] > midway["m2:poisoned"]["health"]
        > dead["m2:poisoned"]["health"] == late["m2:poisoned"]["health"] == 0
        and dead["m2:poisoned"]["position"] == late["m2:poisoned"]["position"]
        and dead["m2:poisoned"]["death_tick"] == late["m2:poisoned"]["death_tick"]
        and late["m2:poisoned"]["intent"]["kind"] == "dead",
    }


def _life_nascent_soul_escape(request, inputs):
    position = inputs["position"]
    spacing = (("eligible", 4, True), ("sealed", 4, True), ("lower", 3, True), ("declined", 4, False))
    creatures = [_creature(name, _offset(position, 10 * index), realm=realm, escape=escape, health=.05, poison=1)
                 for index, (name, realm, escape) in enumerate(spacing)]
    _start(request, _offset(position, -12), ecology={
        "creatures": creatures,
        "barriers": [{"center": creatures[1]["position"], "half": [2, 2, 2]}],
    })
    _step(request)
    first = _creatures(request)
    request(op="teleport", position=_offset(position, CHUNK_SIZE_M * 2))
    _round_trip(request)
    _step(request, 6)
    request(op="teleport", position=position)
    _step(request)
    last = _creatures(request)
    body_ids = {body["id"] for body in creatures}
    soul = "m2:eligible:nascent_soul"
    original = request(op="m2_identity", identity="m2:eligible", at_tick=1)["state"]
    escaped = request(op="m2_identity", identity=soul, at_tick=1)["state"]
    with TemporaryDirectory() as directory:
        saved = _save(request, Path(directory) / "escape.json")
    events = [(tick, event["kind"]) for tick, event in saved["records"]["cultivation"] if event["identity"] == soul]
    return {
        "soul_conditions_gate_escape": first.keys() == last.keys() == body_ids | {soul},
        "soul_body_stays_dead": not original["alive"] and all(last[identity]["intent"]["kind"] == "dead"
                                                            and last[identity]["position"] == first[identity]["position"]
                                                            for identity in body_ids),
        "soul_one_identity_after_return": escaped["alive"] and first[soul]["position"] != first["m2:eligible"]["position"]
        and events == [(1, "spawn_creature")],
    }


SCENARIOS = {
    "life_demonic_guard": _life_demonic_guard,
    "life_malice_exposure": _life_malice_exposure,
    "life_herb_growth": _life_herb_growth,
    "life_herb_harvest": _life_herb_harvest,
    "life_ore_inventory": _life_ore_inventory,
    "life_goods_spoilage": _life_goods_spoilage,
    "life_pill_recovery": _life_pill_recovery,
    "life_furnace_window": _life_furnace_window,
    "life_market_trade": _life_market_trade,
    "life_ecology_migration": _life_ecology_migration,
    "life_patrol_response": _life_patrol_response,
    "life_resource_contact": _life_resource_contact,
    "life_nest_capacity": _life_nest_capacity,
    "life_creature_incapacity": _life_creature_incapacity,
    "life_nascent_soul_escape": _life_nascent_soul_escape,
}


COMPLETE_RULE_CRITERIA = {
    "R07-05": {"life_patrol_response": (
        ("patrol_valid_local_territory", "eq", True), ("patrol_visits_multiple_points", "eq", True),
        ("patrol_need_and_threat_switch_intent", "eq", True),
    )},
    "R07-07": {"life_resource_contact": (
        ("resource_food_consumed_on_contact", "eq", True), ("resource_water_consumed_on_contact", "eq", True),
        ("resource_threshold_and_wall", "eq", True), ("resource_needs_in_bounds", "eq", True),
    )},
    "R07-08": {"life_nest_capacity": (
        ("nest_light_verified", "eq", True), ("nest_only_dark_and_calm", "eq", True),
        ("nest_capacity_and_alternate", "eq", True),
    )},
    "R07-11": {"life_creature_incapacity": (
        ("incapacity_injury_slows", "eq", True), ("incapacity_frozen_then_thaws", "eq", True),
        ("incapacity_poison_damage_and_death", "eq", True),
    )},
    "R07-14": {"life_nascent_soul_escape": (
        ("soul_conditions_gate_escape", "eq", True), ("soul_body_stays_dead", "eq", True),
        ("soul_one_identity_after_return", "eq", True),
    )},
    "R13-07": {"life_demonic_guard": (
        ("demonic_field_verified", "eq", True), ("demonic_guard_before_erosion", "eq", True),
        ("demonic_prethreshold_health_loss", "eq", 0), ("demonic_delayed_guard_damage", "eq", True),
        ("demonic_damage_continues", "eq", True), ("demonic_unguarded_health_loss", "gt", 0),
        ("demonic_guarded_health_loss", "gt", 0), ("demonic_sealed_untouched", "eq", True),
    )},
    "R13-08": {"life_malice_exposure": (
        ("malice_neutral_bearings_correct", "eq", True), ("malice_dose_bearing_order", "eq", True),
        ("malice_alert_dose_and_cap", "eq", True), ("malice_exit_and_recovery", "eq", True),
    )},
    "R09-01": {"life_herb_growth": (
        ("growth_measured_environment", "eq", True), ("growth_controls_lag", "eq", True),
        ("growth_suitable_plant_matures", "eq", True), ("growth_progress_in_bounds", "eq", True),
    )},
    "R09-02": {"life_herb_harvest": (
        ("harvest_maturity_gate", "eq", True), ("harvest_scheduled_regrowth", "eq", True),
        ("harvest_empty_until_regrowth", "eq", True), ("harvest_new_identity", "eq", True),
        ("harvest_total_after_retries", "eq", 1),
    )},
    "R09-04": {"life_ore_inventory": (
        ("ore_rejected_tools_no_side_effect", "eq", True), ("ore_quality_yield_order", "eq", True),
        ("ore_depletion_persists", "eq", True), ("ore_conservation", "eq", True),
    )},
    "R09-10": {"life_goods_spoilage": (
        ("spoilage_temperature_and_humidity", "eq", True), ("spoilage_sealed_slower", "eq", True),
        ("spoilage_color_changes", "eq", True), ("spoilage_progress_and_bounds", "eq", True),
        ("spoilage_no_restore", "eq", True),
    )},
    "R15-05": {"life_pill_recovery": (
        ("pill_mana_capped", "eq", True), ("pill_health_capped", "eq", True),
        ("pill_cooldown_and_empty", "eq", True), ("pill_stock_debited_once", "eq", True),
        ("pill_disabled_unchanged", "eq", True),
    )},
    "R15-06": {"life_furnace_window": (
        ("furnace_duration_preserved", "eq", True), ("furnace_quality_order", "eq", True),
        ("furnace_failed_batch_no_result", "eq", True), ("furnace_batch_accounts", "eq", True),
    )},
    "R09-11": {"life_market_trade": (
        ("market_bilateral_deltas", "eq", True), ("market_failures_unchanged", "eq", True),
        ("market_fills_update_price", "eq", True), ("market_floor_price", "eq", 1),
    )},
    "R07-13": {"life_ecology_migration": (
        ("migration_three_routes_equal", "eq", True), ("migration_exact_lifecycle", "eq", True),
        ("migration_actual_streaming", "eq", True), ("migration_invalid_moves_rejected", "eq", True),
    )},
}
