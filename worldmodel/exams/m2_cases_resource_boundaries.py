"""用真实世界步、区块与账本核对野外资源循环。"""

from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.exams.m2_cases_life import (
    _climate, _creature, _creatures, _resource, _round_trip, _save, _start, _step,
)
from worldmodel.schema.units import CHUNK_SIZE_M, DT, chunk_at


def _at(position, x=0, z=0):
    return [position[0] + x, position[1], position[2] + z]


def _region(position):
    return list(chunk_at(position[0], position[2]))


def _identity(request, identity, tick):
    return request(op="m2_identity", identity=identity, at_tick=tick)["state"]


def _history(request):
    with TemporaryDirectory() as directory:
        return _save(request, Path(directory) / "wildlife.json")["records"]["cultivation"]


def _ecology(request):
    return request(op="m2_state", domain="ecology")["scene"]


def _tree_after_fire(request, inputs):
    position = inputs["position"]
    good_root, weak_root, dead_root = "m2:good-root", "m2:weak-root", "m2:dead-root"
    roots = {good_root: 1., weak_root: .5, dead_root: 0.}
    grow_ticks = inputs["growth_ticks"]
    trees = {identity: {"position": _at(position, 4 + index * 7, 2), "growth_ticks": grow_ticks,
                        "root_health": health} for index, (identity, health) in enumerate(roots.items())}
    controls = {}
    for wetness in (0., .85):
        _start(request, position, resources={"trees": trees})
        _round_trip(request, configure=lambda world: _climate(world, wetness=wetness))
        frame = _step(request)
        controls[wetness] = (frame["surface"]["wetness"], _resource(request)["trees"])

    survivor, lost = "m2:survivor", "m2:lost"
    burned_sites = {
        identity: {"position": _at(position, 4 + index * 9, 2), "progress": 1,
                   "root_health": initial_root, "root_protection": .35,
                   "growth_ticks": grow_ticks, "regrow_ticks": inputs["regrow_ticks"]}
        for index, (identity, initial_root) in enumerate(((survivor, 1.), (lost, .2)))
    }
    trunks = [{"id": identity, "pos": tree["position"], "material": "live_wood", "kind": "spirit_tree",
               "static": True, "solid": False, "burning": True, "fire_intensity": 1., "temp": 665,
               "fuel": .001} for identity, tree in burned_sites.items()]
    request(op="start", position=position, active_radius=0, flat_ground=0,
            m2_world={"resources": {"trees": burned_sites}}, m2_entities=trunks)
    _round_trip(request, configure=lambda world: _climate(world, wetness=.85))
    partial_frame = _step(request)
    partial = _resource(request)["trees"]
    out = _step(request)
    burnt = _resource(request)["trees"]
    _step(request, inputs["regrow_ticks"] - 1)
    waiting = _resource(request)["trees"]
    _round_trip(request)
    bud_frame = _step(request)
    bud = _resource(request)["trees"]
    away = request(op="teleport", position=_at(position, 2 * CHUNK_SIZE_M))["snapshot"]
    _step(request, 2)
    _round_trip(request)
    returned = request(op="teleport", position=position)["snapshot"]
    final = _resource(request)["trees"]
    entities = {entity["id"]: entity for entity in returned["entities"]}
    first_water, dry = controls[0.]
    last_water, wet = controls[.85]
    return {
        "tree_live_roots_and_water_limit_growth": (
            first_water <= 1e-12 < .6 < last_water and all(dry[key]["progress"] <= 1e-12 for key in roots)
            and all(isclose(wet[key]["progress"], root / grow_ticks, abs_tol=1e-12)
                    for key, root in roots.items())
        ),
        "tree_actual_fire_injures_roots": (
            not any(event["kind"] == "burnout" for event in partial_frame["events"])
            and {event["target"] for event in out["events"] if event["kind"] == "burnout"} == {survivor, lost}
            and 0 < burnt[survivor]["root_health"] < partial[survivor]["root_health"] < 1
            and partial[lost]["root_health"] == burnt[lost]["root_health"] == 0
        ),
        "tree_old_trunks_cannot_be_restored": (
            all(record[key]["burned_out"] and record[key]["progress"] == 0
                and record[key]["generation"] == 0 and record[key]["identity"] == key
                for key in (survivor, lost) for record in (burnt, waiting))
            and final[lost] == waiting[lost] and final[lost]["regrow_at"] is None
            and all(entities[key]["fuel"] == entities[key]["integrity"] == 0 for key in (survivor, lost))
        ),
        "tree_new_growth_keeps_permanent_scar": (
            _region(position) not in away["active_chunks"]
            and bud_frame["tick"] == burnt[survivor]["regrow_at"] == out["tick"] + inputs["regrow_ticks"]
            and 0 < bud[survivor]["progress"] < final[survivor]["progress"] <= 1
            and bud[survivor]["generation"] == final[survivor]["generation"] == 1
            and bud[survivor]["identity"] == final[survivor]["identity"] == survivor + "#1"
            and all(record[key]["char_scar"] == 1 for key in (survivor, lost) for record in (burnt, bud, final))
            and entities[survivor + "#1"]["fuel"] > 0 and lost + "#1" not in entities
        ),
    }


