from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.s3_layout import decorate
from worldmodel.runtime.service import SimulationService


class PlaytestLayoutTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService(decorate_generators=decorate)
        self.addCleanup(self.service.close)
        self.initial = self.send("start", seed=4611686020453509204, active_radius=0)

    def send(self, op, **args):
        return self.service.handle(dict(op=op, **args))

    @staticmethod
    def entity(snapshot, entity_id):
        return next(item for item in snapshot["entities"] if item["id"] == entity_id)

    def ignite_and_strike(self, fuel, target):
        x, y, z = self.entity(self.initial, fuel)["pos"]
        position = [x, y + 5., z + 4.]
        self.send("teleport", position=position)
        fired = self.send("step", actions=[dict(kind="fire", position=position,
                                                vector=[0, -5.1, -4.08], amount=4200, source="player")])
        self.assertTrue(self.entity(fired, fuel)["burning"])
        cracked = self.send("step", actions=[dict(kind="impact", target=target, amount=80_000, source="player")])
        self.assertTrue(any(event["kind"] == "fracture" and event["target"] == target for event in cracked["events"]))
        self.assertFalse(self.entity(cracked, target)["solid"])
        return cracked

    def test_pine_fragments_remain_lit_and_persist_after_leaving(self):
        pine = "0:0:pine:trial:15:13"
        cracked = self.ignite_and_strike(pine, pine)
        fragments = [item for item in cracked["entities"] if item["kind"] == "pine_fragment"]
        self.assertEqual(len(fragments), 3)
        self.assertTrue(all(item["burning"] and item["solid"] for item in fragments))
        neighbor = "0:0:pine:trial:14:13"
        self.assertFalse(self.entity(cracked, neighbor)["burning"])
        settled = self.send("step", ticks=60)
        self.assertTrue(self.entity(settled, neighbor)["burning"])
        after = [self.entity(settled, item["id"]) for item in fragments]
        self.assertTrue(all(before["pos"] != landed["pos"] for before, landed in zip(fragments, after)))

        self.send("teleport", position=[2200., 150., 64.])
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "碎木回访.json")
            self.send("save", path=path)
            self.send("load", path=path)
        returned = self.send("teleport", position=list(settled["player"]["pos"]))
        self.assertEqual(self.entity(returned, pine)["integrity"], 0.)
        self.assertEqual(self.entity(returned, pine)["char_level"], self.entity(settled, pine)["char_level"])
        self.assertEqual([self.entity(returned, item["id"])["pos"] for item in fragments],
                         [item["pos"] for item in after])

    def test_fuel_on_rock_is_carried_by_solid_fragments(self):
        rock = "0:0:trial_rock:trial:14:15"
        fuel = "0:0:rock_fuel:trial:14:15"
        cracked = self.ignite_and_strike(fuel, rock)
        fragments = [item for item in cracked["entities"] if item["kind"] == "trial_rock_fragment"]
        embers = [item for item in cracked["entities"] if item["kind"] == "ember"]
        self.assertEqual(len(fragments), 3)
        self.assertTrue(all(item["solid"] and not item["burning"] for item in fragments))
        self.assertEqual({item["attached_to"] for item in embers}, {item["id"] for item in fragments})
        self.assertTrue(all(item["burning"] for item in embers))

    def test_water_and_ice_are_queryable_from_the_world(self):
        reply = self.service.query({"op": "chunk_surface", "coord": [0, 0]})
        self.assertEqual(reply["tick"], 0)
        self.assertGreater(max(map(max, reply["chunk"]["water_depth"])), 2)
        self.assertGreater(max(map(max, reply["chunk"]["ice"])), .012)

    def test_walk_through_shallows_into_deep_water(self):
        saw_ice = False
        saw_shallows = False
        for _ in range(175):
            reply = self.send("step", actions=[dict(kind="move", target="player", vector=[1, 0, 0])])
            depth = reply["surface"]["water_depth"]
            saw_ice |= reply["surface"]["ice"] > .012
            saw_shallows |= .10 < depth < 1 and reply["player"]["stance"] != "swimming"
        self.assertTrue(saw_ice)
        self.assertTrue(saw_shallows)
        self.assertEqual(reply["player"]["stance"], "swimming")

    def test_pickup_accepts_crate_and_refuses_boulder(self):
        def near(entity_id):
            x, y, z = self.entity(self.initial, entity_id)["pos"]
            self.send("teleport", position=[x, y + .45, z + 1.5])

        rock = "0:0:trial_rock:trial:14:15"
        near(rock)
        refused = self.send("step", actions=[dict(kind="pickup", target=rock, source="player")])
        self.assertIsNone(self.entity(refused, rock)["attached_to"])
        crate = "0:0:crate:trial:16:14"
        near(crate)
        carried = self.send("step", actions=[dict(kind="pickup", target=crate, source="player")])
        self.assertEqual(self.entity(carried, crate)["attached_to"], "player")
        thrown = self.send("step", actions=[dict(kind="throw", target=crate, vector=[1, .35, 0], amount=20)])
        self.assertIsNone(self.entity(thrown, crate)["attached_to"])
        self.assertGreater(self.entity(thrown, crate)["vel"][1], 0)

    def test_exhausted_pine_leaves_solid_charred_fragments(self):
        pine = "0:0:pine:trial:15:13"
        x, y, z = self.entity(self.initial, pine)["pos"]
        self.send("teleport", position=[x, y + 5., z + 4.])
        self.send("step", actions=[dict(kind="fire", position=[x, y + 5., z + 4.],
                                       vector=[0, -5.1, -4.08], amount=4200, source="player")])
        tree = self.service._simulator.world.entities[pine]
        self.assertTrue(tree.burning)
        tree.fuel = .00001
        burnt = self.send("step")
        self.assertTrue(any(event["kind"] == "burnout" and event["target"] == pine for event in burnt["events"]))
        fragments = [item for item in burnt["entities"] if item["id"].startswith(pine + ":debris:")]
        self.assertEqual(len(fragments), 3)
        self.assertTrue(all(item["solid"] and item["fuel"] == 0 and item["char_level"] > 0 for item in fragments))

    def test_loading_ordinary_save_keeps_ordinary_ground(self):
        ordinary = SimulationService()
        self.addCleanup(ordinary.close)
        scene = ordinary.handle({"op": "start", "seed": 4611686020453509204, "position": [88, 80, 56],
                                 "active_radius": 0})
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "旧通用档.json")
            ordinary.handle({"op": "save", "path": path})
            loaded = self.send("load", path=path)
        self.assertEqual(scene["base_collision_height"], loaded["base_collision_height"])
        self.assertEqual(scene["surface"], loaded["surface"])

    def test_ordinary_service_rejects_s3_save_before_replacing_world(self):
        ordinary = SimulationService()
        self.addCleanup(ordinary.close)
        before = ordinary.handle({"op": "start", "seed": 41, "active_radius": 0})
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "试玩档.json")
            self.send("save", path=path)
            with self.assertRaisesRegex(ValueError, "布局"):
                ordinary.handle({"op": "load", "path": path})
        self.assertEqual(ordinary.handle({"op": "snapshot"}), before)


    def test_impact_dent_is_available_in_live_mesh_and_reload(self):
        baseline = self.service.query({"op": "chunk_data", "coord": [0, 0]})["chunk"]["height"]
        self.send("teleport", position=[64, 520, 64])
        self.send("step", ticks=240)
        landed = self.send("step", ticks=120)
        edits = dict(landed["terrain_edits"])[(0, 0)]
        self.assertGreater(len(edits), 0)
        current = self.service.query({"op": "chunk_data", "coord": [0, 0]})["chunk"]["height"]
        for row, col, height in edits:
            self.assertLess(height, baseline[row][col])
            self.assertEqual(height, current[row][col])
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "落地地形.json")
            self.send("save", path=path)
            self.send("load", path=path)
        self.assertEqual(self.service.query({"op": "chunk_data", "coord": [0, 0]})["chunk"]["height"], current)

    def test_shelter_blocks_ordinary_rain_and_lightning_expires(self):
        shelter = [48, 62, 68]
        nearby = self.send("teleport", position=shelter)
        shelter[1] = nearby["surface"]["height"] + .875
        self.send("teleport", position=shelter)
        rained = self.send("step", ticks=120, actions=[dict(kind="weather", vector=[1, 0, 0])])
        positions = [shelter, [64, shelter[1], 68]]
        ambient = self.service.query({"op": "local_ambient", "positions": positions})["ambient"]
        self.assertLess(ambient[0]["rain"], .01)
        self.assertGreater(ambient[1]["rain"], .8)
        self.assertEqual(rained["player"]["wetness"], 0)
        self.assertFalse(any(event["kind"] == "lightning" for event in rained["events"]))

        sparked = self.send("step", actions=[dict(kind="weather", vector=[0, 0, 0]),
                                             dict(kind="lightning", position=[72, shelter[1], 68])])
        self.assertTrue(any(event["kind"] == "lightning" for event in sparked["events"]))
        self.assertFalse(self.send("step", ticks=240)["transients"])
