import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from combat_dynamics import CombatCase, held_cases, rollout
from combat_f import CombatF


class CombatFTest(unittest.TestCase):
    def test_weights_drive_each_exported_branch_and_existing_regressions(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            subprocess.run(
                [sys.executable, "-B", "train_combat_f.py", "--output-dir", output,
                 "--comparison", output / "comparison.json"],
                check=True, capture_output=True, text=True,
            )
            report = json.loads((output / "evaluation.json").read_text())
            for section in ("trained", "pine_regression", "flight_regression"):
                self.assertEqual(report[section]["passed_count"], 12)
            self.assertLess(report["masked_sword"]["passed_count"], 12)
            self.assertEqual(report["independent_held_inputs"], {
                "case_count": 11, "passed_count": {"trained": 11, "masked_sword": 4},
            })
            model = CombatF.load(output / "combat_f.safetensors")
            replay = json.loads((output / "comparison.json").read_text())
            for case in held_cases()[:8]:
                reference = replay["branches"][case.case_id]
                predicted = replay["model_branches"][case.case_id]
                self.assertEqual(reference["actions"], predicted["actions"])
                for snap, frame in zip(predicted["snapshots"], rollout(case, model.step), strict=True):
                    self.assertEqual(snap["combat"]["fox_injury"], round(frame.state.fox_injury, 6))
                    self.assertEqual(snap["combat"]["hit"], frame.hit)
                    self.assertEqual(snap["combat"]["interrupt"], frame.interrupt)
                    self.assertEqual(snap["combat"]["player_injury"], round(frame.state.player.injury, 6))

    def test_reloaded_model_resolves_hits_and_interruptions_near_boundaries(self):
        model = CombatF.load(Path("combat_f_results/combat_f.safetensors"))
        self.assertFalse(model.judge(0.4603, 0.95, 0.0, "charging")[0])
        self.assertTrue(model.judge(0.4597, 0.95, 0.0, "charging")[0])
        self.assertFalse(model.judge(0.0, 0.72, 0.02, "casting")[2])
        self.assertTrue(model.judge(0.0, 0.73, 0.02, "casting")[2])
        track = list(rollout(CombatCase("edge", "打断边界", 3.5, 0.73, fox_injury=0.02), model.step))
        self.assertTrue(track[84].interrupt)
        self.assertFalse(any(frame.state.player.injury for frame in track))
        self.assertFalse(any(frame.state.pine.burning for frame in track))

    def test_late_interrupt_preserves_damage_that_already_happened(self):
        model = CombatF.load(Path("combat_f_results/combat_f.safetensors"))
        case = CombatCase("late", "起火后打断", 5.75, 0.90)
        track = list(rollout(case, model.step))
        before, after = track[137:139]
        self.assertTrue(after.interrupt)
        self.assertEqual(after.state.phase, "interrupted")
        self.assertGreater(before.state.player.injury, 0.0)
        self.assertGreater(after.state.player.injury, 0.0)
        self.assertLess(after.state.player.injury, before.state.player.injury)
        self.assertTrue(after.state.pine.burning)
        self.assertTrue(track[-1].state.pine.scorched)

    def test_missing_or_old_weights_report_clear_error(self):
        with self.assertRaisesRegex(FileNotFoundError, "缺少剑气 F 权重"):
            CombatF.load(Path("missing.safetensors"))
        with self.assertRaisesRegex(ValueError, "剑气 F 权重"):
            CombatF.load(Path("flight_f_results/flight_f.safetensors"))
