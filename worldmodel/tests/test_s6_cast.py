from unittest import TestCase

from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_cast_queue import CastQueue
from worldmodel.sim.m2_magic import MagicState, apply_magic


class PlayerCastTests(TestCase):
    def setUp(self):
        self.world = world = WorldState(WorldKey(53), flat_ground=0.)
        world.chunk((0, 0))
        world.cultivation_practice = CultivationPractice(realm=1, mana=70.)
        world.magic_state = MagicState.from_dict({})
        world.add(Entity('player', 'flesh', (4., 1., 6.)))

    def test_point_cast_resume_and_cost(self):
        q = CastQueue()
        cast = dict(kind='begin_cast', spell='fire', target='@point', strength=1., aim=[12., 1., 6.])
        self.assertTrue(q.begin(self.world, cast)['applied'])
        q = CastQueue.from_dict(q.to_dict())
        self.world.tick = 2
        result, = q.advance(self.world, health_before=100., impact=0.)
        self.assertFalse(result['hit'])
        self.assertEqual(result['endpoint'], (12., 1., 6.))
        self.assertEqual(self.world.cultivation_practice.mana, 60.)
        self.assertNotIn('@point', self.world.entities)

    def test_target_at_limit_and_beyond(self):
        obj = Entity('post', 'dry_wood', (37., 1., 6.))
        self.world.add(obj)
        action = dict(kind='cast', spell='water', target='post', strength=1.)
        self.assertEqual(apply_magic(self.world, action)['reason'], 'out_of_range')
        obj.pos = (36., 1., 6.)
        self.assertTrue(apply_magic(self.world, action)['applied'])
