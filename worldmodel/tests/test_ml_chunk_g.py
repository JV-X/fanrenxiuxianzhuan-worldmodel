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

    def test_execution_format_keeps_legacy_and_generates_identical_across_threads(self):
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch

        from safetensors.numpy import save_file

        from worldmodel.ml.model_chunk_g import (
            ChunkGenerator, HYDRO_INPUTS, LAND_INPUTS, METAL_MODEL_FORMAT, MODEL_FORMAT,
        )

        try:
            import mlx.core as mx
        except ImportError:
            self.skipTest("缺少 MLX")
        if not mx.metal.is_available():
            self.skipTest("Metal 不可用")
        rng = np.random.default_rng(821)
        width = 32
        tensors = {}
        for name, inputs in (("land", LAND_INPUTS), ("hydro", HYDRO_INPUTS)):
            for layer, shape in (("encode", (width, inputs)), ("hidden", (width, width)),
                                 ("decode", (4, width))):
                tensors[f"{name}.{layer}.weight"] = rng.uniform(-.1, .1, shape).astype(np.float16)
                bias = np.full(shape[0], .25, dtype=np.float16) if layer == "decode" else np.zeros(shape[0], np.float16)
                tensors[f"{name}.{layer}.bias"] = bias
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for path, version in ((base / "legacy.safetensors", MODEL_FORMAT), (base / "metal.safetensors", METAL_MODEL_FORMAT)):
                save_file(tensors, path, metadata={"format": version})
            legacy = ChunkGenerator.load(base / "legacy.safetensors")
            with patch.object(mx.metal, "is_available", return_value=False):
                with self.assertRaisesRegex(ValueError, "Metal"):
                    ChunkGenerator.load(base / "metal.safetensors")
                ChunkGenerator.load(base / "legacy.safetensors")
            metal = ChunkGenerator.load(base / "metal.safetensors")
        coord = (-3, 1)
        expected = legacy(self.key, coord)
        observed = metal(self.key, coord)
        with ThreadPoolExecutor(max_workers=4) as pool:
            threaded = list(pool.map(lambda _: metal(self.key, coord), range(8)))
        for field in ("height", "water_depth", "water_flow", "biome_weights"):
            source = getattr(observed, field)
            np.testing.assert_allclose(source, getattr(expected, field), rtol=1e-5, atol=1e-5)
            for item in threaded:
                np.testing.assert_array_equal(source, getattr(item, field))
        self.assertTrue(all(item.river_centerline == observed.river_centerline for item in threaded))


