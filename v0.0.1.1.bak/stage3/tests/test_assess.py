from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stage2.layouts import generate_layout


def case(case_id, group, seed):
    return {"id": case_id, "group": group, "seed": seed, "backup_seeds": [seed + 1, seed + 2],
            "genesis": {"rain": {"pine_valley": 0.4}}}


def exam(cases, groups):
    return {"version": "synthetic-exam", "scoring_version": "synthetic-scoring", "cases": cases, "groups": groups}


class FakeGenesis:
    def __init__(self, layout, candidates, unconditioned):
        self.layout = layout
        self.candidates = candidates
        self.unconditioned = unconditioned
        self.seeds = []

    def make_candidate(self, seed, kind):
        if kind == "error":
            raise ValueError("模型没有生成候选")
        result = deepcopy(self.layout)
        result["seed"] = seed
        if kind == "wrong_seed":
            result["seed"] = -1
        if kind == "wrong_rain":
            result["weather"]["pine_valley"]["rain"] = 0.2
        if kind == "blocked":
            result["terrain"]["surfaces"] = [["blocked"] * len(row) for row in result["terrain"]["surfaces"]]
        return result

    def generate(self, conditions, seed):
        self.seeds.append(seed)
        self.assert_conditions(conditions)
        return self.make_candidate(seed, self.candidates[seed])

    def prior(self, conditions, seeds):
        self.assert_conditions(conditions[0])
        return [self.make_candidate(seed, self.unconditioned[seed]) for seed in seeds]

    @staticmethod
    def assert_conditions(conditions):
        if conditions != {"rain": {"pine_valley": 0.4}}:
            raise AssertionError(conditions)


def decode_unconditioned(prediction, conditions, *, seed, spatial_constraints):
    if conditions or spatial_constraints or seed != prediction["seed"]:
        raise AssertionError("原始对照须关闭显式条件，并保留原种子")
    return prediction


class AssessmentTests(unittest.TestCase):
    def setUp(self):
        self.layout = generate_layout("assessment-unit", 42, {"rain": {"pine_valley": 0.4}})
        raw_decoder = patch("stage3.assess.decode_world", side_effect=decode_unconditioned)
        raw_decoder.start()
        self.addCleanup(raw_decoder.stop)

    def test_static_denominators_keep_failure_despite_backup_recovery(self):
        from stage3.assess import assess_cases

        checked_exam = exam([case("a-1", "a", 10), case("a-2", "a", 20), case("b-1", "b", 30)],
                            {"a": {"total": 2, "minimum": 2}, "b": {"total": 1, "minimum": 1}})
        model = FakeGenesis(self.layout, {10: "ok", 20: "wrong_rain", 21: "wrong_seed", 22: "ok",
                                         30: "error", 31: "ok"},
                            {10: "blocked", 20: "wrong_rain", 30: "error"})
        submissions = {}
        report = assess_cases(model, checked_exam, submissions=submissions)

        self.assertEqual(report["scope"], "g_only")
        self.assertNotIn("passed", report)
        self.assertFalse(report["static_thresholds_met"])
        self.assertEqual(report["totals"]["reported"], 3)
        self.assertEqual(report["totals"]["missing"], 0)
        self.assertEqual(report["totals"]["first_legal"], 1)
        self.assertEqual(report["totals"]["first_connected"], 2)
        self.assertEqual(report["totals"]["raw_first_connected"], 1)
        self.assertEqual(report["totals"]["raw_first_legal"], 0)
        self.assertEqual(report["totals"]["resampled_legal"], 2)
        group = report["groups"]["a"]
        self.assertEqual((group["total"], group["minimum"], group["first_legal"], group["resampled_legal"]), (2, 2, 1, 1))
        self.assertEqual(model.seeds, [10, 20, 21, 22, 30, 31])
        first, mixed, error = report["cases"]
        self.assertEqual(first["id"], "a-1")
        self.assertTrue(first["first"]["legal"])
        self.assertEqual(first["backups"], [])
        self.assertIn("区域不连通", first["raw_first"]["errors"][0])
        self.assertIn("pine_valley.rain", mixed["first"]["errors"][0])
        self.assertEqual(mixed["recovery_seed"], 22)
        self.assertEqual([attempt["seed"] for attempt in mixed["backups"]], [21, 22])
        self.assertIn("创世种子", mixed["backups"][0]["errors"][0])
        self.assertTrue(mixed["backups"][1]["legal"])
        self.assertIn("模型没有生成候选", error["first"]["errors"][0])
        self.assertIn("模型没有生成候选", error["raw_first"]["errors"][0])
        self.assertIsNone(submissions["b-1"]["g_candidate"])
        self.assertEqual([candidate["seed"] for candidate in submissions["a-2"]["g_retries"]], [-1, 22])

    def test_missing_case_prevents_static_acceptance_even_above_minimum(self):
        from stage3.assess import assess_cases

        checked_exam = exam([case("a-1", "a", 10)], {"a": {"total": 2, "minimum": 1}})
        report = assess_cases(FakeGenesis(self.layout, {10: "ok"}, {10: "ok"}), checked_exam)

        self.assertEqual(report["totals"]["missing"], 1)
        self.assertFalse(report["static_thresholds_met"])

    def test_static_line_allows_frozen_margin_and_reports_exhausted_backups(self):
        from stage3.assess import assess_cases

        checked_exam = exam([case("a-1", "a", 10), case("a-2", "a", 20)], {"a": {"total": 2, "minimum": 1}})
        model = FakeGenesis(self.layout, {10: "ok", 20: "wrong_rain", 21: "error", 22: "wrong_seed"},
                            {10: "ok", 20: "wrong_rain"})
        report = assess_cases(model, checked_exam)

        self.assertTrue(report["static_thresholds_met"])
        self.assertEqual(report["totals"]["first_illegal_with_retries"], 1)
        self.assertEqual(report["totals"]["backup_attempts"], 2)
        self.assertEqual(report["totals"]["unrecovered"], 1)
        failed = report["cases"][1]
        self.assertIsNone(failed["recovery_seed"])
        self.assertTrue(all(not attempt["legal"] for attempt in failed["backups"]))

    def test_cli_reloads_weights_and_writes_report_and_raw_submissions(self):
        from stage3.assess import main

        checked_exam = exam([case("a-1", "a", 10)], {"a": {"total": 1, "minimum": 1}})
        model = FakeGenesis(self.layout, {10: "ok"}, {10: "ok"})
        with TemporaryDirectory() as folder:
            weights = Path(folder) / "test.safetensors"
            output = Path(folder) / "g-assessment.json"
            submissions = Path(folder) / "g-submissions.json"
            weights.write_bytes(b"test-weight-bytes")
            with patch("stage3.assess.load_exam", return_value=checked_exam), patch(
                "stage3.assess.GenesisG.load", return_value=model
            ) as reload_model:
                status = main([str(weights), str(output), "--submissions", str(submissions)])
            self.assertEqual(status, 0)
            reload_model.assert_called_once_with(weights)
            report = json.loads(output.read_text(encoding="utf-8"))
            submission = json.loads(submissions.read_text(encoding="utf-8"))
            self.assertTrue(report["static_thresholds_met"])
            self.assertEqual(report["exam_version"], "synthetic-exam")
            self.assertRegex(report["exam_sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(report["weights_sha256"], hashlib.sha256(b"test-weight-bytes").hexdigest())
            self.assertEqual(submission["a-1"]["g_candidate"]["seed"], 10)
            self.assertEqual(submission["a-1"]["g_retries"], [])
