import unittest

from worldmodel.exams.m2_grader import m2_seed_for
from worldmodel.ml.m2_wet_fire_eval import _HOME, _ExactShadow, _actions, _make_world, evaluate
from worldmodel.schema.protocol import world_to_dict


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

    def test_synchronized_water_probe_reports_residency_cost(self):
        report = evaluate(ticks=192, streamed_water=True)
        for mode, comparison in report["comparison"].items():
            with self.subTest(mode=mode):
                self.assertTrue(comparison["inbound_water_ledger_matches"])
                self.assertTrue(comparison["outbound_water_ledger_matches"])
                self.assertTrue(comparison["fire_event_identities_match"])
                self.assertTrue(comparison["target_entity_ids_match"])
                self.assertTrue(comparison["target_entity_state_matches"])
                self.assertEqual(comparison["maximum_depth_error_m"], 0.)
                self.assertEqual(report["routes"][mode]["resident_ticks_while_away"], 192)
                self.assertEqual(report["routes"][mode]["active_tick_latency"]["count"], 192)

    def test_advancing_dry_shadow_matches_reference_return(self):
        def run(advance_ahead):
            sim = _make_world(m2_seed_for("development", 100_021), stages=None, time_skip=None)
            sim.step()
            sim.unload(_HOME)
            shadow = _ExactShadow(sim) if advance_ahead else None
            schedule = _actions(192)
            del schedule[1]
            for tick in range(1, 48):
                sim.step(schedule.get(tick, ()))
                if shadow is not None:
                    shadow.advance(sim)
            if shadow is None:
                sim.restore(_HOME)
            else:
                shadow.merge(sim)
            return world_to_dict(sim.world), sim.records.to_dict()

        self.assertEqual(run(True), run(False))
