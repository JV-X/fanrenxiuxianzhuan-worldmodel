import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from stage2.layouts import generate_layout
from stage2.simulator import RULES_VERSION, fingerprint


def example_case(case_id="test", seed=501):
    return {
        "id": case_id, "group": "example", "profile": "custom", "layout_family": f"example-{seed}",
        "seed": seed, "backup_seeds": [seed + 1, seed + 2], "genesis": {}, "duration_ticks": 24,
        "check_ticks": [24], "branches": [{"id": "run", "variant": "run"}],
        "reference_rules_version": RULES_VERSION,
        "targets": {
            "exact": [["state", "alive"], ["state", "veiled"]],
            "critical": [["state", "alive"], ["state", "veiled"]],
            "scalar": [["state", "injury"]],
        },
    }


def example_exam(*cases):
    return {
        "version": "虚拟题", "scoring_version": "stage2-score-1", "reference_rules_version": RULES_VERSION,
        "tolerances": {"position_m": 3, "normalized": 0.1, "wind_mps": 1, "event_ticks": 12},
        "groups": {"example": {"total": len(cases), "minimum": len(cases)}}, "cases": list(cases),
    }


def initial(family, seed):
    return generate_layout(family, seed)


def trace(world, actions, ticks, *, alive=True, veiled=True, injury=0.5):
    return {
        "initial_state_id": fingerprint(world), "rules_version": RULES_VERSION, "actions": actions, "events": [],
        "snapshots": [
            {"tick": 0, "state": {"alive": True, "veiled": True, "injury": 0.5}},
            {"tick": ticks, "state": {"alive": alive, "veiled": veiled, "injury": injury}},
        ],
    }


