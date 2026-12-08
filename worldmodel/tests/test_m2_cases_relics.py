import json
from io import StringIO
import unittest

from worldmodel.runtime.service import SimulationService, serve


class RelicExamTests(unittest.TestCase):
    def test_xutian_window_requires_renewed_admission_for_the_old_gate_progress(self):
        from worldmodel.exams.m2_cases_relics import SCENARIOS

        service = SimulationService()
        self.addCleanup(service.close)

        def request(**payload):
            output = StringIO()
            serve(service, StringIO(json.dumps({"seed": (14 << 59) | 266, "ruleset": "m2", **payload})), output)
            reply = json.loads(output.getvalue())
            self.assertTrue(reply["ok"], reply)
            return reply

        ruin, core, tripod = "m2:ruin-window", "m2:ruin-core", "m2:ruin-tripod"
        gates = [[6144, .875, 2248], [6146, .875, 2249], [6148, .875, 2249]]
        result = SCENARIOS["relic_xutian_window"](request, {
            "start": {
                "position": gates[0], "flat_ground": 0, "active_radius": 0,
                "m2_world": {
                    "society": {"windows": {"xutian": {"opens": 4, "closes": 11, "period": 16}}},
                    "relics": {
                        "formations": {core: {"position": gates[-1], "half": [1, 1, 1], "channels": {}}},
                        "ruins": {ruin: {"gates": gates, "inner_formation": core, "tripod": tripod}},
                    },
                },
            },
            "region": [48, 17], "ruin": ruin, "core": core, "artifact": tripod, "gates": gates,
        })
        self.assertTrue(result["relic_xutian_closed_core_inert"])
        self.assertTrue(result["relic_xutian_new_round_needs_new_admission"])
        self.assertTrue(result["relic_xutian_claims_with_renewed_admission"])

    def test_attack_talisman_is_spent_once_and_wrong_target_does_not_spend(self):
        from worldmodel.exams.m2_cases_relics import SCENARIOS

        service = SimulationService()
        self.addCleanup(service.close)

        def request(**payload):
            output = StringIO()
            serve(service, StringIO(json.dumps({"seed": (14 << 59) | 260, "ruleset": "m2", **payload})), output)
            reply = json.loads(output.getvalue())
            self.assertTrue(reply["ok"], reply)
            return reply

        result = SCENARIOS["relic_talismans"](request, {
            "start": {
                "position": [13, .875, 21], "flat_ground": 0, "active_radius": 0,
                "m2_entities": [{"id": "m2:target", "material": "flesh", "static": True,
                                 "pos": [15, .875, 21]}],
                "m2_world": {"relics": {"items": {
                    "m2:burn": {"kind": "talisman", "effect": "attack", "strength": 17},
                }}},
            },
            "region": [0, 0], "target": "m2:target", "missing": "m2:missing",
            "items": {"attack": "m2:burn"},
        })
        self.assertTrue(result["relic_talisman_invalid_rejected"])
        self.assertTrue(result["relic_talisman_kept_after_invalid"])
        self.assertTrue(result["relic_talisman_consumed_once"])
        self.assertEqual(result["relic_talisman_attack_health"], 83)
