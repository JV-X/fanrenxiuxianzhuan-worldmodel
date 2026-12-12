from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.collision import GroundCollider
from worldmodel.chunks.m2_geography import LANDMARKS, landmarks_in_chunk
from worldmodel.chunks.macro_map import macro_climate
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
from worldmodel.schema.units import SURFACE_CELLS
from worldmodel.schema.world_state import WorldKey

_G_INPUTS = 139


class M2GeographyCandidateTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.directory = Path(workspace.name)
        self.key = WorldKey(982)

    def weights(self, name, *, biome_index=0, spirit=(.22, .33, .44), inputs=_G_INPUTS, outputs=11, cut=0.):
        config = ExpertConfig("G", inputs, outputs, context=3, families=3, experts_per_family=3, width=4)
        tensors = {name: np.zeros(shape, np.float32) for name, shape in config.parameter_shapes.items()}
        if outputs in (11, 12):
            tensors["specialist_output.bias"][:, biome_index] = .7
            tensors["specialist_output.bias"][:, 8:11] = spirit
        if outputs == 12:
            tensors["specialist_output.bias"][:, 11] = cut
        path = self.directory / f"{name}.safetensors"
        M2Predictor(config, tensors).save(path)
        return path

    def test_weights_change_actual_output_without_a_teacher_geography_call(self):
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate

        first_trace = CandidateTrace({"G": self.weights("one")})
        second_trace = CandidateTrace({"G": self.weights("two", biome_index=3, spirit=(.87, -.5, 1.2))})
        location = (1800., 20., 2400.)
        with patch("worldmodel.chunks.m2_geography.geography_at", side_effect=AssertionError("不能查询 G 教师输出")):
            first = GeographyCandidate(first_trace).at(self.key, location, tick=17)
            second = GeographyCandidate(second_trace).at(self.key, location, tick=18)
        self.assertEqual(first["biome"], "pine-valley")
        self.assertEqual(second["biome"], "ancient-battlefield")
        np.testing.assert_allclose([first["spirit_background"], first["spirit_vein"], first["spirit_eye"]], [.22, .33, .44])
        np.testing.assert_allclose([second["spirit_background"], second["spirit_vein"], second["spirit_eye"]], [.87, 0., 1.])
        self.assertEqual(first_trace.summary()["executed_clusters"], ["G"])
        self.assertEqual(second_trace.summary()["step_activation"]["samples"][0]["tick"], 18)

    def test_point_features_have_the_same_order_and_values_as_supervision(self):
        from worldmodel.ml.m2_dataset import _geography_frames
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate

        path = self.weights("feature-order")
        trace = CandidateTrace({"G": path})
        point = (-3141., 20., 3023.)
        climate = macro_climate(self.key, point[0], point[2])
        ground = (point[0], climate.elevation_m, point[2])
        expected = _geography_frames(self.key, {"positions": [ground, point]})
        with patch.object(trace, "predict", wraps=trace.predict) as predict:
            GeographyCandidate(trace).at(self.key, point, tick=0)
        args, kwargs = predict.call_args
        self.assertEqual(args[0], "G")
        self.assertEqual(kwargs, {"tick": 0})
        np.testing.assert_array_equal(args[1], np.asarray([frame["features"] for frame in expected], np.float32))

    def test_chunk_wrapper_preserves_m1_terrain_and_exact_shared_edges(self):
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate

        config = ExpertConfig("G", _G_INPUTS, 11, context=4, families=3, experts_per_family=3, width=5)
        rng = np.random.default_rng(31)
        tensors = {name: rng.normal(0., .1, shape).astype(np.float32) for name, shape in config.parameter_shapes.items()}
        tensors["specialist_output.bias"][:, :8] += .3
        path = self.directory / "position-sensitive.safetensors"
        M2Predictor(config, tensors, feature_scale=np.full(_G_INPUTS, 1024.)).save(path)
        trace = CandidateTrace({"G": path})
        candidate = GeographyCandidate(trace)
        generate = candidate.decorate(generate_chunk, tick=lambda: 12)
        with (patch("worldmodel.chunks.m2_geography._world_biome_weights", side_effect=AssertionError),
              patch("worldmodel.schema.cultivation_field.CultivationField.sample", side_effect=AssertionError)):
            west, east, north = [generate(self.key, coord) for coord in [(-1, -1), (0, -1), (-1, 0)]]
        reference = generate_chunk(self.key, (-1, -1))
        self.assertEqual(west.biome_weights.shape, (33, 33, 8))
        self.assertFalse(west.biome_weights.flags.writeable)
        self.assertGreater(np.ptp(west.biome_weights[..., 0]), 1.e-6)
        np.testing.assert_allclose(west.biome_weights.sum(axis=-1), 1., atol=1e-7)
        np.testing.assert_array_equal(west.biome_weights[:, -1], east.biome_weights[:, 0])
        np.testing.assert_array_equal(west.biome_weights[-1], north.biome_weights[0])
        for field in ("height", "water_depth", "water_flow", "objects", "road_centerline", "river_centerline"):
            np.testing.assert_equal(getattr(west, field), getattr(reference, field))
        np.testing.assert_array_equal(west.biome_weights, generate(self.key, (-1, -1)).biome_weights)
        self.assertEqual(trace.summary()["routes"]["G"]["rows"], 4 * (SURFACE_CELLS + 1) ** 2)
        sample = candidate.at(self.key, (0., 100., -84.), tick=12)["biome_weights"]
        np.testing.assert_allclose(west.biome_weights[11, -1], tuple(sample.values()), atol=1e-7)

    def test_landmark_identity_anchor_and_permissions_are_from_the_blueprint(self):
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate

        location = (384., 40., 80.)
        anchor = next(item for item in landmarks_in_chunk((3, 0)) if item["id"] == "tainan-market")
        self.assertTrue(anchor["owns_entrance"])
        trace = CandidateTrace({"G": self.weights("opposite-biome", biome_index=7)})
        candidate = GeographyCandidate(trace).at(self.key, location, tick=1)
        marker = next(item for item in candidate["landmarks"] if item["id"] == "tainan-market")
        self.assertEqual(candidate["permission_zone"], "tainan_market")
        self.assertEqual(marker["entrance_xz"], (384., 80.))
        for field in ("center_xz", "entrance_xz", "story_ids", "biome"):
            self.assertEqual(marker[field], anchor[field])
        self.assertEqual(candidate["biome"], "nether-wastes")

    def test_requires_an_explicitly_loaded_compatible_g_candidate(self):
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate

        for checkpoints in ({}, {"G": self.weights("old-preview-shape", inputs=9)}):
            with self.subTest(checkpoints=checkpoints), self.assertRaisesRegex(ValueError, "G.*139.*11"):
                GeographyCandidate(CandidateTrace(checkpoints))

    def test_map_head_changes_collision_and_water_with_identical_boundary_contract(self):
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate

        first_trace = CandidateTrace({"G": self.weights("shallow-map", biome_index=4, outputs=12, cut=150.)})
        second_trace = CandidateTrace({"G": self.weights("deep-map", biome_index=4, outputs=12, cut=240.)})
        first = GeographyCandidate(first_trace).for_m2(seafloor=True, tick=lambda: 19)
        second = GeographyCandidate(second_trace).for_m2(seafloor=True, tick=lambda: 20)
        point = (5542., -35., 1190.)
        first_chunk = first(self.key, (43, 9))
        second_chunk = second(self.key, (43, 9))
        first_collider = GroundCollider.from_chunk(first_chunk)
        second_collider = GroundCollider.from_chunk(second_chunk)
        x, _, z = point
        self.assertAlmostEqual(first_collider.height_at(x, z) - second_collider.height_at(x, z), 90.)
        for generate, chunk, collider in ((first, first_chunk, first_collider), (second, second_chunk, second_collider)):
            sample = generate.geography_at(self.key, point)
            self.assertEqual(sample["biome"], "star-sea")
            self.assertTrue(sample["submerged"])
            self.assertEqual(sample["seabed_m"], collider.height_at(x, z))
            self.assertEqual(sample["sea_depth_m"], chunk.water_depth[9, 9])
            np.testing.assert_array_equal(chunk.height[:, -1], generate(self.key, (44, 9)).height[:, 0])
            np.testing.assert_array_equal(chunk.height[0], generate(self.key, (43, 8)).height[-1])
        self.assertEqual(first_trace.summary()["step_activation"]["samples"][0]["tick"], 19)
        self.assertEqual(second_trace.summary()["step_activation"]["samples"][0]["tick"], 20)

    def test_map_cannot_submerge_an_authored_landmark_or_move_its_entrance(self):
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate
        from worldmodel.schema.units import chunk_at

        trace = CandidateTrace({"G": self.weights("overdeep-landmark", biome_index=4, outputs=12, cut=480.)})
        generate = GeographyCandidate(trace).for_m2(seafloor=True, tick=lambda: 4)
        port = LANDMARKS["coastal-mountain-port"]
        x, z = port.center_xz
        coord = chunk_at(x, z)
        baseline = GroundCollider.from_chunk(generate_chunk(self.key, coord))
        chunk = GroundCollider.from_chunk(generate(self.key, coord))
        self.assertEqual(chunk.height_at(x, z), baseline.height_at(x, z))
        result = generate.geography_at(self.key, (x, 0., z))
        signal = next(site for site in result["landmarks"] if site["id"] == port.id)
        self.assertEqual((signal["entrance_xz"], signal["story_ids"]), (port.entrance_xz, port.story_ids))
        self.assertEqual(result["sea_depth_m"], 0.)

    def test_preload_reverse_entry_and_cold_read_use_candidate_terrain(self):
        from worldmodel.chunks.manager import ChunkManager
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate

        trace = CandidateTrace({"G": self.weights("navigation", biome_index=4, outputs=12, cut=150.)})
        candidate = GeographyCandidate(trace)
        west, east = (5350., 20., 1190.), (5745., 20., 1190.)
        target = (5542., 20., 1190.)
        saved = self.directory / "chunk-navigation.json"
        visited = []
        for entry in (west, east):
            with ChunkManager(self.key, generator=candidate.for_m2(seafloor=True, tick=lambda: 0), workers=1) as chunks:
                chunks.visit(entry)
                chunks.wait_for_preload(timeout=5.)
                self.assertTrue(chunks.collision_ready(target[0], target[2]))
                terrain = chunks.visit(target)
                chunks.wait_for_preload(timeout=5.)
                chunks.visit(entry)
                self.assertTrue(chunks.collision_ready(target[0], target[2]))
                chunks.visit(target)
                chunks.save(saved)
                visited.append(terrain)
        with ChunkManager.load(saved, generator=candidate.for_m2(seafloor=True, tick=lambda: 42)) as reopened:
            visited.append(reopened.visit(target))
            self.assertTrue(reopened.collision_ready(target[0], target[2]))
        self.assertLess(float(visited[0].height[9, 9]), -70.)
        for other in visited[1:]:
            for name in ("height", "water_depth", "water_flow", "biome_weights"):
                np.testing.assert_array_equal(getattr(visited[0], name), getattr(other, name))
        summary = trace.summary()
        self.assertEqual(summary["executed_clusters"], ["G"])
        self.assertEqual({sample["tick"] for sample in summary["step_activation"]["samples"]}, {0, 42})

    def test_service_open_save_reload_and_query_the_same_learned_water_column(self):
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate
        from worldmodel.runtime.service import SimulationService

        checkpoint = self.weights("service-open-water", biome_index=4, outputs=12, cut=180.)
        traces = [CandidateTrace({"G": checkpoint}) for _ in range(2)]
        path = str(self.directory / "sea.json")
        position = [5542., -30., 1190.]
        query = {"op": "m2_geography", "position": position}

        def launch(trace):
            service = SimulationService(backends={"G": {"m2-map": GeographyCandidate(trace)}},
                                        default_backends={"G": "m2-map"})
            self.addCleanup(service.close)
            return service

        service = launch(traces[0])
        first = service.handle({"op": "start", "ruleset": "m2", "seed": self.key.seed, "active_radius": 0,
                                "m2_world": {"geography": True}, "position": position})
        sample = service.query(query)["geography"]
        self.assertEqual(first["modules"]["G"], "m2-map")
        self.assertTrue(first["collision_ready"])
        self.assertEqual(first["base_collision_height"], sample["seabed_m"])
        self.assertEqual(first["surface"]["height"] + first["surface"]["water_depth"], sample["sea_surface_m"])
        self.assertEqual(sample["biome"], "star-sea")
        self.assertEqual(service.handle({"op": "step"})["player"]["stance"], "swimming")
        service.handle({"op": "save", "path": path})
        service.close()

        reopened = launch(traces[1])
        loaded = reopened.handle({"op": "load", "path": path, "active_radius": 0})
        self.assertEqual(loaded["modules"]["G"], "m2-map")
        self.assertEqual(reopened.query(query)["geography"], sample)
        self.assertEqual(loaded["tick"], 1)
        for tick, trace in enumerate(traces):
            self.assertEqual(trace.summary()["executed_clusters"], ["G"])
            self.assertIn(tick, {sample["tick"] for sample in trace.summary()["step_activation"]["samples"]})
    def test_training_far_wild_points_cover_every_quadrant(self):
        from worldmodel.exams.m2_grader import m2_seed_for
        from worldmodel.ml.m2_geography_map_data import geography_map_configuration

        _, training = geography_map_configuration('training', m2_seed_for('training', 180000))
        _, development = geography_map_configuration('development', m2_seed_for('development', 180000))
        quadrants = {(x > 0., z > 0.) for x, _, z in training['positions'] if abs(x) > 12000. and abs(z) > 12000.}
        self.assertEqual(quadrants, {(True, True), (True, False), (False, True), (False, False)})
        self.assertTrue(set(map(tuple, training['positions'])).isdisjoint(map(tuple, development['positions'])))

    def test_map_and_active_air_share_native_field_with_candidate_biome_bonus(self):
        from worldmodel.ml.m2_geography_candidate import GeographyCandidate
        from worldmodel.runtime.service import SimulationService

        trace = CandidateTrace({'G': self.weights('native-sources', outputs=12, spirit=(.8, .0, .0))})
        candidate = GeographyCandidate(trace)
        service = SimulationService(backends={'G': {'candidate': candidate}}, default_backends={'G': 'candidate'})
        self.addCleanup(service.close)
        for point in ([1244., 45., 256.], [16000., 45., 9000.]):
            with self.subTest(point=point):
                service.handle({'op': 'start', 'ruleset': 'm2', 'active_radius': 0, 'position': point,
                                'm2_world': {'geography': True}})
                air = service.query({'op': 'm2_environment', 'positions': [point]})['field'][0]['spirit']
                map_value = service.query({'op': 'm2_geography', 'position': point})['geography']
                self.assertAlmostEqual(map_value['spirit_background'], air, places=12)
                if point[0] == 1244.:
                    self.assertGreater(map_value['spirit_vein'], 0.)
                    self.assertGreater(map_value['spirit_eye'], 0.)
                    self.assertGreater(air, .1 + map_value['spirit_vein'] + map_value['spirit_eye'])
                else:
                    self.assertEqual(map_value['spirit_background'], .1)
                    self.assertEqual((map_value['spirit_vein'], map_value['spirit_eye']), (0., 0.))


if __name__ == "__main__":
    unittest.main()
