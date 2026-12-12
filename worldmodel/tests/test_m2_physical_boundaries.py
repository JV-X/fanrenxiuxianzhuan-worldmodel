from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService


class M2PhysicalBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def start(self, position, *, entities=(), **domains):
        return self.service.handle({"op": "start", "ruleset": "m2", "position": position,
                                    "flat_ground": 0, "active_radius": 0,
                                    "m2_world": domains, "m2_entities": list(entities)})

    def step(self, *actions, ticks=1):
        return self.service.handle({"op": "step", "ticks": ticks, "actions": list(actions)})

    def test_cave_gate_blocks_crossing_and_keeps_one_interior_after_streaming(self):
        self.start([40.4, .875, 30.], caves={"caves": [
            {"id": "m2:west", "minimum": [41., 0., 27.], "maximum": [48., 4., 33.]},
        ]})
        run = {"kind": "run", "target": "player", "vector": [1., 0., 0.]}
        for _ in range(12):
            snapshot = self.step(run)
        self.assertLess(snapshot["player"]["pos"][0], 41.)
        self.assertTrue(any(event["kind"] == "cave_door_collision" for event in snapshot["events"]))

        open_gate = {"kind": "open_door", "target": "m2:west", "source": "player"}
        opened = self.step(open_gate, run)
        self.assertTrue(any(event["kind"] == "cave_door_open" for event in opened["events"]))
        for _ in range(12):
            entered = self.step(run)
        self.assertGreater(entered["player"]["pos"][0], 41.5)

        def probe():
            return self.service.query({"op": "m2_state", "domain": "caves", "positions": [
                [40.9, .875, 30.], [41., .875, 30.], [47.9, 3.99, 30.], [48., .875, 30.],
            ]})["scene"]

        after = probe()
        self.assertEqual([row["cave"] for row in after["positions"]], [None, "m2:west", "m2:west", None])
        self.assertEqual([row["open"] for row in after["caves"]], [True])
        self.service.handle({"op": "teleport", "position": [190., .875, 30.], "active_radius": 0})
        with TemporaryDirectory() as directory:
            path = str(Path(directory, "world.json"))
            self.service.handle({"op": "save", "path": path})
            self.service.handle({"op": "load", "path": path, "active_radius": 0})
            returned = self.service.handle({"op": "teleport", "position": [40.4, .875, 30.], "active_radius": 0})
        self.assertEqual(probe(), after)
        door = [row for row in returned["entities"] if row["kind"] == "cave_door"]
        self.assertEqual(len(door), 1)
        self.assertFalse(door[0]["solid"])

    def test_cave_rejects_ambiguous_overlapping_interiors(self):
        with self.assertRaisesRegex(ValueError, "重叠"):
            self.start([39., .875, 30.], caves={"caves": [
                {"id": "m2:west", "minimum": [41., 0., 27.], "maximum": [48., 4., 33.]},
                {"id": "m2:east", "minimum": [47., 0., 28.], "maximum": [54., 4., 34.]},
            ]})

    def test_door_on_chunk_edge_blocks_inward_side_before_crossing_and_can_open(self):
        self.start([128.8, .875, 30.], caves={"caves": [
            {"id": "m2:edge", "minimum": [128., 0., 27.], "maximum": [135., 4., 33.]},
        ]})
        run = {"kind": "run", "target": "player", "vector": [-1., 0., 0.]}
        for _ in range(12):
            snapshot = self.step(run)
        self.assertGreaterEqual(snapshot["player"]["pos"][0], 128.319)
        self.assertEqual(snapshot["active_chunks"], [(1, 0)])
        self.assertTrue(any(event["kind"] == "cave_door_collision" for event in snapshot["events"]))
        self.step({"kind": "open_door", "target": "m2:edge"}, run)
        for _ in range(12):
            outside = self.step(run)
        self.assertLess(outside["player"]["pos"][0], 127.5)
        self.service.handle({"op": "teleport", "position": [127.9, .875, 30.]})
        blocked_close = self.step({"kind": "close_door", "target": "m2:edge"})
        self.assertFalse(any(event["kind"] == "cave_door_close" for event in blocked_close["events"]))
        self.assertTrue(self.service.query({"op": "m2_state", "domain": "caves"})["scene"]["caves"][0]["open"])

    def test_supported_motion_resizes_at_feet_and_rejects_standing_in_a_low_gap(self):
        roof = {"id": "m2:roof", "material": "rock", "pos": [42., 1.45, 30.], "half": [1., .15, 1.],
                "static": True}
        self.start([40.2, .875, 30.], entities=[roof])
        move = {"kind": "move", "target": "player", "vector": [1., 0., 0.]}
        crouch = dict(move, kind="crouch")
        for _ in range(19):
            blocked = self.step(move)["player"]
        self.assertLessEqual(blocked["pos"][0], 40.681)
        for _ in range(17):
            under_roof = self.step(crouch)["player"]
        self.assertGreater(under_roof["pos"][0], 41.)
        self.assertAlmostEqual(under_roof["pos"][1] - under_roof["half"][1], 0.)
        low = self.step({"kind": "stand", "target": "player"})["player"]
        self.assertEqual(low["stance"], "crouching")
        self.assertLess(low["pos"][1] + low["half"][1], 1.3)
        self.service.handle({"op": "teleport", "position": [40., low["pos"][1], 30.]})
        standing = self.step({"kind": "stand", "target": "player"})["player"]
        self.assertEqual(standing["stance"], "ground")
        self.assertEqual(standing["half"][1], .875)

    def test_climb_needs_reachable_solid_contact_and_roll_needs_ground(self):
        wall = {"id": "m2:wall", "material": "rock", "pos": [42., 1., 30.], "half": [.5, 1., 1.],
                "static": True}
        climb = {"kind": "climb", "target": "player", "vector": [1., 1., 0.]}
        roll = {"kind": "roll", "target": "player", "vector": [0., 0., 1.]}
        self.start([41.16, .875, 30.], entities=[wall])
        climbed = self.step(climb)["player"]
        self.assertEqual(climbed["stance"], "climbing")
        self.assertGreater(climbed["pos"][1], .875)
        self.start([41.16, .875, 30.], entities=[dict(wall, solid=False)])
        self.assertEqual(self.step(climb)["player"]["stance"], "ground")
        competing = self.step(climb, roll)["player"]
        self.assertEqual(competing["stance"], "rolling")
        self.assertGreater(competing["vel"][2], 3.)
        self.start([40., 2., 30.])
        air = self.step(roll)["player"]
        self.assertEqual(air["stance"], "airborne")
        self.assertLess(air["pos"][1], 2.)

    def test_dive_requires_deep_water_and_steers_down_after_contact(self):
        dive = {"kind": "dive", "target": "player", "vector": [0., -1., 0.]}
        dry = self.start([64., .875, 31.])["player"]
        for actual, expected in zip(self.step(dive)["player"]["pos"], dry["pos"], strict=True):
            self.assertAlmostEqual(actual, expected, places=4)
        sea = self.service.handle({"op": "start", "ruleset": "m2", "position": [5504., -.3, 1152.],
                                   "active_radius": 0, "flat_ground": -160., "m2_world": {"geography": True}})["player"]
        for _ in range(5):
            below = self.step(dive)["player"]
        self.assertEqual(below["stance"], "swimming")
        self.assertLess(below["pos"][1], sea["pos"][1] - .1)
