from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.m2_geography import landmarks_in_chunk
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

    def weights(self, name, *, biome_index=0, spirit=(.22, .33, .44), inputs=_G_INPUTS, outputs=11):
        config = ExpertConfig("G", inputs, outputs, context=3, families=3, experts_per_family=3, width=4)
        tensors = {name: np.zeros(shape, np.float32) for name, shape in config.parameter_shapes.items()}
        if outputs == 11:
            tensors["specialist_output.bias"][:, biome_index] = .7
            tensors["specialist_output.bias"][:, 8:] = spirit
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


if __name__ == "__main__":
    unittest.main()
