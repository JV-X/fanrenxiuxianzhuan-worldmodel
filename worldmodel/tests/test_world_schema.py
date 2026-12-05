import unittest


class WorldSchemaTests(unittest.TestCase):
    def test_two_resolutions_and_shared_air_samples(self):
        from worldmodel.schema.world_state import WorldKey, WorldState

        world = WorldState(WorldKey(1), flat_ground=3)
        left = world.chunk((0, 0))
        right = world.chunk((1, 0))
        self.assertEqual(left.height.shape, (33, 33))
        self.assertEqual(left.water_depth.shape, (32, 32))
        self.assertEqual(left.wind.shape, (4, 16, 16, 3))
        self.assertEqual(world.surface(-0.1, 0).height, 3)
        left.wind[..., 0] = 4
        right.wind[..., 0] = 8
        self.assertEqual(world.ambient((128, 30, 32)).wind, (6, 0, 0))

    def test_r05_01_material_validation(self):
        from worldmodel.schema.materials import MATERIALS
        from worldmodel.schema.world_state import Entity, WorldKey, WorldState

        self.assertEqual(MATERIALS["dry_wood"].density, 550)
        self.assertEqual(MATERIALS["live_wood"].ignition, 320)
        world = WorldState(WorldKey(2), flat_ground=0)
        for entity in (
            Entity("rock", "rock", (0, 1, 0), burning=True),
            Entity("unknown", "magic", (0, 1, 0)),
            Entity("wet", "soil", (0, 1, 0), wetness=1.01),
            Entity("no-volume", "rock", (0, 1, 0), half=(0, 1, 1)),
        ):
            with self.subTest(entity=entity.id), self.assertRaises(ValueError):
                world.add(entity)
        world.add(Entity("wood", "live_wood", (0, 1, 0), burning=True, temp=400))
        self.assertEqual(set(world.entities), {"wood"})

    def test_passive_queries_leave_offscreen_chunk_unloaded(self):
        from worldmodel.schema.world_state import WorldKey, WorldState

        world = WorldState(WorldKey(4), flat_ground=10)
        world.offscreen_coords = {(1, 0)}
        self.assertEqual(world.surface(147, 0).height, 10)
        self.assertNotIn((1, 0), world.chunks)

    def test_r01_08_water_is_interpolated_when_crossing_chunk_boundary(self):
        from worldmodel.schema.world_state import WorldKey, WorldState

        world = WorldState(WorldKey(6), flat_ground=0.)
        for coord, depth, speed in [((-1, 0), 1., 2.), ((0, 0), 3., 4.)]:
            chunk = world.chunk(coord)
            chunk.water_depth[:] = depth
            chunk.water_flow[..., 0] = speed
        west = world.surface(-1e-5, 32)
        east = world.surface(1e-5, 32)
        self.assertAlmostEqual(west.water_depth, east.water_depth, places=4)
        self.assertAlmostEqual(west.water_flow[0], east.water_flow[0], places=4)
        self.assertEqual(world.surface(0, 32).water_depth, 2)
        self.assertEqual(world.surface(0, 32).water_flow, (3, 0))

    def test_initial_entity_listing_does_not_activate_a_chunk(self):
        from worldmodel.schema.world_state import WorldKey, WorldState

        world = WorldState(WorldKey(20))
        coord = (-1, 1)
        initial = world.initial_entities(coord)
        self.assertTrue(initial)
        self.assertEqual(world.chunks, {})
        self.assertEqual(world.entities, {})
        world.chunk(coord)
        self.assertEqual(world.entities, initial)

    def test_loaded_chunk_reuses_initial_objects_without_regenerating_terrain(self):
        from worldmodel.chunks.generator_ref import generate_chunk
        from worldmodel.schema.world_state import WorldKey, WorldState

        calls = []

        def generator(key, coord):
            calls.append(coord)
            return generate_chunk(key, coord)

        world = WorldState(WorldKey(20), generator=generator)
        coord = (-1, 1)
        world.chunk(coord)
        entity = next(iter(world.entities.values()))
        entity.temp = 45.
        initial = world.initial_entities(coord)
        self.assertEqual(initial[entity.id].temp, 20.)
        self.assertEqual(calls, [coord])

    def test_air_query_does_not_blend_in_stale_offscreen_weather(self):
        from worldmodel.schema.world_state import WorldKey, WorldState

        world = WorldState(WorldKey(25), flat_ground=0.)
        active = world.chunk((0, 0))
        active.rain[:] = .5
        world.passive_chunks[(1, 0)] = world.make_chunk((1, 0))
        world.offscreen_coords = {(1, 0)}
        self.assertEqual(world.ambient((127, 2, 30)).rain, .5)

    def test_offscreen_reads_reuse_a_bounded_cache(self):
        from worldmodel.schema.world_state import WorldKey, WorldState

        world = WorldState(WorldKey(27), flat_ground=1.)
        world.offscreen_coords = {(index, 0) for index in range(100)}
        for index in range(100):
            self.assertEqual(world.surface(index * 128 + 64, 64).height, 1)
        self.assertEqual(world.chunks, {})
        self.assertLessEqual(len(world.passive_chunks), 32)
