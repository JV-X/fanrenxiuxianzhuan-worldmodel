"""从真实世界步、离屏存档和历史回查验证永久因果。"""

import json
from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory


def _event(kind, identity, event_id, **fields):
    return {"kind": kind, "identity": identity, "event_id": event_id, **fields}


def _identity(request, identity, **fields):
    return request(op="m2_identity", identity=identity, **fields)["state"]


def _cultivation_history(request, path):
    request(op="save", path=str(path))
    return json.loads(path.read_text(encoding="utf-8"))["records"]["cultivation"]


def _death_history(request, inputs):
    start = inputs["start"]
    origin, destination = inputs["regions"]
    neighbor, away = inputs["destination"], inputs["away"]
    mortal, living = inputs["creatures"]

    def creatures():
        return {row["id"]: row for row in request(op="m2_state", domain="ecology")["scene"]["creatures"]}

    def signals():
        return request(op="m2_state", domain="signals")["scene"]

    def travel(position):
        return request(op="teleport", position=position)["snapshot"]

    initial = request(op="start", **start)["snapshot"]
    registered = request(op="step")["snapshot"]
    crossed = request(op="step")["snapshot"]
    travel(neighbor)
    before = creatures()[mortal]
    before_signals = signals()
    left = travel(away)
    settled = request(op="step", ticks=inputs["offscreen_steps"])["snapshot"]
    last = creatures()[mortal]
    dead_tick = last["death_tick"]
    far_signals = signals()

    with TemporaryDirectory() as folder:
        path = Path(folder) / "life-history.json"
        original = _cultivation_history(request, path)
        loaded = request(op="load", path=str(path), active_radius=0)["snapshot"]
        travel(start["position"])
        wrong_region = signals()
        travel(neighbor)
        first_visit = signals()
        surviving_before = creatures()[living]
        request(op="step", ticks=inputs["revisit_steps"])
        surviving_after = creatures()[living]
        travel(away)
        travel(neighbor)
        second_visit = signals()
        final_state = creatures()[mortal]
        history = _cultivation_history(request, path)

    history = [(tick, event) for tick, event in history if event["identity"] == mortal]
    original = [(tick, event) for tick, event in original if event["identity"] == mortal]
    corpse = {"position": last["position"], "region": destination}
    future = {"kind": "creature", "region": destination, "alive": False}
    previously_alive = {**future, "alive": True}
    return {
        "death_recorded_once_when_health_reaches_zero": dead_tick is not None and before["health"] > 0
        and last["health"] == 0 and history == original and [(tick, event["kind"]) for tick, event in history] == [
            (registered["tick"], "spawn_creature"), (crossed["tick"], "move_creature"), (dead_tick, "kill_creature"),
        ],
        "death_history_keeps_first_fatal_tick_and_last_chunk": dead_tick is not None
        and _identity(request, mortal, at_tick=0) is None
        and _identity(request, mortal, at_tick=registered["tick"]) == {**previously_alive, "region": origin}
        and _identity(request, mortal, at_tick=dead_tick - 1) == previously_alive
        and _identity(request, mortal, at_tick=dead_tick) == _identity(request, mortal) == future,
        "death_stops_autonomous_control_while_live_peer_moves": final_state == last
        and final_state["intent"]["kind"] == "dead" and before["position"] != final_state["position"]
        and surviving_after["health"] > 0 and surviving_after["position"] != surviving_before["position"],
        "death_rendering_leaves_one_corpse_in_last_loaded_region": initial["active_chunks"] == [origin]
        and left["active_chunks"] == settled["active_chunks"] == loaded["active_chunks"]
        and destination not in loaded["active_chunks"] and origin not in loaded["active_chunks"]
        and mortal not in before_signals["remains"]["corpses"]
        and mortal not in far_signals["remains"]["corpses"] and mortal not in wrong_region["remains"]["corpses"]
        and all(row["remains"]["corpses"] == {mortal: corpse}
                and row["entities"][mortal]["position"] == corpse["position"]
                and row["entities"][mortal]["action"] == "death" and row["entities"][mortal]["death"] == 1
                for row in (first_visit, second_visit)),
    }


