"""逐步复现游戏窗口的下降、停剑、耗尽和非御剑坠落。"""

import unittest

from worldmodel.schema.protocol import Action, world_from_dict, world_to_dict
from worldmodel.sim.engine import Simulator
from worldmodel.tests.test_m2_motion import session


class SwordLandingTests(unittest.TestCase):
    def flight(self, mana=100., height=148.):
        sim, player = session((4752., height, 1158.), floor=33., stance='flying', mana=mana)
        player.half = (.32, .875, .32)
        player.health = 39.8
        return sim, player

    def land(self, sim, inputs=()):
        player = sim.world.entities['player']
        for _ in range(500):
            sim.step(inputs)
            if player.stance == 'ground':
                break
        self.assertEqual(player.stance, 'ground')
        self.assertAlmostEqual(player.pos[1], 33.875, places=4)
        self.assertAlmostEqual(player.health, 39.8)
        self.assertFalse(player.sword_gliding)

    def test_holding_ctrl_lands_without_damage_or_relaunch(self):
        for speed in (18., 55.):
            with self.subTest(speed=speed):
                sim, player = self.flight()
                down = (Action('fly', 'player', vector=(0., -1., 0.), amount=speed),)
                self.land(sim, down)
                mana = sim.world.cultivation_practice.mana
                sim.step(down)
                self.assertEqual(player.stance, 'ground')
                self.assertEqual(mana, sim.world.cultivation_practice.mana)

    def test_one_stop_in_midair_brakes_even_after_save_load(self):
        sim, player = self.flight()
        player.vel = (6., -25., 0.)
        sim.step((Action('land', 'player'),))
        self.assertEqual(player.stance, 'airborne')
        self.assertGreater(player.vel[0], 0.)
        restored = Simulator(world_from_dict(world_to_dict(sim.world)))
        self.land(restored)
        self.assertEqual(restored.world.cultivation_practice.mana, 100.)

    def test_exhaustion_glides_while_client_is_still_requesting_flight(self):
        sim, player = self.flight(mana=.01)
        player.vel = (1., 0., 0.)
        for _ in range(12):
            sim.step()
        self.assertGreater(player.vel[0], 0.)
        self.assertLess(player.vel[1], 0.)
        self.land(sim, (Action('fly', 'player', vector=(0., 1., 0.)),))
        self.assertEqual(sim.world.cultivation_practice.mana, 0.)

    def test_glide_can_be_interrupted_by_paid_takeoff(self):
        sim, player = self.flight()
        sim.step((Action('land', 'player'),))
        self.assertTrue(player.sword_gliding)
        sim.step((Action('fly', 'player', vector=(0., 1., 0.)),))
        self.assertEqual(player.stance, 'flying')
        self.assertFalse(player.sword_gliding)
        self.assertLess(sim.world.cultivation_practice.mana, 98.)

    def test_ordinary_fall_still_hurts_even_with_land_command(self):
        sim, player = self.flight(height=45.)
        player.stance = 'airborne'
        for _ in range(60):
            sim.step((Action('land', 'player'),))
            if player.stance == 'ground':
                break
        self.assertLess(player.health, 39.8)

    def test_swimmer_can_take_off_without_holding_space_and_fly_across_sea(self):
        sim, player = session((5504., -2.22, 1152.), floor=-160., stance="swimming")
        for _ in range(48):
            sim.step((Action("fly", "player", amount=18.),))
        self.assertEqual(player.stance, "flying")
        self.assertGreater(player.pos[1], player.half[1])
        self.assertLess(sim.world.cultivation_practice.mana, 98.)
        x = player.pos[0]
        for _ in range(48):
            sim.step((Action("fly", "player", vector=(1., 0., 0.), amount=18.),))
        self.assertGreater(player.pos[0] - x, 15.)
        self.assertEqual(player.stance, "flying")

    def test_dive_from_flight_then_retry_does_not_lose_swim_or_health(self):
        sim, player = session((5504., 3., 1152.), floor=-160., stance="flying")
        for _ in range(36):
            sim.step((Action("fly", "player", vector=(0., -1., 0.), amount=18.),))
        self.assertEqual(player.stance, "swimming")
        for _ in range(48):
            sim.step((Action("fly", "player", vector=(0., 1., 0.), amount=18.),))
        self.assertEqual(player.stance, "flying")
        self.assertGreater(player.pos[1], 1.)
        self.assertEqual(player.health, 100.)

    def test_rejected_underwater_takeoff_preserves_swimming(self):
        for realm, mana in ((0, 0.), (1, 1.)):
            sim, player = session((5504., -4., 1152.), floor=-160., stance="swimming", realm=realm, mana=mana)
            sim.step((Action("fly", "player", amount=18.),))
            self.assertEqual(player.stance, "swimming")
            self.assertEqual(sim.world.cultivation_practice.mana, mana)
            for _ in range(12):
                sim.step((Action("move", "player", vector=(0., 1., 0.)),))
            self.assertGreater(player.pos[1], -3.5)
