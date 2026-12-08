from io import StringIO
import json
import unittest

from worldmodel.exams.grader import OPERATORS
from worldmodel.exams.m2_cases_life import COMPLETE_RULE_CRITERIA, SCENARIOS
from worldmodel.runtime.service import SimulationService, serve


class LifePaperTests(unittest.TestCase):
    def run_scene(self, name, index, position, **inputs):
        service = SimulationService()
        self.addCleanup(service.close)

        def request(*, op, ok=True, **payload):
            if op == "start":
                payload.update(seed=(14 << 59) | index, ruleset="m2")
            reply = StringIO()
            serve(service, StringIO(json.dumps({"op": op, **payload}, allow_nan=False)), reply)
            result = json.loads(reply.getvalue())
            if ok:
                self.assertTrue(result["ok"], result.get("error"))
            return result

        readings = SCENARIOS[name](request, {"position": position, **inputs})
        for rule, scenes in COMPLETE_RULE_CRITERIA.items():
            for metric, operator, expected in scenes.get(name, ()):
                with self.subTest(rule=rule, metric=metric):
                    self.assertTrue(OPERATORS[operator](readings[metric], expected),
                                    f"{readings[metric]!r} {operator} {expected!r}")
        return readings

    def test_demonic_guard_delays_damage_and_full_guard_blocks_it(self):
        metrics = self.run_scene("life_demonic_guard", 150, [20, 1, 20])
        self.assertEqual(metrics["demonic_prethreshold_health_loss"], 0)
        self.assertGreater(metrics["demonic_unguarded_health_loss"], metrics["demonic_guarded_health_loss"])
        self.assertTrue(metrics["demonic_sealed_untouched"])

    def test_malice_changes_bearings_and_alert_subsides_after_exiting(self):
        metrics = self.run_scene("life_malice_exposure", 151, [20, 1, 20])
        self.assertTrue(metrics["malice_neutral_bearings_correct"])
        self.assertTrue(metrics["malice_dose_bearing_order"])
        self.assertTrue(metrics["malice_exit_and_recovery"])

    def test_herb_growth_responds_to_light_water_temperature_and_spirit(self):
        metrics = self.run_scene("life_herb_growth", 152, [84, 1, 92])
        self.assertTrue(metrics["growth_measured_environment"])
        self.assertTrue(metrics["growth_controls_lag"])
        self.assertTrue(metrics["growth_progress_in_bounds"])

    def test_harvesting_clears_site_and_old_identity_stays_used_after_reload(self):
        metrics = self.run_scene("life_herb_harvest", 153, [32, 1, 52])
        self.assertTrue(metrics["harvest_empty_until_regrowth"])
        self.assertTrue(metrics["harvest_new_identity"])
        self.assertEqual(metrics["harvest_total_after_retries"], 1)

    def test_mining_uses_quality_tools_and_remaining_inventory(self):
        metrics = self.run_scene("life_ore_inventory", 154, [48, 1, 44])
        self.assertTrue(metrics["ore_quality_yield_order"])
        self.assertTrue(metrics["ore_rejected_tools_no_side_effect"])
        self.assertTrue(metrics["ore_depletion_persists"])

    def test_spoilage_tracks_climate_and_does_not_heal_on_return(self):
        metrics = self.run_scene("life_goods_spoilage", 155, [76, 1, 60])
        self.assertTrue(metrics["spoilage_temperature_and_humidity"])
        self.assertTrue(metrics["spoilage_sealed_slower"])
        self.assertTrue(metrics["spoilage_no_restore"])

    def test_pills_consume_valid_stock_only_and_respect_recovery_caps(self):
        metrics = self.run_scene("life_pill_recovery", 156, [68, 1, 76])
        self.assertTrue(metrics["pill_mana_capped"])
        self.assertTrue(metrics["pill_health_capped"])
        self.assertTrue(metrics["pill_disabled_unchanged"])

    def test_furnace_uses_whole_temperature_window_and_tracks_inputs(self):
        metrics = self.run_scene("life_furnace_window", 157, [88, 1, 88])
        self.assertTrue(metrics["furnace_duration_preserved"])
        self.assertTrue(metrics["furnace_quality_order"])
        self.assertTrue(metrics["furnace_batch_accounts"])

    def test_market_accepts_two_sides_and_preserves_price_on_refusal(self):
        metrics = self.run_scene("life_market_trade", 158, [44, 1, 84])
        self.assertTrue(metrics["market_bilateral_deltas"])
        self.assertTrue(metrics["market_failures_unchanged"])
        self.assertEqual(metrics["market_floor_price"], 1)

    def test_automatic_migration_matches_live_offscreen_and_reloaded_routes(self):
        metrics = self.run_scene("life_ecology_migration", 159, [127.8, 1, 20])
        self.assertTrue(metrics["migration_three_routes_equal"])
        self.assertTrue(metrics["migration_exact_lifecycle"])
        self.assertTrue(metrics["migration_actual_streaming"])

    def test_patrol_stays_local_and_changes_with_food_water_and_threat(self):
        self.run_scene("life_patrol_response", 160, [42, 1, 42])

    def test_hunger_and_thirst_only_use_reachable_resources_after_contact(self):
        self.run_scene("life_resource_contact", 161, [50, 1, 62])

    def test_nest_choice_requires_darkness_and_respects_capacity(self):
        self.run_scene("life_nest_capacity", 162, [56, 1, 56])

    def test_injury_ice_and_poison_control_ecology_health_and_movement(self):
        self.run_scene("life_creature_incapacity", 163, [60, 1, 72])

    def test_only_unsealed_eligible_body_leaves_one_nascent_soul(self):
        self.run_scene("life_nascent_soul_escape", 164, [22, 1, 24])

    def test_every_declared_rule_uses_its_own_scene(self):
        registered = [next(iter(scenes)) for scenes in COMPLETE_RULE_CRITERIA.values()]
        self.assertCountEqual(registered, SCENARIOS)


if __name__ == "__main__":
    unittest.main()