def _ruin_history(request, inputs):
    start = inputs["start"]
    region, away = inputs["region"], inputs["away"]
    gates = inputs["gates"]
    ruin, core, artifact, stone = (inputs[key] for key in ("ruin", "core", "artifact", "stone"))
    player = "m2:player"

    def action(kind, **fields):
        return {"kind": kind, "actor": player, **fields}

    def step(*actions, **fields):
        return request(op="step", m2_actions=list(actions), **fields)["snapshot"]

    def travel(position):
        return request(op="teleport", position=position)["snapshot"]

    def walk_gates():
        checked = []
        for index, position in enumerate(gates, 1):
            travel(position)
            passed, = step(action("pass_ruin_gate", ruin=ruin, gate=index))["m2_results"]
            checked.append(passed.get("gate"))
        return checked

    break_core = action("break_formation", formation=core)
    claim = action("claim_ruin", ruin=ruin)
    request(op="start", **start)
    early, = step(claim, m2_events=[
        _event("spawn_creature", player, "history-player", region=region),
        _event("spawn_item", stone, "history-stone", region=region),
        _event("transfer_item", stone, "history-stone-owned", holder=player),
    ])["m2_results"]
    first_break_id = f"relic:break:{core}:0"
    mark = f"m2:{first_break_id}"
    forged = request(op="step", ok=False, m2_events=[_event("milestone", mark, "unearned-break", region=region)])
    entry = step({"kind": "enter_event", "event": "xutian"})
    admission = next(row for row in entry["m2_results"] if row["kind"] == "enter_event")
    first_gates = walk_gates()
    guarded, = step(claim)["m2_results"]
    not_written = _identity(request, mark) is None and _identity(request, artifact) is None
    success = step(break_core, break_core, claim, claim)
    broken, repeat_break, claimed, repeat_claim = success["m2_results"]
    first_mark = _identity(request, mark)
    acquired = _identity(request, artifact)

    away_frame = travel(away)
    step(ticks=2)
    with TemporaryDirectory() as folder:
        path = Path(folder) / "ruin-history.json"
        request(op="save", path=str(path))
        loaded = request(op="load", path=str(path), active_radius=0)["snapshot"]
        away_item = _identity(request, artifact)
        travel(gates[0])
        reset, = step(action("reset_ruin", ruin=ruin))["m2_results"]
        next_gates = walk_gates()
        replayed = step(break_core, claim)
        repair = action("repair_formation", formation=core, stone=stone)
        followup = step(repair, break_core, claim)
        repaired, new_break, after_repair_claim = followup["m2_results"]
        rows = _cultivation_history(request, path)

    when = success["tick"]
    first = {"kind": "milestone", "region": region, "tick": when}
    artifact_state = {"kind": "item", "region": region, "holder": player}
    new_event_id = f"relic:break:{core}:1"
    event_track = [
        (tick, event["kind"], event["event_id"]) for tick, event in rows
        if event["identity"] in (mark, f"m2:{new_event_id}", artifact)
    ]
    claim_id = f"relic:ruin:claim:{ruin}"
    return {
        "history_ruin_absent_without_fulfilled_prerequisites": early["applied"] is False
        and admission["accepted"] and first_gates == [1, 2, 3] and guarded["applied"] is False
        and not forged["ok"] and not_written and _identity(request, mark, at_tick=when - 1) is None
        and _identity(request, artifact, at_tick=when - 1) is None,
        "history_ruin_break_precedes_one_unique_claim": broken["applied"] and broken["event_id"] == first_break_id
        and claimed["applied"] and claimed["event_id"] == claim_id and first_mark == first and acquired == artifact_state
        and not repeat_break["applied"] and not repeat_claim["applied"] and event_track == [
            (when, "milestone", first_break_id), (when, "spawn_item", f"relic:ruin:spawn:{ruin}"),
            (when, "transfer_item", claim_id), (followup["tick"], "milestone", new_event_id),
        ],
        "history_ruin_revisit_keeps_old_time_and_unique_ownership": loaded["active_chunks"] == away_frame["active_chunks"]
        and region not in loaded["active_chunks"] and away_item == {**artifact_state, "region": loaded["current_chunk"]}
        and reset["applied"] and next_gates == [1, 2, 3] and not after_repair_claim["applied"]
        and not any(result["applied"] or "event_id" in result for result in replayed["m2_results"])
        and _identity(request, mark) == first and _identity(request, artifact, at_tick=when) == artifact_state
        and _identity(request, artifact) == artifact_state,
        "history_ruin_repaired_core_records_a_new_revision": repaired["applied"] and new_break["applied"]
        and new_break["event_id"] == new_event_id and _identity(request, f"m2:{new_event_id}") == {
            **first, "tick": followup["tick"],
        } and _identity(request, mark) == first,
    }


