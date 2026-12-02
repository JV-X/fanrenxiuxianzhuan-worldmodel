"""把同种初态、动作与两种推演来源导出给 Godot。"""

from flight_dynamics import DEFAULT_TRIO, FlightFrame, contact_windows
from pine_dynamics import TICK_RATE
from simulate_replay import DEFAULT_SEED, build_initial


def _serialize_track(track: list[FlightFrame]) -> dict:
    snapshots = []
    actions = []
    previous = track[0].action
    for tick, frame in enumerate(track):
        action = frame.action
        if action != previous:
            actions.append({"tick": tick, "velocity": action.velocity, "fire_effort": action.effort})
        previous = action
        snapshots.append({
            "tick": tick,
            "position": [round(value, 6) for value in frame.state.position],
            "injury": round(frame.state.injury, 6),
            "exposure": round(frame.exposure, 6),
            "contact": frame.exposure > 0,
            "casting": action.effort > 0,
        })
    events = [
        {"tick": tick, "kind": kind, "entity_id": "han-li"}
        for start, stop in contact_windows(track)
        for tick, kind in ((start, "fire_contact_started"), (stop + 1, "fire_contact_ended"))
        if tick < len(track)
    ]
    return {"actions": actions, "snapshots": snapshots, "events": events}


def build_flight_replay(references: dict, predictions: dict) -> dict:
    direct = references[DEFAULT_TRIO["direct"]]
    fire = next(frame.action for frame in direct if frame.action.effort)
    initial = build_initial(DEFAULT_SEED)
    initial["entities"]["han-li"] = {
        "kind": "player",
        "position": [round(value, 6) for value in direct[0].state.position],
        "injury": round(direct[0].state.injury, 6),
    }
    return {
        "schema_version": 1,
        "world_id": f"pine-mountain-{DEFAULT_SEED}",
        "tick_rate": TICK_RATE,
        "initial": initial,
        "fire": {"start": fire.fire_start, "end": fire.fire_end, "radius": fire.radius, "effort": fire.effort},
        "branches": {branch: _serialize_track(references[case]) for branch, case in DEFAULT_TRIO.items()},
        "model_branches": {branch: _serialize_track(predictions[case]) for branch, case in DEFAULT_TRIO.items()},
    }
