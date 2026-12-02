from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np


class DatasetSplitTests(unittest.TestCase):
    def test_layout_family_split_keeps_all_short_variants_in_dev_budget(self):
        from stage2.dataset import _requests

        known = {variant for _, _, _, variants, *_ in _requests(50, 4, 720, 0, 17) for variant in variants}
        actual = {variant for _, split, _, variants, *_ in _requests(50, 4, 720, 0, 17)
                  if split == "dev" for variant in variants}
        self.assertEqual(actual, known)

    def test_formal_layout_families_and_backup_seeds_cannot_be_admitted(self):
        from stage2.dataset import SplitGuard

        guard = SplitGuard([{"layout_family": "exam-a", "seed": 101, "backup_seeds": [201, 301]}])
        with self.assertRaises(ValueError):
            guard.admit("train", "exam-a", 8)
        with self.assertRaises(ValueError):
            guard.admit("dev", "different-family", 201)
        guard.admit("train", "other-family", 10)
        guard.admit("train", "other-family", 11)
        with self.assertRaises(ValueError):
            guard.admit("dev", "other-family", 19)
        with self.assertRaises(ValueError):
            guard.admit("dev", "yet-another-family", 10)

    def test_training_statistics_only_use_training_values_with_valid_masks(self):
        from stage2.dataset import TrainingStatistics

        statistics = TrainingStatistics()
        statistics.add("train", "test", np.array([[1.0, 8.0], [3.0, 100.0]]),
                       np.array([[True, True], [True, False]]))
        statistics.add("dev", "test", np.array([[800.0, 800.0]]), np.array([[True, True]]))
        self.assertEqual(statistics.report()["test"], {"count": [2, 1], "mean": [2.0, 8.0], "std": [1.0, 0.0]})

    def test_formal_combination_emerging_mid_trajectory_is_rejected(self):
        from stage2.dataset import reject_formal_combinations

        before = {"tick": 0, "entities": {
            "han-li": {"region": "wetland", "position": [0, 0, 12]},
            "nangong-wan": {"region": "wetland", "position": [1, 0, 0]},
            "mo-jiao": {"region": "wetland", "position": [0, 0, 1], "alive": True},
        }, "weather": {"wetland": {"rain": 0.5}}}
        after = {"tick": 1, "entities": {
            **before["entities"], "han-li": {"region": "wetland", "position": [0, 0, 0]},
            "mo-jiao": {**before["entities"]["mo-jiao"], "alive": False},
        }, "weather": before["weather"]}
        event = {"kind": "mo_jiao_encounter", "tick": 1, "entity_ids": ["han-li", "nangong-wan", "mo-jiao"],
                 "details": {}}
        with self.assertRaisesRegex(ValueError, "1"):
            reject_formal_combinations([before, after], [event])

    def test_crow_and_zi_ling_ridge_history_matters_after_leaving_ridge(self):
        from stage2.dataset import reject_formal_combinations

        player = {"position": [0, 0, 0], "injury": 0.2, "region": "pine_valley"}
        wet_pine = {"kind": "pine", "position": [0, 0, 1], "moisture": 0.8}
        groups = (
            ("crow-1", "fire_crow", "rain_after_crow"),
            ("zi-ling", "zi_ling", "ridge_zi_ling"),
        )
        for actor_id, kind, group in groups:
            with self.subTest(group=group):
                actor = {"kind": kind, "position": [8, 0, 0], "region": "ridge", "veiled": True}
                weather = {"pine_valley": {"rain": 0.0, "rain_history": 2.0}}
                before = {"tick": 0, "entities": {"han-li": player, actor_id: actor, "pine-1": wet_pine},
                          "weather": weather}
                after = {"tick": 1, "entities": {**before["entities"], actor_id: {
                    **actor, "position": [1, 0, 0], "region": "pine_valley",
                }}, "weather": weather, "fire_streams": {"fire-crow-1": {"source": "crow-1"}}}
                reject_formal_combinations([after], [])
                with self.assertRaisesRegex(ValueError, group):
                    reject_formal_combinations([before, after], [])

    def test_formal_zi_ling_encounter_has_a_wet_pine_at_the_arrival_step(self):
        from stage2.dataset import reject_formal_combinations
        from stage2.exam import load_exam
        from stage2.scenarios import formal_initial, reference_case

        case = next(case for case in load_exam()["cases"] if case["id"] == "ridge_zi_ling-01")
        initial = formal_initial(case)
        crossing = reference_case(case, initial)["ziling_near"]
        with self.assertRaisesRegex(ValueError, "ridge_zi_ling"):
            reject_formal_combinations(crossing["snapshots"], crossing["events"], initial)

    def test_same_fire_stream_crossing_rain_and_contacting_dry_and_wet_pines_is_held_out(self):
        from stage2.dataset import reject_formal_combinations

        entities = {
            "fox-1": {"kind": "fire_fox", "position": [-2, 0, 0]},
            "pine-1": {"kind": "pine", "position": [-2, 0, 0], "moisture": 0.10, "fire_exposure": 1.0},
            "pine-2": {"kind": "pine", "position": [2, 0, 0], "moisture": 0.81, "fire_exposure": 1.0},
        }
        frame = {"tick": 10, "entities": entities, "weather": {"ridge": {"rain": 0}, "wetland": {"rain": 0.7}},
                 "fire_streams": {"fire-fox-1": {"source": "fox-1", "start": [-2, 1.1, 0],
                                                  "end": [2, 1.1, 0], "radius": 0.72}}}
        initial = {"terrain": {"origin_xz": [-3, 0], "spacing": 3,
                               "region_ids": [["ridge", "wetland", "wetland"]]}}
        with self.assertRaisesRegex(ValueError, "fire_across_rain"):
            reject_formal_combinations([frame], [], initial)
        entities["pine-2"]["position"] = [-1.7, 0, 0]
        reject_formal_combinations([frame], [], initial)
        entities["pine-2"]["position"] = [2, 0, 0]
        frame["fire_streams"]["fire-fox-1"]["end"] = [-1, 1.1, 0]
        reject_formal_combinations([frame], [], initial)


