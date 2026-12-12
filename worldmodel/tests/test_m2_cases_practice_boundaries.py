import unittest
from unittest.mock import patch

from worldmodel.exams import m2_cases, m2_cases_practice_boundaries


class PracticeBoundaryExamTests(unittest.TestCase):
    def run_scenario(self, scenario, index, inputs):
        with patch.dict(m2_cases.SCENARIOS, m2_cases_practice_boundaries.SCENARIOS):
            return m2_cases.run_case({"scenario": scenario, "seed": (14 << 59) | index, "inputs": inputs})

    def test_spirit_after_leaving_old_chunk_and_interruptions_in_rich_air(self):
        metrics = self.run_scenario("breathe_at_location", 330, {
            "rich": [3849, .875, -3639], "poor": [4017, .875, -3627],
            "base_spirit": .25, "radius": 13, "near_cap": 99.94,
        })
        self.assertTrue(metrics["breath_sampled_current_chunk"])
        self.assertTrue(metrics["breath_rich_one_step"])
        self.assertAlmostEqual(metrics["breath_poor_after_move"], 1 / 24, places=12)
        self.assertTrue(metrics["breath_no_recovery_on_hit"])
        self.assertTrue(metrics["breath_hit_requires_restart"])
        self.assertTrue(metrics["breath_wrong_stance_no_recovery"])
        self.assertEqual(metrics["breath_clipped_to_capacity"], 100)
        self.assertEqual(metrics["breath_full_has_zero_mana_gain"], 0)

    def test_concealment_pays_after_breathing_clips_at_mana_cap(self):
        metrics = self.run_scenario("breathe_and_maintain", 331, {
            "position": [4373, .875, -3881], "self_funding_spirit": .25, "insufficient_spirit": .125,
        })
        self.assertTrue(metrics["breath_new_mana_pays_same_tick"])
        self.assertTrue(metrics["breath_idle_cannot_maintain_empty_reserve"])
        self.assertTrue(metrics["breath_insufficient_recovery_cannot_pay"])
        self.assertTrue(metrics["breath_caps_before_maintenance"])

    def test_active_retreat_uses_effective_steps_and_retains_breakthrough_after_load(self):
        metrics = self.run_scenario("retreat_steps", 334, {
            "position": [4883, .875, -4011], "dry": [4905, .875, -3992],
            "radius": 11, "mana": 62, "progress": .9995,
        })
        self.assertTrue(metrics["retreat_only_effective_ticks_advance"])
        self.assertTrue(metrics["retreat_hit_and_no_spirit_pause"])
        self.assertTrue(metrics["retreat_breakthrough_paid_once"])
        self.assertTrue(metrics["retreat_breakthrough_ledger_idempotent"])
