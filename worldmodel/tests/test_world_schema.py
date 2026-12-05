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
