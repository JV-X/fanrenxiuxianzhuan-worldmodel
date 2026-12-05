import json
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
        position = (-46, 40, 78)
        old = manager.visit(position)
        manager.visit((192, 40, 78))
        manager.unload(old.coord)
        rebuilt = manager.visit(position)
        self.assertIsNot(rebuilt, old)
        np.testing.assert_array_equal(rebuilt.height, old.height)
        np.testing.assert_array_equal(rebuilt.water_depth, old.water_depth)
        self.assertEqual(rebuilt.objects, old.objects)

    def test_save_reload_restores_position_and_world_without_storing_chunks(self):
        manager = ChunkManager(WorldKey(seed_for(SeedPool.DEVELOPMENT, 188)))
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
            self.assertEqual(path.read_bytes(), original_save)
            self.assertEqual(list(Path(directory).iterdir()), [path])

        self.assertEqual(reopened.world, manager.world)
        self.assertEqual(reopened.position, position)
        after = reopened.current_chunk
        self.assertEqual(after.coord, (-1, 1))
        np.testing.assert_array_equal(after.height, before.height)
        np.testing.assert_array_equal(after.water_depth, before.water_depth)
        self.assertEqual(after.river_centerline, before.river_centerline)
        self.assertEqual(after.road_centerline, before.road_centerline)
        self.assertEqual(after.objects, before.objects)

    def test_unknown_version_or_incomplete_save_is_rejected(self):
        manager = ChunkManager(WorldKey(seed_for(SeedPool.DEVELOPMENT, 19)))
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
