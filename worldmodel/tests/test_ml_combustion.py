import importlib.util
import unittest

import numpy as np

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.world_state import Ambient, Entity
from worldmodel.sim.stage_c_matter import Contact


@unittest.skipUnless(importlib.util.find_spec("mlx"), "需要 MLX")
class CombustionTests(unittest.TestCase):
    def test_ignition_hysteresis_and_output_owned_by_weights(self):
        from worldmodel.ml.combustion import CombustionModel

        calls = []

        def forecast(rows):
            calls.extend(rows)
            return np.tile([.35, .5, .01, .16, .03, 0.], (len(rows), 1))

        model = CombustionModel(forecast)
        air = Ambient()
        wood = MATERIALS["dry_wood"]
        contact = Contact(air, wood, 0., 0., 0., 10.)
        entity = Entity("wood", "dry_wood", (0., .5, 0.), temp=261.)
        self.assertFalse(model.burn(entity, contact))
        self.assertTrue(entity.burning)
        self.assertAlmostEqual(entity.fire_intensity, .35)
        self.assertEqual(entity.fuel, 1.)
        self.assertFalse(model.burn(entity, contact))
        self.assertAlmostEqual(entity.temp, 261.5)
        self.assertAlmostEqual(entity.fire_intensity, .70)
        self.assertAlmostEqual(entity.char_level, .16)
        self.assertAlmostEqual(entity.fuel, .99)
        self.assertEqual(len(calls), 2)

        contact.immersion = 1.
        self.assertFalse(model.burn(entity, contact))
        self.assertFalse(entity.burning)
        self.assertEqual(entity.fire_intensity, 0.)
        self.assertEqual(len(calls), 2)

    def test_zero_prediction_has_no_ongoing_thermal_or_material_change(self):
        from worldmodel.ml.combustion import CombustionModel

        active = Entity("wood", "dry_wood", (0., .5, 0.), temp=320., burning=True, fire_intensity=.6)
        contact = Contact(Ambient(), MATERIALS["dry_wood"], 0., 0., 0., 10.)
        model = CombustionModel(lambda rows: np.zeros((len(rows), 6)))
        self.assertFalse(model.burn(active, contact))
        self.assertEqual((active.temp, active.fire_intensity, active.fuel, active.char_level, active.integrity),
                         (320., .6, 1., 0., 1.))
