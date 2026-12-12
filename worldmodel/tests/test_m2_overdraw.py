import json
import unittest

from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_cast_queue import CastQueue
from worldmodel.sim.m2_magic import MagicState, apply_magic


class OverdrawTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(560), flat_ground=0.)
        self.world.cultivation_practice = self.practice = CultivationPractice(realm=3, mana=5.)
        self.world.magic_state = MagicState()
        self.player = Entity("player", "flesh", (4., 1., 6.))
        self.target = Entity("target", "flesh", (10., 1., 6.))
        self.world.add(self.player)
        self.world.add(self.target)
        self.cast = {"kind": "cast", "spell": "bane_lightning", "target": "target", "strength": .5}

    def test_only_authorized_spell_with_explicit_permission_can_overdraw(self):
        for cast in (self.cast, self.cast | {"allow_overdraw": False},
                     self.cast | {"spell": "lightning", "strength": .5, "allow_overdraw": True}):
            with self.subTest(cast=cast):
                result = apply_magic(self.world, cast)
                self.assertEqual(result["reason"], "insufficient_mana")
                self.assertEqual((result["mana_spent"], self.practice.mana, self.target.health), (0., 5., 100.))
        result = apply_magic(self.world, self.cast | {"allow_overdraw": True})
        self.assertTrue(result["applied"])
        self.assertEqual((result["mana_spent"], self.practice.mana), (5., 0.))
        self.assertEqual(result["effects"]["mana_backlash"], 16.)
        self.assertEqual(self.world.magic_state.to_dict()["mana_backlash"], 16.)

    def test_true_flag_does_not_bypass_caster_status_or_format(self):
        self.player.health = 0.
        result = apply_magic(self.world, self.cast | {"allow_overdraw": True})
        self.assertEqual(result["reason"], "invalid_caster")
        self.assertEqual((self.practice.mana, self.target.health), (5., 100.))
        self.player.health = 100.
        for flag in (1, "true", None):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                apply_magic(self.world, self.cast | {"allow_overdraw": flag})
        self.assertEqual((self.practice.mana, self.target.health), (5., 100.))

    def test_paid_windup_rechecks_available_mana_once_at_release(self):
        self.practice.mana = 21.
        queue = CastQueue()
        started = queue.begin(self.world, self.cast | {"kind": "begin_cast", "allow_overdraw": True, "windup_ticks": 1})
        self.assertEqual(started.get("phase"), "windup")
        self.assertEqual(self.practice.mana, 21.)
        queue = CastQueue.from_dict(json.loads(json.dumps(queue.to_dict())))
        self.practice.mana = 2.
        self.world.tick += 1
        result, = queue.advance(self.world, health_before=100., impact=0.)
        self.assertEqual((result["mana_spent"], result["effects"]["mana_backlash"]), (2., 19.))
        self.assertEqual(self.practice.mana, 0.)
        self.assertEqual(queue.advance(self.world, health_before=100., impact=0.), [])
        self.assertEqual(self.world.magic_state.to_dict()["mana_backlash"], 19.)

    def test_backlash_record_caps_without_reducing_the_reported_shortfall(self):
        self.world.magic_state = MagicState.from_dict({"mana_backlash": 1195.})
        result = apply_magic(self.world, self.cast | {"allow_overdraw": True})
        self.assertEqual(result["effects"]["mana_backlash"], 16.)
        self.assertEqual(self.world.magic_state.to_dict()["mana_backlash"], 1200.)
        for bad in (True, -1., 1200.01, float("inf"), float("nan")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                MagicState.from_dict({"mana_backlash": bad})
