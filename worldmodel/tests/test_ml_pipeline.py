import unittest
from unittest.mock import patch

from worldmodel.exams.generator import iter_samples
from worldmodel.exams.seeds import SeedPool


class FormalSamplingTests(unittest.TestCase):
    def test_critical_cases_have_opposite_outcomes_and_rollout_windows(self):
        for pool in (SeedPool.TRAINING, SeedPool.DEVELOPMENT):
            rows = dict(
                ((row["threshold"], row["threshold_side"]), row)
                for row in iter_samples(pool, "Causal-MoE-F", count=1, profile="training")
                if "threshold" in row and len(row["frames"]) >= 12
            )
            for side, above in (("below", False), ("above", True)):
                for threshold in ("ignition", "extinction", "wet_heat", "ice_load"):
                    with self.subTest(pool=pool, threshold=threshold, side=side):
                        frame = rows[threshold, side]["frames"][0]
                        entities = {entity["id"]: entity for entity in frame["stages"][2]["state"]["entities"]}
                        if threshold == "ice_load":
                            self.assertEqual(any(e["kind"] == "ice_break" for e in frame["events"]), above)
                        elif threshold == "wet_heat":
                            self.assertEqual(entities["threshold_target"]["wetness"] == 0, above)
                        else:
                            self.assertEqual(entities["ignition_target"]["burning"], above)


class EvaluationTests(unittest.TestCase):
    def test_candidate_is_injected_and_timed_and_regressions_are_reported(self):
        from worldmodel.ml.eval_suite import evaluate

        worlds = []

        def candidate(world, context):
            worlds.append(world)

        def grade(groups, *, stages, time_skip, generator):
            use_candidate = stages is not None
            if use_candidate:
                stages[2]("world", None)
            return {"groups": [{"id": 4, "cases": [{
                "id": "fire", "checks": [{
                    "metric": "ignites", "passed": not use_candidate, "critical": True,
                }, {"metric": "ignites", "passed": True, "critical": False}],
            }]}]}

        with patch("worldmodel.ml.eval_suite.grade_exam", side_effect=grade) as grader:
            result = evaluate({"C": candidate}, compare_reference=True)
        self.assertEqual(worlds, ["world"])
        self.assertEqual(grader.call_args.args[0], set(range(1, 8)))
        self.assertEqual(result["latency"]["C"]["count"], 1)
        self.assertEqual(result["changes"], [
            {"case": "fire", "metric": "ignites", "check_index": 0,
             "reference_passed": True, "candidate_passed": False},
        ])
        self.assertEqual(result["candidate"]["checks_total"], 2)
        self.assertEqual(result["candidate"]["checks_passed"], 1)

    def test_reports_a_candidate_that_no_selected_case_exercised(self):
        from worldmodel.ml.eval_suite import evaluate

        with patch("worldmodel.ml.eval_suite.grade_exam", return_value={"groups": []}):
            report = evaluate({"T": lambda *args: None}, groups={1})
        self.assertEqual(report["unexercised_backends"], ["T"])
        self.assertIsNone(report["latency"]["T"]["p99_ms"])


class DatasetTests(unittest.TestCase):
    def test_reader_rejects_duplicate_manifests_and_leaked_layouts(self):
        from pathlib import Path
        from worldmodel.ml.datasets import AuditedDataset

        first, second = Path("first/manifest.json"), Path("second/manifest.json")
        training = {"id": "one", "split": "training", "seed": 1, "layout_family": "family"}
        development = {"id": "two", "split": "development", "seed": (1 << 61) + 2,
                       "layout_family": "family"}
        manifest = {"profile": "training", "shards": []}
        with patch("worldmodel.ml.datasets.read_manifest", return_value=manifest):
            with self.assertRaisesRegex(ValueError, "重复"):
                AuditedDataset([first, first])
            with patch("worldmodel.ml.datasets.verified_manifest_rows", side_effect=[
                iter([training]), iter([development]),
            ]), self.assertRaisesRegex(ValueError, "布局族有交集"):
                AuditedDataset([first, second])

    def test_critical_weights_are_fit_only_on_selected_training_rows(self):
        from worldmodel.ml.datasets import critical_weight

        self.assertEqual(critical_weight({"threshold": "ice_load", "threshold_side": "above"}), 4.)
        self.assertEqual(critical_weight({"threshold": "ice_load", "threshold_side": "below"}), 4.)
        self.assertEqual(critical_weight({"scenario": "frost"}), 1.)

    def test_legacy_formal_manifest_has_to_include_the_new_threshold_rollouts(self):
        from pathlib import Path
        from worldmodel.ml.datasets import AuditedDataset

        rows = [
            {"id": "one", "split": "training", "seed": 1, "layout_family": "old-dry-field"},
            {"id": "two", "split": "development", "seed": (1 << 61) + 2, "layout_family": "old-wet-field"},
        ]
        manifest = {"profile": "training", "shards": []}
        with patch("worldmodel.ml.datasets.read_manifest", return_value=manifest):
            with patch("worldmodel.ml.datasets.verified_manifest_rows", return_value=iter(rows)):
                with self.assertRaisesRegex(ValueError, "缺少.*临界"):
                    AuditedDataset([Path("old/manifest.json")])
