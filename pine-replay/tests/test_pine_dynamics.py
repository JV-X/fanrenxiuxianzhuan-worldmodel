import json
from pathlib import Path
import unittest

import pine_dynamics as pine


class PineDynamicsTest(unittest.TestCase):
    def test_seeded_training_excludes_both_held_combinations(self):
        left = pine.training_cases(7, 64)
        self.assertEqual(left, pine.training_cases(7, 64))
        self.assertFalse(any(pine.held_combination(case) for case in left))
        self.assertEqual(len({case.input_signature() for case in left}), 64)
        self.assertTrue(any(case.fire_effort == 0 for case in left))
        holds = pine.held_cases()
        self.assertEqual(sum(pine.held_combination(case) for case in holds), 8)
        self.assertTrue({case.input_signature() for case in left}.isdisjoint(case.input_signature() for case in holds))

    def test_shipped_seed_has_no_duplicate_effective_trajectories(self):
        def inputs(case):
            return case.initial_moisture, tuple(
                case.action(tick) for tick in range(1, pine.FINAL_TICK + 1)
            )

        trained = [inputs(case) for case in pine.training_cases(20261202, 320)]
        self.assertEqual(len(set(trained)), 320)
        self.assertTrue(set(trained).isdisjoint(inputs(case) for case in pine.held_cases()))

    def test_dry_wet_and_no_fire_have_expected_events(self):
        cases = {case.case_id: case for case in pine.held_cases()}
        wet = list(pine.rollout(cases["hold-wet"], pine.reference_step))
        dry = list(pine.rollout(cases["hold-dry"], pine.reference_step))
        no_fire = list(pine.rollout(cases["hold-no-fire-1"], pine.reference_step))
        self.assertEqual(wet[288].action, dry[288].action)
        self.assertGreater(wet[288].state.moisture, 0.98)
        self.assertLess(dry[288].state.moisture, 0.02)
        self.assertEqual([f.event for f in dry if f.event], ["ignited", "scorched", "fire_ended"])
        self.assertFalse(any(f.event for f in (*wet, *no_fire)))
        self.assertTrue(dry[-1].state.scorched)

    def test_original_replay_can_still_be_regenerated(self):
        from simulate_replay import build_replay

        shipped = Path(__file__).resolve().parents[1] / "godot/data/pine_replay.json"
        self.assertEqual(build_replay(20261202), json.loads(shipped.read_text()))


if __name__ == "__main__":
    unittest.main()
