from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np

from worldmodel.ml.m2_environment_candidate import FIELD_SHAPE, _WeatherProjection
from worldmodel.ml.m2_weather_native import NativeWeather, _smoke_flux, build
from worldmodel.schema.world_state import WorldKey, WorldState
from worldmodel.sim.stage_a_environment import _near_water


@unittest.skipUnless(sys.platform == 'darwin', '需要 macOS 原生气象库')
class NativeWeatherTests(unittest.TestCase):
    def test_near_water_matches_reference_at_banks_and_chunk_edges(self):
        with TemporaryDirectory() as directory:
            native = NativeWeather(build(Path(directory) / 'm2-weather.dylib'))
            chunk = WorldState(WorldKey(16), flat_ground=0.).chunk((0, 0))
            self.assertEqual(native.near_water(chunk), 0.)
            rng = np.random.default_rng(16)
            for amount in (.01, .18, 1.):
                chunk.water_depth[:] = rng.uniform(0., amount, chunk.water_depth.shape)
                chunk.water_depth[1:-1, :] = 0.
                np.testing.assert_array_equal(native.near_water(chunk), _near_water(chunk))
                chunk.water_depth = chunk.water_depth[:, ::-1]
                np.testing.assert_array_equal(native.near_water(chunk), _near_water(chunk))

    def test_smoke_flux_matches_numpy_for_all_directions(self):
        with TemporaryDirectory() as directory:
            native = NativeWeather(build(Path(directory) / 'm2-weather.dylib'))
            rng = np.random.default_rng(42)
            density = rng.uniform(0., 1., FIELD_SHAPE)
            roof = rng.uniform(0., 1., FIELD_SHAPE)
            wind = rng.normal(0., 16., (*FIELD_SHAPE, 3))
            wind[:, ::3, ::3] = (-0., 0., -0.)
            for diffuse in (0., .00075):
                expected = _smoke_flux(density, wind, roof, diffuse)
                actual = native.smoke_flux(density, wind, roof, diffuse)
                fallback = native.smoke_flux(density[..., ::-1], wind, roof, diffuse)
                np.testing.assert_array_equal(np.asarray(actual).view(np.uint64), np.asarray(expected).view(np.uint64))
                np.testing.assert_array_equal(fallback, _smoke_flux(density[..., ::-1], wind, roof, diffuse))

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
