from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from worldmodel.exams.m2_grader import MANIFEST_PATH


class M2AcceptanceTests(unittest.TestCase):
    def test_reference_runtime_cannot_count_as_a_candidate(self):
        from worldmodel.ml.m2_acceptance import probe_reference_runtime

        evidence = probe_reference_runtime()
        self.assertEqual(evidence["ruleset"], "m2")
        self.assertEqual(evidence["tick_rate"], 24)
        self.assertEqual(evidence["tick"], 1)
        self.assertEqual(evidence["modules"], dict.fromkeys(("G", "A", "B", "C", "D", "T"), "reference"))
        self.assertGreater(evidence["step_ns"], 0)
        self.assertEqual(evidence["candidate_binding"]["status"], "pending")

    def test_missing_or_tampered_lock_cannot_be_reported_as_frozen(self):
        from worldmodel.ml.m2_acceptance import check_frozen_manifest

        with TemporaryDirectory() as directory:
            manifest = Path(directory, "manifest.json")
            manifest.write_bytes(MANIFEST_PATH.read_bytes())
            self.assertEqual(check_frozen_manifest(manifest)["status"], "pending")
            manifest.with_suffix(".lock.json").write_text("{}", encoding="utf-8")
            self.assertEqual(check_frozen_manifest(manifest)["status"], "failed")

    def test_reference_scores_both_draft_papers_and_keeps_coverage_gap(self):
        from worldmodel.ml.m2_acceptance import _grade_m2

        manifest = json.loads(MANIFEST_PATH.read_bytes())
        for paper in manifest["papers"]:
            paper["cases"] = paper["cases"][:1]
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            path.write_text(json.dumps(manifest), encoding="utf-8")
            result = _grade_m2(path)

        self.assertEqual(result["status"], "pending")
        self.assertEqual(set(result["papers"]), {"A", "B"})
        self.assertTrue(result["scored_checks_passed"])
        self.assertEqual(result["coverage"]["required"], 132)
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(result["freeze"]["status"], "pending")

    def test_matching_lock_binds_its_fingerprint_but_still_requires_coverage(self):
        from worldmodel.exams.m2_grader import _input_hashes
        from worldmodel.ml.m2_acceptance import _grade_m2

        manifest = json.loads(MANIFEST_PATH.read_bytes())
        for paper in manifest["papers"]:
            paper["cases"] = paper["cases"][:1]
        raw = json.dumps(manifest).encode()
        lock = json.dumps({"schema_version": 1, "inputs": _input_hashes(raw)}).encode()
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            path.write_bytes(raw)
            path.with_suffix(".lock.json").write_bytes(lock)
            result = _grade_m2(path)

        self.assertEqual(result["freeze"]["status"], "verified")
        self.assertEqual(result["freeze"]["lock_sha256"], sha256(lock).hexdigest())
        self.assertTrue(result["scored_checks_passed"])
        self.assertEqual(result["status"], "pending")

    def test_actual_bad_reference_score_is_reported_even_with_draft_gaps(self):
        from worldmodel.ml.m2_acceptance import _grade_m2

        manifest = json.loads(MANIFEST_PATH.read_bytes())
        for paper in manifest["papers"]:
            paper["cases"] = paper["cases"][:1]
        failing_case = manifest["papers"][0]["cases"][0]
        check = next(check for check in failing_case["checks"] if check["metric"] == "spirit_peak")
        check.update(op="eq", value=9999, partial=True)
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            path.write_text(json.dumps(manifest), encoding="utf-8")
            result = _grade_m2(path)

        self.assertEqual(result["status"], "failed")
        self.assertFalse(result["scored_checks_passed"])
        self.assertEqual(result["papers"]["A"]["failed_cases"][0]["id"], failing_case["id"])
        failed = next(check for check in result["papers"]["A"]["failed_cases"][0]["checks"]
                      if check["metric"] == "spirit_peak")
        self.assertEqual(failed["actual"], 1)
        self.assertFalse(failed["passed"])

    def test_missing_manifest_returns_nonzero_and_preserves_pending_evidence(self):
        from worldmodel.ml import m2_acceptance

        with TemporaryDirectory() as directory:
            missing = Path(directory, "missing.json")
            stdout = StringIO()
            args = ["m2_acceptance", "--reference-readiness", "--manifest", str(missing)]
            with patch.object(m2_acceptance.m1_grader, "grade_exam", return_value={
                "offline_complete": True, "offline_status": "passed", "offline_cases": 28,
                "passed_cases": 28, "critical_errors": 0, "groups": [
                    {"id": group, "cases": [{"id": str(group), "checks": [], "passed": True}]}
                    for group in range(1, 8)
                ],
            }), patch.object(sys, "argv", args), redirect_stdout(stdout):
                self.assertEqual(m2_acceptance.main(), 2)

        report = json.loads(stdout.getvalue())
        self.assertEqual(report["status"], "pending")
        self.assertEqual(report["reference"]["m1"]["status"], "passed")
        self.assertEqual(report["reference"]["m2"]["status"], "pending")
        self.assertTrue(all(gate["status"] == "pending" for gate in report["candidate"].values()))

    def test_invalid_lock_is_failed_when_manifest_is_missing(self):
        from worldmodel.ml.m2_acceptance import _grade_m2

        with TemporaryDirectory() as directory:
            manifest = Path(directory, "missing.json")
            manifest.with_suffix(".lock.json").write_text("{}", encoding="utf-8")
            result = _grade_m2(manifest)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["freeze"]["status"], "failed")

    def test_report_path_cannot_write_outside_ignored_assets(self):
        with TemporaryDirectory() as directory:
            output = Path(directory, "report.json")
            result = subprocess.run(
                [sys.executable, "-m", "worldmodel.ml.m2_acceptance", "--reference-readiness",
                 "--output", str(output)],
                capture_output=True, text=True, check=False,
            )
            self.assertFalse(output.exists())
        self.assertEqual(result.returncode, 2)
        self.assertIn("assets", result.stderr)

    def test_report_path_cannot_replace_the_exam_manifest(self):
        from worldmodel.ml import m2_acceptance

        with TemporaryDirectory() as directory:
            assets = Path(directory).resolve()
            manifest = assets / "exam.json"
            manifest.write_bytes(b"original")
            args = ["m2_acceptance", "--manifest", str(manifest), "--output", str(manifest)]
            with patch.object(m2_acceptance, "_ASSET_ROOT", assets), patch.object(
                m2_acceptance, "reference_readiness", return_value={"status": "pending"},
            ), patch.object(sys, "argv", args), redirect_stderr(StringIO()):
                with self.assertRaises(SystemExit) as error:
                    m2_acceptance.main()
                self.assertEqual(error.exception.code, 2)
            self.assertEqual(manifest.read_bytes(), b"original")

    def test_writing_report_does_not_change_linked_input_contents(self):
        from worldmodel.ml import m2_acceptance

        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            external = root / "existing.json"
            external.write_bytes(b"original")
            assets = root / "assets"
            assets.mkdir()
            report = assets / "report.json"
            report.hardlink_to(external)
            args = ["m2_acceptance", "--output", str(report)]
            with patch.object(m2_acceptance, "_ASSET_ROOT", assets), patch.object(
                m2_acceptance, "reference_readiness", return_value={"status": "pending"},
            ), patch.object(sys, "argv", args), redirect_stdout(StringIO()):
                self.assertEqual(m2_acceptance.main(), 2)
            self.assertEqual(external.read_bytes(), b"original")
            self.assertEqual(json.loads(report.read_bytes()), {"status": "pending"})

    def test_candidate_progress_keeps_stdout_machine_readable(self):
        from worldmodel.ml import m2_acceptance, m2_candidate_acceptance

        def verify(weights, _manifest, *, progress):
            self.assertEqual(tuple(weights), ("G",))
            progress("开始 M2 替换复验")
            return {"status": "passed"}

        stdout, stderr = StringIO(), StringIO()
        args = ["m2_acceptance", "--weights", "unused", "--replace-through", "G"]
        with patch.object(m2_candidate_acceptance, "grade_cluster_replacement", side_effect=verify), \
                patch.object(sys, "argv", args), redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(m2_acceptance.main(), 0)
        self.assertEqual(json.loads(stdout.getvalue()), {"status": "passed"})
        self.assertIn("开始 M2 替换复验", stderr.getvalue())

    def test_six_cluster_acceptance_can_run_on_the_real_world_clock(self):
        from worldmodel.ml import m2_acceptance, m2_candidate_acceptance

        def verify(weights, dataset, _manifest, *, realtime, progress):
            self.assertEqual((weights, dataset), (Path('weights'), Path('dataset')))
            self.assertTrue(realtime)
            progress('开始真实时钟热区测量')
            return {'status': 'passed'}

        stdout, stderr = StringIO(), StringIO()
        args = ['m2_acceptance', '--weights', 'weights', '--dataset', 'dataset', '--realtime']
        with patch.object(m2_candidate_acceptance, 'evaluate_candidate', side_effect=verify), \
                patch.object(sys, 'argv', args), redirect_stdout(stdout), redirect_stderr(stderr):
            self.assertEqual(m2_acceptance.main(), 0)
        self.assertEqual(json.loads(stdout.getvalue()), {'status': 'passed'})
        self.assertIn('开始真实时钟热区测量', stderr.getvalue())

    def test_prior_manifest_is_accepted_only_for_unchanged_cluster_shards(self):
        from worldmodel.ml.m2_candidate_acceptance import _unchanged_training_clusters
        from worldmodel.ml.m2_dataset import _recipes

        recipes = _recipes(("G", "C"), expanded=True)
        sources = {path: "same" for recipe in recipes.values() for path in recipe.sources}
        schemas = {cluster: {"recipe": recipe.id} for cluster, recipe in recipes.items()}
        original = {"scope": "production", "reference": {"lock": "same"}, "schemas": schemas,
                    "sources": sources,
                    "shards": [{"cluster": "G", "sha256": "g"}, {"cluster": "C", "sha256": "c"}]}
        updated = {**original, "shards": [{"cluster": "G", "sha256": "g"}, {"cluster": "C", "sha256": "new"}]}
        self.assertEqual(_unchanged_training_clusters(original, updated), {"G"})
        self.assertEqual(_unchanged_training_clusters(original, {**updated, "reference": {"lock": "new"}}), set())
        changed = {**updated, "sources": sources | {recipes["G"].sources[0]: "new"}}
        self.assertEqual(_unchanged_training_clusters(original, changed), set())


if __name__ == "__main__":
    unittest.main()
