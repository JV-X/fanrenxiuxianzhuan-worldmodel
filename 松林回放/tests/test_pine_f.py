import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import pine_dynamics as dynamics
from pine_f import PineF


class PineFTest(unittest.TestCase):
    def test_train_save_and_run_open_loop_on_held_cases(self):
        with tempfile.TemporaryDirectory() as directory:
            results = Path(directory) / "results"
            comparison = Path(directory) / "comparison.json"
            subprocess.run(
                [sys.executable, "-B", "train_pine_f.py", "--count", "64",
                 "--output-dir", results, "--comparison", comparison],
                check=True, capture_output=True, text=True,
            )
            report = json.loads((results / "evaluation.json").read_text())
            self.assertEqual(report["trained"]["case_count"], 12)
            self.assertEqual(report["trained"]["passed_count"], 12)
            self.assertLess(report["action_masked"]["passed_count"], 12)
            self.assertLess(report["untrained"]["passed_count"], 12)
            model = PineF.load(results / "pine_f.safetensors")
            wet = dynamics.held_cases()[0]
            predicted = list(dynamics.rollout(wet, model.step))
            self.assertGreater(predicted[288].state.moisture, 0.97)
            self.assertFalse(any(frame.event for frame in predicted))

            replay = json.loads(comparison.read_text())
            teacher = replay["branches"]["dry"]
            learned = replay["model_branches"]["dry"]
            self.assertEqual(teacher["actions"], learned["actions"])
            self.assertEqual(teacher["snapshots"][0], learned["snapshots"][0])
            self.assertEqual(
                [(event["kind"], event["tick"]) for event in learned["events"]],
                [("fire_cast", 288), ("ignited", 306), ("scorched", 336), ("fire_ended", 402)],
            )

    def test_missing_weights_fail_explicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(FileNotFoundError, "缺少 F 权重"):
                PineF.load(Path(directory) / "missing.safetensors")


if __name__ == "__main__":
    unittest.main()
