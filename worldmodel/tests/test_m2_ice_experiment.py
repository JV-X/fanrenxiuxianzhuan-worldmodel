import unittest

import numpy as np

from worldmodel.ml.m2_ice_experiment import IcePath, temperature_basis


class IcePathTests(unittest.TestCase):
    def test_training_recovers_rates_from_observed_changes(self):
        temperatures = np.array([-3., -.5, .5, 3.])
        observed_rates = np.array([.01, .003, -.004, -.015])
        model = IcePath.fit(temperature_basis(temperatures), observed_rates)
        np.testing.assert_allclose(model.rate(temperatures), observed_rates, atol=1e-8)

    def test_order_matters_after_ice_reaches_full_depth(self):
        temperatures = np.array([-3., 3.])
        model = IcePath.fit(temperature_basis(temperatures), np.array([.03, -.025]))
        initial = np.array([.08, .08])
        depth = np.array([.10, .10])
        seconds = np.array([2., 2.])
        paths = np.array([[-3., 3.], [3., -3.]])
        complete = model.advance(initial, depth, paths, seconds)
        first = model.advance(initial, depth, paths[:, :1], seconds[:1])
        split = model.advance(first, depth, paths[:, 1:], seconds[1:])
        np.testing.assert_allclose(complete, [.05, .09], atol=1e-7)
        np.testing.assert_allclose(complete, split, atol=1e-12)


if __name__ == "__main__":
    unittest.main()