def _finite_prey(request, inputs):
    spot = inputs["prey"]
    prey, hunter, first, second = "m2:prey", "m2:hunter", "m2:a-scavenger", "m2:b-scavenger"
    remains = prey + ":remains"
    hunters = [
        _creature("hunter", _at(spot, -1), predator=True, size=2, hunger=.82),
        _creature("a-scavenger", _at(spot, 0, .2), hunger=.9),
        _creature("b-scavenger", _at(spot, 0, -.2), hunger=.9),
    ]

    def trial(*, size=1., health=10., poison=0.):
        _start(request, _at(spot, 12), ecology={
            "creatures": [*hunters, _creature("prey", spot, health=health, size=size, poison=poison)],
        })
        readings = []
        for _ in range(3):
            frame = _step(request)
            scene = _ecology(request)
            readings.append((frame["tick"], {actor["id"]: actor for actor in scene["creatures"]},
                             {food["id"]: food["stock"] for food in scene["resources"]}))
        return readings

    (_, ready, clean), (killed_at, killed, left), (_, fed, exhausted) = trial()
    sequence = _history(request)
    request(op="teleport", position=_at(spot, 3 * CHUNK_SIZE_M))
    _step(request, 2)
    _round_trip(request)
    request(op="teleport", position=spot)
    _step(request)
    later = _ecology(request)
    retried = _history(request)
    _, (_, failed, no_food), _ = trial(health=.25, poison=1)
    _, (_, undersized, empty_at_kill), (_, undersized_eaters, empty_next) = trial(size=.4)
    drift = .006 * DT
    return {
        "prey_consumed_at_kill_matches_hunger": (
            ready[hunter]["intent"]["kind"] == "strike" and ready[prey]["health"] > 0 and clean == {}
            and killed[prey]["death_tick"] == killed_at and killed[prey]["health"] == 0
            and left == {remains: .25}
            and isclose(ready[hunter]["hunger"] + drift - killed[hunter]["hunger"], 1 - left[remains])
        ),
        "prey_last_portion_consumed_by_only_one": (
            all(killed[actor]["intent"]["target"] == remains for actor in (first, second))
            and exhausted == {remains: 0}
            and isclose(killed[first]["hunger"] + drift - fed[first]["hunger"], left[remains])
            and isclose(killed[second]["hunger"] + drift - fed[second]["hunger"], 0, abs_tol=1e-12)
            and all(fed[actor]["intent"]["target"] != remains for actor in (first, second))
        ),
        "prey_small_stock_bounds_meal": (
            undersized[prey]["health"] == 0 and empty_at_kill == empty_next == {remains: 0}
            and isclose(ready[hunter]["hunger"] + drift - undersized[hunter]["hunger"], .4)
            and all(isclose(undersized_eaters[actor]["hunger"] - undersized[actor]["hunger"], drift)
                    for actor in (first, second))
        ),
        "prey_failed_strike_does_not_feed": (
            failed[prey]["death_tick"] == killed_at and failed[hunter]["cooldown"] == 0 and no_food == {}
            and isclose(failed[hunter]["hunger"], ready[hunter]["hunger"] + drift)
        ),
        "prey_zero_stock_and_death_persist": (
            {row["id"]: row["stock"] for row in later["resources"]} == exhausted
            and sequence == retried and [(tick, event["kind"]) for tick, event in retried if event["identity"] == prey]
            == [(1, "spawn_creature"), (killed_at, "kill_creature")]
        ),
    }


