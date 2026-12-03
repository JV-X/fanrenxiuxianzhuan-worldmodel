import json
import re
import unittest
from unittest.mock import patch

from stage2.layouts import generate_layout
from stage4 import compare


def fixture():
    initial = generate_layout("combat-compare-unit", 4)
    initial["entities"] = {key: initial["entities"][key] for key in ("han-li", "fox-1")}
    initial["entities"]["han-li"].update(position=[0.0, 25.0, 0.0])
    initial["entities"]["fox-1"].update(position=[4.0, 25.0, 0.0], phase="casting", fire_effort=0.0)

    def cast(effort):
        return {"tick": 12, "kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": effort}

    return {"id": "demo-01</script>", "initial": initial, "duration_ticks": 240,
            "branches": {"stop": [], "light": [cast(0.4)], "heavy": [cast(0.95)]}}


def predict(model, initial, actions, ticks, *, hide_actions=False):
    active = actions[0] if actions and model == "trained" and not hide_actions else None
    events = []
    if active:
        strong = active["effort"] > 0.5
        target = "fox-1" if strong else "han-li"
        events.append({"kind": "spell_hit", "tick": 12, "entity_ids": ["han-li", target],
                       "details": {"target": target, "damage": 0.3 if strong else 0.1, "interrupted": strong}})
    snapshots = []
    for tick in range(ticks + 1):
        entities = {key: item.copy() for key, item in initial["entities"].items()}
        if active and tick >= 12:
            entities["fox-1"].update(injury=0.32 * active["effort"], phase="recovering")
        snapshots.append({"tick": tick, "entities": entities})
    return {"events": events, "snapshots": snapshots}


class CompareTests(unittest.TestCase):
    def report(self, **kwargs):
        with patch.object(compare, "_roll_out", side_effect=predict):
            return compare.evaluate("trained", [fixture()], untrained="untrained", **kwargs)

    def test_scoring_separates_hit_target_interrupt_and_action_controls(self):
        report = self.report()
        self.assertEqual(report["check_ticks"], [24, 120, 240])
        self.assertEqual(report["summary"]["trained"]["hit_targets"], {"matches": 2, "total": 3})
        self.assertEqual(report["summary"]["trained"]["interruptions"], {"matches": 3, "total": 3})
        for source in ("untrained", "masked"):
            self.assertEqual(report["summary"][source]["hit_targets"], {"matches": 1, "total": 3})
            self.assertEqual(report["summary"][source]["interruptions"], {"matches": 2, "total": 3})
        branch = report["cases"][0]["branches"]["light"]
        hit = next(event for event in branch["reference"]["events"] if event["kind"] == "spell_hit")
        self.assertEqual((hit["tick"], hit["details"]["target"]), (12, "fox-1"))
        self.assertFalse(hit["details"]["interrupted"])
        self.assertAlmostEqual(
            branch["metrics"]["trained"]["checkpoints"]["24"]["fox-1"]["injury_error"], 0.005958
        )
        self.assertGreater(branch["metrics"]["untrained"]["checkpoints"]["24"]["fox-1"]["injury_error"], 0.1)

    def test_cast_metrics_use_their_own_denominators_and_reference_misses(self):
        case = fixture()
        case["branches"]["miss"] = [{**case["branches"]["light"][0], "direction": [0.0, 0.0, 1.0]}]
        with patch.object(compare, "_roll_out", side_effect=predict):
            report = compare.evaluate("trained", [case], untrained="untrained")
        self.assertEqual(report.get("reference_miss_count"), 1)
        trained = report["summary"]["trained"]
        self.assertEqual(trained["hit_targets"], {"matches": 2, "total": 4})
        self.assertEqual(trained["cast_branches"]["hit_targets"], {"matches": 1, "total": 3})
        self.assertEqual(trained["cast_branches"]["hit_and_interrupt"], {"matches": 1, "total": 3})
        self.assertEqual(trained["interruptions_on_reference_hits"], {"matches": 1, "total": 2})
        self.assertEqual(trained["first_hit_damage"], {"mae": 0.004, "max_error": 0.004, "total": 1})
        untrained = report["summary"]["untrained"]
        self.assertEqual(untrained["interruptions_on_reference_hits"], {"matches": 0, "total": 2})
        self.assertEqual(untrained["first_hit_damage"], {"mae": None, "max_error": None, "total": 0})

    def test_branches_keep_same_prefix_and_reveal_injury_direction(self):
        case = self.report()["cases"][0]
        for source in ("reference", "trained", "untrained", "masked"):
            self.assertTrue(case["branch_comparison"][source]["pre_action_consistent"])
            self.assertTrue(case["branch_comparison"][source]["initial_matches_reference"])
        self.assertEqual(case["masked_matches_stop"], {"stop": True, "light": True, "heavy": True})
        self.assertTrue(case["branch_comparison"]["trained"]["injury_direction"]["24"]["matches_reference"])
        self.assertFalse(case["branch_comparison"]["masked"]["injury_direction"]["24"]["matches_reference"])
        self.assertNotIn("last_states", case["branches"]["heavy"])
        last = self.report(include_last_state=True)["cases"][0]["branches"]["heavy"]["last_states"]
        self.assertEqual(last["trained"]["tick"], 240)
        self.assertAlmostEqual(last["trained"]["entities"]["fox-1"]["injury"], 0.304)

    def test_local_replay_embeds_parseable_data_and_escapes_script_end(self):
        report = self.report()
        replay = compare.render_html(report)
        embedded = re.search(r'<script type="application/json" id="replay-data">(.*?)</script>', replay, re.S)
        self.assertIsNotNone(embedded)
        self.assertEqual(json.loads(embedded.group(1)), report)

    def test_branch_checks_notice_when_a_future_action_changes_the_initial_frame(self):
        def leaking_model(model, initial, actions, ticks, *, hide_actions=False):
            result = predict(model, initial, actions, ticks, hide_actions=hide_actions)
            if actions:
                result["snapshots"][0]["entities"]["fox-1"]["injury"] = 0.2
            return result

        with patch.object(compare, "_roll_out", side_effect=leaking_model):
            case = compare.evaluate("trained", [fixture()], untrained="untrained")["cases"][0]
        self.assertFalse(case["branch_comparison"]["trained"]["pre_action_consistent"])
        self.assertFalse(case["branch_comparison"]["trained"]["initial_matches_reference"])
        self.assertEqual(case["masked_matches_stop"], {"stop": True, "light": False, "heavy": False})


if __name__ == "__main__":
    unittest.main()
