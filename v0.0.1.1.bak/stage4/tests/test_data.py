import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from stage2.dataset import (
    ACTION_COLUMNS, CATEGORY_CODES, COLUMNS, DATASET_VERSION, ENTITY_COLUMNS, REGIONS, WEATHER_COLUMNS, _Shards,
    _write_layout, encode_trajectory,
)
from stage2.layouts import generate_layout
from stage2.scenarios import training_initial
from stage2.simulator import run


def column(columns, name):
    return next(index for index, (field, _) in enumerate(columns) if field == name)


def frames(duration, marker):
    return [
        {"tick": tick, "entities": {"han-li": {"position": [marker, 0, 0], "phase_tick": tick}}, "weather": {}}
        for tick in range(duration + 1)
    ]


def write_dataset(root, tracks):
    manifest = {"format_version": DATASET_VERSION, "tick_rate": 24, "columns": COLUMNS, "counts": {}, "shards": {}}
    for split, split_tracks in tracks.items():
        with _Shards(root, split, 2) as writer:
            for index, track in enumerate(split_tracks):
                track.metadata.update(id=f"{split}-{index}", split=split)
                writer.write(track)
        manifest["counts"][split] = {
            "trajectories": len(split_tracks), "steps": sum(len(track.arrays["state_tick"]) - 1 for track in split_tracks),
        }
        manifest["shards"][split] = writer.index
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


class SamplesTests(unittest.TestCase):
    def test_simulator_histories_actions_and_commands_align_with_current_step(self):
        from stage4.data import HISTORY, MAX_ACTIONS, samples_from_track

        initial = training_initial(generate_layout("f-data", 24), ("light",), 8)
        player = initial["entities"]["han-li"]["position"]
        crow = initial["entities"]["crow-1"]["position"]
        actions = [
            {"tick": 1, "kind": "cast", "spell": "sword_qi", "effort": "light", "target": "fox-1"},
            {"tick": 2, "kind": "navigate", "destination": [player[0], player[1] + 5, player[2]], "speed": 2},
            {"tick": 3, "kind": "aim_fire", "source": "fox-1", "direction": [1, 0, 0]},
            {"tick": 4, "kind": "set_weather", "scope": "global", "goal": "rain"},
            {"tick": 5, "kind": "navigate", "entity": "crow-1", "destination": [crow[0], crow[1] + 5, crow[2]],
             "speed": 2},
            {"tick": 6, "kind": "steer", "brake": True},
        ]
        record = run(initial, actions, 8)
        track = encode_trajectory(record, record["applied_actions"])
        sample = samples_from_track(track, [0, 1, 4, 5, 6])
        self.assertEqual((HISTORY, MAX_ACTIONS), (4, 4))
        self.assertEqual(sample["entity"].shape, (5, 4, 10, len(ENTITY_COLUMNS)))
        self.assertEqual(sample["weather"].shape, (5, 4, 3, len(WEATHER_COLUMNS)))
        self.assertEqual(sample["actions"].shape, (5, 4, 4, len(ACTION_COLUMNS)))
        self.assertEqual(sample["commands"].shape, (5, 4, len(ACTION_COLUMNS)))
        np.testing.assert_array_equal(sample["history_valid"][:2], [[0, 0, 0, 1], [0, 0, 1, 1]])
        for name in ("entity", "weather", "actions"):
            self.assertFalse(sample[name][0, :3].any())
        for name in ("entity_valid", "weather_valid", "action_valid"):
            self.assertFalse(sample[name][0, :3].any())

        fox = track.metadata["entity_slots"].index("fox-1")
        injury = column(ENTITY_COLUMNS, "injury")
        self.assertEqual(sample["entity"][0, -1, fox, injury], 0)
        next_injury = record["snapshots"][1]["entities"]["fox-1"]["injury"]
        self.assertAlmostEqual(sample["next_entity"][0, fox, injury], next_injury, places=6)
        self.assertEqual(np.flatnonzero(sample["hits"][0]).tolist(), [fox])
        self.assertAlmostEqual(sample["damage"][0, fox], 0.128, places=6)
        self.assertTrue(sample["interrupted"][0, fox])
        self.assertFalse(sample["hits"][1:].any())
        self.assertFalse(sample["damage"][1:].any())

        rain_target = column(WEATHER_COLUMNS, "target.rain")
        previous_goals = [record["snapshots"][3]["weather"][region]["target"]["rain"] for region in REGIONS]
        np.testing.assert_allclose(sample["weather"][2, -2, :, rain_target], previous_goals)
        np.testing.assert_allclose(sample["weather"][2, -1, :, rain_target], 0.6)
        np.testing.assert_array_equal(sample["next_weather_valid"], track.arrays["weather_valid"][[1, 2, 5, 6, 7]])
        np.testing.assert_array_equal(sample["next_entity_valid"], track.arrays["entity_valid"][[1, 2, 5, 6, 7]])

        kind = column(ACTION_COLUMNS, "kind")
        codes = CATEGORY_CODES["action"]
        self.assertEqual(sample["actions"][0, -1, 0, kind], codes["cast"])
        self.assertEqual(sample["actions"][1, -1, 0, kind], codes["navigate"])
        np.testing.assert_array_equal(sample["actions"][2, :, 0, kind],
                                      [codes[k] for k in ["navigate", "aim_fire", "set_weather", "navigate"]])
        kinds = sample["commands"][..., kind]
        valid = sample["command_valid"][..., kind]
        self.assertEqual([row[mask].tolist() for row, mask in zip(kinds, valid)], [
            [], [], [codes["navigate"], codes["aim_fire"]],
            [codes["navigate"], codes["aim_fire"], codes["navigate"]], [codes["aim_fire"], codes["navigate"]],
        ])

    def test_hit_labels_use_actual_target_and_combine_multiple_hits(self):
        from stage4.data import samples_from_track

        hits = [
            {"tick": 2, "kind": "spell_hit", "entity_ids": ["han-li", "fox-1"],
             "details": {"requested_target": "crow-1", "target": "fox-1", "damage": damage, "interrupted": interrupted}}
            for damage, interrupted in [(0.2, True), (0.3, False)]
        ]
        miss = {"tick": 3, "kind": "spell_miss", "entity_ids": ["han-li"], "details": {"requested_target": "crow-1"}}
        track = encode_trajectory({"snapshots": frames(3, 0), "events": [*hits, miss]}, [])
        sample = samples_from_track(track, [2, 1, 0, 1])
        fox = track.metadata["entity_slots"].index("fox-1")
        self.assertEqual(np.nonzero(sample["hits"])[0].tolist(), [1, 3])
        self.assertEqual(np.nonzero(sample["hits"])[1].tolist(), [fox, fox])
        np.testing.assert_allclose(sample["damage"][:, fox], [0, 0.5, 0, 0.5])
        np.testing.assert_array_equal(sample["interrupted"][:, fox], [0, 1, 0, 1])


