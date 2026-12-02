import unittest

from combat_dynamics import BRANCHES, held_cases, reference_step, rollout, training_cases


class CombatDynamicsTest(unittest.TestCase):
    def test_phase_changes_interrupt_but_not_the_hit(self):
        cases = {case.case_id: case for case in held_cases()}
        for phase in ("charge", "cast"):
            tracks = {branch: list(rollout(cases[f"{phase}_{branch}"], reference_step)) for branch in BRANCHES}
            baseline, miss, light, heavy = (tracks[key] for key in BRANCHES)
            self.assertTrue(all(track[0].state == baseline[0].state for track in tracks.values()))
            self.assertEqual([f.state for f in baseline], [f.state for f in miss])
            self.assertGreater(heavy[-1].state.fox_injury, light[-1].state.fox_injury)
            self.assertEqual(sum(f.hit for f in light), 1)
            self.assertEqual(sum(f.hit for f in heavy), 1)
            self.assertEqual(sum(f.interrupt for f in light), int(phase == "charge"))
            self.assertEqual(sum(f.interrupt for f in heavy), 1)
            self.assertGreater(max(f.state.player.injury for f in baseline), 0.1)
            self.assertTrue(any(f.state.pine.burning for f in baseline))
            self.assertFalse(any(f.state.pine.burning for f in heavy))
            self.assertEqual(heavy[-1].state.player.injury, 0)
            self.assertTrue(any(f.state.phase == "interrupted" for f in heavy))
            self.assertFalse(any(f.state.phase == "casting" for f in heavy if f.state.interrupted))

    def test_training_excludes_held_combinations_and_effective_duplicates(self):
        cases = training_cases(161, 120)
        keys = {case.sample_key() for case in cases}
        self.assertEqual(len(keys), 120)
        self.assertTrue(keys.isdisjoint(case.sample_key() for case in held_cases()))
        self.assertTrue(all(not case.held_combination() for case in cases))
        self.assertTrue(any(case.effort == 0 for case in cases))

    def test_finite_sword_range_rejects_aligned_target(self):
        case = next(case for case in held_cases() if case.case_id == "short_range")
        self.assertFalse(any(f.hit for f in rollout(case, reference_step)))
