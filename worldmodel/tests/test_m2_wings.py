"""风雷翅的连续碰撞、非接触对照和单次结算。"""

import json
import unittest

from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_relics import Relics


class WindThunderWingsTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(19), flat_ground=0)
        self.world.tick = 1
        self.world.cultivation_practice = CultivationPractice(realm=2, mana=40)
        self.player = Entity("player", "flesh", (32, 3, 32), stance="airborne", kind="player", half=(.32, .875, .32))
        self.wings = Entity("m2:wings", "metal", (32, 3.2, 32), attached_to="player", solid=False, half=(.2, .2, .2))
        self.world.add(self.player)
        self.world.add(self.wings)
        self.ledger = CultivationLedger()
        self.ledger.commit(1, self.ledger.prepare(1, [
            {"event_id": "player", "kind": "spawn_creature", "identity": "m2:player", "region": [0, 0]},
            {"event_id": "wings", "kind": "spawn_item", "identity": "m2:wings", "region": [0, 0]},
            {"event_id": "owned", "kind": "transfer_item", "identity": "m2:wings", "holder": "m2:player"},
            {"event_id": "other", "kind": "spawn_item", "identity": "m2:wings-alt", "region": [0, 0]},
            {"event_id": "owned-other", "kind": "transfer_item", "identity": "m2:wings-alt", "holder": "m2:player"},
        ]))
        self.config = {"items": {key: {"kind": "wind_thunder_wings"} for key in ("m2:wings", "m2:wings-alt")}}
        self.relics = Relics.from_dict(self.config)

    def burst(self, direction=(1, 0, 0), item="m2:wings", **kwargs):
        return self.relics.apply(self.world, self.ledger, {
            "kind": "burst_wings", "actor": "m2:player", "item": item, "direction": direction,
        }, **kwargs)

    def test_sweeps_volume_off_center_and_preserves_attachment(self):
        self.world.add(Entity("far-stone", "rock", (32.79, 3, 32.32), half=(.02, .4, .05), static=True))
        self.world.add(Entity("stone", "rock", (32.73, 3, 32.31), half=(.025, .4, .05), static=True))
        self.world.add(Entity("m2:load", "rock", (32, 3.3, 32.2), attached_to=self.wings.id, solid=False))
        result = self.burst((23, 0, 0))
        self.assertTrue(result["applied"], result)
        self.assertEqual(result["blocked_by"], "stone")
        self.assertGreater(self.player.pos[0], 32.38)
        self.assertLess(self.player.pos[0], 32.385)
        self.assertEqual(self.player.vel, (0., 0., 0.))
        self.assertEqual(self.wings.attached_to, self.player.id)
        self.assertEqual(self.wings.pos, (self.player.pos[0], 3.2, 32.))
        self.assertEqual(self.world.entities["m2:load"].pos, (self.player.pos[0], 3.3, 32.2))
        self.assertEqual(result["wing_states"], ["extended", "folded"])
        self.assertEqual(self.world.cultivation_practice.mana, 35)

    def test_checks_swept_terrain_footprint_along_rock_ridge_between_corner_paths(self):
        self.player.pos = (31.35, 3.4, 32.15)
        self.player.half = (.25, .5, .4)
        self.wings.pos = (31.35, 3.6, 32.15)
        self.world.chunks[(0, 0)].height[8, 8] = 3.
        result = self.burst()
        self.assertTrue(result["applied"], result)
        self.assertEqual(result["blocked_by"], "terrain")
        self.assertGreater(self.player.pos[0], 31.61)
        self.assertLess(self.player.pos[0], 31.617)
        self.assertEqual(self.player.pos[1:], (3.4, 32.15))

    def test_respects_physical_ward_and_ignores_visual_ward(self):
        ward = {"position": [32.76, 3, 32.4], "half": [.04, 1.4, .15], "energy": 20, "active": True}
        for channel, distance, obstacle in (("visible", .5, None), ("physical", .39999, "m2:ward")):
            with self.subTest(channel=channel):
                self.player.pos, self.wings.pos = (32, 3, 32), (32, 3.2, 32)
                self.relics = Relics.from_dict({
                    **self.config, "formations": {"m2:ward": {**ward, "channels": {channel: 1.}}},
                })
                result = self.burst()
                self.assertTrue(result["applied"], result)
                self.assertEqual(result["blocked_by"], obstacle)
                self.assertAlmostEqual(result["distance"], distance)

    def test_catches_thin_rock_only_overlapped_between_clear_endpoints(self):
        self.world.add(Entity("corner", "rock", (32.41, 3, 31.75), half=(.03, .4, .05), static=True))
        result = self.burst((1, 0, 1))
        self.assertEqual(result["blocked_by"], "corner")
        self.assertAlmostEqual(result["distance"], .06 * 2**.5 - .00001)
        self.assertGreater(self.player.pos[0], 32.05)
        self.assertLess(self.player.pos[0], 32.06)
        self.assertEqual(self.player.pos[0], self.player.pos[2])

    def test_uses_wing_geometry_and_rejects_an_immediately_blocked_start(self):
        self.wings.pos = (32, 3.2, 32.65)
        self.world.add(Entity("wing-rock", "rock", (32.27, 3.2, 32.65), half=(.07, .3, .15), static=True))
        self.assertFalse(self.burst()["applied"])
        self.assertEqual(self.player.pos, (32, 3, 32))
        self.assertEqual(self.world.cultivation_practice.mana, 40)
        opposite = self.burst((-1, 0, 0))
        self.assertEqual(opposite["distance"], .5)
        self.assertEqual(self.wings.pos, (31.5, 3.2, 32.65))

    def test_rejected_start_and_duplicate_after_reload_are_atomic(self):
        alternate = Entity("m2:wings-alt", "metal", self.wings.pos, attached_to="player", solid=False)
        self.world.add(alternate)
        self.player.pos, self.wings.pos, alternate.pos = (32, .875, 32), (32, 1.075, 32), (32, 1.075, 32)
        self.assertFalse(self.burst(direction=(0, -1, 0))["applied"])
        self.assertEqual(self.player.pos, (32, .875, 32))
        self.assertEqual(self.relics.items["m2:wings"]["ready_at"], 0)
        self.assertEqual(self.world.cultivation_practice.mana, 40)
        first = self.burst(direction=(15, 0, 0))
        self.assertEqual(first["distance"], .5)
        self.relics = Relics.from_dict(json.loads(json.dumps(self.relics.to_dict())))
        self.assertFalse(self.burst(item=alternate.id)["applied"])
        self.world.tick = first["ready_at"] - 1
        self.assertFalse(self.burst()["applied"])
        self.assertEqual(self.player.pos, (32.5, .875, 32))
        self.assertEqual(self.world.cultivation_practice.mana, 35)
        self.world.tick = first["ready_at"]
        second = self.burst()
        self.assertTrue(second["applied"], second)
        self.assertEqual(self.player.pos, (33, .875, 32))
        self.assertEqual(self.world.cultivation_practice.mana, 30)

    def test_streaming_boundary_reads_offscreen_blockers_and_commits_crossing_once(self):
        self.player.pos, self.wings.pos = (127.78, 3, 32), (127.78, 3.2, 32)
        self.world.offscreen_coords = {(1, 0)}
        peer = Entity("seam-rock", "rock", (128.45, 3, 32), half=(.1, .4, .45), static=True)
        result = self.burst(landing_entities=lambda world, coord: [peer] if coord == (1, 0) else [])
        self.assertTrue(result["applied"], result)
        self.assertAlmostEqual(self.player.pos[0], 128.02999)
        self.assertEqual(result["blocked_by"], peer.id)
        self.assertEqual(self.ledger.inspect(self.wings.id, self.world.tick)["region"], (1, 0))
        self.assertNotIn((1, 0), self.world.chunks)
        self.assertNotIn(peer.id, self.world.entities)