def _soul_causality(request, inputs):
    start = inputs["start"]
    bodies, relic, region = inputs["bodies"], inputs["relic"], inputs["region"]
    eligible, alternate = bodies["eligible"], bodies["alternate"]
    soul = f"{eligible}:nascent_soul"
    alternate_soul = f"{alternate}:nascent_soul"

    def ecology():
        return {row["id"]: row for row in request(op="m2_state", domain="ecology")["scene"]["creatures"]}

    def travel(position):
        return request(op="teleport", position=position)["snapshot"]

    request(op="start", **start)
    request(op="step")
    registered = ecology()
    prior = request(op="step", m2_events=[
        _event("spawn_item", relic, "soul-linked-relic", region=region),
        _event("transfer_item", relic, "soul-carrier-holds-relic", holder=eligible),
    ])["snapshot"]
    still_alive = ecology()
    held = _identity(request, relic)
    travel(inputs["away"])
    result = request(op="step")["snapshot"]
    terminal = ecology()
    turn = result["tick"]
    been_alive = {"kind": "creature", "region": region, "alive": True}
    dead = {**been_alive, "alive": False}
    on_ground = {"kind": "item", "region": region, "holder": None}
    dropped = _identity(request, relic)

    with TemporaryDirectory() as folder:
        path = Path(folder) / "soul-history.json"
        request(op="save", path=str(path))
        loaded = request(op="load", path=str(path), active_radius=0)["snapshot"]
        request(op="step", ticks=4)
        travel(start["position"])
        revisited = request(op="m2_state", domain="signals")["scene"]
        final = ecology()
        rows = _cultivation_history(request, path)

    events = [(tick, event["kind"], event["identity"]) for tick, event in rows]
    body_ids = set(bodies.values())
    soul_ids = {soul, alternate_soul}
    born = {(tick, identity) for tick, kind, identity in events if kind == "spawn_creature" and identity in soul_ids}
    deaths = [(tick, identity) for tick, kind, identity in events if kind == "kill_creature"]
    blocked = [bodies[rule] for rule in ("sealed", "lower", "declined", "blocked")]
    at_arrival = terminal[alternate]["position"]
    return {
        "soul_causality_death_precedes_escape_in_same_step": registered.keys() == still_alive.keys() == body_ids
        and all(row["health"] > 0 for row in still_alive.values()) and set(terminal) == body_ids | soul_ids
        and all(events.index((turn, "kill_creature", body)) < events.index((turn, "spawn_creature", spirit))
                for body, spirit in ((eligible, soul), (alternate, alternate_soul)))
        and region not in result["active_chunks"] and result["active_chunks"] == loaded["active_chunks"],
        "soul_causality_death_leaves_unique_held_relic_after_escape": held == {**on_ground, "holder": eligible}
        and dropped == _identity(request, relic) == on_ground and _identity(request, relic, at_tick=turn - 1) == held
        and sum(kind == "spawn_item" and identity == relic for _, kind, identity in events) == 1
        and relic in revisited["remains"]["relics"],
        "soul_causality_corpse_and_escaped_are_distinct_single_identities": len(deaths) == len(body_ids)
        and set(deaths) == {(turn, identity) for identity in body_ids} and born == {(turn, identity) for identity in soul_ids}
        and sum(kind == "spawn_creature" and identity in soul_ids for _, kind, identity in events) == len(soul_ids)
        and _identity(request, eligible, at_tick=prior["tick"]) == been_alive and _identity(request, eligible) == dead
        and all(_identity(request, identity, at_tick=turn - 1) is None
                and _identity(request, identity) == been_alive for identity in soul_ids)
        and set(revisited["remains"]["corpses"]) == body_ids,
        "soul_escape_blocked_by_realm_permission_seal_and_space": all(terminal[identity]["health"] == 0
            and _identity(request, f"{identity}:nascent_soul") is None for identity in blocked)
        and terminal[soul]["health"] > 0 and terminal[alternate_soul]["health"] > 0,
        "soul_escape_uses_reachable_alternative_and_corpse_cannot_revive": dist(terminal[soul]["position"],
                                                                              terminal[eligible]["position"]) == 1
        and terminal[alternate_soul]["position"] == [at_arrival[0], at_arrival[1], at_arrival[2] + 1]
        and set(final) == body_ids | soul_ids
        and all(terminal[identity] == final[identity] and final[identity]["intent"]["kind"] == "dead"
                for identity in body_ids),
    }


