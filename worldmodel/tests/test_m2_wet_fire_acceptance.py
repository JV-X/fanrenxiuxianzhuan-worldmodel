import unittest

from worldmodel.ml.m2_wet_fire_acceptance import evaluate


class WetFireAcceptanceTests(unittest.TestCase):
    def test_two_hotspots_keep_water_and_fire_history_after_cold_load(self):
        result = evaluate(ticks=240, seed_indices=(100_071,), modes=("present", "cold"), legacy_fallback=True)

        scenario, = result["scenarios"]
        self.assertTrue(scenario["reference_exercises_interactions"])
        self.assertTrue(scenario["routes"]["cold"]["all_hotspots_left_window"])
        self.assertEqual(scenario["routes"]["cold"]["step_latency"]["count"], 240)
        self.assertEqual(scenario["routes"]["cold"]["cold_first_return_latency"]["count"], 2)
        self.assertEqual(scenario["routes"]["cold"]["cold_load_and_return_latency"]["count"], 2)
        self.assertTrue(scenario["routes"]["cold"]["same_water_crossings"])
        self.assertTrue(scenario["routes"]["cold"]["same_fire_events"])
        fallback = scenario["routes"]["cold"]["legacy_fallback"]
        self.assertTrue(fallback["same_water_and_fire"])
        self.assertTrue(fallback["same_water_depth_and_entity_state"])
        self.assertFalse(result["gates"]["legacy_fallback_water_fire_and_state"])
        self.assertFalse(result["gates"]["full_600_second_suite"])
