import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import beast_dynamics as beasts
from beast_f import BeastF


class BeastFTest(unittest.TestCase):
    def test_reloaded_weights_drive_all_three_exported_tracks(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            subprocess.run(
                [sys.executable, "-B", "train_beast_f.py", "--count", "96",
                 "--output-dir", output, "--comparison", output / "comparison.json"],
                check=True, capture_output=True, text=True,
            )
            report = json.loads((output / "evaluation.json").read_text())
            self.assertEqual(report["trained"]["passed_count"], len(beasts.held_cases()))
            self.assertLess(report["masked_sword"]["passed_count"], len(beasts.held_cases()))
            self.assertEqual(report["regression"], {"pine": 12, "flight": 12, "combat": 11})
            model = BeastF.load(output / "beast_f.safetensors")
            replay = json.loads((output / "comparison.json").read_text())
            for case in beasts.held_cases()[:3]:
                predicted = replay["model_branches"][case.case_id]
                self.assertEqual(predicted["actions"], replay["branches"][case.case_id]["actions"])
                for frame, snapshot in zip(beasts.rollout(case, model.step), predicted["snapshots"], strict=True):
                    for species in beasts.SPECIES:
                        expected = getattr(frame.state, species)
                        recorded = snapshot["beasts"][expected.entity_id]
                        self.assertEqual(recorded["phase"], expected.phase)
                        self.assertEqual(recorded["injury"], round(expected.injury, 6))
                        self.assertEqual(recorded["position"], [round(value, 6) for value in expected.position])
                    self.assertEqual(snapshot["away"], frame.action.away)

    def test_fails_when_required_weights_are_missing(self):
        with self.assertRaisesRegex(FileNotFoundError, "缺少双灵兽 F 权重"):
            BeastF.load(Path("missing.safetensors"))
        with self.assertRaisesRegex(ValueError, "双灵兽 F 权重"):
            BeastF.load(Path("combat_f_results/combat_f.safetensors"))
