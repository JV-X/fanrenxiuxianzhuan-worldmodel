import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.exams import generator, leakage
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.protocol import world_from_dict
from worldmodel.schema.world_state import WorldKey


def _provenance(split, pool, index, layout):
    return {"split": split, "seed": seed_for(pool, index), "layout_family": layout}


def _entity(snapshot, entity_id):
    return next(item for item in snapshot["entities"] if item["id"] == entity_id)


class LeakageTests(unittest.TestCase):
    def setUp(self):
        self.frozen = {"groups": [{"cases": [
            {"id": "exam", "seed": seed_for(SeedPool.FROZEN, 3), "layout_family": "exam-family"},
        ]}]}
        self.training = _provenance("training", SeedPool.TRAINING, 1, "train-family")
        self.development = _provenance("development", SeedPool.DEVELOPMENT, 1, "dev-family")

    def test_seed_and_layout_disjointness_is_checked_pairwise(self):
        report = leakage.audit_isolation([self.training, self.development], self.frozen)
        self.assertEqual(report["layout_families"], {"training": 1, "development": 1, "frozen": 1})
        for other in (
            {**self.training, "seed": seed_for(SeedPool.FROZEN, 3)},
            {**self.training, "layout_family": "exam-family"},
            {**self.training, "layout_family": "dev-family"},
            {**self.training, "seed": self.development["seed"]},
        ):
            with self.subTest(sample=other), self.assertRaises(ValueError):
                leakage.audit_isolation([other, self.development], self.frozen)

    def test_rejects_a_missing_split_and_an_invalid_layout(self):
        with self.assertRaises(ValueError):
            leakage.audit_isolation([self.training], self.frozen)
        with self.assertRaises(ValueError):
            leakage.audit_isolation(
                [self.training, {**self.development, "layout_family": ""}], self.frozen
            )

    def test_rejects_frozen_seed_as_a_generation_input(self):
        with self.assertRaises(ValueError):
            list(generator.iter_samples(SeedPool.FROZEN, "Chunk-G", count=1))


class DataExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.output = Path(temporary.name) / "samples"
        cls.manifest_path = generator.export_dataset(cls.output, count=1, shard_size=2)
        cls.manifest = json.loads(cls.manifest_path.read_text(encoding="utf-8"))
        cls.samples = [
            row
            for shard in cls.manifest["shards"]
            for row in generator.read_shard(cls.output, shard)
        ]

    def test_exported_shards_match_all_three_sample_families_in_both_splits(self):
        self.assertTrue(all(1 <= shard["rows"] <= 2 for shard in self.manifest["shards"]))
        self.assertEqual(len({row["id"] for row in self.samples}), len(self.samples))
        self.assertEqual(
            {(row["split"], row["family"]) for row in self.samples},
            {
                (split, family)
                for split in ("training", "development")
                for family in ("Chunk-G", "Causal-MoE-F", "TimeSkip-T")
            },
        )
        report = leakage.audit_manifest(self.manifest_path)
        self.assertEqual(report["samples"], len(self.samples))
        self.assertGreater(report["seeds"]["frozen"], 0)

    def test_chunk_shard_contains_shared_boundaries_and_reference_terrain(self):
        row = next(row for row in self.samples if row["family"] == "Chunk-G")
        chunk = generate_chunk(
            WorldKey(row["seed"], row["generator_version"]), tuple(row["input"]["coord"])
        )
        np.testing.assert_array_equal(row["target"]["height"], chunk.height)
        np.testing.assert_array_equal(row["target"]["water_depth"], chunk.water_depth)
        south = row["input"]["boundaries"]["south"]["height"]
        np.testing.assert_array_equal(south, chunk.height[0])
        second = next(generator.iter_samples(SeedPool.TRAINING, "Chunk-G", count=1))
        self.assertEqual(row, second)

    def test_causal_shard_retains_ordered_real_states_and_threshold_outcomes(self):
        rows = [
            row for row in self.samples
            if row["family"] == "Causal-MoE-F" and row["split"] == "training"
            and row["threshold"] == "ignition"
        ]
        self.assertEqual({len(row["frames"]) for row in rows}, {1, 4})
        self.assertEqual({row["threshold_side"] for row in rows}, {"below", "above"})
        for row in rows:
            with self.subTest(row=row["id"]):
                start = row["input"]["tick"]
                self.assertEqual([frame["tick"] for frame in row["frames"]],
                                 list(range(start + 1, start + 1 + len(row["frames"]))))
                frame = row["frames"][0]
                self.assertEqual([stage["phase"] for stage in frame["stages"]], list("ABCD"))
                before = _entity(row["input"], "ignition_target")
                material_state = _entity(frame["stages"][2]["state"], "ignition_target")
                self.assertFalse(before["burning"])
                self.assertIs(material_state["burning"], row["threshold_side"] == "above")
                self.assertTrue(frame["actions"])

    def test_causal_shard_keeps_both_sides_of_the_extinction_threshold(self):
        rows = [
            row for row in self.samples
            if row["family"] == "Causal-MoE-F" and row["threshold"] == "extinction"
        ]
        self.assertEqual({row["threshold_side"] for row in rows}, {"below", "above"})
        for row in rows:
            with self.subTest(row=row["id"]):
                self.assertTrue(_entity(row["input"], "ignition_target")["burning"])
                stage = row["frames"][0]["stages"][2]
                after = _entity(stage["state"], "ignition_target")
                self.assertIs(after["burning"], row["threshold_side"] == "above")

    def test_timeskip_shard_keeps_elapsed_time_and_timestamped_event_inputs(self):
        rows = [row for row in self.samples if row["family"] == "TimeSkip-T"]
        self.assertGreaterEqual(len({row["elapsed_ticks"] for row in rows}), 3)
        self.assertTrue(any(row["input"]["crossings"] for row in rows))
        for row in rows:
            with self.subTest(row=row["id"]):
                before, after = row["input"]["snapshot"], row["target"]
                self.assertEqual(after["tick"] - before["tick"], row["elapsed_ticks"])
                self.assertEqual(
                    {entity["id"] for entity in before["entities"]},
                    {entity["id"] for entity in after["entities"]},
                )
                self.assertNotEqual(before["entities"], after["entities"])
                for crossing in row["input"]["crossings"]:
                    self.assertLess(before["tick"], crossing["tick"])
                    self.assertLessEqual(crossing["tick"], after["tick"])

    def test_state_snapshots_decode_through_the_world_protocol(self):
        row = next(row for row in self.samples if row["family"] == "Causal-MoE-F")
        before = world_from_dict(row["input"])
        after = world_from_dict(row["frames"][0]["stages"][-1]["state"])
        self.assertEqual(before.key.seed, row["seed"])
        self.assertEqual(after.tick, before.tick + 1)
        self.assertNotEqual(before.entities["carrier"].pos, after.entities["carrier"].pos)

    def test_reader_rejects_a_modified_shard(self):
        shard = self.manifest["shards"][0]
        path = self.output / shard["file"]
        original = path.read_bytes()
        try:
            path.write_bytes(original + b"unexpected")
            with self.assertRaises(ValueError):
                generator.read_shard(self.output, shard)
        finally:
            path.write_bytes(original)


