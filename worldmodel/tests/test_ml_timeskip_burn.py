import unittest
import numpy as np

from worldmodel.ml.model_timeskip_t import TimeInput, TimeSkipModel


class LearnedBurnTests(unittest.TestCase):
    def test_optional_schedule_does_not_alter_rain_or_new_ignition(self):
        from types import SimpleNamespace

        before = np.broadcast_to([450., 0., 1., .5, .5, 0., 1., 1.], (4, 8)).copy()
        condition = np.broadcast_to([20., .6, .1, 2., 0., 0., 20., .12, .19, 320., 0., 0., 0.],
                                    (4, 13)).copy()
        before[0, 4] = .5
        condition[1, 4] = .5
        condition[2, 5] = 1.
        before[3, 7] = 0.
        base = SimpleNamespace(parameters=0, predict=lambda raw: np.zeros_like(raw.state))
        burner = SimpleNamespace(parameters=0, apply=lambda state, raw: state.__setitem__((0, 4), .1))
        model = TimeSkipModel(base, base, burn=burner)
        raw = TimeInput(before, condition, np.full(4, 50))
        state = model._predict_entity(raw)
        self.assertEqual(state[0, 4], .1)
        np.testing.assert_array_equal(state[1:], TimeSkipModel(base, base)._predict_entity(raw)[1:])

    def test_actual_learned_response_inverts_the_same_clock_and_preserves_wet_cases(self):
        from worldmodel.ml.timeskip_burn import CLOCK_INPUTS, TRAJECTORY_INPUTS, SteadyBurn

        weights = np.zeros(CLOCK_INPUTS)
        weights[1] = 200.
        outcomes = np.zeros((TRAJECTORY_INPUTS, 5))
        outcomes[0] = [450., 1., .48, .6, .91]
        candidate = SteadyBurn(weights, outcomes)
        state = np.broadcast_to([450., 0., 1., .5, .5, 0., 1., 1.], (4, 8)).copy()
        conditions = np.broadcast_to([20., .6, .1, 2., 0., 0., 20., .12, .19, 320., 0., 0., 0.],
                                     (4, 13)).copy()
        conditions[2, 4] = .1
        conditions[3, 5] = 1.
        intervals = np.array([50, 100, 200, 200])
        outputs = state.copy()
        candidate.apply(outputs, TimeInput(state, conditions, intervals))
        self.assertAlmostEqual(outputs[0, 4], (50. - .5) / 200., places=5)
        self.assertEqual(outputs[1, 4], 0.)
        self.assertEqual(outputs[1, 7], 0.)
        np.testing.assert_array_equal(outputs[2:], state[2:])