class DatasetRoundTripTests(unittest.TestCase):
    def test_weather_goal_event_encodes_region_and_target_separately(self):
        from stage2.dataset import encode_trajectory
        from stage2.layouts import generate_layout
        from stage2.simulator import run

        initial = generate_layout("dataset-weather", 33)
        actions = [{"tick": 1, "kind": "set_weather", "scope_ids": ["pine_valley"], "goal": "rain"}]
        track = encode_trajectory(run(initial, actions, 1), actions)
        _, labels = track.step(0)
        columns = track.metadata["columns"]["event_values"]
        target = columns.index(["target", "实体槽位"])
        region = columns.index(["regions.pine_valley", "布尔"])
        rain = columns.index(["weather_goal.rain", "0–1"])
        self.assertFalse(labels["events"]["event_valid"][0, target])
        self.assertEqual(labels["events"]["event_values"][0, region], 1)
        self.assertAlmostEqual(float(labels["events"]["event_values"][0, rain]), 0.6)

    def test_round_trip_keeps_full_trajectories_with_one_terrain_per_layout(self):
        from stage2.dataset import generate_dataset, iter_trajectories, read_layout, replay_trajectory

        with TemporaryDirectory() as directory:
            output = Path(directory) / "first"
            manifest = generate_dataset(output, layouts=6, branches=4, ticks=8, long_per_duration=0,
                                        shard_trajectories=5)
            tracks = [*iter_trajectories(output, "train"), *iter_trajectories(output, "dev")]
            self.assertEqual(len(tracks), 24)
            self.assertEqual(len(manifest["layouts"]), 6)
            self.assertEqual(Counter(track.metadata["layout_id"] for track in tracks),
                             Counter({row["id"]: 4 for row in manifest["layouts"]}))
            self.assertEqual(len(list((output / "layouts").iterdir())), 6)
            layout = read_layout(output, tracks[0].metadata["layout_id"])
            self.assertEqual(layout["arrays"]["terrain_height"].shape, (29, 29))
            np.testing.assert_array_equal(layout["arrays"]["terrain_height"], layout["initial"]["terrain"]["heights"])

            for split in ("train", "dev"):
                self.assertTrue(any(track.metadata["split"] == split for track in tracks))
            for track in tracks:
                self.assertEqual(track.arrays["state_tick"].tolist(), list(range(9)))
                self.assertNotIn("terrain", track.metadata)
                self.assertEqual(len(track.arrays["entity_values"]), 9)

            track = next(track for track in tracks if track.metadata["variant"] == "wait")
            record = replay_trajectory(output, track)
            self.assertEqual(record["initial_state_id"], track.metadata["initial_state_id"])
            self.assertEqual(record["snapshots"][-1]["tick"], 8)
            first = next(row for row in manifest["layouts"] if row["id"] == track.metadata["layout_id"])
            self.assertEqual(record["initial"]["seed"], first["seed"])
            other = Path(directory) / "other"
            generate_dataset(other, layouts=6, branches=4, ticks=8, long_per_duration=0,
                             shard_trajectories=5, workers=2)
            self.assertEqual(
                {path.relative_to(output): path.read_bytes() for path in output.rglob("*") if path.is_file()},
                {path.relative_to(other): path.read_bytes() for path in other.rglob("*") if path.is_file()},
            )

    def test_model_step_excludes_future_state_and_hides_action_history(self):
        from stage2.dataset import encode_trajectory

        def state(tick, injury):
            return {"tick": tick, "entities": {"han-li": {"kind": "player", "position": [1, 2, 3],
                                                           "injury": injury, "alive": True,
                                                           "flight_controls": {"throttle": 0.6}}},
                    "weather": {}, "fire_streams": {}, "smoke": {}}

        snapshots = [state(0, 0), state(1, 0.2), state(2, 0.7)]
        actions = [{"tick": 1, "kind": "cast", "target": "han-li", "effort": "light"},
                   {"tick": 2, "kind": "set_weather", "scope_ids": ["pine_valley"], "goal": "rain"}]
        events = [{"tick": 2, "kind": "spell_hit", "entity_ids": ["han-li"],
                   "details": {"position": [3, 3, 4], "damage": 0.5}}]
        track = encode_trajectory({"snapshots": snapshots, "events": events}, actions)
        inputs, labels = track.step(1, history=2)
        injury = track.metadata["columns"]["entity_values"].index(["injury", "0–1"])
        self.assertAlmostEqual(float(inputs["states"]["entity_values"][-1, 0, injury]), 0.2)
        self.assertAlmostEqual(float(labels["state"]["entity_values"][0, injury]), 0.7)
        self.assertEqual(len(inputs["actions"]), 2)
        self.assertTrue(all(len(frame["action_values"]) == 1 for frame in inputs["actions"]))
        scope = track.metadata["columns"]["action_values"].index(["scope.pine_valley", "布尔"])
        self.assertEqual(float(inputs["actions"][-1]["action_values"][0, scope]), 1.0)
        self.assertEqual(len(labels["events"]["event_values"]), 1)
        self.assertNotIn("events", inputs)
        hidden, _ = track.step(1, history=2, hide_actions=True)
        self.assertTrue(all(len(frame["action_values"]) == 0 for frame in hidden["actions"]))
        throttle = track.metadata["columns"]["entity_values"].index(["flight_controls.throttle", "−1–1"])
        self.assertTrue(inputs["states"]["entity_valid"][:, 0, throttle].all())
        self.assertFalse(hidden["states"]["entity_valid"][:, 0, throttle].any())
        self.assertFalse(hidden["states"]["entity_values"][:, 0, throttle].any())
        beginning, _ = track.step(0, history=2, hide_actions=True)
        self.assertEqual(beginning["state_history_valid"].tolist(), [False, True])

    def test_trajectory_keeps_scripted_navigation_arguments(self):
        from stage2.dataset import CATEGORIES, encode_trajectory

        frames = [{"tick": tick, "entities": {}, "weather": {}} for tick in range(2)]
        actions = [{"tick": 1, "kind": "navigate", "entity": "crow-1", "destination": [1, 2, 3],
                    "speed": 6.0, "terrain_clearance": 2.5, "auto_face": True}]
        track = encode_trajectory({"snapshots": frames, "events": []}, actions)
        inputs, _ = track.step(0)
        columns = track.metadata["columns"]["action_values"]
        action = inputs["actions"][0]["action_values"][0]
        self.assertEqual(CATEGORIES["action"][int(action[columns.index(["kind", "类别编号"])])], "navigate")
        self.assertEqual(action[columns.index(["destination.y", "米"])], 2)
        self.assertEqual(action[columns.index(["speed", "米/秒"])], 6)
        self.assertEqual(track.metadata["entity_slots"][int(action[columns.index(["entity", "实体槽位"])])], "crow-1")

    def test_camera_applied_after_action_only_enters_the_following_state(self):
        from stage2.dataset import encode_trajectory

        frames = [{"tick": tick, "entities": {}, "weather": {}} for tick in range(2)]
        view = {"direction": [0, 0, 1], "fov": 120, "range": 32}
        frames[1]["view"] = view
        track = encode_trajectory({"snapshots": frames, "events": []}, [{"tick": 1, "kind": "look", **view}])
        inputs, labels = track.step(0)
        self.assertFalse(inputs["states"]["view_valid"].any())
        distance = track.metadata["columns"]["view_values"].index(["range", "米"])
        self.assertEqual(labels["state"]["view_values"][distance], 32)

    def test_persistent_commands_predate_each_state_and_player_steer_clears_navigation(self):
        from stage2.dataset import encode_trajectory
        from stage2.layouts import generate_layout
        from stage2.simulator import run

        initial = generate_layout("dataset-routes", 24)
        player = initial["entities"]["han-li"]["position"]
        crow = initial["entities"]["crow-1"]["position"]
        actions = [
            {"tick": 1, "kind": "navigate", "destination": [player[0], player[1] + 5, player[2]], "speed": 2},
            {"tick": 2, "kind": "aim_fire", "source": "fox-1", "direction": [1, 0, 0]},
            {"tick": 9, "kind": "navigate", "entity": "crow-1", "destination": [crow[0], crow[1] + 5, crow[2]],
             "speed": 2},
            {"tick": 10, "kind": "steer", "brake": True},
        ]
        result = run(initial, actions, 12)
        track = encode_trajectory(result, result["applied_actions"])
        inputs, _ = track.step(8, history=2)
        self.assertEqual([frame["issued_tick"].tolist() for frame in inputs["active_commands"]], [[1, 2], [1, 2]])
        self.assertEqual(len(inputs["actions"][-1]["action_values"]), 1)
        advanced, _ = track.step(10, history=2)
        self.assertEqual([frame["issued_tick"].tolist() for frame in advanced["active_commands"]], [[1, 2, 9], [2, 9]])
        hidden, _ = track.step(10, history=2, hide_actions=True)
        self.assertEqual([frame["issued_tick"].tolist() for frame in hidden["active_commands"]], [[], []])
