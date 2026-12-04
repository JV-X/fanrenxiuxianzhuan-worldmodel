import unittest

from flight_dynamics import DEFAULT_TRIO, held_cases, reference_step, rollout, training_cases


class FlightDynamicsTest(unittest.TestCase):
    def test_same_fire_different_routes(self):
        trio = [case for case in held_cases() if case.case_id in DEFAULT_TRIO.values()]
        tracks = {case.case_id: list(rollout(case, reference_step)) for case in trio}
        direct, graze, avoid = [tracks[DEFAULT_TRIO[key]] for key in ("direct", "graze", "avoid")]
        self.assertEqual(direct[0].state, graze[0].state)
        self.assertEqual(direct[0].state, avoid[0].state)
        self.assertEqual([f.action.effort for f in direct], [f.action.effort for f in avoid])
        peaks = [max(f.state.injury for f in track) for track in (direct, graze, avoid)]
        self.assertGreater(peaks[0], 0.10)
        self.assertGreater(peaks[1], 0.01)
        self.assertGreater(peaks[0], peaks[1] * 2)
        self.assertEqual(peaks[2], 0.0)
        self.assertEqual(direct[-1].state.injury, 0.0)
        self.assertEqual(sum(f.exposure > 0 for f in avoid), 0)

    def test_crossing_in_a_single_tick_is_detected(self):
        case = next(case for case in held_cases() if case.case_id == "fast-direct")
        track = list(rollout(case, reference_step))
        moments = [i for i, frame in enumerate(track) if frame.exposure > 0]
        self.assertEqual(len(moments), 1)
        tick = moments[0]
        self.assertGreater(track[tick - 1].state.position[2], case.center[2] + 0.7)
        self.assertLess(track[tick].state.position[2], case.center[2] - 0.7)
        self.assertGreater(track[tick].state.injury, track[tick - 1].state.injury)

    def test_training_has_no_duplicates_or_held_combinations(self):
        left = training_cases(73, 128)
        held = held_cases()
        self.assertEqual(left, training_cases(73, 128))
        self.assertEqual(len({case.signature() for case in left}), len(left))
        self.assertTrue({c.signature() for c in left}.isdisjoint(c.signature() for c in held))
        self.assertTrue(all(not c.is_held_combination() for c in left))
        no_fire = next(case for case in held if case.case_id == "no-fire")
        track = list(rollout(no_fire, reference_step))
        self.assertTrue(all(f.exposure == 0 for f in track))
        self.assertLess(track[100].state.injury, track[0].state.injury)
