import tempfile
import unittest
from pathlib import Path

import numpy as np

from worldmodel.chunks.manager import ChunkManager, prepare_chunk
from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELLS
from worldmodel.schema.world_state import WorldKey


class ChunkGeneratorTests(unittest.TestCase):
    def setUp(self):
        from worldmodel.ml.model_chunk_g import ChunkGenerator, HYDRO_CHANNELS, LAND_CHANNELS

        def land(points):
            return np.broadcast_to((.25, .6, .25, .15), (len(points), LAND_CHANNELS)).copy()

        def water(points):
            return np.broadcast_to((1., .3, .14, -.21), (len(points), HYDRO_CHANNELS)).copy()

        self.model = ChunkGenerator(land, water)
        self.key = WorldKey(2**61 + 322000)

    def test_inside_is_predicted_and_shared_edges_are_exact(self):
        west = self.model(self.key, (-3, 1))
        east = self.model(self.key, (-2, 1))
        north = self.model(self.key, (-3, 2))
        self.assertAlmostEqual(west.height[5, 6], 45.)
        self.assertAlmostEqual(west.water_depth[7, 8], .3)
        np.testing.assert_allclose(west.water_flow[7, 8], (.14, -.21))
        np.testing.assert_allclose(west.biome_weights[5, 6], (.6, .25, .15))
        for array in (west.height, west.water_depth, west.water_flow, west.biome_weights):
            self.assertFalse(array.flags.writeable)
        np.testing.assert_array_equal(west.height[:, -1], east.height[:, 0])
        np.testing.assert_array_equal(west.biome_weights[-1], north.biome_weights[0])
        np.testing.assert_array_equal(west.water_depth[:, -1], east.water_depth[:, 0])
        np.testing.assert_array_equal(west.water_flow[:, -1], east.water_flow[:, 0])
        np.testing.assert_array_equal(west.water_depth[:, -1], west.water_depth[:, -2])
        np.testing.assert_array_equal(east.water_depth[:, 0], east.water_depth[:, 1])
        self.assertEqual(west.river_centerline[-1], east.river_centerline[0])

    def test_manager_reload_and_collision_use_predicted_terrain(self):
        coord = (-3, 0)
        position = ((coord[0] + .5) * CHUNK_SIZE_M, 0., (coord[1] + .5) * CHUNK_SIZE_M)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chunk.json"
            with ChunkManager(self.key, generator=self.model) as manager:
                expected = manager.visit(position)
                manager.save(path)
            with ChunkManager.load(path, generator=self.model) as reopened:
                np.testing.assert_array_equal(reopened.current_chunk.height, expected.height)
                self.assertEqual(reopened.current_chunk.objects, expected.objects)
        collider = prepare_chunk(self.key, coord, generator=self.model).collider
        self.assertEqual(collider.height_at(position[0], position[2]), 45.)
        self.assertEqual(expected.height.shape, (SURFACE_CELLS + 1,) * 2)


    def test_training_and_development_scenarios_are_definitionally_disjoint(self):
        from worldmodel.exams.leakage import audit_against_frozen
        from worldmodel.ml.model_chunk_g_train import scenarios

        train, dev = scenarios("training", 16), scenarios("development", 16)
        report = audit_against_frozen((*train, *dev))
        self.assertEqual(report["seed_overlaps"], 0)
        self.assertEqual(report["layout_family_overlaps"], 0)
        self.assertTrue(all(row["coord"][0] > 0 for row in train))
        self.assertTrue(all(row["coord"][0] < 0 for row in dev))
        self.assertEqual({row["generator_version"] for row in train}, {1, 2})

    def test_checkpoint_requires_all_and_only_model_weights(self):
        from safetensors.numpy import save_file
        from worldmodel.ml.model_chunk_g import ChunkGenerator, MODEL_FORMAT

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidate.safetensors"
            save_file({"unknown": np.array([1], dtype=np.float16)}, path, metadata={"format": MODEL_FORMAT})
            with self.assertRaisesRegex(ValueError, "权重字段"):
                ChunkGenerator.load(path)

    def test_full_capacity_checkpoint_predicts_inside_and_keeps_the_seam(self):
        from safetensors.numpy import save_file
        from worldmodel.ml.model_chunk_g import ChunkGenerator, HYDRO_INPUTS, LAND_INPUTS, MODEL_FORMAT

        width = 900
        weights = {}
        for name, inputs, bias in (("land", LAND_INPUTS, [.25, .5, .25, .25]),
                                   ("hydro", HYDRO_INPUTS, [1., .5, .25, -.25])):
            shapes = {"encode.weight": (width, inputs), "encode.bias": (width,),
                      "hidden.weight": (width, width), "hidden.bias": (width,),
                      "decode.weight": (4, width)}
            weights.update({f"{name}.{key}": np.zeros(shape, dtype=np.float16) for key, shape in shapes.items()})
            weights[f"{name}.decode.bias"] = np.asarray(bias, dtype=np.float16)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "candidate.safetensors"
            save_file(weights, path, metadata={"format": MODEL_FORMAT})
            model = ChunkGenerator.load(path)
            west, east = model(self.key, (-3, 1)), model(self.key, (-2, 1))
        self.assertEqual(west.height[5, 6], 45.)
        self.assertEqual(west.water_depth[7, 8], .5)
        np.testing.assert_array_equal(west.height[:, -1], east.height[:, 0])

    def test_mouths_cannot_certify_an_unpredicted_river_interior(self):
        from worldmodel.ml.model_chunk_g import ChunkGenerator, HYDRO_CHANNELS

        model = ChunkGenerator(self.model.land, lambda points: np.zeros((len(points), HYDRO_CHANNELS)))
        chunk = model(self.key, (-3, 1))
        self.assertTrue(chunk.water_depth[:, 0].any())
        self.assertTrue(chunk.water_depth[:, -1].any())
        self.assertFalse(chunk.water_depth[:, 2:-2].any())
        self.assertEqual(chunk.river_centerline, ())
