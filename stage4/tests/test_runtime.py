from copy import deepcopy
import unittest
from unittest.mock import patch

import numpy as np

from stage2.dataset import ACTION_COLUMNS, CATEGORY_CODES, ENTITY_COLUMNS, PLAYER_CONTROL_COLUMNS, WEATHER_COLUMNS
from stage2.layouts import generate_layout
from stage2.simulator import fingerprint


ACTION = {name: index for index, (name, _) in enumerate(ACTION_COLUMNS)}
ENTITY = {name: index for index, (name, _) in enumerate(ENTITY_COLUMNS)}
WEATHER = {name: index for index, (name, _) in enumerate(WEATHER_COLUMNS)}
FOX = 4
PINE = 8


class PredictingModel:
    def __init__(self, change=None):
        self.inputs = []
        self.change = change

    def predict(self, batch):
        self.inputs.append({field: data.copy() for field, data in batch.items()})
        prediction = {
            "entity": batch["entity"][0, -1].copy(), "weather": batch["weather"][0, -1].copy(),
            "hit": None, "damage": 0.0, "interrupted": False,
        }
        if self.change:
            self.change(len(self.inputs), prediction)
        return prediction


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.initial = generate_layout("runtime-unit", 42, {"rain": {"pine_valley": 0.0}})

    def test_multistep_predictions_feed_the_next_window_without_teacher(self):
        from stage4.runtime import roll_out

        def change(_, result):
            result["entity"][FOX, ENTITY["injury"]] += 0.125
            result["weather"][0, WEATHER["rain"]] += 0.125

        model = PredictingModel(change)
        before = deepcopy(self.initial)
        with (
            patch("stage2.simulator.run", side_effect=AssertionError("调用了教师推演")),
            patch("stage2.simulator.update_motion", side_effect=AssertionError("调用了教师运动规则")),
            patch("stage2.simulator.update_weather", side_effect=AssertionError("调用了教师天气规则")),
            patch("stage2.simulator.apply_action", side_effect=AssertionError("调用了教师动作规则")),
        ):
            result = roll_out(model, self.initial, [], 5)

        self.assertEqual(self.initial, before)
        self.assertEqual(result["initial_state_id"], fingerprint(before))
        self.assertEqual([frame["tick"] for frame in result["snapshots"]], list(range(6)))
        self.assertEqual([frame["entities"]["fox-1"]["injury"] for frame in result["snapshots"]],
                         [0.0, 0.125, 0.25, 0.375, 0.5, 0.625])
        self.assertEqual(result["snapshots"][-1]["weather"]["pine_valley"]["rain"], 0.625)
        self.assertEqual(result["snapshots"][-1]["weather"]["pine_valley"]["target"]["rain"], 0.0)
        self.assertEqual(model.inputs[0]["entity"].shape, (1, 4, 10, len(ENTITY_COLUMNS)))
        self.assertEqual(model.inputs[0]["weather"].shape, (1, 4, 3, len(WEATHER_COLUMNS)))
        np.testing.assert_array_equal(model.inputs[0]["history_valid"], [[False, False, False, True]])
        np.testing.assert_array_equal(model.inputs[4]["entity"][0, :, FOX, ENTITY["injury"]],
                                      [0.125, 0.25, 0.375, 0.5])
        np.testing.assert_array_equal(model.inputs[4]["weather"][0, :, 0, WEATHER["rain"]],
                                      [0.125, 0.25, 0.375, 0.5])

    def test_active_commands_follow_their_issue_order_and_current_action_is_separate(self):
        from stage4.runtime import roll_out

        model = PredictingModel()
        player_position = self.initial["entities"]["han-li"]["position"]
        actions = [
            {"tick": 1, "kind": "navigate", "destination": player_position, "speed": 10},
            {"tick": 1, "kind": "aim_fire", "source": "fox-1", "aim": player_position},
            {"tick": 2, "kind": "navigate", "destination": player_position, "speed": 12},
            {"tick": 3, "kind": "steer", "throttle": 0.5},
            {"tick": 4, "kind": "look", "direction": [0, 1, 0]},
        ]
        roll_out(model, self.initial, actions, 4)

        kinds = ACTION["kind"]
        code = CATEGORY_CODES["action"]
        inputs = model.inputs
        self.assertEqual(inputs[0]["actions"].shape, (1, 4, 4, len(ACTION_COLUMNS)))
        self.assertEqual(inputs[0]["commands"].shape, (1, 4, len(ACTION_COLUMNS)))
        self.assertFalse(inputs[0]["command_valid"].any())
        self.assertEqual(inputs[0]["action_valid"][0, :, :, kinds].sum(), 2)
        self.assertEqual(inputs[0]["actions"][0, -1, :2, kinds].tolist(), [code["navigate"], code["aim_fire"]])
        self.assertEqual(inputs[1]["commands"][0, :2, kinds].tolist(), [code["navigate"], code["aim_fire"]])
        self.assertEqual(inputs[1]["commands"][0, 0, ACTION["speed"]], 10)
        self.assertEqual(inputs[1]["actions"][0, -1, 0, ACTION["speed"]], 12)
        self.assertEqual(inputs[2]["commands"][0, :2, kinds].tolist(), [code["aim_fire"], code["navigate"]])
        self.assertEqual(inputs[3]["commands"][0, 0, kinds], code["aim_fire"])
        self.assertFalse(inputs[3]["command_valid"][0, 1:].any())
        self.assertEqual(inputs[3]["actions"][0, :, 0, kinds].tolist(),
                         [code["navigate"], code["navigate"], code["steer"], code["look"]])

    def test_hidden_actions_produce_identical_inputs_and_keep_step_zero_controls(self):
        from stage4.runtime import roll_out

        player = self.initial["entities"]["han-li"]
        player["flight_controls"] = {"throttle": 0.75, "brake": True, "velocity": [2, 0, 0]}
        wait, cast = PredictingModel(), PredictingModel()
        wait_result = roll_out(wait, self.initial, [], 2, hide_actions=True)
        cast_result = roll_out(cast, self.initial, [
            {"tick": 1, "kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": "light"},
            {"tick": 2, "kind": "steer", "throttle": 1.0},
        ], 2, hide_actions=True)

        for left, right in zip(wait.inputs, cast.inputs, strict=True):
            self.assertEqual(left.keys(), right.keys())
            for field in left:
                np.testing.assert_array_equal(left[field], right[field], err_msg=field)
            for field in ("actions", "action_valid", "commands", "command_valid"):
                self.assertFalse(right[field].any())
            self.assertFalse(right["entity"][..., PLAYER_CONTROL_COLUMNS].any())
            self.assertFalse(right["entity_valid"][..., PLAYER_CONTROL_COLUMNS].any())
        self.assertEqual(wait_result["snapshots"], cast_result["snapshots"])
        self.assertEqual(cast_result["snapshots"][0]["entities"]["han-li"]["flight_controls"], player["flight_controls"])
        self.assertEqual(cast_result["events"], [])

    def test_events_publish_model_damage_and_irreversible_state_once(self):
        from stage4.runtime import roll_out

        def change(tick, result):
            result["entity"][FOX, ENTITY["alive"]] = tick != 1
            result["entity"][FOX, ENTITY["injury"]] = 0.25
            result["entity"][FOX, ENTITY["phase"]] = CATEGORY_CODES["phase"]["dead" if tick == 1 else "idle"]
            result["entity"][PINE, ENTITY["burning"]] = tick == 1
            result["entity"][PINE, ENTITY["scorched"]] = False
            if tick == 1:
                result.update(hit=FOX, damage=0.25, interrupted=False)

        model = PredictingModel(change)
        result = roll_out(model, self.initial, [
            {"tick": 1, "kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": "light"},
            {"tick": 2, "kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": "heavy"},
        ], 2)

        events = result["events"]
        self.assertEqual([event["kind"] for event in events],
                         ["spell_cast", "spell_hit", "entity_death", "pine_ignited", "spell_cast", "spell_miss",
                          "pine_extinguished"])
        self.assertEqual([event["event_id"] for event in events], list(range(1, 8)))
        self.assertEqual(events[1]["entity_ids"], ["han-li", "fox-1"])
        self.assertEqual(events[1]["details"]["damage"], 0.25)
        self.assertEqual(events[1]["details"]["target"], "fox-1")
        first, last = (frame["entities"] for frame in result["snapshots"][1:])
        self.assertEqual(first["fox-1"]["injury"], 0.25)
        self.assertFalse(last["fox-1"]["alive"])
        self.assertEqual(last["fox-1"]["phase"], "dead")
        self.assertEqual(last["fox-1"]["death_tick"], 1)
        self.assertFalse(last["pine-1"]["burning"])
        self.assertTrue(last["pine-1"]["scorched"])

    def test_repeated_death_prediction_preserves_unknown_original_death_time(self):
        from stage4.runtime import roll_out

        self.initial["entities"]["fox-1"].update(alive=False, phase="dead")

        def change(tick, result):
            result["entity"][FOX, ENTITY["death_tick"]] = tick

        result = roll_out(PredictingModel(change), self.initial, [], 1)

        self.assertNotIn("death_tick", result["snapshots"][1]["entities"]["fox-1"])
        self.assertEqual([event["kind"] for event in result["events"]], ["repeated_death_prediction"])
        self.assertIsNone(result["events"][0]["details"]["death_tick"])

    def test_beast_casting_predictions_publish_fire_transitions(self):
        from stage4.runtime import roll_out

        self.initial["entities"]["fox-1"]["phase"] = "casting"

        def change(tick, result):
            phase = ("casting", "recovering", "casting", "casting", "recovering")[tick - 1]
            result["entity"][FOX, ENTITY["phase"]] = CATEGORY_CODES["phase"][phase]

        result = roll_out(PredictingModel(change), self.initial, [], 5)

        fire = [event for event in result["events"] if event["kind"] in {"fire_started", "fire_ended"}]
        self.assertEqual([(event["tick"], event["kind"], event["entity_ids"]) for event in fire], [
            (1, "fire_started", ["fox-1"]), (2, "fire_ended", ["fox-1"]),
            (3, "fire_started", ["fox-1"]), (5, "fire_ended", ["fox-1"]),
        ])
        self.assertEqual([event["details"] for event in fire], [
            {"source": "fox-1", "stream_id": "fire-fox-1", "phase_step": tick} for tick in (1, 2, 3, 5)
        ])

    def test_casting_can_end_before_first_fire_publication(self):
        from stage4.runtime import roll_out

        self.initial["entities"]["fox-1"]["phase"] = "casting"

        def change(_, result):
            result["entity"][FOX, ENTITY["phase"]] = CATEGORY_CODES["phase"]["recovering"]

        result = roll_out(PredictingModel(change), self.initial, [], 1)

        self.assertEqual([event["kind"] for event in result["events"]], ["beast_phase"])

    def test_positions_below_ground_and_outside_map_are_preserved(self):
        from stage4.runtime import roll_out

        positions = ([-99, -500, 99], [0, -500, 0])

        def change(tick, result):
            axes = [ENTITY[f"position.{axis}"] for axis in "xyz"]
            result["entity"][FOX, axes] = positions[tick - 1]

        model = PredictingModel(change)
        result = roll_out(model, self.initial, [], 2)

        first, second = (frame["entities"]["fox-1"] for frame in result["snapshots"][1:])
        self.assertEqual(first["position"], positions[0])
        self.assertEqual(first["region"], "")
        self.assertEqual(second["position"], positions[1])
        self.assertFalse(model.inputs[1]["entity_valid"][0, -1, FOX, ENTITY["region"]])

    def test_fire_configuration_remains_static_when_actions_are_hidden(self):
        from stage4.runtime import roll_out

        baseline = PredictingModel()
        roll_out(baseline, self.initial, [], 1)
        self.initial["entities"]["fox-1"].update(fire_effort=0.42, fire_radius=1.2, fire_direction=[1, 0, 0])
        actions = [{"tick": 1, "kind": "aim_fire", "source": "fox-1", "direction": [0, 1, 0]}]
        shown, hidden = PredictingModel(), PredictingModel()
        roll_out(shown, self.initial, actions, 2)
        roll_out(hidden, self.initial, actions, 2, hide_actions=True)

        setup = shown.inputs[0]["fire_setup"]
        self.assertEqual(setup.shape, (1, 10, 14))
        self.assertFalse(np.array_equal(setup[0, FOX], baseline.inputs[0]["fire_setup"][0, FOX]))
        np.testing.assert_array_equal(shown.inputs[1]["fire_setup"], setup)
        for batch in hidden.inputs:
            np.testing.assert_array_equal(batch["fire_setup"], setup)
        self.assertTrue(shown.inputs[1]["command_valid"].any())
        self.assertFalse(hidden.inputs[1]["command_valid"].any())

    def test_model_fire_exposure_validity_survives_into_the_next_input(self):
        from stage4.runtime import roll_out

        column = ENTITY["fire_exposure"]

        def change(tick, result):
            result["entity_valid"] = model.inputs[-1]["entity_valid"][0, -1].copy()
            result["entity_valid"][0, column] = True
            result["entity"][0, column] = 0.0 if tick == 1 else 1.25

        model = PredictingModel(change)
        result = roll_out(model, self.initial, [], 2)

        self.assertFalse(model.inputs[0]["entity_valid"][0, -1, 0, column])
        self.assertTrue(model.inputs[1]["entity_valid"][0, -1, 0, column])
        self.assertEqual(model.inputs[1]["entity"][0, -1, 0, column], 0.0)
        self.assertEqual(result["snapshots"][2]["entities"]["han-li"]["fire_exposure"], 1.25)


if __name__ == "__main__":
    unittest.main()
