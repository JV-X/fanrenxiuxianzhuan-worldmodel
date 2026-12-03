from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from stage2.simulator import run
from stage4.combat import combat_cases
from stage4.world_model import WorldF
from stage4.world_runtime import roll_world


WEIGHTS = Path(__file__).parents[1] / "results" / "world" / "world_f.json"


class WorldRuntimeIntegrationTests(unittest.TestCase):
    def test_missing_and_incompatible_weights_report_clear_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.json"
            with self.assertRaisesRegex(FileNotFoundError, "完整世界 F"):
                WorldF.load(path)
            path.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "协议不匹配"):
                WorldF.load(path)

    def test_reloaded_world_uses_hit_for_conditional_weather_without_teacher(self):
        case = next(combat_cases("demo", 1, 8))
        model = WorldF.load(WEIGHTS)
        request = {"tick": 1, "kind": "language_request", "request_id": 1, "template": [
            {"kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": 0.95},
            {"kind": "wait_for_hit", "spell": "sword_qi", "target": "fox-1", "cast_index": 0},
            {"kind": "set_weather", "scope": "global", "goal": "rain"},
        ]}
        expected = run(case["initial"], [request], 5)
        with patch("stage2.simulator.run", side_effect=AssertionError("调用了教师")), \
                patch("stage2.actions._cast", side_effect=AssertionError("借用了教师施法")), \
                patch("stage2.weather.update_weather", side_effect=AssertionError("借用了教师天气")):
            actual = roll_world(model, case["initial"], [request], 5)
        meaningful = {"spell_hit", "spell_miss", "weather_set"}
        events = lambda record: [(row["kind"], row["tick"]) for row in record["events"] if row["kind"] in meaningful]
        self.assertEqual(events(expected), [("spell_hit", 1), ("weather_set", 2)])
        self.assertEqual(events(actual), events(expected))
        self.assertGreater(actual["snapshots"][-1]["weather"]["pine_valley"]["rain"], 0)

    def test_loaded_model_preserves_summon_rejections_and_missing_target_arrival(self):
        initial = next(combat_cases("demo", 1, 8))["initial"]
        model = WorldF.load(WEIGHTS)
        for target, caster_alive, target_alive, expected_kind, reason in (
            ("zi-ling", False, True, "summon_rejected", "unknown_target"),
            ("mo-jiao", False, True, "summon_rejected", "no_caster"),
            ("mo-jiao", False, False, "summon_rejected", "dead"),
            ("mo-jiao", True, None, "summon_arrival", None),
        ):
            with self.subTest(target=target, caster_alive=caster_alive, target_alive=target_alive):
                world = deepcopy(initial)
                if not caster_alive:
                    world["entities"]["han-li"].update(alive=False, phase="dead", injury=1.0)
                if target_alive is None:
                    del world["entities"][target]
                elif not target_alive:
                    world["entities"][target].update(alive=False, phase="dead", injury=1.0)
                actions = [{"tick": 1, "kind": "summon", "target": target}]
                reference = run(world, actions, 1)
                actual = roll_world(model, world, actions, 1)
                expected = [event for event in reference["events"] if event["kind"].startswith("summon_")]
                observed = [event for event in actual["events"] if event["kind"].startswith("summon_")]
                self.assertEqual([(event["kind"], event["details"].get("reason")) for event in expected],
                                 [(expected_kind, reason)])
                self.assertEqual(observed, expected)
