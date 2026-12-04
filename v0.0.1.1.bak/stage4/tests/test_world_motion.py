from collections import defaultdict
from copy import deepcopy
from math import dist
from types import SimpleNamespace
import unittest

import numpy as np

from stage2.layouts import generate_layout
from stage2.simulator import run
from stage4.world_control import WorldControl


def _events(trace):
    result = defaultdict(list)
    for event in trace["events"]:
        result[event["tick"]].append(event)
    return result


class WorldMotionTests(unittest.TestCase):
    def test_offline_velocity_changes_fit_player_acceleration(self):
        from stage4.world_motion import advance_motion, fit_motion, motion_rows

        world = generate_layout("motion-acceleration", 21)
        player = world["entities"]["han-li"]
        player["position"][1] += 15
        player["flight_controls"] = {"velocity": [0.0, 10.0, 0.0]}
        previous = deepcopy(world)
        player["velocity"] = [0.0, 0.5, 0.0]
        player["position"][1] += 0.5 / 24
        controller = SimpleNamespace(routes={})
        weights = fit_motion(motion_rows(previous, world, controller, [], 1))

        start = previous["entities"]["han-li"]["position"][:]
        advance_motion(weights, previous, controller, 1, lambda *args, **details: None)
        self.assertAlmostEqual(previous["entities"]["han-li"]["velocity"][1], 0.5)
        self.assertAlmostEqual(previous["entities"]["han-li"]["position"][1], start[1] + 0.5 / 24)

    def test_interruption_preserves_first_recovery_frame(self):
        from stage4.world_motion import advance_motion, fit_motion

        world = generate_layout("motion-interruption", 17)
        fox = world["entities"]["fox-1"]
        fox.update(phase="recovering", phase_tick=0, injury=0.4)
        weights = fit_motion([("fox.recovery_ticks", 2), ("fox.healing", 0.24)])
        observed = []

        def emit(tick, kind, entity_ids, **details):
            if entity_ids == ["fox-1"]:
                observed.append((tick, kind, details["phase"]))

        control = SimpleNamespace(routes={})
        advance_motion(weights, world, control, 8, emit, interrupted_ids=("fox-1",))
        self.assertAlmostEqual(fox["injury"], 0.39)
        self.assertEqual(fox["phase_tick"], 0)
        advance_motion(weights, world, control, 10, emit, dt_ticks=2)
        self.assertEqual(observed, [(10, "beast_phase", "patrol")])

    def test_learned_motion_replays_unseen_multibeast_trajectory(self):
        from stage4.world_motion import advance_motion, fit_motion, motion_calibration_cases, motion_rows

        rows = []
        for case in motion_calibration_cases(count=2):
            initial = case["initial"]
            actions = case["branches"]["steering"]
            trace = run(initial, actions, case["duration_ticks"])
            events = _events(trace)
            for before, after in zip(trace["snapshots"], trace["snapshots"][1:]):
                tick = after["tick"]
                rows.extend(motion_rows(before, after, SimpleNamespace(routes={}), events[tick], tick))
        labels = {name for name, _ in rows}
        self.assertTrue({"player.cruise_acceleration", "player.boost_acceleration", "player.brake_acceleration",
                         "fox.healing", "crow.healing", "fox.patrol_speed", "crow.patrol_speed",
                         "fox.charging_ticks", "crow.casting_ticks"}.issubset(labels))
        weights = fit_motion(rows)

        world = generate_layout("motion-holdout", 272, {"entities": {
            "fox-1": {"injury": 0.61}, "crow-2": {"injury": 0.43},
        }})
        player = world["entities"]["han-li"]
        player["position"][1] += 40
        visitor = world["entities"]["nangong-wan"]["position"]
        navigation = [visitor[0], visitor[1] + 3, visitor[2]]
        actions = [
            {"tick": 1, "kind": "steer", "lift": 1.0},
            {"tick": 13, "kind": "navigate", "entity": "nangong-wan", "destination": navigation,
             "speed": 12, "auto_face": True},
            {"tick": 39, "kind": "steer", "boost": True},
            {"tick": 81, "kind": "steer", "brake": True},
        ]
        trace = run(world, actions, 360)
        control = WorldControl(world)
        by_tick = defaultdict(list)
        for action in actions:
            by_tick[action["tick"]].append(action)
        actual_events = []

        def emit(tick, kind, entity_ids, **details):
            actual_events.append((tick, entity_ids, details["phase"]))

        max_distance = 0.0
        for expected in trace["snapshots"][1:]:
            tick = expected["tick"]
            control.apply(world, by_tick[tick], tick, emit)
            advance_motion(weights, world, control, tick, emit)
            for key in ("han-li", "fox-1", "fox-2", "crow-1", "crow-2", "nangong-wan"):
                entity = world["entities"][key]
                reference = expected["entities"][key]
                max_distance = max(max_distance, dist(entity["position"], reference["position"]))
                self.assertEqual((entity["region"], entity["phase"], entity["phase_tick"]),
                                 (reference["region"], reference["phase"], reference["phase_tick"]))
        self.assertLess(max_distance, 1e-4)
        np.testing.assert_allclose(world["entities"]["nangong-wan"]["direction"], [0, 1, 0])
        self.assertEqual(actual_events, [(event["tick"], event["entity_ids"], event["details"]["phase"])
                                        for event in trace["events"] if event["kind"] == "beast_phase"])
