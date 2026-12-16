import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.runtime.service import SimulationService


class PracticeInitiationTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def start(self, spirit, *, realm=0):
        return self.service.handle({"op": "start", "ruleset": "m2", "flat_ground": 0, "active_radius": 0,
                                    "m2_world": {}, "m2_field": {"base_spirit": spirit},
                                    "m2_practice": {"realm": realm}})

    def initiate(self, copies=1, **options):
        return self.service.handle({"op": "step", "m2_actions": [{"kind": "initiate_practice"}] * copies, **options})

    def history(self, **options):
        return self.service.query({"op": "m2_identity", "identity": "m2:player-initiated", **options})["state"]

    def test_mortal_starts_practice_once_and_breathes_after_reading_save(self):
        start = self.start(.8)
        self.assertEqual(start["cultivation"]["realm"], 0)
        result = self.initiate(copies=2)
        actions = result["m2_results"]
        self.assertEqual([row["applied"] for row in actions], [True, False])
        self.assertEqual(result["cultivation"]["realm"], 1)
        self.assertEqual(result["cultivation"]["mana"], 0.)
        self.assertEqual(result["cultivation"]["progress"], 0.)
        self.assertIsNone(self.history(at_tick=0))
        milestone = self.history()
        self.assertEqual(milestone["region"], (0, 0))
        with TemporaryDirectory() as directory:
            save = str(Path(directory) / "入门.json")
            self.service.handle({"op": "save", "path": save})
            self.service.handle({"op": "teleport", "position": [192., .875, 64.]})
            self.service.handle({"op": "load", "path": save})
        retry = self.initiate(meditate=True)
        self.assertFalse(retry["m2_results"][0]["applied"])
        self.assertGreater(retry["cultivation"]["mana"], 0.)
        self.assertGreater(retry["cultivation"]["progress"], 0.)
        self.assertEqual(self.history(), milestone)

    def test_requires_spirit_and_ground_and_cannot_be_written_manually(self):
        self.start(.1)
        result = self.initiate()
        self.assertEqual(result["m2_results"][0]["reason"], "spirit_too_low")
        self.assertEqual(result["cultivation"]["realm"], 0)
        self.assertIsNone(self.history())

        self.start(.8)
        flight = {"kind": "fly", "target": "player", "vector": [0, 1, 0]}
        self.assertFalse(self.initiate(actions=[flight])["m2_results"][0]["applied"])
        self.assertIsNone(self.history())
        forged = {"kind": "milestone", "identity": "m2:player-initiated", "event_id": "forged", "region": [0, 0]}
        with self.assertRaises(ValueError):
            self.service.handle({"op": "step", "m2_events": [forged]})
        self.assertIsNone(self.history())

    def test_practice_hint_uses_actual_local_spirit_at_initiation_threshold(self):
        for spirit in (.399, .4):
            with self.subTest(spirit=spirit):
                start = self.start(spirit)
                self.assertAlmostEqual(start["practice_spirit"], spirit)
                self.assertEqual(self.initiate()["m2_results"][0]["applied"], start["practice_spirit"] >= .4)


if __name__ == "__main__":
    unittest.main()