class TestJointAssess(unittest.TestCase):
    def setUp(self):
        self.case = example_case()
        self.predictions = []
        self.references = []
        self.genesis = []

    def generate(self, conditions, seed):
        self.genesis.append(seed)
        return initial("g", seed)

    def formal_initial(self, case):
        return initial(case["layout_family"], case["seed"])

    def actions(self, case, world, variant):
        return [{"tick": 1, "kind": "wait", "entry": world["layout_family"]}]

    def reference(self, case, world):
        if not any(identity == fingerprint(world) for identity, _ in self.predictions):
            self.fail("本入口的预测须先于离线参考生成")
        self.references.append(fingerprint(world))
        return {"run": trace(world, self.actions(case, world, "run"), case["duration_ticks"])}

    def rollout(self, model, world, actions, ticks, *, keep_ticks):
        self.predictions.append((fingerprint(world), actions))
        return trace(world, actions, ticks)

    def run_exam(self, *cases, leakage_check=True, controls=None):
        from stage4 import joint_assess

        with (patch.object(joint_assess, "formal_initial", self.formal_initial),
              patch.object(joint_assess, "formal_actions", self.actions),
              patch.object(joint_assess, "reference_case", self.reference),
              patch.object(joint_assess, "audit_branch_outcomes", return_value=None)):
            return joint_assess.assess_cases(
                self, object(), example_exam(*cases), rollout=self.rollout, leakage_check=leakage_check,
                controls=controls,
            )

    def test_streams_each_case_with_its_own_two_entries_and_frozen_operations(self):
        first = self.case
        second = example_case("next", 701)
        initial_for_next = self.formal_initial

        def verify_streaming(case):
            if case == second:
                self.assertEqual(len(self.references), 2)
            return initial_for_next(case)

        self.formal_initial = verify_streaming
        result = self.run_exam(first, second)
        self.assertTrue(result["passed"])
        self.assertEqual(result["totals"], {"total": 2, "reported": 2, "missing": 0, "passed": 2})
        self.assertEqual(result["groups"]["example"]["passed"], 2)
        self.assertEqual(self.genesis, [501, 701])
        self.assertEqual(len(set(self.references)), 4)
        self.assertEqual([actions[0]["entry"] for _, actions in self.predictions], ["example-501", "g", "example-701", "g"])

    def test_keeps_frozen_threshold_and_records_each_critical_failure(self):
        def diverge(model, world, actions, ticks, *, keep_ticks):
            self.predictions.append((fingerprint(world), actions))
            values = {"alive": False, "veiled": False, "injury": 0.600001} if world["layout_family"] == "g" else {}
            return trace(world, actions, ticks, **values)

        self.rollout = diverge
        result = self.run_exam(self.case)
        score = result["cases"][0]
        self.assertFalse(result["passed"])
        self.assertEqual(result["critical_error_cases"], 1)
        self.assertEqual(score["first_failure"]["field"], "state.alive")
        self.assertEqual(score["first_critical_failure"]["entry"], "g")
        self.assertEqual({failure["field"] for failure in score["critical_failures"]}, {"state.alive", "state.veiled"})
        self.assertIsNone(score["entry_first_failures"]["simulator"])
        self.assertEqual(score["entry_first_failures"]["g"]["field"], "state.alive")

    def test_controls_share_the_frozen_references_and_keep_expected_actions(self):
        self.case["branches"].append({"id": "other", "variant": "other"})
        empty = object()
        observed = []

        def operations(case, world, variant):
            return [{"tick": 1, "kind": "wait", "variant": variant}]

        def reference(case, world):
            self.references.append(fingerprint(world))
            return {branch: {**trace(world, operations(case, world, branch), 24), "playback_starts": []}
                    for branch in ("run", "other")}

        def rollout(model, world, actions, ticks, *, keep_ticks, hide_actions=False):
            observed.append((model is empty, hide_actions, actions[0]["variant"]))
            return {**trace(world, actions, ticks, injury=0.8 if model is empty or hide_actions else 0.5),
                    "playback_starts": []}

        self.actions = operations
        self.reference = reference
        self.rollout = rollout
        report = self.run_exam(self.case, controls=empty)
        self.assertTrue(report["passed"])
        self.assertEqual(len(self.references), 2)
        self.assertEqual(observed[:8], [(False, False, "run"), (False, False, "other"),
                                       (True, False, "run"), (True, False, "other"),
                                       (False, True, "run"), (False, True, "other"),
                                       (False, False, "other"), (False, False, "run")])
        self.assertEqual(report["controls"], {
            "empty_weights": {"passed": 0, "total": 1}, "masked_actions": {"passed": 0, "total": 1},
            "shuffled_actions": {"passed": 1, "total": 1},
        })
        self.assertEqual([check["matched"] for check in report["cases"][0]["playback_checks"]], [True] * 4)

    def test_counts_successful_backup_without_replacing_failed_first_candidate(self):
        original = self.generate

        def fail_first(conditions, seed):
            if seed == self.case["seed"]:
                self.genesis.append(seed)
                return {"seed": seed}
            return original(conditions, seed)

        self.generate = fail_first
        result = self.run_exam(self.case)
        score = result["cases"][0]
        self.assertEqual(self.genesis, [501, 502])
        self.assertFalse(score["passed"])
        self.assertEqual(score["first_failure"]["field"], "g.legal")
        self.assertEqual(result["g_first_and_retry"]["resampled_legal"], 1)
        self.assertEqual(len(self.predictions), 1)

    def test_reference_geometry_in_g_is_reported_as_a_case_failure(self):
        original = self.reference

        def unavailable_geometry(case, world):
            if world["layout_family"] == "g":
                raise ValueError("无法安排虚拟航点")
            return original(case, world)

        self.reference = unavailable_geometry
        result = self.run_exam(self.case)
        score = result["cases"][0]
        self.assertFalse(score["passed"])
        self.assertEqual(score["first_failure"]["field"], "reference")
        self.assertEqual(score["first_failure"]["entry"], "g")
        self.assertEqual(score["first_failure"]["actual"], "无法安排虚拟航点")

    def test_g_action_geometry_failure_is_reported_without_running_that_branch(self):
        original = self.actions

        def unavailable_geometry(case, world, variant):
            if world["layout_family"] == "g":
                raise ValueError("虚拟初态没有合适的航点")
            return original(case, world, variant)

        self.actions = unavailable_geometry
        score = self.run_exam(self.case)["cases"][0]
        self.assertFalse(score["passed"])
        self.assertEqual(len(self.predictions), 1)
        self.assertEqual(len(self.references), 1)
        failure = score["first_failure"]
        self.assertEqual((failure["field"], failure["entry"], failure["branch"]), ("reference", "g", "run"))
        self.assertEqual(failure["actual"], "虚拟初态没有合适的航点")

    def test_leakage_verification_is_required_even_when_all_cases_pass(self):
        result = self.run_exam(self.case, leakage_check=False)
        self.assertTrue(result["cases"][0]["passed"])
        self.assertFalse(result["passed"])

    def test_cli_records_weights_and_frozen_versions_to_report(self):
        from stage4 import joint_assess

        with tempfile.TemporaryDirectory() as directory:
            g_path = Path(directory) / "g.safetensors"
            f_path = Path(directory) / "f.safetensors"
            output_path = Path(directory) / "output.json"
            g_path.write_bytes(b"g weights")
            f_path.write_bytes(b"f weights")
            dependencies = {
                "stage3.model": SimpleNamespace(GenesisG=SimpleNamespace(load={g_path: self}.__getitem__)),
                "stage4.world_model": SimpleNamespace(WorldF=SimpleNamespace(load={f_path: object()}.__getitem__)),
                "stage4.world_runtime": SimpleNamespace(roll_world=self.rollout),
            }
            with (patch.dict(sys.modules, dependencies),
                  patch.object(joint_assess, "load_exam", return_value=example_exam(self.case)),
                  patch.object(joint_assess, "formal_initial", self.formal_initial),
                  patch.object(joint_assess, "formal_actions", self.actions),
                  patch.object(joint_assess, "reference_case", self.reference),
                  patch.object(joint_assess, "audit_branch_outcomes", return_value=None),
                  self.assertRaises(SystemExit) as raised):
                joint_assess.main([str(g_path), str(f_path), "--output", str(output_path), "--leakage-check-passed"])

            result = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(raised.exception.code, 0)
            self.assertEqual(result["exam_sha256"], joint_assess.EXAM_SHA256)
            self.assertEqual(result["reference_rules_version"], RULES_VERSION)
            self.assertEqual(result["weights"], {
                "g": {"path": str(g_path), "sha256": hashlib.sha256(b"g weights").hexdigest()},
                "f": {"path": str(f_path), "sha256": hashlib.sha256(b"f weights").hexdigest()},
            })

    def test_missing_weight_reports_which_model_cannot_load(self):
        from stage4.joint_assess import main

        with tempfile.TemporaryDirectory() as directory:
            g_weights = Path(directory) / "g.safetensors"
            f_weights = Path(directory) / "f.safetensors"
            for model, path in [("G", g_weights), ("F", f_weights)]:
                error = io.StringIO()
                with self.assertRaises(SystemExit) as raised, contextlib.redirect_stderr(error):
                    main([str(g_weights), str(f_weights)])
                self.assertEqual(raised.exception.code, 2)
                self.assertIn(f"缺少 {model} 权重", error.getvalue())
                self.assertIn(str(path), error.getvalue())
                path.touch()
