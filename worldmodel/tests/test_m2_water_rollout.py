import unittest

from worldmodel.ml.m2_water_rollout import WaterReplayTrace, compare, development_seed, run_route


class ZeroOutput:
    parameters = 0

    def predict(self, raw):
        raise AssertionError("活动积水未退，不能调用预测网络")


class WaterRolloutTests(unittest.TestCase):
    def test_online_crossings_quench_the_same_fire_after_both_revisit_routes(self):
        seed = development_seed(0)
        present = run_route(seed, 240, "present")
        self.assertGreater(present.final.summary["crossing_volume_m3"], 0.)
        self.assertIn("extinguish", {event[1] for event in present.final.events})

        for route, count in (("away", 1), ("split", 2)):
            with self.subTest(route=route):
                trace = WaterReplayTrace(ZeroOutput(), ZeroOutput())
                replayed = run_route(seed, 240, route, trace)
                self.assertEqual(len(replayed.restores), count)
                self.assertTrue(all(item["incoming_crossing_ticks"] > 0 for item in replayed.restores))
                self.assertTrue(any(item["rejected_gaps_with_mobile_water"] > 0 for item in replayed.restores))
                for item in replayed.restores:
                    self.assertEqual(item["elapsed_ticks"], item["scheduler_ticks"] + item["learned_ticks"])
                differences = compare(present.final, replayed.final)
                self.assertTrue(differences["event_identities_match"])
                self.assertTrue(differences["crossing_values_match"])
                self.assertLess(differences["max_cell_water_depth_error_m"], 1e-12)
                self.assertLess(differences["receiver_water_volume_error_m3"], 1e-12)

    def test_closed_water_slot_keeps_fire_in_full_replay_and_retains_every_arrival(self):
        seed = development_seed(1, closed_slot=True)
        present = run_route(seed, 480, "present", closed_slot=True)
        self.assertIn("burnout", {event[1] for event in present.final.events})
        for route in ("away", "split"):
            with self.subTest(route=route):
                result = run_route(seed, 480, route, closed_slot=True, water_only=True)
                self.assertGreater(sum(item["water_only_incoming_ticks"] for item in result.restores), 0)
                self.assertGreater(sum(item["full_pipeline_ticks"] for item in result.restores), 0)
                self.assertGreater(sum(item["water_only_ticks"] for item in result.restores), 0)
                differences = compare(present.final, result.final)
                self.assertTrue(differences["event_identities_match"])
                self.assertTrue(differences["crossing_values_match"])
                self.assertTrue(differences["entity_states_match"])
                self.assertLess(differences["max_cell_water_depth_error_m"], 1e-12)
                self.assertLess(differences["max_cell_water_temp_error_c"], 1e-12)
                if route == "split":
                    self.assertTrue(compare(present.mid, result.mid)["crossing_values_match"])


if __name__ == "__main__":
    unittest.main()
