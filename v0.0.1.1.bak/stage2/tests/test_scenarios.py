import unittest

from stage2.audit import audit_branch_outcomes
from stage2.exam import load_exam
from stage2.layouts import generate_layout
from stage2.scenarios import reference_case
from stage2.simulator import fingerprint


class CandidateScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {case["id"]: case for case in load_exam()["cases"]}

    def test_wetland_routes_use_the_supplied_candidate_without_modification(self):
        case = self.cases["rainy_wetland_trio-01"]
        initial = generate_layout(case["layout_family"], case["seed"], case["genesis"])
        identity = fingerprint(initial)
        branches = reference_case(case, initial)
        self.assertEqual(fingerprint(initial), identity)
        self.assertTrue(all(branch["initial_state_id"] == identity for branch in branches.values()))
        self.assertIsNone(audit_branch_outcomes(case, initial, branches))

    def test_cross_rain_uses_real_regions_on_a_supplied_candidate(self):
        case = self.cases["fire_across_rain-01"]
        initial = generate_layout(case["layout_family"], case["seed"], case["genesis"])
        with self.assertRaisesRegex(ValueError, "无雨区和降雨区"):
            reference_case(case, initial)