def _atomic_applications(request, inputs):
    start, region = inputs["start"], inputs["region"]
    market, ward, stone, rival_stone, rival = (inputs[key] for key in ("market", "ward", "stone", "rival_stone", "rival"))
    player = "m2:player"

    def step(*actions, **fields):
        return request(op="step", m2_actions=list(actions), **fields)["snapshot"]

    def trade(quantity):
        return {"kind": "exchange_goods", "target": market, "side": "buy", "item": "ore", "amount": quantity}

    def ward_action(kind, **fields):
        return {"kind": kind, "actor": player, "formation": ward, **fields}

    def setup(*, licensed):
        world = {**start["m2_world"], "society": {"actors": {"player": {"trader": licensed}}}}
        request(op="start", **{**start, "m2_world": world})
        step(m2_events=[
            _event("spawn_creature", player, "atomic-player", region=region),
            _event("spawn_creature", rival, "atomic-rival", region=region),
            _event("spawn_item", stone, "atomic-stone", region=region),
            _event("spawn_item", rival_stone, "atomic-rival-stone", region=region),
            _event("transfer_item", stone, "atomic-stone-owner", holder=player),
            _event("transfer_item", rival_stone, "atomic-rival-stone-owner", holder=rival),
        ])

    def observed(path):
        domain_state = {
            domain: {key: value for key, value in request(op="m2_state", domain=domain)["scene"].items()
                     if key != "last_tick"}
            for domain in ("resources", "relics", "society")
        }
        return domain_state, _cultivation_history(request, path)

    def rejected(path, action, reason=None):
        before = observed(path)
        frame = step(action)
        result, = frame["m2_results"]
        return ((result.get("ok") is False or result.get("applied") is False)
                and (reason is None or reason == result.get("reason")) and "event_id" not in result
                and observed(path) == before)

    with TemporaryDirectory() as folder:
        path = Path(folder) / "atomic-applications.json"
        setup(licensed=False)
        unlicensed = rejected(path, trade(1), "market_permission_denied")
        setup(licensed=True)
        request(op="teleport", position=inputs["too_far"])
        distant_trade = rejected(path, trade(1), "market_unavailable")
        distant_feed = rejected(path, ward_action("feed_formation", stone=stone))
        request(op="teleport", position=start["position"])
        no_coins = rejected(path, trade(3), "insufficient_coins")
        no_stock = rejected(path, trade(9), "insufficient_stock")
        no_permission = rejected(path, ward_action("feed_formation", stone=rival_stone))
        no_power = rejected(path, ward_action("set_formation", enabled=True))
        before, history = observed(path)
        frame = step(trade(1), ward_action("feed_formation", stone=stone), ward_action("set_formation", enabled=True))
        bought, charged, enabled = frame["m2_results"]
        after, written = observed(path)

    a, b = before["resources"], after["resources"]
    am, bm = a["markets"][market], b["markets"][market]
    return {
        "atomic_trade_denials_leave_both_inventories_price_coins_and_history": unlicensed and distant_trade
        and no_coins and no_stock,
        "atomic_formation_denials_leave_formation_stones_and_history": distant_feed and no_permission and no_power,
        "atomic_valid_trade_and_formation_commit_exact_changes": bought["ok"] and bought["total"] == 3
        and b["coins"] == a["coins"] - 3 and bm["coins"] == am["coins"] + 3
        and b["inventory"]["ore"] == a["inventory"]["ore"] + 1 and bm["stock"]["ore"] == am["stock"]["ore"] - 1
        and bm["prices"]["ore"] == am["prices"]["ore"] + 1 and bm["trades"] == am["trades"] + 1
        and charged["applied"] and enabled["applied"] and after["relics"]["formations"][ward]["energy"] == 20
        and after["relics"]["formations"][ward]["active"] and written[:-1] == history
        and written[-1] == [frame["tick"], _event("consume_item", stone, f"relic:consume:{stone}")]
        and _identity(request, stone).get("consumed") is True and _identity(request, rival_stone)["holder"] == rival,
    }


