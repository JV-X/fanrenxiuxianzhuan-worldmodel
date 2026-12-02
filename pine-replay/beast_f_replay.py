"""将双灵兽参考和自训轨迹导出为 Godot 同帧回放。"""

from beast_dynamics import BRANCHES, LEAVE_TICK, RETURN_TICK, SPECIES, TICK_RATE
from simulate_replay import DEFAULT_SEED, REGIONS, build_initial


def point(values: tuple) -> list[float]:
    return [round(value, 6) for value in values]


def serialize(track: list) -> dict:
    snapshots, actions, events = [], [], []
    previous = None
    previous_phases = {}
    for tick, frame in enumerate(track):
        state, action = frame.state, frame.action
        if action != previous:
            command = {"tick": tick, "rain": action.rain, "velocity": action.velocity, "away": action.away}
            if action.sword:
                command["sword"] = {"effort": action.sword.effort, "aim": action.sword.aim, "reach": action.sword.reach}
            actions.append(command)
        previous = action
        region = "ridge" if state.player.position[0] >= REGIONS["ridge"]["x_range"][0] else "pine_valley"
        snapshots.append({
            "tick": tick,
            "weather": {"wetland": 0.0, "pine_valley": action.rain, "ridge": 0.0},
            "entities": {
                "han-li": {"position": point(state.player.position), "look_at": [0, 2, 0], "region_id": region},
                "fox-1": {
                    "phase": "idle" if state.fox.phase == "patrol" else state.fox.phase,
                    "fire_target_id": "pine-1" if state.fox.phase == "casting" else None,
                },
                "pine-1": {"moisture": round(state.pine.moisture, 6), "burning": state.pine.burning, "scorched": state.pine.scorched, "heat": round(state.pine.heat, 6)},
            },
            "beasts": {
                animal.entity_id: {
                    "position": point(animal.position), "phase": animal.phase, "injury": round(animal.injury, 6),
                    "heading": animal.heading, "phase_age": animal.age,
                }
                for animal in (getattr(state, kind) for kind in SPECIES)
            },
            "player_injury": round(state.player.injury, 6), "away": action.away,
            "sword_ray": frame.ray, "hit": frame.hit, "interrupted": frame.interrupted,
        })
        for animal in (state.fox, state.crow):
            if previous_phases.get(animal.entity_id) != animal.phase:
                previous_phases[animal.entity_id] = animal.phase
                events.append({
                    "tick": tick, "kind": animal.phase, "entity_id": animal.entity_id, "event_id": len(events) + 1,
                })
        for kind, entity in (
            ("sword_cast" if frame.ray else None, "han-li"),
            ("sword_hit" if frame.hit else None, state.fox.entity_id),
            ("cast_interrupted" if frame.interrupted else None, state.fox.entity_id),
            (frame.pine_event, "pine-1"),
            ("left_valley" if action.away and tick == LEAVE_TICK else None, "han-li"),
            ("returned" if tick == RETURN_TICK and track[tick - 1].action.away else None, "han-li"),
        ):
            if kind:
                events.append({"tick": tick, "kind": kind, "entity_id": entity, "event_id": len(events) + 1})
    return {"actions": actions, "snapshots": snapshots, "events": events}


def build_beast_replay(references: dict, predictions: dict) -> dict:
    initial = build_initial(DEFAULT_SEED)
    opening = references["wait"][0].state
    initial["entities"]["han-li"]["position"] = point(opening.player.position)
    start = serialize(references["wait"][:1])["snapshots"][0]
    initial["beasts"] = start["beasts"]
    initial["entities"]["fox-1"]["position"] = start["beasts"]["fox-1"]["position"]
    initial["entities"]["crow-1"] = {"kind": "fire_crow", "position": start["beasts"]["crow-1"]["position"]}
    initial["entities"]["han-li"]["injury"] = start["player_injury"]
    return {
        "schema_version": 1, "tick_rate": TICK_RATE, "world_id": f"pine-mountain-{DEFAULT_SEED}",
        "initial": initial,
        "branches": {key: serialize(references[key]) for key in BRANCHES},
        "model_branches": {key: serialize(predictions[key]) for key in BRANCHES},
    }
