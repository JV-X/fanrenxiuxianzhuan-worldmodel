import tempfile
import unittest
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import numpy as np

from stage2.dataset import ACTION_COLUMNS, ENTITY_COLUMNS, WEATHER_COLUMNS
from stage4.model import DynamicsF


def batch_of_zeros():
    entity = np.zeros((2, 4, 10, len(ENTITY_COLUMNS)), np.float32)
    weather = np.zeros((2, 4, 3, len(WEATHER_COLUMNS)), np.float32)
    action = np.zeros((2, 4, 4, len(ACTION_COLUMNS)), np.float32)
    return {
        "entity": entity, "entity_valid": np.ones_like(entity, bool),
        "weather": weather, "weather_valid": np.ones_like(weather, bool),
        "history_valid": np.ones((2, 4), bool), "actions": action,
        "action_valid": np.zeros_like(action, bool), "commands": action[:, -1],
        "command_valid": np.zeros_like(action[:, -1], bool),
        "next_entity": entity[:, -1], "next_entity_valid": np.ones_like(entity[:, -1], bool),
        "next_weather": weather[:, -1], "next_weather_valid": np.ones_like(weather[:, -1], bool),
        **{key: np.zeros((2, 10), np.float32) for key in ("hits", "damage", "interrupted")},
    }


class DynamicsTests(unittest.TestCase):
    def test_gradient_is_finite_and_weights_reload(self):
        model = DynamicsF()
        batch = batch_of_zeros()
        values = {key: mx.array(value) for key, value in batch.items()}
        loss, gradients = nn.value_and_grad(model, model.objective)(values)
        mx.eval(loss, gradients)
        self.assertTrue(np.isfinite(loss.item()))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "f.safetensors"
            model.save(path)
            twin = DynamicsF.load(path)
            firsts = {key: value[:1] for key, value in batch.items()}
            a, b = model.predict(firsts), twin.predict(firsts)
            np.testing.assert_array_equal(a["entity"], b["entity"])
            np.testing.assert_array_equal(a["weather"], b["weather"])
            self.assertIsNone(b["hit"])

    def test_missing_checkpoint_is_a_clear_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(FileNotFoundError, "missing.safetensors"):
                DynamicsF.load(Path(folder) / "missing.safetensors")
