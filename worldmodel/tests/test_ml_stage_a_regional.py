import importlib.util
import unittest

import numpy as np

from worldmodel.ml.model_stage_a import INPUTS
from worldmodel.schema.units import AIR_CELLS


@unittest.skipUnless(importlib.util.find_spec("mlx"), "需要 MLX")
class RegionalWindTests(unittest.TestCase):
    def test_native_regional_statistics_match_every_feature(self):
        from pathlib import Path
        from shutil import which
        from tempfile import TemporaryDirectory

        from worldmodel.ml.stage_a_native import NativeWindow, build
        from worldmodel.ml.stage_a_regional import regional_features

        if which("clang") is None:
            self.skipTest("需要 clang")
        rng = np.random.default_rng(174)
        rows = rng.uniform(-30., 70., (4 * AIR_CELLS ** 2, INPUTS)).astype(np.float32)
        with TemporaryDirectory() as directory:
            native = NativeWindow(build(Path(directory) / "environment.dylib"))
            np.testing.assert_array_equal(native.regional_features(rows), regional_features(rows))

    def test_weights_correct_wind_at_every_cell_without_merging_inputs(self):
        from worldmodel.ml.stage_a_regional import RegionalWind

        width = 8
        tensors = {
            "mean": np.zeros(2 * INPUTS), "scale": np.ones(2 * INPUTS),
            "router.weight": np.zeros((6, 2 * INPUTS)), "router.bias": np.zeros(6),
            "encode.weight": np.zeros((6, 2 * INPUTS, width)), "encode.bias": np.zeros((6, width)),
            "hidden.weight": np.zeros((6, width, width)), "hidden.bias": np.zeros((6, width)),
            "decode.weight": np.zeros((6, width, 1)), "decode.bias": np.full((6, 1), .02),
        }
        cells = AIR_CELLS ** 2
        features = np.zeros((cells * 2, INPUTS), dtype=np.float32)
        forecast = np.zeros((len(features), 9), dtype=np.float32)
        forecast[:, 6] = np.linspace(0., 10., len(features))
        forecast[:, 4] = .1
        forecast.flags.writeable = False
        adjusted = RegionalWind(tensors)(features, forecast)
        np.testing.assert_allclose(adjusted[:, 6], forecast[:, 6] + .5)
        np.testing.assert_array_equal(adjusted[:, 4], forecast[:, 4])
        np.testing.assert_array_equal(adjusted[:, :4], forecast[:, :4])

    def test_rejects_partial_weights(self):
        from worldmodel.ml.stage_a_regional import RegionalWind

        with self.assertRaisesRegex(ValueError, "区域风"):
            RegionalWind({"mean": np.zeros(2 * INPUTS)})
