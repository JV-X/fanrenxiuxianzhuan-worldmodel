import os
import subprocess
import sys
import unittest

import numpy as np

from worldmodel.chunks import boundary, collision, generator_ref, macro_map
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

    def test_r01_01_visiting_from_east_or_west_yields_same_target(self):
        world = WorldKey(seed_for(SeedPool.DEVELOPMENT, 0))
        results = []
        for start_x in (-64, 192):
            manager = ChunkManager(world)
            self.addCleanup(manager.close)
            manager.visit((start_x, 40, -64))
            results.append(manager.visit((64, 40, -64)))

        west, east = results
        self.assertEqual(west.coord, (0, -1))
        self.assertEqual(east.coord, west.coord)
        np.testing.assert_array_equal(east.height, west.height)
        np.testing.assert_array_equal(east.water_depth, west.water_depth)
        np.testing.assert_array_equal(east.water_flow, west.water_flow)
        np.testing.assert_array_equal(east.biome_weights, west.biome_weights)
        self.assertGreater(len(west.objects), 0)
        self.assertEqual(east.objects, west.objects)
        self.assertEqual(east.river_centerline, west.river_centerline)
        self.assertEqual(east.road_centerline, west.road_centerline)

    def test_macro_climate_varies_across_the_map_and_blends_across_tile_edges(self):
        world = WorldKey(37)
        left = macro_map.macro_climate(world, 1024 - 0.01, -37)
        right = macro_map.macro_climate(world, 1024 + 0.01, -37)
        distant = macro_map.macro_climate(world, 7168, -37)
        self.assertAlmostEqual(left.elevation_m, right.elevation_m, places=4)
        self.assertAlmostEqual(left.temperature_c, right.temperature_c, places=4)
        self.assertAlmostEqual(left.humidity, right.humidity, places=4)
        np.testing.assert_allclose(left.biome_weights, right.biome_weights, atol=1e-6)
        self.assertGreater(abs(distant.elevation_m - left.elevation_m), 1)
        self.assertAlmostEqual(sum(left.biome_weights), 1)
        self.assertTrue(all(0 < weight < 1 for weight in left.biome_weights))

    def test_biome_edges_are_shared_on_both_axes(self):
        world = WorldKey(412)
        chunk = generate_chunk(world, (0, -1))
        east = generate_chunk(world, (1, -1))
        north = generate_chunk(world, (0, 0))
        east_boundary = boundary.shared_boundary(world, "z", (1, -1))
        north_boundary = boundary.shared_boundary(world, "x", (0, 0))
        self.assertEqual(chunk.biome_weights.shape, (33, 33, 3))
        np.testing.assert_allclose(chunk.biome_weights.sum(axis=-1), 1)
        np.testing.assert_array_equal(chunk.biome_weights[:, -1], east.biome_weights[:, 0])
        np.testing.assert_array_equal(chunk.biome_weights[:, -1], east_boundary.biome_weights)
        np.testing.assert_array_equal(chunk.biome_weights[-1, :], north.biome_weights[0, :])
        np.testing.assert_array_equal(chunk.biome_weights[-1, :], north_boundary.biome_weights)

    def test_water_depth_and_flow_are_continuous_through_a_river_mouth(self):
        world = WorldKey(53)
        seam = boundary.shared_boundary(world, "z", (1, -1)).river
        self.assertIsNotNone(seam)
        z = -128 + seam.offset_m
        self.assertGreater(seam.width_m, 0)
        self.assertGreater(abs(seam.flow_mps[0]), 0)
        left_depth, left_flow = generator_ref.initial_water_at(world, 128 - 0.001, z)
        right_depth, right_flow = generator_ref.initial_water_at(world, 128 + 0.001, z)
        self.assertGreater(left_depth, 1.1)
        self.assertAlmostEqual(left_depth, right_depth, places=4)
        np.testing.assert_allclose(left_flow, right_flow, atol=1e-5)
        self.assertEqual(generator_ref.initial_water_at(world, 128, z)[1], seam.flow_mps)
        self.assertEqual(generator_ref.initial_water_at(world, 128, z + seam.width_m), (0, (0, 0)))

        for coord, column in (((0, -1), 31), ((1, -1), 0)):
            chunk = generate_chunk(world, coord)
            row = int(seam.offset_m // 4)
            x = coord[0] * 128 + 4 * column + 2
            center_z = -128 + 4 * row + 2
            depth, flow = generator_ref.initial_water_at(world, x, center_z)
            self.assertAlmostEqual(chunk.water_depth[row, column], depth)
            np.testing.assert_allclose(chunk.water_flow[row, column], flow)

    def test_collider_bilinearly_samples_negative_coordinates_and_both_sides_of_edge(self):
        world = WorldKey(924)
        west = generate_chunk(world, (-1, -1))
        east = generate_chunk(world, (0, -1))
        west_ground = collision.GroundCollider.from_chunk(west)
        east_ground = collision.GroundCollider.from_chunk(east)
        expected = float((west.height[0, 0] + west.height[0, 1] + west.height[1, 0] + west.height[1, 1]) / 4)
        self.assertAlmostEqual(west_ground.height_at(-126, -126), expected)
        self.assertEqual(west_ground.height_at(0, -58), east_ground.height_at(0, -58))
        self.assertAlmostEqual(west_ground.height_at(-0.00001, -58), east_ground.height_at(0.00001, -58), places=4)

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
