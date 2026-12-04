from copy import deepcopy
import unittest

import numpy as np

from stage2.layouts import generate_layout
from stage2.simulator import run
from stage4.fire_features import ENTITY_SLOTS, fire_setup


class FireFeaturesTests(unittest.TestCase):
    def test_initial_fire_knobs_are_causal_and_distinguishable(self):
        initial = generate_layout("fire-context", 42)
        source = initial["entities"]["fox-1"]
        source.update(fire_effort=0.9, fire_radius=1.2, fire_duration_ticks=100, fire_aim=[1, 2, 3])
        after = deepcopy(initial)
        after["entities"]["fox-1"]["fire_effort"] = 0
        slot = ENTITY_SLOTS.index("fox-1")
        matrix = fire_setup(initial)
        self.assertEqual(matrix.shape, (10, 14))
        self.assertAlmostEqual(float(matrix[slot, 0]), 0.9)
        self.assertEqual(fire_setup(after)[slot, 0], 0)
        np.testing.assert_array_equal(fire_setup(initial), matrix)
        self.assertEqual(len(run(initial, [], 1)["snapshots"]), 2)
