from contextlib import redirect_stderr, redirect_stdout
from hashlib import file_digest
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.ml import m2_dataset
from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor


class M2TrainingCliTests(unittest.TestCase):
    def setUp(self):
        try:
            import mlx.core
        except ImportError:
            self.skipTest("需要安装 MLX")
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.destination = self.root / "runs" / "G"

    def arguments(self, manifest=None):
        dataset = str(self.root / "small-fixture.json" if manifest is None else manifest)
        return ["--dataset", dataset, "--cluster", "G", "--output", str(self.destination), "--device", "cpu"]

    def small_pair(self):
        x = np.linspace(-1., 1., 51, dtype=np.float32)[:, None]
        samples = m2_dataset.M2Split(x[:36], 0.7 * x[:36] + .1, ("x",), ("target",))
        development = m2_dataset.M2Split(x[36:], 0.7 * x[36:] + .1, ("x",), ("target",))
        return samples, development, {"scope": "production", "production_ready": True, "manifest_sha256": "1" * 64}

    def test_real_preview_is_rejected_before_any_output(self):
        manifest = m2_dataset.export_m2_dataset(self.root / "preview", count=1)
        process = subprocess.run([sys.executable, "-m", "worldmodel.ml.m2_train", *self.arguments(manifest)],
                                 capture_output=True, text=True, check=False)
        self.assertEqual(process.returncode, 2, process.stderr)
        self.assertIn("开发预览不能用于正式训练", process.stderr)
        self.assertFalse(self.destination.parent.exists())

    def test_self_declared_production_without_frozen_reference_is_rejected(self):
        from worldmodel.ml import m2_train

        path = m2_dataset.export_m2_dataset(self.root / "preview", count=1)
        manifest = json.loads(path.read_bytes())
        manifest["scope"] = "production"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        unlocked = self.root / "exam.json"
        unlocked.write_bytes(m2_dataset.M2_EXAM_PATH.read_bytes())
        errors = StringIO()
        with (patch.object(m2_dataset, "M2_EXAM_PATH", unlocked), patch.object(m2_train, "train_cluster") as train,
              redirect_stderr(errors), self.assertRaises(SystemExit)):
            m2_train.main(self.arguments(path))
        self.assertIn("SHA-256 冻结清单", errors.getvalue())
        train.assert_not_called()
        self.assertFalse(self.destination.parent.exists())

    def test_one_audited_read_returns_both_splits_for_the_requested_cluster(self):
        path = m2_dataset.export_m2_dataset(self.root / "preview", count=1, clusters=("G", "A"))
        with patch.object(m2_dataset, "_scan", wraps=m2_dataset._scan) as scan:
            training, development, audit = m2_dataset.load_m2_training_dataset(path, "G")
        scan.assert_called_once()
        self.assertEqual(training.features.shape, (33, 139))
        self.assertEqual(development.targets.shape, (33, 11))
        self.assertEqual(audit["frames_by_split_and_cluster"], {
            "training": {"G": 33, "A": 6}, "development": {"G": 33, "A": 6},
        })

    def test_output_columns_must_agree_before_training_or_creating_directory(self):
        from worldmodel.ml import m2_train

        samples, development, audit = self.small_pair()
        wrong_order = m2_dataset.M2Split(development.features, development.targets, ("x",), ("other_target",))
        errors = StringIO()
        with (patch.object(m2_train, "load_m2_training_dataset", return_value=(samples, wrong_order, audit)),
              patch.object(m2_train, "train_cluster") as train, redirect_stderr(errors), self.assertRaises(SystemExit)):
            m2_train.main(self.arguments())
        self.assertIn("特征与目标列定义", errors.getvalue())
        train.assert_not_called()
        self.assertFalse(self.destination.parent.exists())

    def test_nonfinite_development_values_are_rejected_before_training(self):
        from worldmodel.ml import m2_train

        samples, development, audit = self.small_pair()
        development.features[0, 0] = np.nan
        errors = StringIO()
        with (patch.object(m2_train, "load_m2_training_dataset", return_value=(samples, development, audit)),
              patch.object(m2_train, "train_cluster") as train, redirect_stderr(errors), self.assertRaises(SystemExit)):
            m2_train.main(self.arguments())
        self.assertIn("需要有限", errors.getvalue())
        train.assert_not_called()
        self.assertFalse(self.destination.parent.exists())

    def test_invalid_epoch_count_is_rejected_before_reading_dataset(self):
        from worldmodel.ml import m2_train

        errors = StringIO()
        with (patch.object(m2_train, "load_m2_training_dataset") as load,
              redirect_stderr(errors), self.assertRaises(SystemExit)):
            m2_train.main([*self.arguments(), "--epochs", "0"])
        self.assertIn("训练轮次", errors.getvalue())
        load.assert_not_called()
        self.assertFalse(self.destination.parent.exists())

    def test_qualified_fixture_runs_gradient_training_and_reports_reopened_fp16_weights(self):
        from worldmodel.ml import m2_train

        samples, development, audit = self.small_pair()
        config = ExpertConfig("G", 1, 1, context=3, families=3, experts_per_family=3, width=4)
        printed = StringIO()
        with (patch.object(m2_train, "load_m2_training_dataset", return_value=(samples, development, audit)) as load,
              patch.object(m2_train, "production_config", return_value=config) as make_config,
              redirect_stdout(printed)):
            self.assertEqual(m2_train.main([*self.arguments(), "--epochs", "3", "--batch-size", "9"]), 0)
        load.assert_called_once_with(self.root / "small-fixture.json", "G", require_production=True)
        make_config.assert_called_once_with("G", inputs=1, outputs=1)
        report = json.loads((self.destination / "report.json").read_bytes())
        self.assertEqual(json.loads(printed.getvalue()), report)
        self.assertEqual(report["dataset_audit"], audit)
        self.assertEqual(report["target_names"], ["target"])
        checkpoint = m2_train.TrainingResult.load_checkpoint(self.destination / "checkpoint.safetensors")
        self.assertEqual(len(checkpoint.losses), 3)
        self.assertEqual(checkpoint.optimizer_state["step"].item(), 12)

        weight_path = self.destination / "weights-fp16.safetensors"
        reopened = M2Predictor.load(weight_path)
        self.assertEqual({weights.dtype for weights in reopened.weights.values()}, {np.dtype(np.float16)})
        predicted, trace = reopened.predict_with_routes(development.features)
        measured = report["development"]["float16"]
        self.assertAlmostEqual(measured["mae"]["target"], float(np.abs(predicted - development.targets).mean()), places=6)
        np.testing.assert_array_equal(measured["routing"]["expert_counts"], trace.statistics(config).expert_counts)
        self.assertEqual(measured["routing"]["development_unique_parameters"], trace.statistics(config).batch_unique_parameters)
        with weight_path.open("rb") as file:
            self.assertEqual(report["artifacts"][weight_path.name]["sha256"], file_digest(file, "sha256").hexdigest())


if __name__ == "__main__":
    unittest.main()
