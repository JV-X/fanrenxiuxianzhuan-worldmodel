import unittest

import numpy as np

from stage2.layouts import generate_layout
from stage2.simulator import run
from stage4.world_thermal import ThermalFit, apply_thermal


class ThermalTests(unittest.TestCase):
    def test_fit_and_apply_recover_rain_moisture_and_recovery(self):
        worlds = [generate_layout("fit-thermal", 2, {"rain": rain, "recent_rain": False}) for rain in (0.0, 0.3)]
        fit = ThermalFit()
        for world in worlds:
            world["entities"]["han-li"]["injury"] = 0.4
            truth = run(world, [], 24)
            for before, after in zip(truth["snapshots"], truth["snapshots"][1:]):
                fit.observe(before, after, ())
        weights = fit.finish()
        for world in worlds:
            truth = run(world, [], 24)
            check = {"entities": world["entities"], "weather": world["weather"]}
            for tick in range(1, 25):
                point = check["entities"]["han-li"]["position"]
                apply_thermal(weights, check, point, {}, tick, lambda *args, **kwargs: None)
            self.assertAlmostEqual(check["entities"]["han-li"]["injury"],
                                   truth["snapshots"][-1]["entities"]["han-li"]["injury"], places=5)
            np.testing.assert_allclose(check["entities"]["pine-1"]["moisture"],
                                       truth["snapshots"][-1]["entities"]["pine-1"]["moisture"], atol=1e-5)
