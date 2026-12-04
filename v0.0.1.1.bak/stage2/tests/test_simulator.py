import unittest

from stage2.layouts import generate_layout
from stage2.simulator import run


class SimulatorTest(unittest.TestCase):
    def test_atomic_story_and_reproducible_weather(self):
        initial = generate_layout("integration", 3, {"together": False, "rain": 0})
        actions = [
            {"tick": 1, "kind": "summon", "target": "nangong-wan"},
            {"tick": 2, "kind": "summon", "target": "mo-jiao"},
            {"tick": 3, "kind": "summon", "target": "mo-jiao"},
            {"tick": 10, "kind": "set_weather", "scope": "global", "goal": "rain"},
        ]
        result = run(initial, actions, 72)
        self.assertEqual(result, run(initial, actions, 72))
        self.assertTrue(initial["entities"]["mo-jiao"]["alive"])
        self.assertEqual([e["tick"] for e in result["events"] if e["kind"] == "mo_jiao_encounter"], [2])
        self.assertEqual(result["playback_starts"][0][2], 2)
        self.assertFalse(result["snapshots"][2]["entities"]["mo-jiao"]["alive"])
        self.assertTrue(all(area["rain"] > 0 for area in result["snapshots"][-1]["weather"].values()))

    def test_checkpoint_run_keeps_ordered_visible_steps(self):
        initial = generate_layout("short", 13)
        result = run(initial, [], 12, keep_ticks={8, 12})
        self.assertEqual([row["tick"] for row in result["snapshots"]], [0, 8, 12])
        self.assertEqual([row["tick"] for row in result["visibility"]], list(range(13)))

    def test_bound_event_wait_does_not_execute_on_wrong_target(self):
        initial = generate_layout("wait", 8, {"rain": 0.0})
        actions = [{"tick": 1, "kind": "language_request", "request_id": 1, "template": [
            {"kind": "cast", "spell": "sword_qi", "target": "fox-1", "reach": 0.01},
            {"kind": "wait_for_hit", "spell": "sword_qi", "target": "fox-1", "cast_index": 0},
            {"kind": "set_weather", "scope": "global", "goal": "rain"},
        ]}]
        result = run(initial, actions, 10)
        self.assertNotIn("weather_set", [record["kind"] for record in result["events"]])
        self.assertIn("cast_did_not_hit_target", [record["reason"] for record in result["language_feedback"]])

    def test_current_aim_does_not_substitute_for_missing_opening_snapshot(self):
        initial = generate_layout("binding", 22)
        action = {"tick": 1, "kind": "language_request", "request_id": 2, "aim_target": "fox-1",
                  "template": [{"kind": "cast", "spell": "sword_qi", "target": "recent_aim"}]}
        result = run(initial, [action], 2)
        self.assertEqual(result["applied_actions"], [])
        rejection = next(event for event in result["events"] if event["kind"] == "language_rejected")
        self.assertEqual(rejection["details"]["reason"], "missing_aim_snapshot")

    def test_look_changes_observation_without_moving_renamed_player(self):
        initial = generate_layout("view", 1)
        entities = initial["entities"]
        player = entities["player-42"] = entities.pop("han-li")
        pine = entities["pine-1"]
        down = [target - origin for target, origin in zip(pine["position"], player["position"], strict=True)]
        up = [-axis for axis in down]
        actions = [
            {"tick": 1, "kind": "look", "direction": up, "fov": 40, "range": 80},
            {"tick": 2, "kind": "look", "direction": down, "fov": 40, "range": 80},
        ]
        result = run(initial, actions, 2)
        self.assertNotIn("pine-1", result["visibility"][1]["visible_ids"])
        self.assertIn("pine-1", result["visibility"][2]["visible_ids"])
        self.assertEqual(result["snapshots"][2]["entities"]["player-42"]["position"], player["position"])
        self.assertEqual(result["snapshots"][2]["view"]["fov"], 40)
