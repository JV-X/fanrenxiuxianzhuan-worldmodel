import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PROJECT = Path(__file__).resolve().parents[1]


class PineReplayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "first.json"
            second = Path(directory) / "second.json"
            for output in (first, second):
                result = subprocess.run(
                    [sys.executable, "-B", PROJECT / "simulate_replay.py", "--output", output],
                    capture_output=True,
                    text=True,
                )
                if result.returncode != 0:
                    raise AssertionError(result.stderr)
            cls.first = first.read_bytes()
            cls.second = second.read_bytes()
        cls.replay = json.loads(cls.first)
        cls.wet = cls.replay["branches"]["wet"]
        cls.dry = cls.replay["branches"]["dry"]

    def test_same_seed_produces_the_same_record(self):
        self.assertEqual(self.first, self.second)
        self.assertEqual(self.replay["schema_version"], 1)
        self.assertEqual(self.replay["tick_rate"], 24)
        self.assertEqual(self.wet["snapshots"][0], self.dry["snapshots"][0])
        self.assertEqual(
            self.wet["actions"][1:],
            self.dry["actions"],
            "降雨之外的动作应保持相同",
        )

    def test_rain_stays_in_valley_and_wetness_persists(self):
        at_rain = self.wet["snapshots"][144]
        self.assertEqual(at_rain["entities"]["han-li"]["region_id"], "ridge")
        self.assertEqual(at_rain["weather"], {"pine_valley": 1.0, "wetland": 0.0, "ridge": 0.0})
        at_cast = self.wet["snapshots"][288]
        self.assertEqual(at_cast["weather"]["pine_valley"], 0.0)
        self.assertGreater(at_cast["entities"]["pine-1"]["moisture"], 0.8)
        self.assertLess(self.dry["snapshots"][288]["entities"]["pine-1"]["moisture"], 0.1)
        self.assertLess(
            self.wet["snapshots"][-1]["entities"]["pine-1"]["moisture"],
            at_cast["entities"]["pine-1"]["moisture"],
        )
        self.assertTrue(all(s["weather"]["pine_valley"] == 0 for s in self.dry["snapshots"]))

    def test_same_fire_load_ignites_only_the_dry_tree(self):
        for tick in range(961):
            wet = self.wet["snapshots"][tick]
            dry = self.dry["snapshots"][tick]
            with self.subTest(tick=tick):
                self.assertEqual(wet["tick"], tick)
                self.assertEqual(dry["tick"], tick)
                self.assertEqual(wet["entities"]["han-li"], dry["entities"]["han-li"])
                self.assertEqual(wet["entities"]["fox-1"], dry["entities"]["fox-1"])
                self.assertEqual(
                    wet["entities"]["pine-1"]["receiving_fire"],
                    288 <= tick < 384,
                )
                self.assertEqual(
                    wet["entities"]["pine-1"]["receiving_fire"],
                    dry["entities"]["pine-1"]["receiving_fire"],
                )

        ignitions = [e for e in self.dry["events"] if e["kind"] == "ignited"]
        self.assertEqual(len(ignitions), 1)
        self.assertEqual(ignitions[0]["entity_id"], "pine-1")
        self.assertGreater(ignitions[0]["tick"], 288)
        self.assertLess(ignitions[0]["tick"], 384)
        self.assertFalse(any(e["kind"] == "ignited" for e in self.wet["events"]))

    def test_ridge_return_keeps_the_same_tree_and_its_scorch(self):
        self.assertIn("pine-1", self.replay["initial"]["entities"])
        dry = self.dry["snapshots"]
        self.assertEqual(dry[624]["entities"]["han-li"]["region_id"], "ridge")
        self.assertEqual(dry[864]["entities"]["han-li"]["region_id"], "pine_valley")
        self.assertEqual(
            dry[0]["entities"]["han-li"]["position"],
            dry[864]["entities"]["han-li"]["position"],
        )
        self.assertTrue(dry[624]["entities"]["pine-1"]["scorched"])
        tree = dry[864]["entities"]["pine-1"]
        self.assertTrue(tree["scorched"])
        self.assertFalse(tree["burning"])
        self.assertFalse(self.wet["snapshots"][864]["entities"]["pine-1"]["scorched"])


if __name__ == "__main__":
    unittest.main()
