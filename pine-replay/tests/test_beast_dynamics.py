import unittest

import beast_dynamics as beasts


class BeastDynamicsTest(unittest.TestCase):
    def test_independent_autonomy_and_interruption(self):
        cases = {case.case_id: case for case in beasts.held_cases()}
        wait, strike, visit = [
            list(beasts.rollout(cases[key], beasts.reference_step))
            for key in ("wait", "strike", "visit")
        ]
        self.assertEqual(wait[0].state, strike[0].state)
        self.assertEqual(wait[0].state, visit[0].state)
        for beast in ("fox", "crow"):
            phases = {getattr(frame.state, beast).phase for frame in wait}
            self.assertEqual(phases, {"patrol", "charging", "casting", "recovering"})
        self.assertEqual([f.state.crow for f in wait], [f.state.crow for f in strike])
        hit = next(tick for tick, f in enumerate(strike) if f.interrupted)
        self.assertEqual(strike[hit - 1].state.fox.phase, "casting")
        self.assertEqual(strike[hit].state.fox.phase, "recovering")
        self.assertEqual(wait[hit].state.fox.phase, "casting")
        self.assertTrue(strike[hit - 1].state.pine.burning)
        self.assertTrue(strike[hit].state.pine.burning)
        self.assertGreater(strike[hit].state.fox.injury, 0.2)
        self.assertGreater(visit[hit].state.fox.injury, 0.2)

    def test_thirty_seconds_offscreen_preserve_ids_and_evolve(self):
        case = next(case for case in beasts.held_cases() if case.case_id == "visit")
        track = list(beasts.rollout(case, beasts.reference_step))
        hidden = [tick for tick, frame in enumerate(track) if frame.action.away]
        self.assertEqual(hidden, list(range(240, 960)))
        ridge_side = [tick for tick, frame in enumerate(track) if frame.state.player.position[0] >= 10.0]
        self.assertEqual(ridge_side, hidden)
        left, returned = track[240].state, track[960].state
        self.assertEqual(left.fox.entity_id, returned.fox.entity_id)
        self.assertEqual(left.crow.entity_id, returned.crow.entity_id)
        self.assertGreater(left.fox.injury, returned.fox.injury)
        self.assertNotEqual(left.crow.position, returned.crow.position)
        self.assertTrue(left.pine.scorched and returned.pine.scorched)
        self.assertTrue(any(frame.state.crow.phase == "casting" for frame in track[240:960]))

    def test_training_tracks_are_disjoint_from_held_cases(self):
        training = beasts.training_cases(7, 48)
        keys = {case.signature() for case in training}
        self.assertEqual(len(keys), 48)
        self.assertTrue(keys.isdisjoint(case.signature() for case in beasts.held_cases()))
        self.assertFalse(any(case.held_combination() for case in training))
