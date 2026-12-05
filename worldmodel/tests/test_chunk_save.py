import json
from hashlib import sha256
from pathlib import Path
import unittest
from tempfile import TemporaryDirectory

import numpy as np

from worldmodel.chunks.manager import ChunkManager
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.world_state import WorldKey


class ChunkSaveTests(unittest.TestCase):
    def test_unload_and_revisit_regenerates_chunk(self):
        manager = ChunkManager(WorldKey(seed_for(SeedPool.DEVELOPMENT, 53)))
        self.addCleanup(manager.close)
        position = (-46, 40, 78)
        old = manager.visit(position)
        manager.visit((192, 40, 78))
        manager.unload(old.coord)
        rebuilt = manager.visit(position)
        self.assertIsNot(rebuilt, old)
        np.testing.assert_array_equal(rebuilt.height, old.height)
        np.testing.assert_array_equal(rebuilt.water_depth, old.water_depth)
        np.testing.assert_array_equal(rebuilt.water_flow, old.water_flow)
        np.testing.assert_array_equal(rebuilt.biome_weights, old.biome_weights)
        self.assertEqual(rebuilt.objects, old.objects)

    def test_save_reload_restores_position_and_world_without_storing_chunks(self):
        manager = ChunkManager(WorldKey(seed_for(SeedPool.DEVELOPMENT, 188)))
        self.addCleanup(manager.close)
        position = (-0.001, 43.5, 128)
        before = manager.visit(position)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "world.json"
            manager.save(path)
            original_save = path.read_bytes()
            for x in range(0, 1280, 128):
                manager.visit((x, 43.5, 128))
            manager.unload(before.coord)
            manager.visit(position)
            manager.save(path)
            reopened = ChunkManager.load(path)
            self.addCleanup(reopened.close)
            self.assertEqual(path.read_bytes(), original_save)
            self.assertEqual(list(Path(directory).iterdir()), [path])

        self.assertEqual(reopened.world, manager.world)
        self.assertEqual(reopened.position, position)
        after = reopened.current_chunk
        self.assertEqual(after.coord, (-1, 1))
        np.testing.assert_array_equal(after.height, before.height)
        np.testing.assert_array_equal(after.water_depth, before.water_depth)
        np.testing.assert_array_equal(after.water_flow, before.water_flow)
        np.testing.assert_array_equal(after.biome_weights, before.biome_weights)
        self.assertEqual(after.river_centerline, before.river_centerline)
        self.assertEqual(after.road_centerline, before.road_centerline)
        self.assertEqual(after.objects, before.objects)

    def test_unknown_version_or_incomplete_save_is_rejected(self):
        manager = ChunkManager(WorldKey(seed_for(SeedPool.DEVELOPMENT, 19)))
        self.addCleanup(manager.close)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "world.json"
            manager.save(path)
            valid = json.loads(path.read_text())
            for replacement in (
                {"save_version": 99},
                {"generator_version": 99},
                {"position": [0, float("nan"), 0]},
                {"position": [0, "43.5", 0]},
                {"seed": True},
            ):
                with self.subTest(replacement=replacement):
                    path.write_text(json.dumps({**valid, **replacement}))
                    with self.assertRaises(ValueError):
                        ChunkManager.load(path)
            path.write_text('{"save_version":1}')
            with self.assertRaises(ValueError):
                ChunkManager.load(path)

    def test_v1_save_regenerates_the_original_terrain_and_landmarks(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "world.json"
            path.write_text('{"save_version":1,"generator_version":1,"seed":53,"position":[-64,40,-64]}')
            manager = ChunkManager.load(path)
        self.addCleanup(manager.close)
        chunk = manager.current_chunk
        self.assertEqual(manager.world.generator_version, 1)
        self.assertNotEqual(WorldKey(53).generator_version, manager.world.generator_version)
        self.assertEqual(sha256(chunk.height.astype("<f8").tobytes()).hexdigest(),
                         "3a6bcca5c20663f409e0682b6bf116327e9224c8a6c0c4cb75044b9304dc6669")
        self.assertEqual(sha256(chunk.water_depth.astype("<f8").tobytes()).hexdigest(),
                         "2c125d96775aa36d48cc72230dc2e768740d64d8bb55ed832923ae8996a022a2")
        self.assertEqual(chunk.river_centerline, ((-128, -89), (0, -88)))
        self.assertEqual(chunk.objects[0].id, "-1:-1:rock:0")

    def test_candidate_generator_is_used_for_preload_and_reload(self):
        from dataclasses import replace

        from worldmodel.chunks.generator_ref import generate_chunk
        from worldmodel.chunks.manager import ChunkManager, measure_chunk_p99
        from worldmodel.schema.world_state import WorldKey

        def raised(world, coord):
            terrain = generate_chunk(world, coord)
            return replace(terrain, height=terrain.height + 10.)

        world = WorldKey(54)
        self.assertGreater(measure_chunk_p99(world, [(0, 0)], generator=raised), 0)
        position = (64., 70., 64.)
        with TemporaryDirectory() as directory:
            save = Path(directory) / "candidate.json"
            with ChunkManager(world, generator=raised) as chunks:
                entered = chunks.visit(position)
                chunks.wait_for_preload(timeout=5)
                ahead = chunks.get_loaded((1, 0))
                self.assertIsNotNone(ahead)
                np.testing.assert_array_equal(ahead.height, generate_chunk(world, (1, 0)).height + 10.)
                chunks.save(save)
            with ChunkManager.load(save, generator=raised) as restored:
                np.testing.assert_array_equal(restored.current_chunk.height, entered.height)
