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
