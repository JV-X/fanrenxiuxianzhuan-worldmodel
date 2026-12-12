import unittest

from worldmodel.ml.m2_wet_fire_eval import evaluate


class WetFireDevelopmentTests(unittest.TestCase):
    def test_return_routes_exercise_fire_ventilation_fracture_and_crossing_water(self):
        report = evaluate(ticks=192)

        for route, expected_returns in (("present", 0), ("away", 1), ("split", 2)):
            with self.subTest(route=route):
                result = report["routes"][route]
                self.assertEqual(result["return_latency"]["count"], expected_returns)
                self.assertGreater(result["incoming_water_events"], 0)
                self.assertGreater(result["incoming_water_m3"], 0.)
                self.assertAlmostEqual(result["net_inflow_m3"], result["incoming_water_m3"] - result["outgoing_water_m3"])
                self.assertGreater(result["target_water_m3"], 0.)
                self.assertIn("m2:wet-fire-rock:debris:0", result["target_entities"])
                events = {(kind, source) for _, kind, source, _ in result["fire_events"]}
                self.assertIn(("ventilation_close", "m2:wet-fire-chamber"), events)
                self.assertIn(("ventilation_open", "m2:wet-fire-chamber"), events)
                self.assertIn(("ignition", "m2:wet-fire-fuel"), events)
                self.assertIn(("burnout", "m2:wet-fire-log"), events)
                self.assertIn(("fracture", "m2:wet-fire-rock"), events)

        self.assertTrue(report["comparison"]["away"]["fire_event_identities_match"])
        self.assertTrue(report["comparison"]["split"]["fire_event_identities_match"])
        self.assertGreater(report["routes"]["split"]["outgoing_water_m3"], 0.)
        self.assertGreater(max(row["maximum_depth_error_m"] for row in report["comparison"].values()), .001)
