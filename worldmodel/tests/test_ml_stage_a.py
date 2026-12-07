import unittest

import numpy as np

from worldmodel.schema.protocol import StepContext
from worldmodel.schema.world_state import WorldKey, WorldState
from worldmodel.sim import stage_a_environment as reference


class StageAModelTests(unittest.TestCase):
    def test_candidate_uses_predictions_and_retains_zero_storm_boundary(self):
        from worldmodel.ml.model_stage_a import StageAModel

        def fields(inputs):
            result = np.zeros((len(inputs), 9), dtype=np.float32)
            result[:, 0] = 17.
            result[:, 1] = .3
            result[:, 2] = .7
            result[:, 3] = .8
            result[:, 4] = .02
            result[:, 5] = .03
            return result

        world = WorldState(WorldKey(41), flat_ground=0.)
        chunk = world.chunk((0, 0))
        world.weather.rain = world.weather.rain_target = .65
        world.weather.weather_until = 0
        context = StepContext()
        StageAModel(fields)(world, context)
        np.testing.assert_allclose(chunk.temp, 17.)
        self.assertEqual(chunk.storm.max(), 0.)
        self.assertFalse(context.lightning)
        self.assertEqual(chunk.rain[0].max(), 0.)
        self.assertGreater(chunk.rain[1].max(), 0.)

    def test_reference_publisher_remains_default(self):
        from worldmodel.ml.model_stage_a import StageAModel

        world = WorldState(WorldKey(41), flat_ground=0.)
        world.chunk((0, 0))
        expected = WorldState(WorldKey(41), flat_ground=0.)
        expected.chunk((0, 0))
        reference.step(world, StepContext())
        reference.step(expected, StepContext(), publish=reference._publish_fields)
        np.testing.assert_array_equal(world.chunks[(0, 0)].wind, expected.chunks[(0, 0)].wind)

    def test_weather_and_smoke_weights_can_override_the_reference(self):
        from worldmodel.ml.model_stage_a import SmokeModel, WeatherTransition

        smoke = SmokeModel(np.zeros(2), np.zeros(5), np.zeros(2))
        density = np.ones((4, 1, 1))
        wind = np.ones((*density.shape, 3))
        for transfer in smoke.horizontal(density, wind, .1):
            np.testing.assert_array_equal(transfer, 0.)
        for transfer in smoke.vertical(density, wind, np.zeros_like(density)):
            np.testing.assert_array_equal(transfer, 0.)
        weather = WeatherTransition(np.zeros(5))
        self.assertEqual(weather.rain(.4, .9), .4)
        self.assertEqual(weather.storm(.1, 0.), .1)
        self.assertEqual(weather.wind((3., 0., 0.), (0., 3., 0.), True), (3., 0., 0.))

    def test_refresh_only_updates_listed_chunks_and_keeps_world_time(self):
        from worldmodel.ml.model_stage_a import StageAModel

        world = WorldState(WorldKey(41), flat_ground=0.)
        chunks = [world.chunk((0, 0)), world.chunk((1, 0))]
        world.tick = 90
        result = np.zeros((len(chunks[1].temp.ravel()), 9))
        result[:, 0] = 35.
        StageAModel(lambda rows: result.copy()).refresh(world, [(1, 0)])
        self.assertEqual(world.tick, 90)
        self.assertNotEqual(chunks[0].temp.max(), 35.)
        self.assertEqual(chunks[1].temp.max(), 35.)

    def test_multiple_chunks_keep_their_own_weather_and_fog_boundaries(self):
        from worldmodel.ml.model_stage_a import StageAModel
        from worldmodel.schema.world_state import Weather

        world = WorldState(WorldKey(61), flat_ground=0.)
        west = world.chunk((0, 0))
        east = world.chunk((1, 0))
        world.weather = Weather(rain=.6, storm=.5, wind=(4., 0., 0.))
        world.local_weather[(1, 0)] = Weather()
        west.humidity.fill(.75)
        east.humidity.fill(np.nextafter(.75, 1.))
        prediction = np.array([150., .8, .7, .04, 0., .03, 60., 0., 0.], dtype=np.float32)
        model = StageAModel(lambda rows: np.broadcast_to(prediction, (len(rows), len(prediction))))
        model.refresh(world, [(0, 0), (1, 0)])

        center = (1, 8, 8)
        self.assertEqual(west.rain[center], .6)
        self.assertEqual(west.storm[center], .5)
        self.assertEqual(east.rain[center], 0.)
        self.assertEqual(east.storm[center], 0.)
        self.assertEqual(west.temp[center], 100.)
        self.assertEqual(east.light[center], .05)
        self.assertEqual(west.fog[center], 0.)
        self.assertEqual(east.fog[center], prediction[5])
        np.testing.assert_array_equal(west.wind[center], [45., 0., 0.])
        np.testing.assert_array_equal(east.wind[center], 0.)

    def test_metal_and_cpu_predict_the_same_six_learned_fields(self):
        try:
            import mlx.core as mx
        except ImportError:
            self.skipTest("本机没有 MLX")
        if not mx.metal.is_available():
            self.skipTest("本机没有 Metal")
        from worldmodel.ml.model_stage_a import FieldNetwork, INPUTS, LEARNED_FIELDS
        from worldmodel.ml.stage_a_gpu import MetalFieldNetwork

        rng = np.random.default_rng(0)
        w, d = 8, len(LEARNED_FIELDS)
        tensors = {
            "mean": (INPUTS,), "scale": (INPUTS,), "router.weight": (6, INPUTS), "router.bias": (6,),
            "encode.weight": (6, INPUTS, w), "encode.bias": (6, w),
            "hidden.weight": (6, w, w), "hidden.bias": (6, w),
            "decode.weight": (6, w, d), "decode.bias": (6, d),
            "linear_rain": (4,), "linear_storm": (4,), "linear_light": (10,), "light_floor": (1,),
        }
        parameters = {key: rng.normal(0., .2, size=shape).astype(np.float32) for key, shape in tensors.items()}
        parameters["scale"].fill(1.)
        rows = rng.normal(size=(2064, INPUTS)).astype(np.float32)
        cpu = FieldNetwork(parameters)(rows)[:, LEARNED_FIELDS]
        gpu = MetalFieldNetwork(parameters)(rows)
        np.testing.assert_allclose(cpu, gpu, rtol=5e-5, atol=5e-6)

    def test_spatial_batching_keeps_abrupt_geometry_at_full_resolution(self):
        from worldmodel.ml.model_stage_a import FIELD_SHAPE, INPUTS, pooled_features

        rows = np.zeros((1, *FIELD_SHAPE, INPUTS), dtype=np.float32)
        rows[0, 1, 2, 2, 8] = 1.
        reduced, restore = pooled_features(rows)
        self.assertEqual(len(reduced), np.prod(FIELD_SHAPE) // 4 + 3)
        observed = reduced[:, 8][restore].reshape(1, *FIELD_SHAPE)
        np.testing.assert_array_equal(observed, rows[..., 8])

    def test_fused_metal_fields_publish_wet_and_dry_temperature(self):
        try:
            import mlx.core as mx
        except ImportError:
            self.skipTest("本机没有 MLX")
        if not mx.metal.is_available():
            self.skipTest("本机没有 Metal")
        from worldmodel.ml.model_stage_a import INPUTS, LEARNED_FIELDS
        from worldmodel.ml.stage_a_gpu import MetalFieldNetwork
        from worldmodel.ml.stage_a_temperature import AirTemperature

        outputs = len(LEARNED_FIELDS) - 1
        parameters = {
            "mean": np.zeros(INPUTS), "scale": np.ones(INPUTS), "router.weight": np.zeros((6, INPUTS)),
            "router.bias": np.zeros(6), "encode.weight": np.zeros((6, INPUTS, 4)),
            "encode.bias": np.zeros((6, 4)), "hidden.weight": np.zeros((6, 4, 4)),
            "hidden.bias": np.zeros((6, 4)), "decode.weight": np.zeros((6, 4, outputs)),
            "decode.bias": np.tile([1., 2., 3., 4., 5.], (6, 1)),
            "linear_rain": [0., 1., 0., -1.], "linear_storm": [0., 1., 0., 0.],
            "linear_light": [0., 1., 0., 0., 0., -1., 0., 0., 0., 0.], "light_floor": [.05],
        }
        parameters = {name: np.asarray(value, dtype=np.float32) for name, value in parameters.items()}
        wet = np.zeros((4, 42), dtype=np.float32)
        wet[1, 14 + 5] = -.5
        temperature = AirTemperature(np.array([5., 1., 0., 0., 0., 0., 0., 0.], dtype=np.float32),
                                     wet, np.array([.1, .2, .3, .4, .5], dtype=np.float32))
        rows = np.zeros((2, INPUTS), dtype=np.float32)
        rows[:, [0, 3, 5, 6, 7, 8]] = [15., .8, 1., .4, .25, .5]
        rows[1, [9, 10]] = [.6, .6]
        metal = MetalFieldNetwork(parameters, active_fields=LEARNED_FIELDS[1:], temperature=temperature)
        expected = [[20., .2, .25, .4, .01, .024, 75., 4., 15.],
                    [16., .2, .25, .4, .01, .024, 75., 4., 15.]]
        np.testing.assert_allclose(metal.with_weather(rows), expected, rtol=1e-6)

        # 单精度加法可把刚低于冰点的气温舍到零度，改变地表冻融的方向。
        freezing = AirTemperature(np.array([-2. ** -25, 1., -1., 0., 0., 0., 0., 0.], dtype=np.float32),
                                   np.zeros_like(wet), temperature.knots)
        rows[0, [0, 2]] = 1.
        metal = MetalFieldNetwork(parameters, active_fields=LEARNED_FIELDS[1:], temperature=freezing)
        self.assertLess(metal.with_weather(rows)[0, 0], 0.)

    def test_light_respects_the_exact_public_floor(self):
        from worldmodel.ml.model_stage_a import StageAModel

        world = WorldState(WorldKey(62), flat_ground=0.)
        chunk = world.chunk((0, 0))
        result = np.zeros((chunk.light.size, 9), dtype=np.float32)
        result[:, 0] = 19.
        result[:, 3] = np.float32(.05)
        StageAModel(lambda rows: result)(world, StepContext())
        self.assertEqual(world.ambient((60., 2., 68.)).light, .05)

    def test_native_window_matches_numpy_for_real_weather_inputs_and_outputs(self):
        import platform
        import shutil
        from pathlib import Path
        from tempfile import TemporaryDirectory

        if platform.system() != "Darwin" or shutil.which("clang") is None:
            self.skipTest("需要本机 Darwin C 工具链")
        from worldmodel.ml.model_stage_a import FIELD_SHAPE, INPUTS, _fill_fields, _write_fields
        from worldmodel.ml.stage_a_native import NativeWindow, build
        from worldmodel.schema.world_state import Weather
        from worldmodel.sim.environment_geometry import geometry_for

        def create():
            world = WorldState(WorldKey(3812022))
            world.tick = 183230
            world.weather = Weather(wind=(6.4, 2.1, -8.9), rain=.49, storm=.31)
            world.local_weather[(0, 0)] = Weather(wind=(0., 0., 0.), rain=.74, storm=.11)
            rng = np.random.default_rng(51234)
            for coord in ((0, 0), (1, 0), (-1, 0), (0, 1), (3, 3)):
                chunk = world.chunk(coord)
                chunk.water_depth[:] = rng.choice((0., .34, .99, 4.5), chunk.water_depth.shape)
                chunk.humidity[:] = rng.uniform(.74, .76, chunk.humidity.shape)
                chunk.fog[:] = rng.choice((0., .13, .32, .99), chunk.fog.shape)
            geometry = geometry_for(world)
            geometry.sync(world)
            return world, geometry

        with TemporaryDirectory() as directory:
            native = NativeWindow(build(Path(directory) / "stage_a.dylib"))
            world, geometry = create()
            expected_world, expected_geometry = create()
            coords = sorted(world.chunks)
            shape = (len(coords), *FIELD_SHAPE, INPUTS)
            rows, batch = native.collect(world, geometry, coords, .51, -.27, None)
            expected_rows = np.empty(shape, dtype=np.float32)
            states = [_fill_fields(values, expected_world, expected_geometry, coord,
                                   expected_world.chunks[coord], .51, -.27, None)
                      for coord, values in zip(coords, expected_rows, strict=True)]
            np.testing.assert_array_equal(rows, expected_rows)
            rng = np.random.default_rng(52134)
            result = rng.uniform(-75., 55., (*shape[:-1], 9)).astype(np.float32)
            result[..., 3] = np.float32(.05)
            self.assertEqual(native.publish(batch, result), _write_fields(
                [expected_world.chunks[coord] for coord in coords], result, states,
            ))
            for coord in coords:
                for name in ("temp", "rain", "storm", "light", "humidity", "fog", "roof", "wind"):
                    np.testing.assert_allclose(getattr(world.chunks[coord], name),
                                               getattr(expected_world.chunks[coord], name), rtol=1e-14, atol=2e-14)

            for wind, local in (((6., 0., -3.), False), ((6., 0., -3.), False),
                                ((-1., 2., 4.), False), ((-1., 2., 4.), True)):
                for candidate in (world, expected_world):
                    candidate.weather.wind = wind
                    candidate.local_weather.clear()
                    if local:
                        candidate.local_weather[(0, 0)] = Weather(wind=(3., 0., 0.), rain=.6)
                rows, _ = native.collect(world, geometry, coords, .51, -.27, None)
                for coord, values in zip(coords, expected_rows, strict=True):
                    _fill_fields(values, expected_world, expected_geometry, coord,
                                 expected_world.chunks[coord], .51, -.27, None)
                np.testing.assert_array_equal(rows, expected_rows)

    def test_native_terrain_keeps_classifications_on_both_sides_of_a_split(self):
        import platform
        import shutil
        from pathlib import Path
        from tempfile import TemporaryDirectory

        if platform.system() != "Darwin" or shutil.which("clang") is None:
            self.skipTest("需要本机 Darwin C 工具链")
        from worldmodel.ml.stage_a_native import NativeWindow, build
        from worldmodel.ml.stage_a_terrain import INPUTS, Tree

        flow = Tree(np.array([
            [0, .5, 1, 2, 0], [-1, 0, 0, 0, 2], [22, -.25, 3, 4, 0],
            [-1, 0, 0, 0, 1], [-1, 0, 0, 0, 0],
        ], dtype=np.float32))
        drift = Tree(np.array([
            [22, -.25, 1, 2, 0], [-1, 0, 0, 0, 0], [-1, 0, 0, 0, 2],
        ], dtype=np.float32))
        values = np.zeros((4, INPUTS), dtype=np.float32)
        values[:, 0] = [.5, np.nextafter(np.float32(.5), np.float32(1.)), 1., 2.]
        values[:, 22] = [-.25, -.25, np.nextafter(np.float32(-.25), np.float32(0.)), -1.]

        with TemporaryDirectory() as directory:
            native = NativeWindow(build(Path(directory) / "stage_a.dylib"))
            actual_flow, actual_drift = native.classify_terrain(values, flow, drift)
        np.testing.assert_array_equal(actual_flow, flow(values))
        np.testing.assert_array_equal(actual_drift, drift(values))

    def test_native_terrain_observations_match_unloaded_edges_and_blockers(self):
        import platform
        import shutil
        from pathlib import Path
        from tempfile import TemporaryDirectory

        if platform.system() != "Darwin" or shutil.which("clang") is None:
            self.skipTest("需要本机 Darwin C 工具链")
        from worldmodel.ml.stage_a_native import NativeWindow, build
        from worldmodel.ml.stage_a_terrain import features
        from worldmodel.schema.world_state import Entity
        from worldmodel.sim.environment_geometry import geometry_for

        world = WorldState(WorldKey(40342))
        world.chunk((-1, 0))
        world.chunk((0, 0))
        world.add(Entity("wall", "rock", (-3., 8., 70.), static=True, half=(8., 2., 1.)))
        geometry = geometry_for(world)
        geometry.sync(world)
        with TemporaryDirectory() as directory:
            native = NativeWindow(build(Path(directory) / "stage_a.dylib"))
            for grid in geometry.grids.values():
                for direction in range(24):
                    np.testing.assert_array_equal(native.terrain_features(grid, direction), features(grid, direction))

    def test_native_window_rejects_unsupported_arrays_before_calling_c(self):
        from unittest.mock import Mock

        from worldmodel.ml.model_stage_a import FIELD_SHAPE
        from worldmodel.ml.stage_a_native import NativeWindow, UnsupportedLayout
        from worldmodel.sim.environment_geometry import geometry_for

        world = WorldState(WorldKey(3812023), flat_ground=0.)
        coord = (0, 0)
        chunk = world.chunk(coord)
        geometry = geometry_for(world)
        geometry.sync(world)
        native = object.__new__(NativeWindow)
        native._collect = Mock()
        initial = chunk.temp
        data = bytearray(initial.nbytes + 1)
        with self.subTest(layout="只读"):
            initial.flags.writeable = False
            with self.assertRaises(UnsupportedLayout):
                native.collect(world, geometry, (coord,), .51, -.27, None)
            initial.flags.writeable = True
        with self.subTest(layout="首地址未对齐"):
            chunk.temp = np.ndarray(FIELD_SHAPE, dtype=np.float64, buffer=data, offset=1)
            with self.assertRaises(UnsupportedLayout):
                native.collect(world, geometry, (coord,), .51, -.27, None)
            chunk.temp = initial
        with self.subTest(layout="水面数组尺寸不足"):
            chunk.water_depth = chunk.water_depth[:1]
            with self.assertRaises(UnsupportedLayout):
                native.collect(world, geometry, (coord,), .51, -.27, None)
        native._collect.assert_not_called()

    def test_native_window_keeps_signed_zero_in_wind_cache(self):
        import platform
        import shutil
        from pathlib import Path
        from tempfile import TemporaryDirectory

        if platform.system() != "Darwin" or shutil.which("clang") is None:
            self.skipTest("需要本机 Darwin C 工具链")
        from worldmodel.ml.model_stage_a import FIELD_SHAPE, INPUTS, _fill_fields
        from worldmodel.ml.stage_a_native import NativeWindow, build
        from worldmodel.schema.world_state import Entity
        from worldmodel.sim.environment_geometry import geometry_for

        coord = (0, 0)
        world = WorldState(WorldKey(1), flat_ground=0.)
        chunk = world.chunk(coord)
        world.add(Entity("wall", "rock", (50., 2., 60.), static=True, half=(8., 3., 8.)))
        geometry = geometry_for(world)
        geometry.sync(world)
        with TemporaryDirectory() as directory:
            native = NativeWindow(build(Path(directory) / "stage_a.dylib"))
            native.collect(world, geometry, [coord], .51, -.27, None)
            world.weather.wind = (-0., 0., 0.)
            rows, _ = native.collect(world, geometry, [coord], .51, -.27, None)
        expected = np.empty((*FIELD_SHAPE, INPUTS), dtype=np.float32)
        _fill_fields(expected, world, geometry, coord, chunk, .51, -.27, None)
        np.testing.assert_array_equal(rows[0], expected)

    def test_native_window_uses_numpy_for_writable_noncontiguous_arrays(self):
        from unittest.mock import Mock

        from worldmodel.ml.model_stage_a import StageAModel
        from worldmodel.ml.stage_a_native import NativeWindow

        def predict(rows):
            output = np.zeros((len(rows), 9), dtype=np.float32)
            output[:, 0] = 31.25
            return output

        expected = WorldState(WorldKey(3812024), flat_ground=0.)
        expected_chunk = expected.chunk((0, 0))
        StageAModel(predict)(expected, StepContext())

        world = WorldState(WorldKey(3812024), flat_ground=0.)
        chunk = world.chunk((0, 0))
        original = chunk.temp = np.asfortranarray(chunk.temp)
        native = object.__new__(NativeWindow)
        native._collect = Mock()
        StageAModel(predict, native=native)(world, StepContext())
        np.testing.assert_array_equal(chunk.temp, expected_chunk.temp)
        self.assertIs(chunk.temp, original)
        native._collect.assert_not_called()