def _carry_unique_relic(request, inputs):
    origin, previous_region, next_region = (inputs[key] for key in ("position", "origin", "destination"))
    near_item, edge_item, too_far = inputs["relic"], inputs["edge_relic"], inputs["distant_relic"]
    rival = inputs["other_carrier"]

    def entity(frame, identity):
        return next(row for row in frame["entities"] if row["id"] == identity)

    def motion(kind, target, actor="player", **fields):
        return {"kind": kind, "target": target, "source": actor, **fields}

    def step(*actions, **fields):
        return request(op="step", actions=list(actions), **fields)["snapshot"]

    def travel(position, radius=0):
        return request(op="teleport", position=position, active_radius=radius)["snapshot"]

    def reset():
        request(op="start", position=origin, flat_ground=0, active_radius=1, m2_entities=inputs["entities"])
        return step(motion("pickup", too_far), m2_events=[
            _event(kind, identity, f"carry-start:{identity}", region=previous_region)
            for kind, identity in (("spawn_creature", "m2:player"), ("spawn_creature", rival),
                                   ("spawn_item", near_item), ("spawn_item", edge_item), ("spawn_item", too_far))
        ])

    def cycle(visits):
        denied = reset()
        far_rejected = entity(denied, too_far)["attached_to"] is None and _identity(request, too_far)["holder"] is None
        at_edge = step(motion("pickup", edge_item))
        edge_accepted = entity(at_edge, edge_item)["attached_to"] == "player" and _identity(request, edge_item)["holder"] == "m2:player"
        step(motion("drop", edge_item))
        picked = step(motion("pickup", near_item))
        pickup_ok = entity(picked, near_item)["attached_to"] == "player"
        step(motion("throw", near_item, rival, vector=inputs["throw"]))
        still_held = _identity(request, near_item)["holder"] == "m2:player"
        toss = motion("throw", near_item, vector=inputs["throw"])
        thrown = step(toss, toss)
        released = entity(thrown, near_item)
        initial_owner = _identity(request, near_item, at_tick=picked["tick"])
        streamed = True
        with TemporaryDirectory() as folder:
            path = Path(folder) / "loose-relic.json"
            for destination, steps in zip(visits, inputs["settle"], strict=True):
                checkpoint = travel(inputs["away"] if destination == "away" else inputs["observation"])
                if destination == "away":
                    streamed &= next_region not in checkpoint["active_chunks"]
                    streamed &= all(row["id"] != near_item for row in checkpoint["entities"])
                    request(op="save", path=str(path))
                    request(op="load", path=str(path), active_radius=0)
                else:
                    streamed &= checkpoint["active_chunks"] == [next_region]
                step(ticks=steps)
            landing = travel(inputs["observation"])
            stopped = entity(landing, near_item)
            correct_landing = _identity(request, near_item) == {"kind": "item", "region": next_region, "holder": None}
            correct_landing &= stopped["attached_to"] is None and stopped["vel"] == [0, 0, 0]
            rendezvous = [stopped["pos"][0] + .85, origin[1], stopped["pos"][2]]
            returned = travel(rendezvous)
            put_back = step(motion("pickup", near_item))
            held_again = _identity(request, near_item)
            dropped = step(motion("drop", near_item), motion("drop", near_item))
            rows = _cultivation_history(request, path)

        item_history = [(tick, event["kind"], event.get("holder"), event.get("region"))
                        for tick, event in rows if event["identity"] == near_item]
        return {
            "at_edge": far_rejected and edge_accepted, "prior": pickup_ok and still_held and initial_owner == {
                "kind": "item", "region": previous_region, "holder": "m2:player",
            },
            "cross": released["attached_to"] is None and released["pos"][0] > entity(picked, near_item)["pos"][0]
            and correct_landing,
            "throw_once": [row[1:] for row in item_history if row[0] == thrown["tick"]] == [
                ("transfer_item", None, previous_region), ("move_item", None, next_region),
            ] and [row[1:] for row in item_history if row[0] == dropped["tick"]] == [
                ("transfer_item", None, next_region),
            ] and entity(dropped, near_item)["attached_to"] is None,
            "visible_once": returned["active_chunks"] == [next_region]
            and sum(row["id"] == near_item for row in returned["entities"]) == 1
            and entity(put_back, near_item)["attached_to"] == "player"
            and held_again == {"kind": "item", "region": next_region, "holder": "m2:player"},
            "timeline": item_history, "streamed": streamed, "landed_at": stopped["pos"],
        }

    routes = [cycle(visits) for visits in (("home", "home", "home"), ("away", "away", "away"), ("away", "home", "away"))]
    reset()
    step(motion("pickup", near_item))
    striking = {"kind": "lightning", "target": "player", "position": origin, "amount": 500}
    nonfatal = step(striking)
    died = step(striking)
    once_dead = _identity(request, near_item)
    first_corpse = entity(died, near_item)
    left = travel(inputs["away"])
    step(ticks=8)
    returned = travel(origin)
    reclaimed = step(motion("pickup", near_item, rival))
    reclaimed_item = _identity(request, near_item)
    return {
        "carry_picks_within_range_and_keeps_assignment_until_released": all(row["at_edge"] and row["prior"] for row in routes),
        "carry_throw_crosses_once_even_when_requested_twice": all(row["cross"] and row["throw_once"] for row in routes),
        "carry_unique_same_history_in_three_streaming_routes": all(row["visible_once"] and row["streamed"] for row in routes)
        and routes[0]["timeline"] == routes[1]["timeline"] == routes[2]["timeline"]
        and all(dist(routes[0]["landed_at"], row["landed_at"]) < .001 for row in routes[1:]),
        "carry_death_detaches_and_another_living_actor_can_recover": nonfatal["player"]["health"] > 0
        and died["player"]["health"] == 0 and first_corpse["attached_to"] is None
        and once_dead == {"kind": "item", "region": previous_region, "holder": None}
        and previous_region not in left["active_chunks"] and sum(row["id"] == near_item for row in returned["entities"]) == 1
        and reclaimed_item == {**once_dead, "holder": rival} and entity(reclaimed, near_item)["attached_to"] == rival,
    }


