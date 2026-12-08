import json
import unittest

from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_cast_queue import CastQueue, validate_cast_intent
from worldmodel.sim.m2_magic import MagicState


class CastQueueTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(54), flat_ground=0.)
        self.world.cultivation_practice = CultivationPractice(realm=4, mana=100.)
        self.world.magic_state = MagicState.from_dict({})
        self.player = Entity('player', 'flesh', (4., 1., 6.))
        self.target = Entity('target', 'flesh', (10., 1., 6.))
        self.world.add(self.player)
        self.world.add(self.target)
        self.queue = CastQueue.from_dict({})

    def action(self, **changes):
        return dict(kind='begin_cast', spell='fire', target=self.target.id, strength=.5) | changes

    def advance(self, health_before=100., impact=0.):
        self.world.tick += 1
        return self.queue.advance(self.world, health_before=health_before, impact=impact)

    def test_intent_validation_rejects_bad_fields_without_queueing(self):
        for fields in ({'kind': 'cast'}, {'strength': True}, {'aim': 12}, {'windup_ticks': True},
                       {'windup_ticks': 0}, {'windup_ticks': 241}, {'extra': 0}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                validate_cast_intent(self.action(**fields))
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.queue.begin(self.world, self.action(**fields))
        self.assertIsNone(self.queue.to_dict().get('pending'))

    def test_begin_checks_realm_range_and_mana_before_queueing(self):
        practice = self.world.cultivation_practice
        for realm, mana, pos, spell, reason in (
            (1, 100., (10., 1., 6.), 'blue_ice_flame', 'realm_too_low'),
            (4, 4., (10., 1., 6.), 'fire', 'insufficient_mana'),
            (4, 100., (36.01, 1., 6.), 'fire', 'out_of_range'),
        ):
            with self.subTest(reason=reason):
                practice.realm, practice.mana, self.target.pos = realm, mana, pos
                result = self.queue.begin(self.world, self.action(spell=spell))
                self.assertFalse(result['applied'])
                self.assertEqual(result['reason'], reason)
                self.assertIsNone(self.queue.to_dict().get('pending'))
                self.assertEqual(practice.mana, mana)

    def test_releases_once_on_due_tick_and_respects_cooldown(self):
        begun = self.queue.begin(self.world, self.action())
        self.assertTrue(begun['applied'])
        self.assertEqual((begun['phase'], begun['release_tick']), ('windup', 2))
        self.assertEqual(self.world.cultivation_practice.mana, 100.)
        self.assertEqual(self.advance(), [])
        self.assertEqual(self.target.health, 100.)
        result, = self.advance()
        self.assertTrue(result['applied'])
        self.assertEqual(result['mana_spent'], 5.)
        self.assertEqual(self.world.cultivation_practice.mana, 95.)
        self.assertLess(self.target.health, 100.)
        self.assertEqual(self.queue.advance(self.world, health_before=100., impact=0.), [])
        self.assertEqual(self.queue.begin(self.world, self.action())['reason'], 'cooldown')
        self.assertEqual(self.advance(), [])
        self.assertTrue(self.queue.begin(self.world, self.action())['applied'])

    def test_duplicate_does_not_extend_windup_or_replace_power(self):
        self.queue.begin(self.world, self.action(windup_ticks=2))
        self.assertEqual(self.queue.begin(self.world, self.action(windup_ticks=12, strength=1.))['reason'], 'duplicate')
        self.assertEqual(self.queue.begin(self.world, self.action(spell='water'))['reason'], 'busy')
        self.assertEqual(self.advance(), [])
        result, = self.advance()
        self.assertEqual(result['mana_spent'], 5.)

    def test_threshold_interrupts_at_due_time_before_any_spell_effects(self):
        self.queue.begin(self.world, self.action(windup_ticks=2))
        self.assertEqual(self.advance(impact=99.9), [])
        self.assertIsNotNone(self.queue.to_dict().get('pending'))
        self.assertEqual(self.advance(impact=100.), [])
        self.assertIsNone(self.queue.to_dict().get('pending'))
        self.assertEqual(self.world.cultivation_practice.mana, 100.)
        self.assertEqual(self.target.health, 100.)

    def test_health_loss_interrupts_before_due_and_does_not_resume(self):
        self.queue.begin(self.world, self.action(windup_ticks=3))
        self.player.health = 99.
        self.assertEqual(self.advance(health_before=100.), [])
        self.assertIsNone(self.queue.to_dict().get('pending'))
        for _ in range(3):
            self.assertEqual(self.advance(health_before=99.), [])
        self.assertEqual(self.target.health, 100.)
        self.assertEqual(self.world.cultivation_practice.mana, 100.)

    def test_frozen_caster_cannot_begin_or_release(self):
        self.queue.begin(self.world, self.action(windup_ticks=1))
        self.world.magic_state = MagicState.from_dict({'targets': {'player': {'frozen': .8}}})
        self.assertEqual(self.advance(), [])
        self.assertEqual(self.advance(), [])
        self.assertEqual(self.queue.begin(self.world, self.action())['reason'], 'invalid_caster')
        self.assertEqual(self.world.cultivation_practice.mana, 100.)

    def test_pending_cast_locks_initial_aim_and_misses_a_moving_target(self):
        self.queue.begin(self.world, self.action(windup_ticks=1))
        self.target.pos = (10., 1., 8.)
        self.assertEqual(self.advance(), [])
        self.assertEqual(self.target.health, 100.)
        self.assertEqual(self.world.cultivation_practice.mana, 100.)

    def test_explicit_aim_can_intercept_a_moving_target(self):
        self.queue.begin(self.world, self.action(aim=[10., 1., 8.], windup_ticks=1))
        self.target.pos = (10., 1., 8.)
        result, = self.advance()
        self.assertTrue(result['applied'])
        self.assertLess(self.target.health, 100.)

    def test_revalidates_current_obstacles_and_available_mana_at_release(self):
        self.queue.begin(self.world, self.action(windup_ticks=1))
        self.world.add(Entity('wall', 'soil', (7., 1., 6.), half=(.5, 2., 2.)))
        self.assertEqual(self.advance(), [])
        self.assertEqual(self.advance(), [])
        self.world.entities.pop('wall')
        self.queue.begin(self.world, self.action(windup_ticks=1))
        self.world.cultivation_practice.mana = 4.
        self.assertEqual(self.advance(), [])
        self.assertEqual(self.world.cultivation_practice.mana, 4.)
        self.assertEqual(self.target.health, 100.)

    def test_json_round_trip_keeps_due_step_and_terminal_cooldown(self):
        self.queue.begin(self.world, self.action(windup_ticks=3))
        self.advance()
        payload = json.loads(json.dumps(self.queue.to_dict(), allow_nan=False))
        self.queue = CastQueue.from_dict(payload)
        self.assertEqual(self.queue.to_dict(), payload)
        self.assertEqual(self.advance(), [])
        self.assertEqual(len(self.advance()), 1)
        payload = json.loads(json.dumps(self.queue.to_dict(), allow_nan=False))
        self.queue = CastQueue.from_dict(payload)
        self.assertEqual(self.queue.begin(self.world, self.action())['reason'], 'cooldown')
        self.assertEqual(self.advance(), [])
        self.assertTrue(self.queue.begin(self.world, self.action())['applied'])

    def test_save_rejects_invalid_clock_or_pending_intent(self):
        self.queue.begin(self.world, self.action())
        data = self.queue.to_dict()
        for invalid in ({'ready_tick': True}, {'ready_tick': -1}, {'pending': []},
                        {'pending': data['pending'] | {'release_tick': 0}},
                        {'pending': data['pending'] | {'aim': None}},
                        {'pending': data['pending'] | {'kind': 'begin_cast'}}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                CastQueue.from_dict(data | invalid)


if __name__ == '__main__':
    unittest.main()
