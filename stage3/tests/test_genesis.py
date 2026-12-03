import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import mlx.core as mx

from stage2.layouts import generate_layout, validate_layout
from stage3.data import decode_world, encode_conditions, encode_world, supplemental_samples
from stage3.model import GenesisG
from stage3.compare import compare
from stage3.train import check_split_identities, fit


class CodecTests(unittest.TestCase):
    def test_condition_mask_distinguishes_explicit_zero(self):
        empty = encode_conditions({})
        dry = encode_conditions({"rain": {"pine_valley": 0}})
        self.assertEqual(empty.shape, dry.shape)
        self.assertFalse(np.array_equal(empty, dry))

    def test_round_trip_can_be_read_by_reference_engine(self):
        from stage2.simulator import run

        layout = generate_layout("genesis-codec", 14)
        layout["entities"]["fox-1"].update(phase_tick=12, fire_effort=0.0, fire_radius=1.1, fire_aim=[7, 8, 9])
        result = decode_world(encode_world(layout), {}, seed=14)
        self.assertEqual(validate_layout(result), [])
        self.assertLess(np.max(np.abs(np.array(layout["terrain"]["heights"]) - result["terrain"]["heights"])), 1e-4)
        actor = result["entities"]["fox-1"]
        self.assertEqual((actor["phase_tick"], actor["fire_effort"]), (12, 0.0))
        np.testing.assert_allclose(actor["fire_aim"], [7, 8, 9])
        self.assertEqual(len(run(result, [], 2)["snapshots"]), 3)

    def test_invalid_or_conflicting_condition_is_reported(self):
        with self.assertRaisesRegex(ValueError, "三个方向分量"):
            encode_conditions({"wind": [0, 1]})
        with self.assertRaisesRegex(ValueError, "生死与动作阶段冲突"):
            encode_conditions({"entities": {"mo-jiao": {"alive": True, "phase": "dead"}}})

    def test_extra_samples_have_independent_factors_and_are_legal(self):
        rows = list(supplemental_samples(40, 5))
        by_ridge = {}
        for sample in rows:
            condition = sample.conditions
            by_ridge.setdefault(condition["ridge_side"], set()).add(condition["rain"]["pine_valley"])
            self.assertEqual(validate_layout(sample.world, condition), [])
        self.assertTrue(all(len(variants) > 1 for variants in by_ridge.values()))


class ModelTests(unittest.TestCase):
    def test_condition_loss_weights_rain_and_player_velocity(self):
        from stage3.data import SHAPES
        from stage3.model import condition_reconstruction_loss

        target = {key: mx.zeros((2, *shape)) for key, shape in SHAPES.items()}
        predictions = {**target, "weather": mx.ones_like(target["weather"]),
                       "entities": mx.ones_like(target["entities"])}
        self.assertGreater(condition_reconstruction_loss(predictions, target).item(), 0.0)
        self.assertEqual(condition_reconstruction_loss(target, target).item(), 0.0)

    def test_demo_checkpoint_makes_distinct_legal_layouts_for_both_sides(self):
        path = Path(__file__).resolve().parents[1] / "results" / "genesis_g.safetensors"
        model = GenesisG.load(path)
        results = compare(model, [41, 42, 43])
        self.assertTrue(all(not row["errors"] and row["reference_steps"] == 24 for row in results))
        heights = [np.asarray(row["initial"]["terrain"]["heights"]) for row in results[::2]]
        self.assertGreater(np.mean(np.abs(heights[0] - heights[1])), 0.1)

    def test_split_audit_rejects_matching_formal_seed(self):
        rows = list(supplemental_samples(2, 3))
        reserved = [{"layout_family": "reserved", "seed": 123, "backup_seeds": [rows[1].world["seed"]]}]
        with self.assertRaisesRegex(ValueError, "冻结留出"):
            check_split_identities(rows, [], reserved)

    def test_train_save_reload_and_sample_without_reference_generator(self):
        rows = list(supplemental_samples(20, 17))
        model, history = fit(rows[:16], rows[16:], epochs=3, batch_size=8, seed=15)
        self.assertTrue(all(np.isfinite(epoch["train_loss"]) for epoch in history))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "g.safetensors"
            model.save(path)
            loaded = GenesisG.load(path)
            conditions = rows[0].conditions
            with patch("stage3.data.generate_layout", side_effect=AssertionError("生成时调用了教师")):
                first = loaded.generate(conditions, 36)
                replay = loaded.generate(conditions, 36)
                other = loaded.generate(conditions, 37)
                loaded.attempt({"spawn_region": None, "spawn_speed": None}, [36])
        self.assertEqual(first, replay)
        self.assertNotEqual(first["terrain"]["heights"], other["terrain"]["heights"])

    def test_missing_weights_report_the_path(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "absent.safetensors"
            with self.assertRaisesRegex(FileNotFoundError, "absent.safetensors"):
                GenesisG.load(path)