def _wild_migration(request, inputs):
    origin = inputs["origin"]
    origin_region = _region(origin)
    east = _at(origin, 2.2)
    east_region = _region(east)
    away = _at(origin, -3 * CHUNK_SIZE_M)
    animal = "m2:herd"
    goal, alternate, threat = "m2:east-resource", "m2:alternate-resource", "m2:wolf"

    def route(mode, *, barrier=False, alternative=False, offscreen=False):
        actor = _creature("herd", origin, speed=9, hunger=.9, thirst=.98 if mode == "water" else .2,
                          vision_angle=360, waypoints=[_at(origin, -1, -1)])
        actors, resources, entities = [actor], [], []
        if mode in ("food", "water"):
            resources = [{"id": goal, "kind": mode, "position": east},
                         {"id": "far", "kind": mode, "position": _at(origin, CHUNK_SIZE_M + 2.2)}]
            if alternative:
                resources.append({"id": alternate, "kind": mode, "position": _at(origin, 3.2, 3)})
        if mode == "threat":
            actors.append(_creature("wolf", _at(origin, -2.1), predator=True, hunger=.9, size=2,
                                    heading=[-1, 0, 0]))
        if barrier:
            entities.append({"id": "m2:bank-wall", "material": "rock", "pos": _at(origin, .6),
                             "static": True, "half": [.16, 2, .23]})
        request(op="start", position=_at(origin, -16), active_radius=0 if offscreen else 1, flat_ground=0,
                m2_entities=entities, m2_world={"ecology": {"creatures": actors, "resources": resources}})
        _step(request)
        first = _creatures(request)[animal]
        if offscreen:
            request(op="teleport", position=away)
        crossed = _step(request)
        after = _creatures(request)[animal]
        actual_window = all((region in crossed["active_chunks"]) == (not offscreen)
                            for region in (origin_region, east_region))
        before_history = [_identity(request, animal, tick) for tick in (0, 1, 2)]
        if offscreen:
            _round_trip(request)
            for visit in (east, away, east):
                request(op="teleport", position=visit)
        history = [(tick, event["kind"], event.get("region")) for tick, event in _history(request)
                   if event["identity"] == animal]
        return first, after, before_history, history, actual_window

    no_driver = route("none")
    food = route("food")
    water = route("water")
    danger = route("threat")
    danger_detour = route("threat", barrier=True)
    obstructed = route("food", barrier=True)
    detour = route("food", barrier=True, alternative=True)
    offscreen = route("food", offscreen=True)

    def migrated(data, kind, target):
        first, after, queried, history, checked_window = data
        return (
            first["position"] == origin and first["intent"]["kind"] == kind and first["intent"]["target"] == target
            and _region(first["intent"]["position"]) == _region(after["position"]) == east_region and checked_window
            and queried == [None, {"kind": "creature", "region": origin_region, "alive": True},
                            {"kind": "creature", "region": east_region, "alive": True}]
            and history == [(1, "spawn_creature", origin_region), (2, "move_creature", east_region)]
        )

    def stays(data):
        return (data[0]["intent"]["kind"] == "patrol" and _region(data[1]["position"]) == origin_region
                and data[3] == [(1, "spawn_creature", origin_region)])

    return {
        "wild_migration_resources_drive_crossing": migrated(food, "eat", goal) and migrated(water, "drink", goal),
        "wild_migration_threat_drives_escape": (
            migrated(danger, "flee", threat) and migrated(danger_detour, "flee", threat)
            and danger_detour[0]["intent"]["position"][2] != danger[0]["intent"]["position"][2]
        ),
        "wild_migration_ignores_unreachable_and_distant_targets": (
            stays(no_driver) and stays(obstructed) and migrated(detour, "eat", alternate)
        ),
        "wild_migration_offscreen_revisits_do_not_respawn": (
            migrated(offscreen, "eat", goal) and food[:4] == offscreen[:4]
        ),
    }


