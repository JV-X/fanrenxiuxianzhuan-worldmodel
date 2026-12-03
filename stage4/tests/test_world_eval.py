from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from stage2.simulator import run


class WorldEvalTest(unittest.TestCase):
    def test_snapshot_and_event_comparisons_include_boundaries_and_missing_fields(self):
        from stage4.world_eval import score_branch

        case = {"group": "fire", "check_ticks": (24,), "duration_ticks": 24, "marks": ("han-li",)}
        entity = {"kind": "han_li", "position": [0, 0, 0], "injury": 0.2, "alive": True}
        frame = {"tick": 24, "world_id": "w", "terrain_id": "t", "terrain_version": "v",
                 "entities": {"han-li": entity}, "fire_streams": {}}
        reference = {
            "initial_state_id": "original", "snapshots": [{**frame, "tick": 0}, frame],
            "events": [{"tick": 1, "kind": "fire_contact", "entity_ids": ["han-li", "fox-1"],
                        "details": {"source": "fox-1", "target": "han-li", "stream_id": "fire-fox-1"}}],
        }
        actual = deepcopy(reference)
        actual["snapshots"][1]["entities"]["han-li"].update(position=[0, 0, 3], injury=0.3)
        actual["events"][0]["tick"] = 13
        self.assertTrue(score_branch(case, reference, actual)["passed"])

        del actual["snapshots"][1]["entities"]["han-li"]["injury"]
        actual["events"][0]["tick"] = 14
        result = score_branch(case, reference, actual)
        self.assertFalse(result["passed"])
        self.assertIn("entities.han-li.injury", {failure["field"] for failure in result["failures"]})
        self.assertEqual(result["first_failure"]["field"], "events.fire_contact.tick")
        self.assertEqual(result["first_failure"]["tick"], 1)

    def test_exclusive_event_requires_reference_tick_and_matching_state(self):
        from stage4.world_eval import score_branch

        case = {"group": "roles", "check_ticks": (2,), "duration_ticks": 2, "marks": ("zi-ling",)}
        frame = {"tick": 0, "world_id": "w", "terrain_id": "t", "terrain_version": "v",
                 "entities": {"zi-ling": {"kind": "zi_ling", "position": [0, 1, 0],
                                          "injury": 0, "alive": True, "veiled": True}}}
        frames = [{**deepcopy(frame), "tick": tick} for tick in range(3)]
        frames[1]["entities"]["zi-ling"]["veiled"] = False
        frames[2]["entities"]["zi-ling"]["veiled"] = False
        event = {"tick": 1, "kind": "veil_removed", "entity_ids": ["han-li", "zi-ling"],
                 "details": {"target_id": "zi-ling"}}
        reference = {"initial_state_id": "original", "snapshots": frames, "events": [event]}
        actual = deepcopy(reference)
        actual["events"][0]["tick"] = 2
        actual["snapshots"][1]["entities"]["zi-ling"]["veiled"] = True
        result = score_branch(case, reference, actual)
        self.assertEqual(result["first_failure"]["field"], "events.veil_removed.tick")
        self.assertTrue(result["first_failure"]["critical"])

        actual["events"][0]["tick"] = 1
        result = score_branch(case, reference, actual)
        self.assertEqual(result["first_failure"]["field"], "entities.zi-ling.veiled")
        self.assertTrue(result["first_failure"]["critical"])

    def test_long_revisit_detects_early_reentry_between_checkpoints(self):
        from stage4.world_eval import score_branch

        frame = {"world_id": "w", "terrain_id": "t", "terrain_version": "v",
                 "entities": {"fox-1": {"kind": "fire_fox", "position": [0, 1, 0],
                                         "injury": 0.2, "alive": True, "phase": "recovering"}}}
        case = {"group": "long", "duration_ticks": 28, "check_ticks": (2, 14, 26, 28),
                "marks": ("fox-1",), "offscreen_seconds": 1, "offscreen_start_tick": 2, "return_tick": 28}
        visibility = [{"tick": tick, "visible_ids": ["fox-1"] if tick in (0, 1, 28) else []}
                      for tick in range(29)]
        reference = {
            "initial_state_id": "original",
            "snapshots": [{**frame, **visibility[tick]} for tick in (0, 2, 14, 26, 28)],
            "events": [], "visibility": visibility,
        }
        actual = deepcopy(reference)
        actual["visibility"][4]["visible_ids"] = ["fox-1"]
        result = score_branch(case, reference, actual)
        self.assertFalse(result["passed"])
        self.assertEqual(result["first_failure"]["tick"], 4)
        self.assertEqual(result["first_failure"]["field"], "visible_ids")

    def test_veil_event_cannot_precede_actual_proximity(self):
        from stage4.world_cases import world_cases
        from stage4.world_eval import score_branch

        case = next(case for case in world_cases("dev", 1, seed=37) if case["group"] == "veil")
        reference = run(case["initial"], case["branches"]["near"], case["duration_ticks"])
        actual = deepcopy(reference)
        tick = next(event["tick"] for event in actual["events"] if event["kind"] == "veil_removed")
        actual["snapshots"][tick]["entities"]["han-li"]["position"][1] += 3
        verdict = score_branch(case, reference, actual)
        self.assertFalse(verdict["passed"])
        self.assertEqual(verdict["first_failure"]["field"], "events.veil_removed.first_near_tick")

    def test_fire_branches_report_divergence_and_auxiliary_baselines(self):
        from stage4.world_cases import world_cases
        from stage4.world_eval import evaluate_world, write_report

        case = next(case for case in world_cases("dev", 1, seed=37) if case["group"] == "fire")

        def offline_prediction(_model, initial, actions, ticks, *, keep_ticks, coarse, hide_actions):
            return run(initial, [] if hide_actions else actions, ticks, keep_ticks=keep_ticks)

        with patch("stage4.world_eval._roll_world", side_effect=offline_prediction):
            report = evaluate_world(object(), [case], untrained=object())
        selected = report["cases"][0]
        self.assertEqual(report["summary"]["fire"]["trained"]["passed"], 1)
        self.assertEqual(report["summary"]["fire"]["masked"]["passed"], 0)
        self.assertEqual(report["summary"]["fire"]["persisted"]["passed"], 0)
        self.assertEqual(report["summary"]["fire"]["shuffled"]["passed"], 0)
        self.assertTrue(selected["comparisons"]["trained"]["injury_order_matches"])
        self.assertFalse(selected["comparisons"]["masked"]["injury_order_matches"])
        through = selected["branches"]["through"]["traces"]["reference"]
        self.assertTrue(through["fire_streams"])
        self.assertTrue(through["fire_contacts"])
        self.assertTrue(through["beast_phases"])
        self.assertTrue(through["frames"])
        with TemporaryDirectory() as directory:
            write_report(report, Path(directory))
            self.assertGreater((Path(directory) / "comparison.html").stat().st_size, 0)
            self.assertGreater((Path(directory) / "evaluation.json").stat().st_size, 0)
