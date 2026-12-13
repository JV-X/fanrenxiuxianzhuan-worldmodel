from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np

from worldmodel.ml.m2_environment_candidate import FIELD_SHAPE, _WeatherProjection
from worldmodel.ml.m2_weather_native import NativeWeather, build


@unittest.skipUnless(sys.platform == 'darwin', '需要 macOS 原生气象库')
class NativeWeatherTests(unittest.TestCase):
    def test_weather_layers_match_reference(self):
        with TemporaryDirectory() as directory:
            publish = NativeWeather(build(Path(directory) / 'm2-weather.dylib'))
            rng = np.random.default_rng(508)
            for index in range(60):
                shape = FIELD_SHAPE
                dry = index % 2 == 0
                before = dict(
                    humidity=rng.uniform(0., 1., shape), fog=np.zeros(shape) if dry else rng.uniform(0., 1., shape),
                    base_humidity=rng.uniform(0., 1.), temp=np.zeros(shape), wind=np.zeros((*shape, 3)),
                    roof=np.zeros(shape), rain=np.zeros(shape), storm=np.zeros(shape), light=np.zeros(shape),
                )
                projection = dict(
                    height=rng.uniform(-90., 1300., shape), cover=rng.uniform(0., 1., shape[-2:]),
                    water=0. if dry else rng.uniform(0., 1., shape), rain=rng.uniform(0., 1., shape),
                    light=rng.uniform(.05, 1., shape), wind=rng.normal(0., 12., (*shape, 3)), storm=.2,
                )
                coefficients = rng.uniform(-.9, 2.2, (shape[0], 6))
                expected, actual = (SimpleNamespace(**projection, chunk=SimpleNamespace(**{
                    key: value.copy() if isinstance(value, np.ndarray) else value for key, value in before.items()
                })) for _ in range(2))
                self.assertEqual(publish(actual, coefficients), _WeatherProjection.publish(expected, coefficients))
                for key in ('temp', 'wind', 'humidity', 'fog', 'roof', 'rain', 'storm', 'light'):
                    np.testing.assert_array_equal(getattr(actual.chunk, key), getattr(expected.chunk, key))
