from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.exams.m2_grader import m2_seed_for
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
from worldmodel.runtime.service import SimulationService
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.units import AIR_CELL_M
from worldmodel.schema.world_state import WorldKey, WorldState
from worldmodel.sim import stage_a_environment
from worldmodel.sim.m2_atmosphere import Atmosphere


class M2EnvironmentCandidateTests(unittest.TestCase):
    def test_forecast_is_private_and_rechecks_weather_water_and_smoke(self):
        from worldmodel.ml.m2_environment_release import ReleaseEnvironment, _AIR_FIELDS
        from worldmodel.schema.protocol import action_from_dict

        for change in ("none", "wind", "water", "smoke", "height"):
            with self.subTest(change=change):
                trace = self.weights(wetting=.25)
                stage = ReleaseEnvironment(trace)
                baseline = ReleaseEnvironment(trace.fork())
                actual, expected = (WorldState(WorldKey(51), flat_ground=0.) for _ in range(2))
                for world in (actual, expected):
                    chunk = world.chunk((0, 0))
                    chunk.water_depth[2, 2] = .5
                    chunk.smoke[1, 2, 3] = .6
                stage.forecast(actual)
                self.assertEqual(actual.tick, 0)
                self.assertEqual(actual.weather, expected.weather)
                calls = trace.summary()["routes"]["A"]["calls"]
                self.assertGreater(calls, 0)
                actions = ()
                if change == "wind":
                    actions = (action_from_dict({"kind": "wind", "vector": [8., 0., 0.], "duration": 2}),)
                for world in (actual, expected):
                    chunk = world.chunk((0, 0))
                    np.testing.assert_array_equal(chunk.smoke, expected.chunk((0, 0)).smoke)
                    if change == "water":
                        chunk.water_depth.fill(.75)
                    elif change == "smoke":
                        chunk.smoke[2, 3, 4] = .8
                    elif change == "height":
                        chunk.height.fill(2.)
                    world.tick += 1
                with trace.in_world_step(1):
                    stage(actual, StepContext(actions))
                baseline(expected, StepContext(actions))
                self.assertEqual(trace.summary()["routes"]["A"]["calls"] == calls, change == "none")
                self.assertEqual(actual.weather, expected.weather)
                for field in _AIR_FIELDS:
                    np.testing.assert_array_equal(getattr(actual.chunk((0, 0)), field),
                                                  getattr(expected.chunk((0, 0)), field))

    def test_release_nearly_calm_wind_cannot_empty_a_gas_cell(self):
        from worldmodel.ml.m2_environment_release import ReleaseEnvironment
        from worldmodel.schema.units import DT

        class Air:
            world = WorldState(WorldKey(1), flat_ground=0.)

            def weather(self, cell):
                return ((.008, .007, 0.), 0., 0.)

        source = (0, 1, 0)
        predictor = ReleaseEnvironment(self.weights(east=5., rise=5.))
        outgoing = dict(predictor._outgoing(Air(), {(source, 'yin_soul'): .8})[(source, 'yin_soul')])
        self.assertLessEqual(outgoing[(1, 1, 0)], .008 * DT / AIR_CELL_M * 1.000001)
        self.assertLess(sum(outgoing.values()), .001)

    def test_release_keeps_fixed_day_temperature_but_reads_learned_humidity(self):
        from worldmodel.ml.m2_environment_release import ReleaseEnvironment

        trace = self.weights(temperature=99., wetting=.25)
        learned = ReleaseEnvironment(trace)
        actual = WorldState(WorldKey(49), flat_ground=0.)
        expected = WorldState(actual.key, flat_ground=0.)
        for world in (actual, expected):
            world.chunk((0, 0)).humidity.fill(.2)
            world.tick = world.day_ticks // 2
            world.weather.rain = .9
        learned(actual, StepContext())
        stage_a_environment.step(expected, StepContext())
        np.testing.assert_array_equal(actual.chunk((0, 0)).temp, expected.chunk((0, 0)).temp)
        self.assertGreater(actual.chunk((0, 0)).humidity.mean(), expected.chunk((0, 0)).humidity.mean())
        self.assertEqual(trace.summary()['executed_clusters'], ['A'])

    def test_release_retains_the_wind_used_for_physics(self):
        from worldmodel.ml.m2_environment_release import ReleaseEnvironment

        actual = WorldState(WorldKey(49), flat_ground=0.)
        expected = WorldState(actual.key, flat_ground=0.)
        for world in (actual, expected):
            world.chunk((0, 0))
            world.tick = 807
            world.weather.wind = (8., .2, -3.)
        ReleaseEnvironment(self.weights(wind=.66))(actual, StepContext())
        stage_a_environment.step(expected, StepContext())
        np.testing.assert_allclose(actual.chunk((0, 0)).wind, expected.chunk((0, 0)).wind,
                                   rtol=0., atol=1e-12)

    def test_release_uses_model_after_a_dry_steady_chunk_gets_wet(self):
        from worldmodel.ml.m2_environment_release import ReleaseEnvironment

        world = WorldState(WorldKey(49), flat_ground=0.)
        chunk = world.chunk((0, 0))
        trace = self.weights(wetting=.25)
        model = ReleaseEnvironment(trace)
        model(world, StepContext())
        self.assertEqual(trace.summary()['executed_clusters'], [])
        np.testing.assert_array_equal(chunk.humidity, chunk.base_humidity)
        chunk.water_depth[16, 16] = .7
        world.tick += 1
        model(world, StepContext())
        self.assertEqual(trace.summary()['executed_clusters'], ['A'])
        self.assertGreater(chunk.humidity.max(), chunk.base_humidity)

    def test_release_limits_dense_smoke_inference_and_keeps_the_plume_conservative(self):
        from worldmodel.ml.m2_environment_release import ReleaseEnvironment

        actual = WorldState(WorldKey(49), flat_ground=0.)
        expected = WorldState(actual.key, flat_ground=0.)
        for world in (actual, expected):
            chunk = world.chunk((0, 0))
            chunk.smoke[1, 3:13, 3:13] = .045
            chunk.smoke[1, 5, 5] = .5
            chunk.wind[..., 0] = .7
        trace = self.weights(rise=.2)
        ReleaseEnvironment(trace)._transport(actual, "smoke", diffuse=.009, buoyancy=True)
        stage_a_environment._transport(expected, "smoke", diffuse=.009, buoyancy=True)
        smoke, reference = (world.chunk((0, 0)).smoke for world in (actual, expected))
        self.assertLessEqual(trace.summary()["routes"]["A"]["rows"], 8)
        self.assertNotEqual(smoke[2, 5, 5], reference[2, 5, 5])
        self.assertAlmostEqual(smoke.sum(), reference.sum(), places=12)

    def test_release_does_not_let_smoke_weights_erase_transport_in_the_wind_direction(self):
        from worldmodel.ml.m2_environment_release import ReleaseEnvironment

        actual = WorldState(WorldKey(726), flat_ground=0.)
        expected = WorldState(actual.key, flat_ground=0.)
        for world in (actual, expected):
            chunk = world.chunk((0, 0))
            chunk.smoke[1, 5, 5] = .5
            chunk.wind[..., 2] = 8.
        ReleaseEnvironment(self.weights(rise=.2))._transport(actual, 'smoke', diffuse=.009, buoyancy=True)
        stage_a_environment._transport(expected, 'smoke', diffuse=.009, buoyancy=True)
        reference = expected.chunk((0, 0)).smoke[1, 6, 5]
        self.assertGreater(reference, 0.)
        self.assertGreaterEqual(actual.chunk((0, 0)).smoke[1, 6, 5], .75 * reference)

    def test_release_carries_trace_smoke_without_expert_prediction(self):
        from worldmodel.ml.m2_environment_release import ReleaseEnvironment

        actual = WorldState(WorldKey(49), flat_ground=0.)
        expected = WorldState(actual.key, flat_ground=0.)
        for world in (actual, expected):
            chunk = world.chunk((0, 0))
            world.chunk((1, 0))
            chunk.smoke[1, 5, -1] = 8e-6
            chunk.wind[..., 0] = 5.
        trace = self.weights(rise=.2)
        ReleaseEnvironment(trace)._transport(actual, "smoke", diffuse=.009, buoyancy=True)
        stage_a_environment._transport(expected, "smoke", diffuse=.009, buoyancy=True)
        self.assertEqual(trace.summary()["executed_clusters"], [])
        self.assertGreater(actual.chunks[1, 0].smoke.sum(), 0.)
        for coord in expected.chunks:
            np.testing.assert_array_equal(actual.chunks[coord].smoke, expected.chunks[coord].smoke)

    def weights(self, *, temperature=0., wind=0., east=0., rise=0., wetting=0.):
        from worldmodel.ml.m2_environment_candidate import A_FEATURES, A_TARGETS

        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "a.safetensors"
        config = ExpertConfig("A", len(A_FEATURES), len(A_TARGETS), 5, 3, 3, 8)
        tensors = {name: np.zeros(shape, np.float32) for name, shape in config.parameter_shapes.items()}
        biases = tensors["specialist_output.bias"]
        for name, value in (("air_temperature_at_datum_over_20c", temperature), ("layer_wind_gain", wind),
                            ("humidity_wetting_rate", wetting),
                            ("air_east_fraction_over_point2", east), ("air_up_fraction_over_point2", rise)):
            biases[:, A_TARGETS.index(name)] = value
        M2Predictor(config, tensors).save(path)
        return CandidateTrace({"A": path})

    def test_loaded_weights_drive_the_normal_stage_and_keep_rain_under_cover_zero(self):
        from worldmodel.ml.m2_environment_candidate import EnvironmentCandidate

        trace = self.weights(temperature=.5, wind=.75)
        stage = EnvironmentCandidate(trace)
        service = SimulationService(backends={"A": {"learned-a": stage}}, default_backends={"A": "learned-a"})
        self.addCleanup(service.close)
        with patch.object(stage_a_environment, "_publish_weather", side_effect=AssertionError("调用气象教师")):
            service.handle({"op": "start", "ruleset": "m2", "position": [36., .875, 36.],
                            "active_radius": 0, "flat_ground": 0., "m2_entities": [
                                {"id": "m2:stone-roof", "material": "rock", "pos": [36., 5., 36.],
                                 "half": [10., .3, 10.], "static": True},
                            ]})
            state = service.handle({"op": "step", "actions": [
                {"kind": "wind", "vector": [8., 0., 0.], "duration": 240},
                {"kind": "weather", "vector": [.8, 0., 0.], "duration": 240},
            ]})
        world = service._simulator.world
        chunk = world.chunks[(0, 0)]
        self.assertTrue((chunk.roof == 1.).any())
        self.assertTrue((chunk.rain > 0.).any())
        self.assertTrue((chunk.rain[chunk.roof >= 1.] == 0.).all())
        from worldmodel.sim.environment_geometry import geometry_for

        grid = geometry_for(world).grids[(0, 0)]
        height = grid.points[..., 1]
        dry_air = 10. - .006 * height
        np.testing.assert_allclose(chunk.temp, dry_air + .8 * chunk.roof * (16. - dry_air))
        speed = np.hypot(chunk.wind[..., 0], chunk.wind[..., 2])
        self.assertLess(float(speed[1, chunk.roof[1] == 1.].max()), float(speed[1, chunk.roof[1] == 0.].min()))
        self.assertGreater(float(speed[1].max()), 0.)
        self.assertEqual(trace.summary()["executed_clusters"], ["A"])
        self.assertEqual(state["modules"]["A"], "learned-a")

    def test_candidate_transports_seven_air_channels_and_preserves_closed_barrier(self):
        from worldmodel.ml.m2_environment_candidate import EnvironmentCandidate
        from worldmodel.sim.m2_atmosphere import _CHANNELS

        world = WorldState(WorldKey(341), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.wind[..., 0] = 8.
        source = (AIR_CELL_M / 2, 2., AIR_CELL_M / 2)
        destination = (3 * AIR_CELL_M / 2, 2., AIR_CELL_M / 2)
        pulses = [{"kind": gas, "position": source, "amount": .5, "tick": 1} for gas in _CHANNELS]
        barriers = [{"center": [8., 2., 4.], "half": [.25, 2., 4.], "attenuation": {"miasma": 1.}}]
        atmosphere = Atmosphere.from_dict({"pulses": pulses, "barriers": barriers,
                                           "settling": {gas: [0., 0.] for gas in _CHANNELS}})
        trace = self.weights(east=.5)
        EnvironmentCandidate(trace).bind(atmosphere)
        world.tick = 1
        atmosphere.step(world)
        origin, dest = atmosphere.sample(world, source), atmosphere.sample(world, destination)
        for gas in _CHANNELS:
            with self.subTest(gas=gas):
                self.assertAlmostEqual(dest[gas], .0 if gas == "miasma" else .05)
                self.assertAlmostEqual(origin[gas] + dest[gas], .5)
        self.assertEqual(trace.summary()["routes"]["A"]["rows"], len(_CHANNELS))

    def test_candidate_controls_smoke_motion_in_the_normal_stage(self):
        from worldmodel.ml.m2_environment_candidate import EnvironmentCandidate

        world = WorldState(WorldKey(566), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.smoke[1, 5, 5] = .5
        trace = self.weights(temperature=.65, wind=.2, east=.5, rise=.25)
        candidate = EnvironmentCandidate(trace)
        world.tick = 1
        candidate(world, StepContext())
        # 上升由候选给定，火源本格正在按原有沉降强度消散。
        self.assertAlmostEqual(chunk.smoke[2, 5, 5], .025 * stage_a_environment._smoke_remaining(0.))
        self.assertAlmostEqual(chunk.smoke.sum(), .5 * stage_a_environment._smoke_remaining(0.))
        self.assertGreater(trace.summary()["routes"]["A"]["rows"], 1)

    def test_reference_frames_are_repeatable_and_include_all_three_environment_tasks(self):
        from worldmodel.ml.m2_environment_candidate import A_FEATURES, A_TARGETS
        from worldmodel.ml.m2_environment_candidate import environment_configuration, environment_frames

        for split in ("training", "development"):
            key = WorldKey(m2_seed_for(split, 902))
            _, config = environment_configuration(split, key.seed)
            expected = environment_frames(key, config)
            self.assertEqual(environment_frames(key, config), expected)
            inputs = np.array([row["features"] for row in expected])
            outputs = np.array([row["targets"] for row in expected])
            self.assertEqual(inputs.shape[1], len(A_FEATURES))
            self.assertEqual(outputs.shape[1], len(A_TARGETS))
            self.assertTrue(np.isfinite(outputs).all())
            self.assertGreaterEqual(np.unique(inputs[:, :3], axis=0).shape[0], 3)
            self.assertTrue((outputs[:, 6:] > 0).any())

    def test_reference_group_starts_with_the_same_weather_row_as_runtime_deduplication(self):
        from worldmodel.ml.m2_environment_candidate import _unique_rows, environment_configuration, environment_frames

        key = WorldKey(m2_seed_for("development", 902))
        _, config = environment_configuration("development", key.seed)
        observations = environment_frames(key, config)
        for tick, group in groupby(observations, key=lambda frame: frame["tick"]):
            weather = np.asarray([frame["features"] for frame in group if frame["features"][0]], dtype=np.float32)
            with self.subTest(tick=tick):
                ordered, _ = _unique_rows(weather)
                np.testing.assert_array_equal(weather[0], ordered[0])

    def test_learned_moisture_rate_controls_local_dampness_under_rain(self):
        from worldmodel.ml.m2_environment_candidate import EnvironmentCandidate

        def humidity(wetting):
            world = WorldState(WorldKey(566), flat_ground=0.)
            chunk = world.chunk((0, 0))
            world.tick = 1
            candidate = EnvironmentCandidate(self.weights(temperature=.65, wetting=wetting))
            from worldmodel.schema.protocol import Action

            candidate(world, StepContext((Action("weather", vector=(.9, 0., 0.), duration=120),)))
            return float(chunk.humidity[1, 8, 8])

        self.assertGreater(humidity(.24), humidity(0.))

    def test_repeated_open_air_rows_share_inference_but_gusts_stay_at_actual_cells(self):
        from worldmodel.ml.m2_environment_candidate import EnvironmentCandidate

        world = WorldState(WorldKey(566), flat_ground=0.)
        chunk = world.chunk((0, 0))
        world.weather.wind = (12., 0., 8.)
        trace = self.weights(temperature=.65, wind=.2)
        candidate = EnvironmentCandidate(trace)
        world.tick = 1
        candidate(world, StepContext())
        self.assertEqual(trace.summary()["routes"]["A"]["rows"], 4)
        self.assertGreater(np.ptp(np.linalg.norm(chunk.wind[1], axis=-1)), .001)

    def test_nine_real_mountain_chunks_only_request_one_coefficient_row_per_air_layer(self):
        from worldmodel.ml.m2_environment_candidate import EnvironmentCandidate

        world = WorldState(WorldKey(567))
        for x in range(-1, 2):
            for z in range(-1, 2):
                world.chunk((x, z))
        world.weather.wind = (12., 0., 8.)
        trace = self.weights(temperature=.4, wind=.75)
        world.tick = 1
        EnvironmentCandidate(trace)(world, StepContext())
        self.assertLessEqual(trace.summary()["routes"]["A"]["rows"], 9 * 4)
        self.assertGreater(float(np.ptp(world.chunks[0, 0].temp[1])), .01)
        self.assertGreater(float(np.ptp(world.chunks[0, 0].wind[1, ..., 0])), .01)

    def test_teacher_coefficients_rebuild_shaded_warm_bank_and_mountain_fields_cell_by_cell(self):
        from worldmodel.ml.m2_environment_candidate import _WeatherProjection
        from worldmodel.sim.environment_geometry import geometry_for
        from worldmodel.schema.world_state import Entity

        for flat_ground in (None, 0.):
            with self.subTest(flat_ground=flat_ground):
                world = WorldState(WorldKey(567), flat_ground)
                chunk = world.chunk((0, 0))
                chunk.base_temp = 12.
                chunk.base_humidity = .75
                ground, _ = chunk.ground(60., 60.)
                world.add(Entity("m2:cover", "rock", (60., ground + 6., 60.), half=(11., .3, 14.), static=True))
                chunk.water_depth[7:22, 8:14] = .23
                chunk.humidity[:, ::2] = .86
                chunk.humidity[:, 1::2] = .59
                chunk.fog[:, 4:12, 4:12] = .09
                geometry = geometry_for(world)
                geometry.sync(world)
                world.weather.rain = .25
                world.weather.wind = (9.3, -.28, 6.)
                world.tick = 327
                sun, warmth = stage_a_environment._sun_and_moon(world.tick, world.day_ticks)
                projection = _WeatherProjection(world, geometry, (0, 0), sun, warmth)
                prior = chunk.humidity.copy(), chunk.fog.copy()
                stage_a_environment._publish_weather(world, geometry, chunk, (0, 0), sun, warmth)
                labels = projection.teacher_coefficients(*prior)
                fields = ("temp", "humidity", "fog", "wind", "rain", "roof", "light")
                expected = {name: getattr(chunk, name).copy() for name in fields}
                chunk.humidity[:], chunk.fog[:] = prior
                projection.publish(labels)
                for name in fields:
                    np.testing.assert_allclose(getattr(chunk, name), expected[name], atol=2e-9,
                                               err_msg=name)


if __name__ == "__main__":
    unittest.main()
