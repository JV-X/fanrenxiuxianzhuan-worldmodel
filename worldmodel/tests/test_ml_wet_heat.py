import importlib.util
import unittest

import numpy as np

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.world_state import Ambient, Entity, WorldKey, WorldState
from worldmodel.sim.stage_c_matter import Contact


@unittest.skipUnless(importlib.util.find_spec("mlx"), "需要 Apple Silicon 上的 MLX")
class WetHeatTests(unittest.TestCase):
    def test_zero_outputs_leave_heated_entity_and_water_unchanged(self):
        from worldmodel.ml.wet_heat import WetHeatModel

        class ZeroModel(WetHeatModel):
            def _capacity(self, raw_heat):
                return 0.

            def _outputs(self, features):
                return np.zeros(3)

        model = ZeroModel(None, None, None, None, None)
        for submerged in (0., 1.):
            with self.subTest(submerged=submerged):
                world = WorldState(WorldKey(1), flat_ground=0.)
                entity = Entity("sample", "dry_wood", (0., .5, 0.), temp=50., wetness=.3)
                contact = Contact(Ambient(), MATERIALS[entity.material], 0., submerged, 0., 18.)
                chunk, row, col = world.surface_cell(0., 0.)
                before = chunk.water_temp[row, col]
                self.assertEqual(model.spend_heat(world, entity, contact, [240.]), 1.)
                self.assertEqual((entity.wetness, entity.temp, contact.steam), (.3, 50., 0.))
                self.assertEqual(chunk.water_temp[row, col], before)

    def test_wet_surface_receives_heat_after_remaining_water_is_consumed(self):
        from worldmodel.ml.wet_heat import WetHeatModel

        class Stub(WetHeatModel):
            def _capacity(self, raw_heat):
                return .2

            def _outputs(self, features):
                return np.array([50., .1, 0.])

        model = Stub(None, None, None, None, None)
        world = WorldState(WorldKey(1), flat_ground=0.)
        entity = Entity("sample", "dry_wood", (0., .5, 0.), temp=50., wetness=.3)
        contact = Contact(Ambient(), MATERIALS[entity.material], 0., 0., 0., 18.)
        gain = model.spend_heat(world, entity, contact, [240.])
        self.assertAlmostEqual(entity.wetness, .1)
        self.assertEqual(entity.temp, 50.)
        self.assertEqual(contact.steam, .1)
        self.assertAlmostEqual(gain, 1.)
        entity.wetness = .1
        model.spend_heat(world, entity, contact, [240.])
        self.assertEqual(entity.temp, 100.)
        self.assertEqual(entity.wetness, 0.)