class ReadSplitTests(unittest.TestCase):
    def test_fire_context_uses_one_complete_initial_per_layout(self):
        from stage4.data import read_split

        initial = generate_layout("f-data-context", 24)
        result = run(initial, [], 2)
        tracks = [encode_trajectory(result, []) for _ in range(3)]
        for track in tracks:
            track.metadata["layout_id"] = "shared"
        seen = []

        def context(world):
            seen.append(world)
            return np.full((10, 14), 0.25)

        with TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = write_dataset(root, {"train": tracks})
            _write_layout(root / "shared.zip", initial, {})
            manifest["layouts"] = [{"id": "shared", "path": "shared.zip", "split": "train"}]
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            arrays, summary = read_split(root, "train", per_track=2, seed=1, context_factory=context)

        self.assertEqual(seen, [initial])
        self.assertEqual(summary["samples"], 6)
        self.assertEqual(arrays["fire_setup"].dtype, np.float32)
        np.testing.assert_array_equal(arrays["fire_setup"], np.full((6, 10, 14), 0.25))

    def test_split_keeps_baseline_coverage_actions_and_rare_events(self):
        from stage4.data import read_split

        events = [
            {"tick": tick, "kind": "beast_phase", "entity_ids": ["fox-1"], "details": {"phase": "patrol"}}
            for tick in range(1, 41)
        ]
        events.append({"tick": 40, "kind": "fire_contact", "entity_ids": ["fox-1", "pine-1"],
                       "details": {"target": "pine-1", "source": "fox-1"}})
        train = encode_trajectory({"snapshots": frames(40, 8), "events": events}, [{"tick": 19, "kind": "cast"}])
        dev = encode_trajectory({"snapshots": frames(4, 20), "events": []}, [])
        callback = []
        with TemporaryDirectory() as directory:
            write_dataset(Path(directory), {"train": [train], "dev": [dev]})
            arrays, summary = read_split(directory, "train", per_track=4, seed=42, progress=lambda *x: callback.append(x))
            repeat, _ = read_split(directory, "train", per_track=4, seed=42)
            dev_arrays, dev_summary = read_split(directory, "dev", per_track=16, seed=42)

        x = column(ENTITY_COLUMNS, "position.x")
        tick = column(ENTITY_COLUMNS, "phase_tick")
        sample_steps = arrays["entity"][:, -1, 0, tick]
        self.assertNotIn("fire_setup", arrays)
        self.assertEqual(callback, [(1, 1)])
        self.assertEqual(summary["trajectories"], 1)
        self.assertEqual(summary["steps"], 40)
        self.assertEqual(summary["samples"], len(sample_steps))
        self.assertLessEqual(len(sample_steps), 7)
        self.assertTrue({0, 18, 39}.issubset(sample_steps))
        self.assertEqual({int(step) // 10 for step in sample_steps}, {0, 1, 2, 3})
        np.testing.assert_array_equal(arrays["entity"], repeat["entity"])
        self.assertTrue((arrays["entity"][:, -1, 0, x] == 8).all())
        self.assertTrue((dev_arrays["entity"][:, -1, 0, x] == 20).all())
        self.assertEqual(dev_summary["samples"], 4)

    def test_rejects_manifest_with_different_tick_rate_or_columns(self):
        from stage4.data import read_split

        train = encode_trajectory({"snapshots": frames(2, 0), "events": []}, [])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = write_dataset(root, {"train": [train]})
            file = root / "manifest.json"
            for patch, message in (({"tick_rate": 25}, "24"), ({"columns": {}}, "列")):
                with self.subTest(patch=patch):
                    file.write_text(json.dumps({**manifest, **patch}), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, message):
                        read_split(root, "train", per_track=2, seed=1)

    def test_rejects_reordered_entity_slots(self):
        from stage4.data import read_split

        train = encode_trajectory({"snapshots": frames(2, 0), "events": []}, [])
        train.metadata["entity_slots"][1:3] = reversed(train.metadata["entity_slots"][1:3])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            write_dataset(root, {"train": [train]})
            with self.assertRaisesRegex(ValueError, "实体槽位"):
                read_split(root, "train", per_track=2, seed=1)