SCENARIOS = {
    "death_history": _death_history,
    "ruin_history": _ruin_history,
    "soul_causality": _soul_causality,
    "atomic_applications": _atomic_applications,
    "carry_unique_relic": _carry_unique_relic,
}

COMPLETE_RULE_CRITERIA = {
    "R07-12": {"death_history": (
        ("death_recorded_once_when_health_reaches_zero", "eq", True),
        ("death_history_keeps_first_fatal_tick_and_last_chunk", "eq", True),
        ("death_stops_autonomous_control_while_live_peer_moves", "eq", True),
        ("death_rendering_leaves_one_corpse_in_last_loaded_region", "eq", True),
    )},
    "R11-06": {
        "ruin_history": (
            ("history_ruin_absent_without_fulfilled_prerequisites", "eq", True),
            ("history_ruin_break_precedes_one_unique_claim", "eq", True),
            ("history_ruin_revisit_keeps_old_time_and_unique_ownership", "eq", True),
            ("history_ruin_repaired_core_records_a_new_revision", "eq", True),
        ),
        "demonic_border_invasion": (
            ("history_important_deaths_written_before_one_story_report", "eq", True),
            ("history_battle_flash_expires_without_replaying_battle", "eq", True),
        ),
    },
    "R10-07": {
        "soul_causality": (
            ("soul_causality_death_precedes_escape_in_same_step", "eq", True),
            ("soul_causality_death_leaves_unique_held_relic_after_escape", "eq", True),
            ("soul_causality_corpse_and_escaped_are_distinct_single_identities", "eq", True),
        ),
        "demonic_border_invasion": (
            ("history_important_deaths_written_before_one_story_report", "eq", True),
            ("demonic_prior_contact_resolves_remote_dual_death_in_order", "eq", True),
        ),
    },
    "R14-11": {"soul_causality": (
        ("soul_escape_blocked_by_realm_permission_seal_and_space", "eq", True),
        ("soul_escape_uses_reachable_alternative_and_corpse_cannot_revive", "eq", True),
    )},
    "R08-14": {"atomic_applications": (
        ("atomic_trade_denials_leave_both_inventories_price_coins_and_history", "eq", True),
        ("atomic_formation_denials_leave_formation_stones_and_history", "eq", True),
        ("atomic_valid_trade_and_formation_commit_exact_changes", "eq", True),
    )},
    "R08-07": {"carry_unique_relic": (
        ("carry_picks_within_range_and_keeps_assignment_until_released", "eq", True),
        ("carry_throw_crosses_once_even_when_requested_twice", "eq", True),
    )},
    "R09-09": {"carry_unique_relic": (
        ("carry_unique_same_history_in_three_streaming_routes", "eq", True),
        ("carry_death_detaches_and_another_living_actor_can_recover", "eq", True),
    )},
}