class TrainingRecipeTests(unittest.TestCase):
    def test_training_recipe_captures_forcing_and_transition_windows(self):
        rows = list(generator.iter_samples(SeedPool.TRAINING, "Causal-MoE-F", count=1,
                                          profile="training"))
        self.assertTrue({"R02-04", "R03-07", "R05-06", "R05-07", "R06-05", "R06-06"}
                        <= {rule for row in rows for rule in row["rules"]})
        actions = {action["kind"] for row in rows for frame in row["frames"]
                   for action in frame["actions"]}
        self.assertTrue({"fire", "lightning", "water", "weather", "wind", "fly"} <= actions)
        self.assertTrue(any(row["input"]["tick"] >= 72 for row in rows))
        self.assertTrue(any(event["kind"] == "electric_shock" for row in rows
                            for frame in row["frames"] for event in frame["events"]))
        self.assertTrue(any(event["kind"] == "steam" for row in rows
                            for frame in row["frames"] for event in frame["events"]))
        self.assertTrue(any(event["kind"] == "ice_break" for row in rows
                            for frame in row["frames"] for event in frame["events"]))

    def test_training_snapshot_preserves_fixed_riverbed_and_water_supply(self):
        row = next(row for row in generator.iter_samples(SeedPool.TRAINING, "Causal-MoE-F", count=1,
                                                          profile="training")
                   if row["scenario"] == "river_motion" and row["input"]["tick"] == 0)
        world = generator.sample_world_from_dict(row["input"])
        chunk = next(iter(world.chunks.values()))
        self.assertGreater(chunk.base_height.max(), 5.)
        np.testing.assert_array_equal(chunk.base_height, chunk.height)
        self.assertGreater(chunk.base_water_depth.max(), 2.)
        np.testing.assert_array_equal(chunk.base_water_depth, chunk.water_depth)

    def test_training_recipe_keeps_full_length_targets_and_weather_history(self):
        rows = list(generator.iter_samples(SeedPool.TRAINING, "TimeSkip-T", count=1,
                                          profile="training"))
        self.assertEqual({row["elapsed_ticks"] for row in rows}, {720, 2880, 7200, 14400})
        self.assertEqual({row["scenario"] for row in rows}, {"dry", "rain"})
        longest = {row["scenario"]: row for row in rows if row["elapsed_ticks"] == 14400}
        self.assertTrue(all(row["input"]["crossings"] for row in longest.values()))
        for row in longest.values():
            self.assertEqual(row["target"]["tick"] - row["input"]["snapshot"]["tick"], 14400)
            self.assertGreater(_entity(row["target"], "receiver")["char_level"], 0)
        self.assertTrue(any(action["kind"] == "weather" and action["vector"][0] > 0
                            for frame in longest["rain"]["input"]["interventions"]
                            for action in frame["actions"]))
        self.assertNotEqual(longest["rain"]["target"]["entities"],
                            longest["dry"]["target"]["entities"])


if __name__ == "__main__":
    unittest.main()
