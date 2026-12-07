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
        with patch.object(model, "_native_surface", None), patch.object(model, "_curve", wraps=model._curve) as calls:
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

    def test_native_surface_matches_python_through_crossings_and_mixed_weather(self):
        from worldmodel.ml.surface_matter import CompactSurfaceModel, _CURVES
        from worldmodel.schema.ledger import WorldRecords

        curves = {name: (np.array([-40., 0., 3., 40.]),
                         np.array([-.00011, 0., .00009, .0006])) for name in _CURVES}
        curves["flux"] = (np.array([-20., 0., 20.]), np.array([.02, .12, .12]))
        curves["velocity"] = (np.array([-20., 0., 20.]), np.array([0., .03, .03]))
        model = CompactSurfaceModel(curves, .75, .6)
        rng = np.random.default_rng(146)
        worlds = [WorldState(WorldKey(99), flat_ground=0.) for _ in range(2)]
        for x in range(5):
            for z in range(5):
                before, after = [world.chunk((x, z)) for world in worlds]
                before.height[:] = rng.uniform(-.5, .5, before.height.shape) - .12 * x
                before.water_temp[:] = rng.uniform(-15., 30., before.water_temp.shape)
                before.soil_wetness[:] = rng.uniform(0., 1., before.soil_wetness.shape)
                before.rain[1] = rng.uniform(0., .7, before.rain[1].shape)
                before.roof[1, :2, 1:4] = 1.
                before.temp[1].fill(12.)
                if (x + z) % 3 == 1:
                    before.temp[1, :4].fill(-10.)
                    before.water_depth[3:8, 7:12] = .5
                    before.ice[3:8, 7:12] = .023
                    before.water_flow[3:8, 7:12, 0] = .13
                    before.base_water_depth[:] = before.water_depth
                elif (x + z) % 3 == 2:
                    before.base_water_depth[5:8, 10:12] = .08
                    before.water_depth[:] = before.base_water_depth
                if (x, z) == (1, 2):
                    before.height.fill(2.)
                    before.water_depth[5, -1] = .4
                for field in ("height", "water_depth", "base_water_depth", "water_flow", "ice",
                              "soil_wetness", "water_temp", "rain", "roof", "temp"):
                    getattr(after, field)[:] = getattr(before, field)
        contexts = [StepContext(records=WorldRecords()) for _ in worlds]
        if model._native_surface is None:
            self.skipTest("缺少本机 C++ 编译器")
        for tick in range(1, 6):
            for world in worlds:
                world.tick = tick
            move_water(worlds[0], contexts[0], outflow=model.outflow, evolve=model.evolve)
            model.move_water(worlds[1], contexts[1])
            self.assertEqual(worlds[0].chunks.keys(), worlds[1].chunks.keys())
            self.assertEqual(contexts[0].records.crossings, contexts[1].records.crossings)
            for coord, first in worlds[0].chunks.items():
                second = worlds[1].chunks[coord]
                for field in ("water_depth", "water_flow", "ice", "soil_wetness", "water_temp"):
                    with self.subTest(tick=tick, region=coord, field=field):
                        np.testing.assert_array_equal(getattr(first, field), getattr(second, field))
        self.assertTrue(contexts[0].records.crossings)

    def test_native_surface_uses_numpy_on_ice_speed_boundary(self):
        from worldmodel.ml.surface_matter import CompactSurfaceModel, _CURVES

        knots = np.array([-20., 0., 20.])
        curves = {name: (knots, np.zeros(3)) for name in _CURVES}
        curves["freeze"] = (knots, np.array([.003, 0., 0.]))
        model = CompactSurfaceModel(curves, 1., .6)
        if model._native_surface is None:
            self.skipTest("缺少本机 C++ 编译器")
        world = WorldState(WorldKey(250), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.temp[1].fill(-10.)
        chunk.water_depth[8, 8] = chunk.base_water_depth[8, 8] = .4
        chunk.water_flow[8, 8, 0] = model.still_speed
        with patch.object(model, "evolve", wraps=model.evolve) as fallback:
            model.move_water(world, StepContext())
        fallback.assert_called_once()
        self.assertEqual(chunk.ice[8, 8], 0.)

    def test_native_surface_does_not_warm_water_on_its_refill_step(self):
        from worldmodel.ml.surface_matter import CompactSurfaceModel, _CURVES
        from worldmodel.sim.stage_c_water import MIN_DEPTH

        knots = np.array([-40., 40.])
        curves = {name: (knots, np.zeros(2)) for name in _CURVES}
        curves["water_temp"] = (knots, np.full(2, .03))
        model = CompactSurfaceModel(curves, 1., .6)
        if model._native_surface is None:
            self.skipTest("缺少本机 C++ 编译器")

        for initial in (0., MIN_DEPTH, np.nextafter(MIN_DEPTH, np.inf)):
            with self.subTest(initial=initial):
                native, python = [WorldState(WorldKey(258), flat_ground=0.) for _ in range(2)]
                for world in (native, python):
                    chunk = world.chunk((0, 0))
                    chunk.water_depth[8, 8] = initial
                    chunk.base_water_depth[8, 8] = .4
                    chunk.soil_wetness[8, 8] = .2
                    chunk.temp[1].fill(32.)
                    chunk.water_temp[8, 8] = 20.

                expected_temperatures = (20., 20. + .03) if initial <= MIN_DEPTH else (20. + .03, 20. + .03 + .03)
                for expected in expected_temperatures:
                    model.move_water(native, StepContext())
                    move_water(python, StepContext(), outflow=model.outflow, evolve=model.evolve)
                    native_chunk, python_chunk = native.chunks[0, 0], python.chunks[0, 0]
                    self.assertEqual(native_chunk.water_depth[8, 8], .4)
                    for field in ("water_depth", "water_temp", "soil_wetness", "ice", "water_flow"):
                        np.testing.assert_array_equal(getattr(native_chunk, field), getattr(python_chunk, field))
                    self.assertEqual(native_chunk.water_temp[8, 8], expected)

    def test_native_surface_requires_writable_outputs_and_aligned_buffers(self):
        from worldmodel.ml.surface_matter import CompactSurfaceModel, _CURVES

        knots = np.array([-20., 20.])
        curves = {name: (knots, np.zeros(2)) for name in _CURVES}
        model = CompactSurfaceModel(curves, 1., .6)
        for bad_field in ("water_depth", "ice", "water_flow", "soil_wetness", "water_temp", "unaligned_water"):
            with self.subTest(bad_field=bad_field):
                world = WorldState(WorldKey(259), flat_ground=0.)
                chunk = world.chunk((0, 0))
                chunk.rain[1].fill(.5)
                if bad_field == "unaligned_water":
                    shape = chunk.water_depth.shape
                    storage = np.zeros(1 + chunk.water_depth.nbytes, dtype=np.uint8)
                    chunk.water_depth = np.ndarray(shape, dtype=np.float64, buffer=storage, offset=1)
                    self.assertTrue(chunk.water_depth.flags.c_contiguous)
                    self.assertFalse(chunk.water_depth.flags.aligned)
                else:
                    getattr(chunk, bad_field).flags.writeable = False
                with patch.object(model, "_native_surface") as kernel, patch.object(model, "evolve") as fallback:
                    model._evolve_native(chunk)
                kernel.assert_not_called()
                fallback.assert_called_once()
