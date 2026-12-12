import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from worldmodel.exams import m2_grader
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.runtime.service import SimulationService


class M2GraderTests(unittest.TestCase):
    def test_draft_executes_both_papers_and_covers_every_rule(self):
        from worldmodel.exams.m2_grader import grade_exam

        report = grade_exam(draft=True)
        self.assertEqual(report["status"], "draft")
        self.assertTrue(report["coverage"]["complete"])
        self.assertEqual(report["coverage"]["required"], 132)
        self.assertEqual(report["coverage"]["covered"], 132)
        self.assertEqual(report["coverage"]["missing"], [])
        self.assertEqual(report["coverage"]["partial"], [])
        self.assertEqual([paper["id"] for paper in report["papers"]], ["A", "B"])
        self.assertTrue(all(paper["checks_passed"] for paper in report["papers"]), report)
        checks = {check["metric"]: check["actual"] for paper in report["papers"]
                  for case in paper["cases"] for check in case["checks"]}
        self.assertEqual(checks["spirit_peak"], 1)
        self.assertEqual(checks["spirit_outside"], 0.2)
        self.assertEqual(checks["migration_clock"], 14401)
        self.assertTrue(checks["migration_streaming_verified"])
        self.assertEqual(checks["milestone_tick"], 1)
        self.assertEqual(checks["balanced_fire_remaining"], 0)
        self.assertGreater(checks["weak_fire_remaining"], 0)
        self.assertLess(checks["blue_flame_cold_flux"], 0)
        self.assertGreater(checks["blue_flame_erosion"], 0)
        self.assertEqual(checks["bane_demonic_removed"], .4)
        self.assertEqual(checks["leader_after_death"], True)
        self.assertEqual(checks["array_blades"], 72)
        self.assertEqual(checks["array_after_damage"], 71)
        self.assertEqual(checks["broken_formation_feedback"], 10)
        self.assertEqual(checks["moon_bottle_shielded_drops"], 0)
        self.assertEqual(checks["green_liquid_mature_progress"], 1)
        self.assertEqual(checks["spirit_open_find_target"], True)
        self.assertEqual(checks["spirit_screened_find_target"], False)
        self.assertEqual(checks["blood_trial_open_tick"], 2)
        self.assertEqual(checks["blood_trial_close_tick"], 5)

    def test_grader_marks_mutated_service_responses_wrong(self):
        from worldmodel.exams.m2_grader import grade_exam

        class FlatSpiritService(SimulationService):
            def query(self, request):
                response = super().query(request)
                if request["op"] == "m2_environment":
                    for sample in response["field"]:
                        sample["spirit"] = 0
                return response

        manifest = json.loads(m2_grader.MANIFEST_PATH.read_bytes())
        for paper in manifest["papers"]:
            paper["cases"] = paper["cases"][:1]
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            path.write_text(json.dumps(manifest), encoding="utf-8")
            report = grade_exam({"A"}, draft=True, manifest_path=path, service_factory=FlatSpiritService)
        self.assertFalse(report["papers"][0]["checks_passed"])
        checks = [check for case in report["papers"][0]["cases"] for check in case["checks"]]
        peak = next(check for check in checks if check["metric"] == "spirit_peak")
        self.assertEqual(peak["actual"], 0)
        self.assertFalse(peak["passed"])

    def test_grader_rejects_service_that_starts_under_wrong_seed(self):
        from worldmodel.exams.m2_cases import run_case

        class WrongSeedService(SimulationService):
            def start(self, request):
                super().start({**request, "seed": 1})

        case = m2_grader.load_manifest(draft=True)["papers"][0]["cases"][0]
        with self.assertRaisesRegex(ValueError, "种子"):
            run_case(case, service_factory=WrongSeedService)

    def test_missing_lock_refuses_official_mode_and_coverage_refuses_lock_creation(self):
        from worldmodel.exams.m2_grader import MANIFEST_PATH, freeze_exam, grade_exam

        with TemporaryDirectory() as directory:
            manifest = Path(directory, "manifest.json")
            data = json.loads(MANIFEST_PATH.read_bytes())
            paper_b = next(paper for paper in data['papers'] if paper['id'] == 'B')
            paper_b['cases'] = [case for case in paper_b['cases'] if case['id'] != 'B-583']
            manifest.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                grade_exam(manifest_path=manifest)
            with self.assertRaisesRegex(ValueError, "覆盖"):
                freeze_exam(manifest_path=manifest)
            self.assertEqual([path.name for path in manifest.parent.iterdir()], ["manifest.json"])

    def test_official_mode_rejects_modified_locked_manifest_before_running_cases(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            raw = m2_grader.MANIFEST_PATH.read_bytes()
            lock = {"schema_version": 1, "inputs": m2_grader._input_hashes(raw)}
            path.with_suffix(".lock.json").write_text(json.dumps(lock), encoding="utf-8")
            path.write_bytes(raw + b" ")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                m2_grader.load_manifest(path)

    def test_reference_failure_blocks_freeze_and_official_pass(self):
        data = json.loads(m2_grader.MANIFEST_PATH.read_bytes())
        data["papers"][0]["cases"] = data["papers"][0]["cases"][:1]
        data["papers"][1]["cases"] = data["papers"][1]["cases"][1:2]
        # 缩小规则表以独立触发正式门槛。实际运行时仍读取规格书全表。
        rules = {"A": {"R01-10"}, "B": {"R13-12"}}
        a, b = (paper["cases"][0] for paper in data["papers"])
        a["checks"] = [check for check in a["checks"] if check["rule"] in rules["A"]]
        a["inputs"]["start"]["m2_field"]["sources"][0]["strength"] = .1
        b["checks"] = [check for check in b["checks"] if check["rule"] in rules["B"]]
        m1_report = {"offline_complete": True, "offline_status": "passed", "offline_cases": 28,
                     "passed_cases": 28, "critical_errors": 0}
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            path.write_text(json.dumps(data), encoding="utf-8")
            lock = path.with_suffix(".lock.json")
            with patch.object(m2_grader, "_rules_by_paper", return_value=rules), patch.object(
                m2_grader.m1_grader, "grade_exam", return_value=m1_report,
            ):
                with self.assertRaisesRegex(ValueError, "参考模拟器未满分"):
                    m2_grader.freeze_exam(manifest_path=path)
                self.assertFalse(lock.exists())
                locked = {"schema_version": 1, "inputs": m2_grader._input_hashes(path.read_bytes())}
                lock.write_text(json.dumps(locked), encoding="utf-8")
                official = m2_grader.grade_exam(manifest_path=path)
                self.assertEqual(official["status"], "reference_failed")
                self.assertFalse(official["checks_passed"])
                self.assertFalse(official["papers"][0]["checks_passed"])

    def test_passing_observation_cannot_be_relabelled_as_complete_untested_rule(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            data = json.loads(m2_grader.MANIFEST_PATH.read_bytes())
            data["papers"][0]["cases"][0]["checks"][0]["rule"] = "R01-11"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "R01-11"):
                m2_grader.load_manifest(path, draft=True)

    def test_missing_required_counterexample_leaves_a_rule_partially_covered(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            data = json.loads(m2_grader.MANIFEST_PATH.read_bytes())
            spirit_eye = data["papers"][0]["cases"][0]
            spirit_eye["checks"] = [check for check in spirit_eye["checks"] if check["metric"] != "spirit_outside"]
            path.write_text(json.dumps(data), encoding="utf-8")
            _, coverage = m2_grader._read_manifest(path.read_bytes())
            self.assertIn("R01-10", coverage["missing"])
            self.assertIn("R01-10", coverage["partial"])

    def test_shortened_migration_without_timing_check_cannot_claim_full_coverage(self):
        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            data = json.loads(m2_grader.MANIFEST_PATH.read_bytes())
            migration = next(case for case in data["papers"][0]["cases"]
                             if case["scenario"] == "identity_migration")
            migration["inputs"]["ticks"] = [3, 5, 7, 9]
            migration["checks"] = [check for check in migration["checks"] if check["metric"] != "migration_clock"]
            path.write_text(json.dumps(data), encoding="utf-8")
            _, coverage = m2_grader._read_manifest(path.read_bytes())
            self.assertIn("R11-05", coverage["missing"])

    def test_a_check_cannot_claim_a_rule_belonging_to_the_other_paper(self):
        from worldmodel.exams.m2_grader import MANIFEST_PATH, grade_exam

        with TemporaryDirectory() as directory:
            path = Path(directory, "manifest.json")
            data = json.loads(MANIFEST_PATH.read_bytes())
            data["papers"][0]["cases"][0]["checks"][0]["rule"] = "R13-12"
            path.write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "R13-12"):
                grade_exam(draft=True, manifest_path=path)

    def test_seed_pools_fit_the_service_and_cannot_reuse_m1_seeds(self):
        from worldmodel.exams.m2_grader import m2_seed_for

        m1_max = max(seed_for(pool, 2**61 - 1) for pool in SeedPool)
        m2_seeds = [m2_seed_for(split, 2**59 - 1)
                    for split in ("training", "development", "frozen")]
        self.assertEqual(len(set(m2_seeds)), 3)
        self.assertTrue(all(m1_max < seed < 2**63 for seed in m2_seeds))
        with self.assertRaises(ValueError):
            m2_seed_for("training", 2**59)

    def test_isolation_requires_both_dataset_splits_and_audits_layouts(self):
        from worldmodel.exams.m2_grader import audit_isolation, m2_seed_for

        training = {"split": "training", "seed": m2_seed_for("training", 0),
                    "layout_family": "m2-training-lava-bed"}
        development = {"split": "development", "seed": m2_seed_for("development", 0),
                       "layout_family": "m2-development-marsh-bank"}
        good = audit_isolation([training, development])
        self.assertEqual(good["seed_overlaps"], 0)
        self.assertEqual(good["layout_family_overlaps"], 0)
        with self.assertRaisesRegex(ValueError, "development"):
            audit_isolation([training])
        with self.assertRaisesRegex(ValueError, "布局族"):
            audit_isolation([training, dict(development, layout_family=training["layout_family"])])
        with self.assertRaisesRegex(ValueError, "种子"):
            audit_isolation([dict(training, seed=seed_for(SeedPool.TRAINING, 8)), development])
        with self.assertRaisesRegex(ValueError, "布局族"):
            audit_isolation([training, dict(development, layout_family="m2-spirit-eye-seam")])
        with self.assertRaisesRegex(ValueError, "布局族"):
            audit_isolation([training, development], m1_rows=[
                {"split": "training", "seed": 11, "layout_family": "m2-development-marsh-bank"},
            ])
