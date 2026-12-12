import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, TerrainChunk, WorldKey, WorldState
from worldmodel.sim import stage_b_physics
from worldmodel.sim.stage_b_physics import _ground_contact, step


class WetPhysicsPerformanceTests(unittest.TestCase):
    def test_release_batch_uses_the_same_surface_for_stationary_body(self):
        from worldmodel.ml.m2_physics_release import ReleasePhysics

        class FixedResponse(ReleasePhysics):
            def __init__(self):
                pass

            def _predict(self, rows, tick):
                return np.zeros((len(rows), 6))

        world = WorldState(WorldKey(16), flat_ground=0.)
        body = Entity('m2:resting', 'rock', (64., .5, 68.))
        world.add(body)
        with patch.object(world, 'surface', wraps=world.surface) as surface:
            FixedResponse()(world, StepContext())
        self.assertEqual(body.pos, (64., .5, 68.))
        self.assertEqual([call.args for call in surface.call_args_list], [(64., 68.)])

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

    def test_small_move_above_known_flat_cell_skips_ground_and_ice_queries(self):
        world = WorldState(WorldKey(16), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.height.fill(3.)
        body = Entity('m2:resting', 'rock', (62., 3.5, 38.))
        world.add(body)
        with patch.object(stage_b_physics, 'terrain_fraction', wraps=stage_b_physics.terrain_fraction) as sweep:
            with patch.object(world, 'surface', wraps=world.surface) as surface:
                contact = _ground_contact(world, body, (.02, 0., -.015))
        self.assertIsNone(contact)
        self.assertEqual(sweep.call_count, 0)
        self.assertEqual(surface.call_count, 0)

    def test_small_move_into_slope_or_through_ice_keeps_normal_sweep(self):
        world = WorldState(WorldKey(16), flat_ground=0.)
        chunk = world.chunk((0, 0))
        body = Entity('m2:resting', 'rock', (61., .5, 38.))
        world.add(body)
        chunk.height[9:11, 16] = 2.
        body.pos = (61., .5 + world.surface(61., 38.).height, 38.)
        contact = _ground_contact(world, body, (.02, 0., -.015))
        self.assertIsNotNone(contact)
        self.assertFalse(contact.ice)

        chunk.height.fill(0.)
        chunk.water_depth.fill(1.)
        chunk.ice.fill(.2)
        body.pos = (61., 1.55, 38.)
        contact = _ground_contact(world, body, (.02, -.10, -.015))
        self.assertIsNotNone(contact)
        self.assertTrue(contact.ice)
        self.assertAlmostEqual(contact.fraction, .5)

    def test_edge_contact_loads_previously_missing_endpoint(self):
        world = WorldState(WorldKey(16), flat_ground=0.)
        world.chunk((0, 0))
        body = Entity('m2:traveler', 'rock', (127.75, .5, 38.))
        world.add(body)

        self.assertIsNone(_ground_contact(world, body, (.25, 0., 0.)))
        self.assertIn((1, 0), world.chunks)

    def test_motion_at_a_seam_reads_neighbor_loaded_by_the_first_surface_pass(self):
        def generate(_key, coord):
            depth = 3. if coord == (1, 0) else 0.
            return TerrainChunk(coord, np.zeros((33, 33)), np.full((32, 32), depth), (), (), ())

        world = WorldState(WorldKey(16), generator=generate)
        world.chunk((0, 0))
        world.add(Entity('m2:a', 'rock', (127.9, .5, 38.)))
        world.add(Entity('m2:b', 'rock', (127.95, .5, 28.), attached_to='m2:c'))
        world.add(Entity('m2:c', 'rock', (127.9, .5, 28.), static=True))
        with patch.object(stage_b_physics, '_integrate', wraps=stage_b_physics._integrate) as integrate:
            step(world, StepContext(actions=(Action('drop', 'm2:b', source='m2:c'),)))
        sampled_surfaces = {call.args[1].id: call.args[6] for call in integrate.call_args_list}
        self.assertAlmostEqual(sampled_surfaces['m2:a'].water_depth, 1.425)

    def test_unmoved_dry_fragment_reuses_surface_until_terrain_changes(self):
        world = WorldState(WorldKey(16), flat_ground=0.)
        quiet = Entity('m2:resting', 'rock', (64., .5, 68.))
        world.add(quiet)
        with patch.object(world, 'surface', wraps=world.surface) as surface:
            step(world, StepContext(replaying=True))
        self.assertEqual(quiet.pos, (64., .5, 68.))
        self.assertEqual([call.args for call in surface.call_args_list], [(64., 68.)])

        world.add(Entity('m2:crater', 'rock', (64., 2., 64.), vel=(0., -95., 0.), mass=1_000.))
        context = StepContext(replaying=True)
        with patch.object(world, 'surface', wraps=world.surface) as surface:
            step(world, context)
        self.assertIn((0, 0), context.terrain_changes)
        self.assertEqual(sum(call.args == (64., 68.) for call in surface.call_args_list), 2)

    def test_separated_bodies_do_not_build_support_loads(self):
        world = WorldState(WorldKey(16), flat_ground=0.)
        chunk = world.chunk((0, 0))
        chunk.height.fill(3.)
        bodies = [Entity(f'm2:fragment:{i}', 'rock', (60. + i * 3., 3.5, 38.)) for i in range(6)]
        for body in bodies:
            world.add(body)
        with patch.object(stage_b_physics, '_mass_in_motion', wraps=stage_b_physics._mass_in_motion) as mass:
            self.assertFalse(stage_b_physics._supported(world, bodies, {}, StepContext()))
        self.assertTrue(all(body.support_parent is None for body in bodies))
        self.assertEqual(mass.call_count, 0)
