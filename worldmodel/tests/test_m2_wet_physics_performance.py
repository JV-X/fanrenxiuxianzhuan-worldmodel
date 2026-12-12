import unittest
from unittest.mock import patch

from worldmodel.schema.protocol import StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.stage_b_physics import _ground_contact, step


class WetPhysicsPerformanceTests(unittest.TestCase):
    def test_physics_reads_only_wind_at_a_chunk_seam(self):
        world = WorldState(WorldKey(16), flat_ground=0.)
        world.chunk((0, 0)).wind[:] = (3., .1, -2.)
        world.chunk((1, 0)).wind[:] = (-12., .2, 4.)
        body = Entity('m2:body', 'rock', (127.75, 7., 20.), vel=(.05, 0., .02))
        world.add(body)
        expected = world.ambient(body.pos).wind

        with patch.object(world, 'ambient', wraps=world.ambient) as ambient:
            with patch.object(world, 'wind_at', wraps=world.wind_at) as wind:
                step(world, StepContext())
        self.assertEqual(ambient.call_count, 0)
        self.assertEqual(wind.call_count, 1)
        self.assertEqual(world.wind_at(wind.call_args.args[0]), expected)

    def test_vertical_terrain_impact_reuses_surface_at_same_coordinates(self):
        world = WorldState(WorldKey(16), flat_ground=0.)
        body = Entity('m2:faller', 'rock', (63., 2.5, 37.))
        world.add(body)
        with patch.object(world, 'surface', wraps=world.surface) as surface:
            contact = _ground_contact(world, body, (0., -3., 0.))
        self.assertAlmostEqual(contact.fraction, 2. / 3.)
        self.assertEqual(contact.normal, (0., 1., 0.))
        self.assertEqual(surface.call_count, 1)