def _nest_breeding(request, inputs):
    nest_position = inputs["nest"]
    region = _region(nest_position)
    nest_id, species = "m2:spring-nest", "sand-fox"
    parents = [
        _creature("vixen", _at(nest_position, -.2), species=species),
        _creature("fox", _at(nest_position, .2), species=species),
    ]
    window = inputs["window"]
    first_tick, second_tick, close_tick = window
    away = _at(nest_position, 2 * CHUNK_SIZE_M)

    def open_nest(*, occupancy=6, limit=4, availability=1, second=None):
        _start(request, _at(nest_position, -7), ecology={
            "creatures": [parents[0], parents[1] | (second or {})],
            "resources": [{"id": nest_id, "kind": "nest", "position": nest_position,
                           "capacity": occupancy, "stock": availability}],
            "species": {species: {"breeding": {
                "nests": [nest_id], "start_tick": first_tick, "interval_ticks": second_tick - first_tick,
                "end_tick": close_tick, "population_capacity": limit,
            }}},
        })

    def young():
        return {identity: row for identity, row in _creatures(request).items() if row["born_at"] is not None}

    open_nest()
    _step(request, first_tick - 1)
    before = young()
    departed = request(op="teleport", position=away)["snapshot"]
    _step(request)
    first = young()
    first_id, = first
    _round_trip(request)
    _step(request, second_tick - first_tick - 1)
    after_load = young()
    _step(request)
    both = young()
    _step(request, close_tick - second_tick)
    request(op="teleport", position=nest_position)
    _step(request)
    last = young()
    for_each_ledger = {
        identity: [_identity(request, identity, row["born_at"] - 1), _identity(request, identity, row["born_at"])]
        for identity, row in last.items()
    }
    births = [(tick, event["identity"], event["region"]) for tick, event in _history(request)
              if event["kind"] == "spawn_creature" and event["identity"] in last]

    open_nest(limit=6)
    _step(request, close_tick + 1)
    limit_free = young()

    dead_controls = []
    for traits in ({"health": .1, "poison": 1.}, {"position": _at(nest_position, 2)},
                   {"species": "other-beast"}):
        open_nest(second=traits)
        _step(request, first_tick)
        dead_controls.append((young(), _creatures(request)[parents[1]["id"]]))

    refused = []
    for settings in ({"occupancy": 2}, {"availability": 0}, {"limit": 2}):
        open_nest(**settings)
        _step(request, close_tick)
        refused.append((young(), _history(request)))

    return {
        "wild_birth_requires_two_living_present_parents": (
            first[first_id]["position"] == nest_position and first[first_id]["species"] == species
            and all(not offspring for offspring, _ in dead_controls)
            and dead_controls[0][1]["health"] == 0 and dead_controls[1][1]["health"] > 0
        ),
        "wild_birth_respects_nest_and_population_caps": (
            len(last) == 2 and last.keys() == both.keys()
            and all(not collected and len(events) == 2 for collected, events in refused)
        ),
        "wild_birth_only_in_configured_window": (
            before == {} and len(first) == len(after_load) == 1 and after_load.keys() == first.keys()
            and [row["born_at"] for row in limit_free.values()] == [first_tick, second_tick]
        ),
        "wild_birth_has_unique_persistent_ledger_identity": (
            region not in departed["active_chunks"]
            and len(last) == 2 and {tick for tick, _, _ in births} == {first_tick, second_tick}
            and len(births) == 2 and {identity for _, identity, _ in births} == last.keys()
            and all(where == region for _, _, where in births)
            and all(timeline == [None, {"kind": "creature", "region": region, "alive": True}]
                    for timeline in for_each_ledger.values())
        ),
    }


