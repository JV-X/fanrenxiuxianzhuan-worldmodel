import unittest
from math import dist

from stage2.layouts import validate_layout
from stage2.simulator import run
from stage4.combat import combat_cases


def sword_events(result):
    return [event for event in result["events"] if event["kind"] in {"spell_hit", "spell_miss"}]


class CombatCasesTest(unittest.TestCase):
    def test_comparison_branches_hit_the_same_fox_during_the_expected_phase(self):
        for split in ("dev", "demo"):
            cases = list(combat_cases(split, 2, seed=37))
            self.assertEqual({case["initial"]["entities"]["fox-1"]["phase"] for case in cases},
                             {"casting", "charging"})
            for case in cases:
                with self.subTest(case=case["id"]):
                    initial = case["initial"]
                    duration = case["duration_ticks"]
                    branches = case["branches"]
                    self.assertEqual(duration, 240)
                    self.assertEqual(set(branches), {"stop", "light", "heavy"})
                    self.assertEqual(validate_layout(initial), [])
                    tick = branches["light"][0]["tick"]
                    self.assertEqual(tick, branches["heavy"][0]["tick"])
                    outcomes = {name: run(initial, actions, duration, keep_ticks={tick - 1, 60, duration})
                                for name, actions in branches.items()}
                    self.assertEqual(len({outcome["initial_state_id"] for outcome in outcomes.values()}), 1)
                    phase = initial["entities"]["fox-1"]["phase"]
                    before_strike = next(frame for frame in outcomes["stop"]["snapshots"] if frame["tick"] == tick - 1)
                    self.assertEqual(before_strike["entities"]["fox-1"]["phase"], phase)
                    self.assertEqual(sword_events(outcomes["stop"]), [])
                    for name, interrupted in (("light", phase == "charging"), ("heavy", True)):
                        hit, = sword_events(outcomes[name])
                        self.assertEqual((hit["kind"], hit["tick"], hit["details"]["target"],
                                          hit["details"]["interrupted"]), ("spell_hit", tick, "fox-1", interrupted))
                    self.assertGreater(sword_events(outcomes["heavy"])[0]["details"]["damage"],
                                       sword_events(outcomes["light"])[0]["details"]["damage"])
                    if phase == "casting":
                        light, heavy = (next(frame for frame in outcomes[name]["snapshots"] if frame["tick"] == 60)
                                        for name in ("light", "heavy"))
                        self.assertIn("fire-fox-1", light["fire_streams"])
                        self.assertNotIn("fire-fox-1", heavy["fire_streams"])
                        self.assertGreater(light["entities"]["han-li"]["injury"], heavy["entities"]["han-li"]["injury"])
                        self.assertGreater(light["entities"]["pine-1"]["heat"], heavy["entities"]["pine-1"]["heat"])

    def test_training_varies_geometry_injury_and_aim_without_varying_the_intended_target(self):
        cases = list(combat_cases("train", 6, seed=37))
        geometries = []
        phases = set()
        for case in cases:
            with self.subTest(case=case["id"]):
                initial = case["initial"]
                self.assertEqual(validate_layout(initial), [])
                player, fox = (initial["entities"][name] for name in ("han-li", "fox-1"))
                phases.add(fox["phase"])
                geometries.append((dist(player["position"], fox["position"]),
                                   player["position"][1] - fox["position"][1], fox["injury"]))
                for name, kind, actual_target in (("light", "spell_hit", "fox-1"),
                                                   ("heavy", "spell_hit", "fox-1"),
                                                   ("miss", "spell_miss", None)):
                    actions = case["branches"][name]
                    tick = actions[-1]["tick"]
                    self.assertLessEqual(tick, 24)
                    result = run(initial, actions, tick, keep_ticks={0})
                    event, = sword_events(result)
                    self.assertEqual((event["kind"], event["details"]["requested_target"], event["details"]["target"]),
                                     (kind, "fox-1", actual_target))
        self.assertEqual(phases, {"casting", "charging"})
        self.assertTrue(all(len(set(values)) == len(cases) for values in zip(*geometries, strict=True)))

    def test_split_seeds_and_case_namespaces_are_disjoint_and_reproducible(self):
        examples = [list(combat_cases(split, 2, seed=7)) for split in ("train", "dev", "demo")]
        cases = [case for group in examples for case in group]
        self.assertEqual(len({case["id"] for case in cases}), len(cases))
        self.assertEqual(len({case["initial"]["seed"] for case in cases}), len(cases))
        self.assertEqual(len({case["initial"]["layout_family"] for case in cases}), len(examples))
        self.assertEqual(examples[0], list(combat_cases("train", 3, seed=7))[:2])


if __name__ == "__main__":
    unittest.main()
