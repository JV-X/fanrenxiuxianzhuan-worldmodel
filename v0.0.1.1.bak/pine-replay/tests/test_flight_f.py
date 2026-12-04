import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from flight_dynamics import FlightAction, FlightState, held_cases, rollout
from flight_f import FlightF
from pine_dynamics import held_cases as pine_cases
from pine_dynamics import reference_step as pine_reference
from pine_dynamics import rollout as pine_rollout
from train_pine_f import evaluate as evaluate_pines


class FlightFTest(unittest.TestCase):
    def test_reloaded_joint_weights_predict_the_exported_tracks(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            subprocess.run(
                [sys.executable, "-B", "train_flight_f.py", "--count", "80",
                 "--output-dir", output, "--comparison", output / "comparison.json"],
                check=True, capture_output=True, text=True,
            )
            model = FlightF.load(output / "flight_f.safetensors")
            report = json.loads((output / "evaluation.json").read_text())
            self.assertEqual(report["trained"]["passed_count"], 12)
            self.assertEqual(report["pine_regression"]["passed_count"], 12)
            self.assertEqual(report["masked_flight"]["passed_count"], 0)
            self.assertEqual(report["untrained"]["passed_count"], 0)
            cases = pine_cases()
            references = {case.case_id: list(pine_rollout(case, pine_reference)) for case in cases}
            pine, _ = evaluate_pines(cases, references, model.pine)
            self.assertEqual(pine["passed_count"], 12)
            replay = json.loads((output / "comparison.json").read_text())
            for branch, case in zip(("direct", "graze", "avoid"), held_cases()[:3], strict=True):
                frames = replay["model_branches"][branch]["snapshots"]
                self.assertEqual(frames[0]["position"], replay["initial"]["entities"]["han-li"]["position"])
                self.assertEqual(frames[0]["injury"], replay["initial"]["entities"]["han-li"]["injury"])
                for frame, predicted in zip(frames, rollout(case, model.step), strict=True):
                    self.assertEqual(frame["position"], [round(p, 6) for p in predicted.state.position])
                    self.assertEqual(frame["injury"], round(predicted.state.injury, 6))
                    self.assertEqual(frame["contact"], predicted.exposure > 0)
                    self.assertEqual(frame["exposure"], round(predicted.exposure, 6))

    def test_tangent_flight_does_not_block_recovery(self):
        model = FlightF.load(Path("flight_f_results/flight_f.safetensors"))
        action = FlightAction(
            effort=2.0, fire_start=(-2.0, 0.0, 0.0), fire_end=(2.0, 0.0, 0.0), radius=0.6
        )
        state = FlightState((0.0, 0.6, 0.0), injury=0.50)
        for _ in range(240):
            state, exposure = model.step(state, action)
            self.assertEqual(exposure, 0.0)
        self.assertAlmostEqual(state.injury, 0.28, places=3)

    def test_missing_or_pine_only_weights_do_not_start_flight(self):
        with self.assertRaisesRegex(FileNotFoundError, "缺少御剑 F 权重"):
            FlightF.load(Path("/missing_flight_weights.safetensors"))
        with self.assertRaisesRegex(ValueError, "御剑 F 权重"):
            FlightF.load(Path("pine_f_results/pine_f.safetensors"))