def _species_drops(request, inputs):
    spot = inputs["position"]
    away = _at(spot, 2 * CHUNK_SIZE_M)
    beast, second, unknown, survivor = "m2:ink-jiao", "m2:horned", "m2:wild", "m2:live"
    positions = {beast: _at(spot, 2), second: _at(spot, 8), unknown: _at(spot, 14), survivor: _at(spot, 21)}
    expected = {
        beast: {"core": 1, "scale": 3}, second: {"core": 1, "horn": 2},
    }
    actors = [
        _creature("ink-jiao", positions[beast], species="ink-jiao", health=.1, poison=1),
        _creature("horned", positions[second], species="horned", health=.35, poison=1),
        _creature("wild", positions[unknown], species="ordinary", health=.1, poison=1),
        _creature("live", positions[survivor], species="horned"),
    ]
    _start(request, spot, ecology={
        "creatures": actors,
        "species": {"ink-jiao": {"drops": expected[beast]}, "horned": {"drops": expected[second]}},
    })
    empty = _ecology(request)["drops"]
    _step(request)
    first = _ecology(request)["drops"]
    departed = request(op="teleport", position=away)["snapshot"]
    _round_trip(request)
    frame = _step(request, 2)
    before_return = _ecology(request)["drops"]
    before_history = _history(request)
    request(op="teleport", position=spot)
    request(op="teleport", position=away)
    _step(request, 3)
    _round_trip(request)
    request(op="teleport", position=spot)
    afterward = _ecology(request)
    history = _history(request)
    same_kind_ids = [identity for identity, drop in afterward["drops"].items() if drop["kind"] == "core"]

    def by_creature(drops):
        result = {}
        for row in drops.values():
            result.setdefault(row["creature"], {})[row["kind"]] = row["quantity"]
        return result

    replayed = request(op="step", ok=False, m2_events=[{
        "event_id": "replay-death-drop", "kind": "spawn_item", "identity": same_kind_ids[0],
        "region": _region(spot),
    }])
    actual_deaths = {row["id"]: row["death_tick"] for row in afterward["creatures"]}
    timelines = []
    for identity, row in afterward["drops"].items():
        death = row["death_tick"]
        position = positions[row["creature"]]
        events = [(tick, event["kind"]) for tick, event in history if event["identity"] == identity]
        timelines.append(
            row["position"] == position and death == actual_deaths[row["creature"]]
            and _identity(request, identity, death - 1) is None
            and _identity(request, identity, death) == {"kind": "item", "region": _region(position), "holder": None}
            and events == [(death, "spawn_item")]
        )
    return {
        "wild_drops_match_species_and_only_deaths": (
            empty == {} and by_creature(first) == {beast: expected[beast]}
            and actual_deaths == {beast: 1, second: 3, unknown: 1, survivor: None}
            and by_creature(afterward["drops"]) == expected
        ),
        "wild_drops_one_entry_per_death_and_kind": (
            len(afterward["drops"]) == len(timelines) == 4 and all(timelines)
            and len(same_kind_ids) == len(set(same_kind_ids)) == 2
        ),
        "wild_drops_keep_identity_after_reload": (
            _region(spot) not in departed["active_chunks"] and _region(spot) not in frame["active_chunks"]
            and before_return == afterward["drops"] == _ecology(request)["drops"]
            and before_history == history == _history(request) and not replayed["ok"]
        ),
    }


SCENARIOS = {
    "wild_tree_after_fire": _tree_after_fire,
    "wild_nest_breeding": _nest_breeding,
    "wild_migration": _wild_migration,
    "wild_finite_prey": _finite_prey,
    "wild_species_drops": _species_drops,
}

COMPLETE_RULE_CRITERIA = {
    "R09-03": {"wild_tree_after_fire": tuple((metric, "eq", True) for metric in (
        "tree_live_roots_and_water_limit_growth", "tree_actual_fire_injures_roots",
        "tree_old_trunks_cannot_be_restored", "tree_new_growth_keeps_permanent_scar",
    ))},
    "R09-05": {"wild_nest_breeding": tuple((metric, "eq", True) for metric in (
        "wild_birth_requires_two_living_present_parents", "wild_birth_respects_nest_and_population_caps",
        "wild_birth_only_in_configured_window", "wild_birth_has_unique_persistent_ledger_identity",
    ))},
    "R09-06": {"wild_migration": tuple((metric, "eq", True) for metric in (
        "wild_migration_resources_drive_crossing", "wild_migration_threat_drives_escape",
        "wild_migration_ignores_unreachable_and_distant_targets", "wild_migration_offscreen_revisits_do_not_respawn",
    ))},
    "R09-07": {"wild_finite_prey": tuple((metric, "eq", True) for metric in (
        "prey_consumed_at_kill_matches_hunger", "prey_last_portion_consumed_by_only_one",
        "prey_small_stock_bounds_meal", "prey_failed_strike_does_not_feed", "prey_zero_stock_and_death_persist",
    ))},
    "R09-08": {"wild_species_drops": tuple((metric, "eq", True) for metric in (
        "wild_drops_match_species_and_only_deaths", "wild_drops_one_entry_per_death_and_kind",
        "wild_drops_keep_identity_after_reload",
    ))},
}
