import os
import subprocess
import sys
import unittest

import numpy as np

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.chunks.manager import ChunkManager
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.units import chunk_at
from worldmodel.schema.world_state import WorldKey


class ChunkGenerationTests(unittest.TestCase):
    def test_points_on_either_side_of_origin_have_distinct_chunks(self):
        for x, z, expected in [
            (-128, -128, (-1, -1)), (-128.001, -0.001, (-2, -1)),
            (0, -0.001, (0, -1)), (-0.001, 0, (-1, 0)),
            (127.999, 128, (0, 1)),
        ]:
            with self.subTest(x=x, z=z):
                self.assertEqual(chunk_at(x, z), expected)

    def test_visiting_from_east_or_west_yields_same_target(self):
        world = WorldKey(seed_for(SeedPool.DEVELOPMENT, 0))
        results = []
        for start_x in (-64, 192):
            manager = ChunkManager(world)
            manager.visit((start_x, 40, -64))
            results.append(manager.visit((64, 40, -64)))

        west, east = results
        self.assertEqual(west.coord, (0, -1))
        self.assertEqual(east.coord, west.coord)
        np.testing.assert_array_equal(east.height, west.height)
        np.testing.assert_array_equal(east.water_depth, west.water_depth)
        self.assertGreater(len(west.objects), 0)
        self.assertEqual(east.objects, west.objects)
        self.assertEqual(east.river_centerline, west.river_centerline)

    def test_four_chunks_share_named_edges_and_corner(self):
        world = WorldKey(seed_for(SeedPool.DEVELOPMENT, 0))
        sw = generate_chunk(world, (-1, -1))
        ne = generate_chunk(world, (0, 0))
        se = generate_chunk(world, (0, -1))
        nw = generate_chunk(world, (-1, 0))
        self.assertEqual(sw.height.shape, (33, 33))
        self.assertEqual(sw.water_depth.shape, (32, 32))
        for west, east in [(sw, se), (nw, ne)]:
            np.testing.assert_array_equal(west.height[:, -1], east.height[:, 0])
        for south, north in [(sw, nw), (se, ne)]:
            np.testing.assert_array_equal(south.height[-1, :], north.height[0, :])
        self.assertEqual(sw.height[-1, -1], ne.height[0, 0])
        self.assertEqual(sw.height[-1, -1], se.height[-1, 0])
        self.assertEqual(sw.height[-1, -1], nw.height[0, -1])

        self.assertEqual(sw.river_centerline[-1], se.river_centerline[0])
        self.assertEqual(nw.road_centerline[-1], ne.road_centerline[0])
        self.assertEqual(sw.river_centerline[-1][0], 0)
        self.assertEqual(nw.road_centerline[-1][0], 0)
        wet_seam = (sw.water_depth[:, -1] > 0) & (se.water_depth[:, 0] > 0)
        self.assertTrue(wet_seam.any())
        self.assertTrue((sw.water_depth.max(axis=0) > 0).all())
        self.assertTrue((se.water_depth.max(axis=0) > 0).all())

        ids = [obj.id for chunk in (sw, ne, se, nw) for obj in chunk.objects]
        self.assertEqual(len(set(ids)), len(ids))

    def test_different_hash_secrets_do_not_change_world(self):
        source = """
import hashlib
import sys
from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.schema.world_state import WorldKey
chunk = generate_chunk(WorldKey(int(sys.argv[1])), (-35, 27))
print(hashlib.sha256(chunk.height.astype('<f8').tobytes()).hexdigest())
print(hashlib.sha256(chunk.water_depth.astype('<f8').tobytes()).hexdigest())
print(chunk.objects, chunk.river_centerline, chunk.road_centerline)
"""
        outputs = [
            subprocess.check_output(
                [sys.executable, "-c", source, str(seed_for(SeedPool.DEVELOPMENT, index))],
                env={**os.environ, "PYTHONHASHSEED": secret},
            )
            for index, secret in [(7, "1"), (7, "2"), (8, "1")]
        ]
        self.assertEqual(outputs[0], outputs[1])
        self.assertNotEqual(outputs[0].splitlines()[0], outputs[2].splitlines()[0])

    def test_seed_pools_are_disjoint(self):
        values = [seed_for(pool, index) for pool in SeedPool for index in (0, 1, 10000)]
        self.assertEqual(len(values), 9)
        self.assertEqual(len(set(values)), len(values))
        with self.assertRaises(ValueError):
            seed_for(SeedPool.DEVELOPMENT, -1)
