from copy import deepcopy
import unittest

import numpy as np


def actor(kind, position, **fields):
    return {
        "kind": kind, "position": list(position), "region": "pine_valley", "alive": True,
        "injury": 0.0, "velocity": [0.0, 0.0, 0.0], "phase": "idle", **fields,
    }


class StoryEventsTests(unittest.TestCase):
    def setUp(self):
        self.world = {
            "terrain": {
                "origin_xz": [-20, -20], "spacing": 40, "heights": [[1, 1], [1, 1]],
                "region_ids": [["pine_valley", "pine_valley"], ["pine_valley", "pine_valley"]],
            },
            "entities": {
                "han-li": actor("player", (0, 9, 0)),
                "guest-18": actor("nangong_wan", (9, 9, 0), role="nangong-wan"),
                "beast-12": actor("mo_jiao", (-8, 9, 0), role="mo-jiao", injury=0.3),
                "zi-ling": actor("zi_ling", (0, 9, -2), veiled=True),
            },
        }
        self.events = []

    def emit(self, tick, kind, ids, **details):
        self.events.append({"tick": tick, "kind": kind, "entity_ids": ids, "details": details})

    def advance(self, tick, actions, predictions, proposed=None):
        from stage4.world_events import publish_story

        if proposed is None:
            proposed = deepcopy(self.world["entities"])
        publish_story(self.world, proposed, actions, predictions, tick, self.emit)
        self.world["entities"] = proposed
        return proposed

    def test_features_use_proposed_player_position_and_all_three_pairs(self):
        from stage4.world_events import story_features

        prior = deepcopy(self.world)
        proposed = deepcopy(self.world["entities"])
        proposed["han-li"]["position"] = [2, 10, 0]
        proposed["guest-18"]["position"] = [4.5, 10, 0]
        proposed["beast-12"]["position"] = [0, 10, 0]
        proposed["zi-ling"]["position"] = [2, 13, 0]
        proposed["beast-12"]["injury"] = 0.7

        features = story_features(self.world, proposed, [])

        self.assertEqual(features["summon"].shape, (0, 4))
        np.testing.assert_allclose(features["death"], [1, 1.125, 0.3, 0.7, 1, 0])
        np.testing.assert_allclose(features["veil"], [1, 1.5])
        self.assertEqual(self.world, prior)
        self.assertEqual(proposed["beast-12"]["position"], [0, 10, 0])

    def test_post_summon_candidates_depend_on_selected_arrivals(self):
        from stage4.world_events import story_features

        proposed = deepcopy(self.world["entities"])
        actions = [{"kind": "summon", "target": target} for target in ("guest-18", "mo-jiao", "zi-ling")]
        features = story_features(self.world, proposed, actions, summon_predictions=[1, 1, 4])
        skipped = story_features(self.world, proposed, actions, summon_predictions=[1, 0, 4])

        np.testing.assert_array_equal(features["summon"], [[1, 1, 0, 1], [1, 1, 0, 1], [0, 0, 0, 1]])
        self.assertAlmostEqual(features["death"][1], 0.625)
        self.assertGreater(skipped["death"][1], 1)
        self.assertEqual(proposed["guest-18"]["position"], [9, 9, 0])

    def test_summon_keeps_alias_and_publishes_ground_landing(self):
        self.world["entities"]["han-li"]["position"] = [0, 1, 0]
        first = self.advance(3, [{"kind": "summon", "target": "mo-jiao"}], {"summon": [1]})
        self.assertNotIn("mo-jiao", first)
        self.assertEqual(first["beast-12"]["injury"], 0.3)
        self.assertEqual(first["beast-12"]["position"], [-1.25, 1, 0])
        self.assertEqual(self.events, [{
            "tick": 3, "kind": "summon_arrival", "entity_ids": ["han-li", "beast-12"],
            "details": {"target_id": "beast-12", "position": [-1.25, 1, 0]},
        }])

    def test_summon_returns_an_absent_actor_to_play(self):
        self.world["entities"]["guest-18"]["present"] = False
        self.world["entities"]["beast-12"]["position"] = [-1, 9, 0]

        entities = self.advance(1, [{"kind": "summon", "target": "nangong-wan"}],
                                {"summon": [1], "death": 2})

        self.assertTrue(entities["guest-18"]["present"])
        self.assertFalse(entities["beast-12"]["alive"])
        self.assertEqual([event["kind"] for event in self.events],
                         ["summon_arrival", "entity_death", "mo_jiao_encounter"])

    def test_both_summon_orders_publish_death_then_playback_then_veil(self):
        for first_target, second_target in (("mo-jiao", "nangong-wan"), ("nangong-wan", "mo-jiao")):
            with self.subTest(first=first_target):
                self.setUp()
                self.world["entities"]["zi-ling"]["position"] = [0, 9, 8]
                first = self.advance(1, [{"kind": "summon", "target": first_target}], {"summon": [1]})
                self.assertTrue(first["beast-12"]["alive"])
                proposal = deepcopy(first)
                proposal["zi-ling"]["position"] = [0, 9, 1]
                second = self.advance(2, [{"kind": "summon", "target": second_target}],
                                      {"summon": [1], "death": 2, "veil": 1}, proposal)

                self.assertEqual([(e["kind"], e["tick"]) for e in self.events], [
                    ("summon_arrival", 1), ("summon_arrival", 2), ("entity_death", 2),
                    ("mo_jiao_encounter", 2), ("veil_removed", 2),
                ])
                dragon = second["beast-12"]
                self.assertEqual((dragon["alive"], dragon["phase"], dragon["death_cause"], dragon["death_tick"]),
                                 (False, "dead", "encounter", 2))
                self.assertEqual(self.events[-2]["entity_ids"], ["han-li", "guest-18", "beast-12"])
                self.assertEqual(self.events[-2]["details"], {"target_id": "beast-12", "death_tick": 2})
                self.assertFalse(second["zi-ling"]["veiled"])

    def test_no_transition_is_inferred_from_generic_snapshot_flags_or_geometry(self):
        proposed = deepcopy(self.world["entities"])
        proposed["guest-18"]["position"] = [1, 9, 0]
        proposed["beast-12"].update(position=[-1, 9, 0], alive=False, phase="dead", death_tick=99,
                                    death_cause="encounter", injury=1.0)
        proposed["zi-ling"]["veiled"] = False

        committed = self.advance(1, [], {"death": 0, "veil": 0}, proposed)

        self.assertTrue(committed["beast-12"]["alive"])
        self.assertEqual(committed["beast-12"]["phase"], "idle")
        self.assertNotIn("death_tick", committed["beast-12"])
        self.assertTrue(committed["zi-ling"]["veiled"])
        self.assertEqual(self.events, [])

    def test_combat_death_has_priority_and_preserves_record_on_resummon(self):
        proposed = deepcopy(self.world["entities"])
        proposed["beast-12"].update(injury=1.0, alive=False, death_cause="ordinary")
        committed = self.advance(7, [], {"death": 2, "veil": 1}, proposed)
        original = deepcopy(committed["beast-12"])
        proposed = deepcopy(committed)
        proposed["beast-12"].update(alive=True, death_cause="encounter", death_tick=8)
        proposed["zi-ling"]["veiled"] = True

        result = self.advance(8, [{"kind": "summon", "target": "mo-jiao"}],
                              {"summon": [2], "death": 2, "veil": 1}, proposed)

        self.assertEqual(original["death_cause"], "ordinary")
        self.assertEqual(original["death_tick"], 7)
        self.assertEqual(result["beast-12"], original)
        self.assertFalse(result["zi-ling"]["veiled"])
        self.assertEqual([event["kind"] for event in self.events],
                         ["entity_death", "veil_removed", "summon_rejected", "repeated_death_prediction"])
        self.assertEqual(self.events[-2]["details"], {
            "target_id": "beast-12", "reason": "dead", "message": "墨蛟已死",
        })

    def test_model_rejection_leaves_state_untouched(self):
        actions = [{"kind": "summon", "target": target} for target in ("zi-ling", "mo-jiao")]
        self.world["entities"]["han-li"]["alive"] = False
        before = deepcopy(self.world["entities"])
        result = self.advance(2, actions, {"summon": [4, 3]}, deepcopy(before))

        self.assertEqual(result, before)
        self.assertEqual([(event["details"]["reason"], event["details"]["target_id"]) for event in self.events],
                         [("unknown_target", "zi-ling"), ("no_caster", "beast-12")])

    def test_model_ordinary_death_does_not_publish_playback(self):
        result = self.advance(4, [], {"death": 1})

        self.assertEqual(result["beast-12"]["death_cause"], "ordinary")
        self.assertEqual([event["kind"] for event in self.events], ["entity_death"])

    def test_wrong_summon_prediction_count_cannot_publish_partial_arrivals(self):
        actions = [{"kind": "summon", "target": target} for target in ("mo-jiao", "nangong-wan")]
        proposed = deepcopy(self.world["entities"])

        with self.assertRaises(ValueError):
            self.advance(1, actions, {"summon": [1]}, proposed)

        self.assertEqual(self.events, [])
        self.assertEqual(proposed, self.world["entities"])

    def test_story_targets_follow_applied_actions_and_named_entities(self):
        from stage4.world_events import story_targets

        applied = [
            {"tick": 7, "kind": "summon", "target": "mo-jiao"},
            {"tick": 7, "kind": "cast", "target": "beast-12"},
            {"tick": 7, "kind": "summon", "target": "zi-ling"},
        ]
        self.emit(6, "summon_arrival", ["han-li", "guest-18"], target_id="guest-18")
        self.emit(7, "summon_arrival", ["han-li", "beast-12"], target_id="beast-12")
        self.emit(7, "summon_rejected", [], target_id="zi-ling", reason="unknown_target")
        self.emit(7, "entity_death", ["guest-18"], target_id="guest-18", death_cause="ordinary")
        self.emit(7, "entity_death", ["beast-12"], target_id="beast-12", death_cause="encounter")
        self.emit(7, "veil_removed", ["han-li", "zi-ling"], target_id="zi-ling")
        record = {
            "actions": [{"kind": "language_request", "tick": 7}], "applied_actions": applied,
            "snapshots": [{"tick": 7, "entities": self.world["entities"]}], "events": self.events,
        }

        labels = story_targets(record, 7)

        np.testing.assert_array_equal(labels["summon"], [1, 4])
        self.assertEqual(labels["death"], 2)
        self.assertEqual(labels["veil"], 1)
        self.assertEqual(story_targets(record, 8)["death"], 0)


if __name__ == "__main__":
    unittest.main()
