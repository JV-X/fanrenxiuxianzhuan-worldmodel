import unittest
from unittest.mock import patch

from worldmodel.exams import m2_cases, m2_cases_extra


class ExtraM2CasesTests(unittest.TestCase):
    def run_scenario(self, name, inputs):
        case = {"scenario": name, "seed": (14 << 59) | 150, "inputs": inputs}
        with patch.dict(m2_cases.SCENARIOS, m2_cases_extra.SCENARIOS):
            return m2_cases.run_case(case)

    def test_cast_requires_contact_after_windup(self):
        actual = self.run_scenario("cast_windup_contact", {
            "position": [44, .875, 64], "strength": .5,
            "range_limit": 32, "target_id": "m2:practice-target", "obstacle_push": 18500,
        })
        self.assertEqual(actual["windup_delay"], 2)
        self.assertTrue(actual["windup_tracks_aim"])
        self.assertEqual(actual["windup_release_count"], 1)
        self.assertGreater(actual["windup_hit_damage"], 0)
        self.assertTrue(actual["windup_outside_rejected"])
        self.assertEqual(actual["windup_miss_damage"], 0)
        self.assertTrue(actual["windup_wall_blocked"])
        self.assertTrue(actual["windup_new_wall_blocks_release"])
        self.assertTrue(actual["windup_moved_wall_allows_release"])

    def test_windup_distinguishes_ground_impulse_from_incapacitation(self):
        actual = self.run_scenario("cast_windup_interrupt", {
            "position": [44, .875, 64], "strength": .5,
            "target_id": "m2:practice-target", "drop_heights": [.14, 1.], "upward_forces": [345, 339],
        })
        self.assertGreater(actual["interrupt_low_impulse"], 99.8)
        self.assertLess(actual["interrupt_low_impulse"], 100)
        self.assertGreater(actual["interrupt_high_impulse"], 100)
        self.assertLess(actual["interrupt_high_impulse"], 100.2)
        self.assertTrue(actual["interrupt_high_health_unchanged"])
        self.assertTrue(actual["interrupt_low_released"])
        self.assertTrue(actual["interrupt_high_no_release"])
        self.assertEqual(actual["interrupt_disabled_health"], 0)
        self.assertTrue(actual["interrupt_disabled_no_release"])

    def test_capped_erosion_is_independent_of_freezing(self):
        actual = self.run_scenario("negative_temperature_ice_flame", {
            "position": [24, .875, 24], "temperature": -30, "strength": .75,
        })
        self.assertLess(actual["ice_flame_temp_before"], 0)
        self.assertLess(actual["ice_flame_cold_flux"], 0)
        self.assertGreater(actual["ice_flame_erosion_output"], 0)
        self.assertEqual(actual["ice_flame_erosion_cap"], 1)
        self.assertEqual(actual["ice_control_erosion"], 0)

    def test_city_permissions_are_backed_by_persisted_residences(self):
        actual = self.run_scenario("tianxing_city_permissions", {
            "position": [6272, .875, 1152],
            "maximum_layers": [0, 20, 40, 60, 81],
        })
        self.assertTrue(actual["city_mortal_foot_allowed"])
        self.assertTrue(actual["city_without_mana_denied"])
        self.assertTrue(actual["city_cultivator_flight"])
        self.assertTrue(actual["city_residence_saved"])
        self.assertTrue(actual["city_upper_layer_rejected"])

    def test_penetration_contacts_only_obstacles_before_target(self):
        actual = self.run_scenario("metal_penetration_budget", {
            "position": [44, .875, 64], "strength": .5,
            "wood_half": .025, "thick_wood_half": .15, "exhausting_half": .235,
            "probes": {"near": [48, .875, 64], "middle": [51, .875, 64], "far": [54, .875, 64],
                       "target": [56, .875, 64], "behind_target": [59, .875, 64]},
        })
        self.assertTrue(actual["sword_wood_penetrated"])
        self.assertTrue(actual["sword_metal_stopped"])
        self.assertTrue(actual["sword_insufficient_stopped"])
        self.assertTrue(actual["sword_second_panel_reduces_impulse"])
        self.assertTrue(actual["sword_thickness_reduces_impulse"])
        self.assertTrue(actual["sword_beyond_target_unchanged"])
        self.assertTrue(actual["sword_contacts_follow_distance"])
        self.assertTrue(actual["sword_material_and_thickness_charge"])
        self.assertTrue(actual["sword_budget_debits_and_never_negative"])

    def test_breakthrough_failure_never_records_a_new_realm(self):
        actual = self.run_scenario("nascent_soul_breakthrough", {
            "position": [2304, .875, 1792], "spirit": .8, "mana": 500,
            "landmark": "luoyun-breakthrough", "omen_ttl": 120,
        })
        self.assertTrue(actual["nascent_prerequisites_rejected"])
        self.assertTrue(actual["nascent_exactly_one_promotion"])
        self.assertEqual(actual["nascent_realm"], 4)
        self.assertEqual(actual["nascent_milestone_tick"], 1)
        self.assertEqual(actual["nascent_progress_reset"], 0)
        self.assertTrue(actual["nascent_at_story_cave"])
        self.assertTrue(actual["nascent_failed_no_omen"])
        self.assertTrue(actual["nascent_omen_matches_promotion"])
        self.assertTrue(actual["nascent_omen_expires_without_replay"])
        self.assertTrue(actual["nascent_ledger_after_omen_expires"])

    def test_cold_and_warm_samples_are_hit_by_matched_projectiles(self):
        actual = self.run_scenario("cold_material_collision", {
            "position": [6020, .875, 2112], "sample": [6025, 3, 2124], "landmark": "ice-fire-trial",
            "mass": 200, "impact_speed": 10, "delta_celsius": [-55, -110],
        })
        self.assertTrue(actual["cold_sample_in_ice_path"])
        self.assertTrue(actual["cold_pair_matches_impact"])
        self.assertEqual(actual["cold_warm_brittleness"], 0)
        self.assertGreater(actual["cold_intermediate_brittleness"], 0)
        self.assertLess(actual["cold_intermediate_brittleness"], 1)
        self.assertEqual(actual["cold_extreme_brittleness"], 1)
        self.assertTrue(actual["cold_extreme_intact_at_rest"])
        self.assertTrue(actual["cold_impacted_warm_intact"])
        self.assertTrue(actual["cold_impacted_sample_fractured"])

    def test_city_ward_and_direct_market_witness_create_traceable_cases(self):
        actual = self.run_scenario("law_evidence", {
            "market": [384, .875, 128], "outside": [700, .875, 128],
            "city": [6272, .875, 1152],
        })
        self.assertTrue(actual["law_market_unseen_no_case"])
        self.assertTrue(actual["law_market_witness_reported"])
        self.assertTrue(actual["law_market_only_one_penalty"])
        self.assertTrue(actual["law_city_ward_reported"])
        self.assertTrue(actual["law_city_guard_pursues"])

    def test_miasma_resistance_and_sealing_reduce_real_material_doses(self):
        actual = self.run_scenario("miasma_material_exposure", {
            "position": [52, .875, 48], "exposure": [36, 3, 36], "clear": [76, 3, 76],
            "dose": .75, "partial_resistance": .5, "preloaded": .99,
        })
        self.assertTrue(actual["miasma_routes_to_distinct_material_states"])
        self.assertTrue(actual["miasma_continues_accumulating"])
        for metric in ("miasma_resistant_corrosion_ratio", "miasma_resistant_toxin_ratio"):
            self.assertGreater(actual[metric], .30)
            self.assertLess(actual[metric], .37)
        self.assertTrue(actual["miasma_full_resistance_zero"])
        self.assertTrue(actual["miasma_sealed_zero"])
        self.assertTrue(actual["miasma_unsealed_positive"])
        self.assertTrue(actual["miasma_clear_air_zero"])
        self.assertEqual(actual["miasma_capped_corrosion"], 1)
        self.assertEqual(actual["miasma_capped_toxin"], 1)

    def test_formation_columns_crack_fail_and_require_a_separate_repair(self):
        actual = self.run_scenario("huanglong_formation_column", {
            "position": [3332, .875, 2564], "landmark": "huanglong-defense",
            "cost": 4, "load_limit": 2, "stored_energy": 40, "failure_tick": 4,
        })
        self.assertTrue(actual["column_in_huanglong"])
        self.assertTrue(actual["column_load_accumulates_cracks"])
        self.assertTrue(actual["column_overload_cuts_energy"])
        self.assertTrue(actual["column_normal_remains_intact"])
        self.assertTrue(actual["column_break_notices_once"])
        self.assertTrue(actual["column_invalid_repair_preserves_damage"])
        self.assertTrue(actual["column_independent_repair_event"])
        self.assertTrue(actual["column_repaired_but_unpowered"])
