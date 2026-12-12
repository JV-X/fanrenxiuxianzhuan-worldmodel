import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService


class M2ElementBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def test_sword_reports_contacts_in_distance_order_and_stops_at_zero(self):
        position = [43.25, .875, 61.4]

        def panel(identity, dx, half, material):
            return {"id": identity, "material": material, "pos": [position[0] + dx, position[1], position[2]],
                    "half": [half, 1, 1], "static": True}

        self.service.handle({
            "op": "start", "ruleset": "m2", "flat_ground": 0, "active_radius": 0, "position": position,
            "m2_practice": {"realm": 3, "mana": 500}, "m2_world": {"magic": {}},
            "m2_entities": [
                panel("m2:a-behind", 10, .025, "dry_wood"),
                panel("m2:b-blocking", 7, .035, "metal"),
                panel("m2:z-first", 4, .025, "dry_wood"),
                panel("m2:target", 12, .5, "flesh"),
            ],
        })
        snapshot = self.service.handle({"op": "step", "m2_actions": [
            {"kind": "cast", "spell": "metal", "target": "m2:target", "strength": .5},
        ]})
        cast = snapshot["m2_results"][0]
        self.assertEqual((cast["applied"], cast["mana_spent"], cast["damage"]), (False, 0, 0))
        trace = cast["effects"].get("penetration", {})
        self.assertEqual([row["target"] for row in trace.get("contacts", [])], ["m2:z-first", "m2:b-blocking"])
        first, stopped = trace["contacts"]
        self.assertLess(first["distance"], stopped["distance"])
        self.assertAlmostEqual(first["remaining"], .42)
        self.assertEqual(stopped["remaining"], 0)
        self.assertEqual(trace["remaining"], 0)

    def test_geography_surface_modifies_only_the_local_source_contribution(self):
        key = 61
        peak, unsaturated, outside = [1216, 45, 256], [1258, 45, 256], [787.25, 45, 256]

        def sample(position):
            return self.service.query({"op": "m2_environment", "positions": [position]})["field"][0]["spirit"]

        def geography(position):
            return self.service.query({"op": "m2_geography", "position": position})["geography"]

        self.service.handle({"op": "start", "ruleset": "m2", "seed": key, "flat_ground": 0, "active_radius": 0,
                             "position": unsaturated, "m2_world": {"geography": True}})
        ground = geography(unsaturated)
        unmodified = .1 + ground["spirit_vein"] + ground["spirit_eye"]
        self.assertGreater(sample(unsaturated), unmodified)
        self.assertAlmostEqual(sample(unsaturated), ground["spirit_background"])
        self.assertEqual(sample(peak), 1)
        with TemporaryDirectory() as root:
            path = Path(root, "older-geography.json")
            self.service.handle({"op": "save", "path": str(path)})
            previous = json.loads(path.read_text())
            del previous["world"]["cultivation_runtime"]["geography_seafloor"]
            path.write_text(json.dumps(previous))
            self.service.handle({"op": "load", "path": str(path), "active_radius": 0})
            self.assertAlmostEqual(sample(unsaturated), ground["spirit_background"])
        self.service.handle({"op": "teleport", "position": outside})
        self.assertEqual(sample(outside), .1)
        self.assertEqual(geography(outside)["spirit_background"], .1)

        self.service.handle({"op": "start", "ruleset": "m2", "seed": key, "flat_ground": 0, "active_radius": 0,
                             "position": unsaturated, "m2_field": {"base_spirit": .12, "sources": [
                                 {"kind": "spirit", "position": unsaturated, "radius": 10, "strength": .32},
                             ]}})
        self.assertAlmostEqual(sample(unsaturated), .44)
