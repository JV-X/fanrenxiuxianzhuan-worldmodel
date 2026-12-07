import importlib.util
import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.schema.protocol import StepContext
from worldmodel.schema.world_state import WorldKey, WorldState
from worldmodel.sim.stage_c_water import move_water


@unittest.skipUnless(importlib.util.find_spec("mlx"), "需要 Apple Silicon 上的 MLX")
class LearnedSurfaceMatterTests(unittest.TestCase):
    def test_zero_prediction_keeps_water_and_ice_stationary(self):
        from worldmodel.ml.surface_matter import SurfaceMatterModel

        world = WorldState(WorldKey(101), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.water_depth[8, 8] = .4
        chunk.ice[8, 8] = .005
        chunk.temp[1].fill(-10.)
        result = SurfaceMatterModel.zero()
        with patch("worldmodel.sim.stage_c_water._reference_outflow", side_effect=AssertionError), patch(
            "worldmodel.sim.stage_c_water._reference_evolve", side_effect=AssertionError,
        ):
            result.move_water(world, StepContext())
        self.assertEqual(chunk.water_depth[8, 8], .4)
        self.assertEqual(chunk.ice[8, 8], .005)

    def test_projected_flux_conserves_mass_and_uses_legal_downstream_cell(self):
        from worldmodel.ml.surface_matter import SurfaceMatterModel

        world = WorldState(WorldKey(113), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.water_depth[8, 8], chunk.base_water_depth[8, 8] = .65, .4
        chunk.height[8:10, 9:11] = 2.

        class SaturatedModel(SurfaceMatterModel):
            def _flow_prediction(self, features):
                return np.broadcast_to([20., .5], (len(features), 2))

        model = SaturatedModel.zero()
        model.move_water(world, StepContext())
        self.assertAlmostEqual(sum(item.water_depth.sum() for item in world.chunks.values()), .65)
        self.assertGreaterEqual(chunk.water_depth[8, 8], .4)
        self.assertEqual(chunk.water_depth[8, 9], 0.)
        self.assertGreater(chunk.water_depth[8, 7], 0.)

    def test_reference_outflow_call_keeps_original_water_change(self):
        world = WorldState(WorldKey(105), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.water_depth[8, 8] = .4
        move_water(world, StepContext())
        self.assertGreater(chunk.water_depth[8, 7], 0.)
        self.assertLess(chunk.water_depth[8, 8], .4)

    def test_cross_chunk_flow_records_same_amount_received_without_loss(self):
        from worldmodel.ml.surface_matter import SurfaceMatterModel
        from worldmodel.schema.ledger import WorldRecords

        class FixedModel(SurfaceMatterModel):
            def _flow_prediction(self, features):
                return np.broadcast_to([.2, .03], (len(features), 2))

        world = WorldState(WorldKey(118), flat_ground=0.)
        left, right = world.chunk((0, 0)), world.chunk((1, 0))
        left.height.fill(5.)
        left.water_depth[2, 31] = .4
        records = WorldRecords()
        world.tick = 1
        FixedModel.zero().move_water(world, StepContext(records=records))
        crossing, = records.crossings
        self.assertEqual((crossing.from_region, crossing.to_region), ((0, 0), (1, 0)))
        self.assertGreater(crossing.strength, 0.)
        self.assertAlmostEqual(float(right.water_depth[2, 0]), crossing.strength)
        self.assertAlmostEqual(float(left.water_depth[2, 31]) + crossing.strength, .4)

    def test_compact_projection_cannot_replace_dropped_outputs_with_teacher(self):
        from worldmodel.ml.surface_matter import CompactSurfaceModel, _CURVES

        curves = {name: (np.array([-1., 1.]), np.zeros(2)) for name in _CURVES}
        model = CompactSurfaceModel(curves, 1., .5)
        world = WorldState(WorldKey(119), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.water_depth[8, 8] = .4
        chunk.ice[8, 8] = .005
        chunk.temp[1].fill(-10.)
        with patch("worldmodel.sim.stage_c_water._reference_outflow", side_effect=AssertionError), patch(
            "worldmodel.sim.stage_c_water._reference_evolve", side_effect=AssertionError,
        ):
            model.move_water(world, StepContext())
        self.assertEqual(chunk.water_depth[8, 8], .4)
        self.assertEqual(chunk.ice[8, 8], .005)
        self.assertEqual(chunk.soil_wetness.sum(), 0.)

    def test_compact_fit_follows_changed_supervision(self):
        from worldmodel.ml.surface_matter_compact_train import _fit

        inputs = np.linspace(0., 2., 250)
        first = _fit(inputs, .05 * inputs)
        changed = _fit(inputs, .15 * inputs)
        self.assertAlmostEqual(np.interp(1., *first), .05, places=8)
        self.assertAlmostEqual(np.interp(1., *changed), .15, places=8)

    def test_compact_rain_over_dry_ground_only_reads_soil_curves(self):
        from worldmodel.ml.surface_matter import CompactSurfaceModel, _CURVES

        knots = np.array([-1., 1.])
        curves = {name: (knots, np.full(2, .02)) for name in _CURVES}
        curves["dry_soil"] = (knots, np.full(2, -.03))
        model = CompactSurfaceModel(curves, 1., .5)
        world = WorldState(WorldKey(122), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.rain[1].fill(.5)
        chunk.roof[1, 0, 0] = 1.
        chunk.soil_wetness.fill(.5)
        chunk.ice.fill(.01)
        chunk.water_flow.fill(.2)
        with patch.object(model, "_curve", wraps=model._curve) as calls:
            model.move_water(world, StepContext())
        self.assertEqual({call.args[0] for call in calls.call_args_list}, {"rain_soil", "puddle_soil", "dry_soil"})
        self.assertAlmostEqual(chunk.soil_wetness[0, 0], .47)
        self.assertAlmostEqual(chunk.soil_wetness[3, 3], .515)
        np.testing.assert_array_equal(chunk.water_temp, 20.)
        np.testing.assert_array_equal(chunk.water_depth, 0.)
        np.testing.assert_array_equal(chunk.ice, 0.)
        np.testing.assert_array_equal(chunk.water_flow, 0.)

    def test_warm_base_water_still_updates_temperature_and_soil(self):
        from worldmodel.ml.surface_matter import CompactSurfaceModel, _CURVES

        knots = np.array([-20., 20.])
        curves = {name: (knots, np.zeros(2)) for name in _CURVES}
        curves["loss"] = (knots, np.full(2, .1))
        curves["water_temp"] = (knots, np.full(2, .5))
        curves["puddle_soil"] = (knots, np.full(2, .02))
        model = CompactSurfaceModel(curves, 1., .5)
        world = WorldState(WorldKey(126), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.water_depth[8, 8] = chunk.base_water_depth[8, 8] = .4
        chunk.water_temp.fill(15.)
        chunk.temp[1].fill(18.)
        model.move_water(world, StepContext())
        self.assertEqual(chunk.water_depth[8, 8], .4)
        self.assertEqual(chunk.ice[8, 8], 0.)
        self.assertEqual(chunk.water_temp[8, 8], 15.5)
        self.assertEqual(chunk.water_temp[8, 9], 15.)
        self.assertEqual(chunk.soil_wetness[8, 8], .02)

    def test_streamed_soil_uses_learned_wetting_and_preserves_roofs_and_memory(self):
        from worldmodel.ml.surface_matter import CompactSurfaceModel, SurfaceMatterModel, _CURVES
        from worldmodel.schema.units import SURFACE_CELLS

        curves = {name: (np.array([0., 1.]), np.zeros(2)) for name in _CURVES}
        curves["rain_soil"] = (np.array([0., 1.]), np.array([.005, .005]))
        model = CompactSurfaceModel(curves, 1., .5)
        world = WorldState(WorldKey(125), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.rain[1].fill(.6)
        chunk.roof[1, :3, :3] = 1.
        chunk.soil_wetness[-1, -1] = .95
        intact = chunk.soil_wetness.copy()
        SurfaceMatterModel.zero().initialize_streamed(chunk)
        np.testing.assert_array_equal(chunk.soil_wetness, intact)
        with patch("worldmodel.sim.stage_c_water.initialize_streamed_soil_wetness", side_effect=AssertionError):
            model.initialize_streamed(chunk)
        self.assertEqual(chunk.soil_wetness[0, 0], 0.)
        self.assertEqual(chunk.soil_wetness[-1, -1], .95)
        self.assertGreater(chunk.soil_wetness[SURFACE_CELLS // 2, SURFACE_CELLS // 2], .4)
        self.assertLess(chunk.soil_wetness.max(), 1.)