class MetalExportTests(unittest.TestCase):
    def test_failed_gate_writes_report_and_never_publishes_weights(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from worldmodel.ml import model_chunk_g_train as trainer

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "export"
            source = Path(directory) / "source.safetensors"
            source.write_bytes(b"existing")
            args = ["chunk-g", "--metal-source", str(source), "--output", str(output),
                    "--development-count", "2", "--benchmark-count", "2"]

            def inspect(source_path, staged, *, development_count, benchmark_count):
                self.assertEqual(source_path, source)
                self.assertEqual(staged.parent, output)
                self.assertNotEqual(staged.name, "chunk-g.safetensors")
                self.assertTrue(staged.is_file())
                self.assertFalse((output / "chunk-g.safetensors").exists())
                return {"acceptance": {"wet_grid_unchanged": False}}

            weights = {"sample": np.array([1.], dtype=np.float16)}
            with (patch.object(trainer, "read_weights", return_value=(trainer.MODEL_FORMAT, weights)),
                  patch.object(trainer, "_measure_metal", side_effect=inspect),
                  patch("sys.argv", args), redirect_stdout(StringIO())):
                self.assertEqual(trainer.main(), 1)
            self.assertFalse((output / "chunk-g.safetensors").exists())
            report = json.loads((output / "evaluation.json").read_text())
            self.assertFalse(report["passed"])
            self.assertFalse(report["published"])
            self.assertEqual(list(output.iterdir()), [output / "evaluation.json"])
            self.assertEqual(source.read_bytes(), b"existing")

    def test_success_publishes_once_and_refuses_to_replace_a_previous_export(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from worldmodel.ml import model_chunk_g_train as trainer

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "export"
            source = Path(directory) / "source.safetensors"
            weights = {"sample": np.array([1.], dtype=np.float16)}
            approved = {"acceptance": {"wet_grid_unchanged": True}}
            with (patch.object(trainer, "read_weights", return_value=(trainer.MODEL_FORMAT, weights)),
                  patch.object(trainer, "_measure_metal", return_value=approved),
                  redirect_stdout(StringIO())):
                self.assertEqual(trainer.accelerate(source, output, development_count=2, benchmark_count=2), 0)
                checkpoint = output / "chunk-g.safetensors"
                saved = checkpoint.read_bytes()
                with self.assertRaises(FileExistsError):
                    trainer.accelerate(source, output, development_count=2, benchmark_count=2)
                self.assertEqual(checkpoint.read_bytes(), saved)
            self.assertTrue(json.loads((output / "evaluation.json").read_text())["published"])
            self.assertEqual({path.name for path in output.iterdir()}, {"chunk-g.safetensors", "evaluation.json"})

    def test_failure_during_evaluation_keeps_evidence_and_cleans_incomplete_export(self):
        import json
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from worldmodel.ml import model_chunk_g_train as trainer

        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "export"
            source = Path(directory) / "source.safetensors"
            weights = {"sample": np.array([1.], dtype=np.float16)}
            with (patch.object(trainer, "read_weights", return_value=(trainer.MODEL_FORMAT, weights)),
                  patch.object(trainer, "_measure_metal", side_effect=RuntimeError("Metal 运行失败")),
                  redirect_stdout(StringIO())):
                self.assertEqual(trainer.accelerate(source, output, development_count=2, benchmark_count=2), 1)
            report = json.loads((output / "evaluation.json").read_text())
            self.assertIn("Metal 运行失败", report["error"])
            self.assertFalse(report["passed"])
            self.assertFalse(report["published"])
            self.assertEqual(list(output.iterdir()), [output / "evaluation.json"])

    def test_hard_gates_reject_an_individually_failed_metric(self):
        from copy import deepcopy
        from worldmodel.ml.model_chunk_g_train import _metal_acceptance

        good = {
            "weights_exact": True,
            "all_fields_bitwise_equal_across_threads": True,
            "wet_cell_classification_changes": 0,
            "preload_radius": 2,
            "development_route": {
                "edge_height_m": 0., "edge_depth_m": 0., "edge_flow_m_s": 0., "edge_biome": 0.,
                "districts_crossed": 10, "unready_steps": 0, "penetrations": 0,
                "reverse_landed": True, "reload_exact": True,
            },
            "max_absolute_change_vs_numpy": {
                "height": 0., "water_depth": 0., "water_flow": 0., "biome_weights": 0.,
            },
            "model": {
                "river_chunks": 4, "rivers_connected_by_wet_cells": 4, "dry_chunks_with_false_river": 0,
            },
        }
        self.assertTrue(all(_metal_acceptance(good).values()))
        for gate, parent, key, bad in (
            ("all_weights_preserved", None, "weights_exact", False),
            ("thread_determinism", None, "all_fields_bitwise_equal_across_threads", False),
            ("wet_grid_unchanged", None, "wet_cell_classification_changes", 1),
            ("output_agrees_with_numpy", "max_absolute_change_vs_numpy", "height", .01),
            ("shared_edges_exact", "development_route", "edge_depth_m", .0001),
            ("interior_rivers_connected", "model", "rivers_connected_by_wet_cells", 3),
            ("preload_and_collision", "development_route", "unready_steps", 1),
            ("reloaded_fields_identical", "development_route", "reload_exact", False),
        ):
            with self.subTest(gate=gate):
                result = deepcopy(good)
                target = result[parent] if parent else result
                target[key] = bad
                self.assertEqual([name for name, passed in _metal_acceptance(result).items() if not passed], [gate])
