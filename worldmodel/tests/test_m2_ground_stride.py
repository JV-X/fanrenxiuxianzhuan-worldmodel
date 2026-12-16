"""实机种子下低坡原地跑与静止漂移的回归。"""

from math import cos, dist, radians, sin
from pathlib import Path
import unittest

from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_runtime import CultivationRuntime
from worldmodel.sim.stage_b_physics import step


SEED = 4611686020453509204
DIRECTION = (cos(radians(67)), 0., sin(radians(67)))
RUN = Action('run', 'player', vector=DIRECTION)


class GroundStrideTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(SEED, 2), flat_ground=0.)
        self.world.cultivation_practice = CultivationPractice()
        self.world.cultivation_runtime = CultivationRuntime.from_dict(self.world, {'geography': True})
        self.chunk = self.world.chunk((0, 0))
        self.player = Entity('player', 'flesh', (61., .875, 61.), mass=70., half=(.32, .875, .32), kind='player')
        self.world.add(self.player)

    def advance(self, *actions, ticks=24):
        for _ in range(ticks):
            self.world.tick += 1
            step(self.world, StepContext(actions=actions))

    def test_diagonal_on_bilinear_rise_keeps_moving_and_follows_surface(self):
        self.chunk.height[16:, 16:] = .24
        self.player.pos = (61., self.world.surface(61., 61.).height + .875, 61.)
        start = self.player.pos
        for _ in range(24):
            self.advance(RUN, ticks=1)
            x, y, z = self.player.pos
            self.assertAlmostEqual(y, self.world.surface(x, z).height + .875, places=6)
        self.assertGreater(dist(start, self.player.pos), 6.)

    def test_idle_on_land_balances_breeze_but_keeps_external_push(self):
        self.chunk.wind[:] = (-.7, 0., -3.8)
        start = self.player.pos
        self.advance()
        self.assertEqual(self.player.pos, start)
        self.assertEqual(self.player.vel, (0., 0., 0.))
        self.advance(Action('push', 'player', vector=(2100., 0., 0.)), ticks=1)
        self.assertGreater(self.player.pos[0], start[0])

    def test_ground_following_still_stops_at_wall_and_cliff(self):
        wall = Entity('wall', 'rock', (61., 1., 63.), half=(3., 1., .02), static=True)
        self.world.add(wall)
        self.advance(RUN)
        self.assertLessEqual(self.player.pos[2], 63. - .02 - .32 + 1e-6)
        del self.world.entities['wall']
        self.chunk.height[17:, :] = 8.
        self.advance(RUN)
        self.assertLessEqual(self.player.pos[2], 64. + 1e-6)

    @unittest.skipUnless(Path('assets/training/m2/s5/final/B.safetensors').is_file(), '本地无正式权重')
    def test_release_shift_d_near_shenshou(self):
        from worldmodel.ml.m2_backends import candidate_service

        service, _ = candidate_service('assets/training/m2/s5/final')
        self.addCleanup(service.close)
        start = [190.43661131855407, 52.625091610288656, 64.02318174078637]
        service.start(dict(ruleset='m2', seed=SEED, generator_version=2, position=start,
                           m2_world={'geography': True}, active_radius=0))
        for tick in range(144):
            reply = service.handle({'op': 'step', 'actions': [{'kind': 'run', 'target': 'player', 'vector': list(DIRECTION)}]})
            self.assertEqual(reply['player']['stance'], 'ground')
            if tick == 23:
                self.assertGreater(dist(start, reply['player']['pos']), 6.)
        self.assertGreater(dist(start, reply['player']['pos']), 45.)
