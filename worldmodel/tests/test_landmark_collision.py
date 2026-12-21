"""地标阻挡与世界坐标一致性。"""

from types import SimpleNamespace
from unittest import TestCase

import numpy as np

from worldmodel.sim.landmark_collision import LandmarkCollision, BODY, _sweep


class LandmarkTests(TestCase):
    def setUp(self):
        self.wall = np.array([[(0., 0., -2.), (0., 3., -2.), (0., 3., 2.)],
                              [(0., 0., -2.), (0., 3., 2.), (0., 0., 2.)]])
        self.barrier = object.__new__(LandmarkCollision)
        self.barrier.ground = {'wall': 0.}
        self.barrier.cells = {(0, z): [("wall", self.wall, self.wall.min(1), self.wall.max(1))] for z in (-1, 0)}

    def test_fast_motion_both_directions_and_clearance(self):
        for side in (1, -1):
            self.assertAlmostEqual(_sweep(self.wall, (-side, 1, 0), (side, 1, 0), BODY), .34)
            self.assertEqual(self.barrier.sweep((-side, 4, 0), (side, 4, 0)), 1.)
        self.assertEqual(self.barrier.sweep((0, 1, 0), (0, 1, 0)), 0.)
        self.assertEqual(self.barrier.sweep((-1, 1, 3), (1, 1, 3)), 1.)

    def test_patrol_detour(self):
        chunk = SimpleNamespace(ground=lambda x, z: (0., (0., 1., 0.)))
        scene = SimpleNamespace(chunks={(x,z): chunk for x in (-1,0) for z in (-1,0)})
        space = SimpleNamespace(transmission=lambda *a: 1., geometry=lambda *a: scene, blocked=lambda *a, **kw: False)
        self.barrier.routes = {}
        actor = SimpleNamespace(intent=SimpleNamespace(position=(1, .875, 0)), id='npc', position=(-.34,.875,0.), heading=(1.,0.,0.))
        for _ in range(100):
            x,y,z = actor.position
            dest = self.barrier.steer(actor, (1-x,0.,-z), .1, space)
            self.assertEqual(self.barrier.sweep(dest,dest), 1.)
            actor.heading = tuple(a-b for a,b in zip(dest,actor.position))
            actor.position = dest
            if dest[0] > .5:
                return
        self.fail('未绕开墙体')

    def test_closed_passage_then_reopen(self):
        chunk = SimpleNamespace(ground=lambda x, z: (0., (0., 1., 0.)))
        scene = SimpleNamespace(chunks={(x,z): chunk for x in (-1,0) for z in (-1,0)})
        self.barrier.routes = {}
        self.barrier.world = SimpleNamespace(tick=0)
        for _ in range(3):
            actor = SimpleNamespace(intent=SimpleNamespace(position=(1, .875, 0)),
                                    id='guard', position=(-.34, .875, 0.))
            space = SimpleNamespace(transmission=lambda *a: 1., geometry=lambda *a: scene,
                                    blocked=lambda a, b, **kw: abs(b[2]) > .5)
            cells = self.barrier.cells
            for _ in range(3):
                self.assertEqual(self.barrier.steer(actor, (1,0,0), .1, space), actor.position)
                self.barrier.world.tick += 1
            self.barrier.cells = {}
            for _ in range(10):
                actor.position = self.barrier.steer(actor, (1,0,0), .1, space)
                self.barrier.world.tick += 1
            self.assertGreater(actor.position[0], .5)
            self.barrier.cells = cells
