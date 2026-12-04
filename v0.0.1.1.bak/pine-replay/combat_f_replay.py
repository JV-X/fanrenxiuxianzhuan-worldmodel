"""导出八条固定分支及参考和模型的可重放状态。"""

from combat_dynamics import BRANCHES, FIRE_END, FIRE_START, PHASES, TICK_RATE
from simulate_replay import DEFAULT_SEED, build_initial


def _serialize(track: list) -> dict:
    snapshots, actions, events = [], [], []
    previous_action = track[0].action
    for tick, frame in enumerate(track):
        state, action = frame.state, frame.action
        if tick == 0 or action != previous_action:
            inputs = {
                "tick": tick, "rain": action.rain, "velocity": action.velocity,
                "scheduled_phase": action.spell, "fire_effort": action.fire_effort,
            }
            if action.sword:
                inputs["sword"] = {"effort": action.sword.effort, "aim": action.sword.aim, "reach": action.sword.reach}
            actions.append(inputs)
        previous_action = action
        snapshots.append({
            "tick": tick,
            "weather": {"wetland": 0.0, "pine_valley": action.rain, "ridge": 0.0},
            "entities": {
                "han-li": {"position": state.player.position, "look_at": FIRE_START, "region_id": "pine_valley"},
                "fox-1": {
                    "phase": state.phase if state.phase != "interrupted" else "idle",
                    "fire_target_id": "pine-1" if state.phase == "casting" else None,
                },
                "pine-1": {
                    "moisture": round(state.pine.moisture, 6), "heat": round(state.pine.heat, 6),
                    "burning": state.pine.burning, "scorched": state.pine.scorched,
                },
            },
            "combat": {
                "phase": state.phase, "fox_injury": round(state.fox_injury, 6),
                "player_injury": round(state.player.injury, 6), "exposure": round(frame.exposure, 6),
                "sword_ray": frame.ray, "hit": frame.hit, "interrupt": frame.interrupt,
            },
        })
        for kind, entity in (
            ("sword_cast" if frame.ray else None, "han-li"),
            ("sword_hit" if frame.hit else None, "fox-1"),
            ("cast_interrupted" if frame.interrupt else None, "fox-1"),
            (frame.pine_event, "pine-1"),
        ):
            if kind:
                events.append({"tick": tick, "kind": kind, "entity_id": entity, "event_id": len(events) + 1})
    return {"snapshots": snapshots, "actions": actions, "events": events}


def build_combat_replay(reference: dict, predictions: dict) -> dict:
    keys = [f"{phase}_{branch}" for phase in PHASES for branch in BRANCHES]
    initial = build_initial(DEFAULT_SEED)
    state = reference[keys[0]][0].state
    initial["entities"]["han-li"] = {"kind": "player", "position": state.player.position, "injury": state.player.injury}
    return {
        "schema_version": 1, "tick_rate": TICK_RATE, "world_id": f"pine-mountain-{DEFAULT_SEED}",
        "initial": initial, "fire": {"start": FIRE_START, "end": FIRE_END, "radius": 0.66},
        "branches": {key: _serialize(reference[key]) for key in keys},
        "model_branches": {key: _serialize(predictions[key]) for key in keys},
    }
