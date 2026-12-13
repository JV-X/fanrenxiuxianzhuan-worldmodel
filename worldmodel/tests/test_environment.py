import unittest
from math import hypot

import numpy as np

from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.environment_geometry import AirGeometry
from worldmodel.sim.stage_a_environment import add_light, add_smoke, sound_level, step


def _world(*coords):
    world = WorldState(WorldKey(169), flat_ground=0.0)
    for coord in coords or ((0, 0),):
        world.chunk(coord)
    return world


def _advance(world, ticks, *actions):
    strikes = []
    for tick in range(ticks):
        world.tick += 1
        context = StepContext(actions=actions if tick == 0 else ())
        step(world, context)
        strikes.extend(context.lightning)
    return strikes


def _rock(world, name, center, half):
    world.add(Entity(name, 'rock', center, static=True, half=half))


def _speed(world, point):
    return hypot(*world.ambient(point).wind)


def _smoke_center(world):
    mass = x_sum = z_sum = 0.0
    centers = np.arange(16) * 8 + 4
    for (cx, cz), chunk in world.chunks.items():
        mass += chunk.smoke.sum()
        x_sum += (chunk.smoke * (centers + 128 * cx)).sum()
        z_sum += (chunk.smoke * (centers + 128 * cz)[None, :, None]).sum()
    return x_sum / mass, z_sum / mass


class EnvironmentTests(unittest.TestCase):
    def test_interpolation_preserves_coordinate_precision_for_same_numeric_value(self):
        boundary = 1 << 19
        world = _world((boundary - 1, 0), (boundary, 0))
        world.chunks[boundary - 1, 0].water_depth.fill(1.)
        world.chunks[boundary, 0].water_depth.fill(3.)
        x = float(boundary * 128)

        self.assertEqual(world.surface(x, 66.).water_depth, 2.)
        self.assertEqual(world.surface(np.float32(x), 66.).water_depth, 3.)

    def test_field_interpolation_follows_live_and_passive_chunk_replacement(self):
        world = _world((-1, 0), (0, 0))
        west, east = world.chunks[(-1, 0)], world.chunks[(0, 0)]
        west.water_depth.fill(1.)
        east.water_depth.fill(3.)
        west.wind[..., 0] = 2.
        east.wind[..., 0] = 6.
        position = (-1., 2., 68.)

        self.assertEqual(world.surface(position[0], position[2]).water_depth, 1.5)
        self.assertEqual(world.wind_at(position)[0], 3.5)
        world.remember_passive(world.chunks.pop((0, 0)))
        self.assertEqual(world.surface(position[0], position[2]).water_depth, 1.5)
        self.assertEqual(world.wind_at(position)[0], 2.)

        del world.passive_chunks[(0, 0)]
        self.assertEqual(world.surface(position[0], position[2]).water_depth, 1.)
        arrived = world.chunk((0, 0))
        arrived.water_depth.fill(5.)
        arrived.wind[..., 0] = 10.
        self.assertEqual(world.surface(position[0], position[2]).water_depth, 2.)
        self.assertEqual(world.wind_at(position)[0], 5.)

    def test_neighbor_activation_preserves_local_vertical_roof_sample(self):
        class MeasuringGeometry(AirGeometry):
            def __init__(self):
                super().__init__()
                self.vertical_samples = 0

            def _roof_ray(self, world, grid, offset):
                if offset == (0.0, 24.0, 0.0):
                    self.vertical_samples += 1
                return super()._roof_ray(world, grid, offset)

        world = _world()
        _rock(world, '屋顶', (60, 10, 68), (16, 1, 16))
        geometry = MeasuringGeometry()
        world.environment_cache['air_geometry'] = geometry
        _advance(world, 72, Action('weather', vector=(0.6, 0, 0)))
        before = geometry.vertical_samples
        self.assertGreater(before, 0)

        world.chunk((1, 0))
        _advance(world, 1)

        self.assertEqual(world.ambient((60, 2, 68)).roof, 1.0)
        self.assertEqual(geometry.vertical_samples, before)

    def test_r01_06_roof_rays_distinguish_eaves_and_indoor(self):
        world = _world()
        _rock(world, '屋顶', (60, 10, 68), (16, 1, 16))
        weather = Action('weather', vector=(0.8, 0.2, 0))
        wind = Action('wind', vector=(20, 0, 0))
        world.tick = world.day_ticks // 2 - 100
        _advance(world, 100, weather, wind)
        exposed = world.ambient((36, 2, 68))
        eaves = world.ambient((44, 2, 68))
        indoor = world.ambient((60, 2, 68))
        self.assertEqual((exposed.roof, eaves.roof, indoor.roof), (0.0, 0.5, 1.0))
        self.assertGreater(exposed.rain, eaves.rain)
        self.assertGreater(eaves.rain, 0.0)
        self.assertEqual(indoor.rain, 0.0)
        self.assertLessEqual(hypot(*indoor.wind), hypot(*exposed.wind) * 0.15)
        self.assertLess(indoor.light, exposed.light * 0.25)

    def test_r01_06_removing_a_small_roof_refreshes_the_shared_rays(self):
        world = _world()
        location = (60, 2, 68)
        _rock(world, '薄屋顶', (60, 3.5, 68), (0.9, 0.25, 0.9))
        _advance(world, 72, Action('weather', vector=(0.6, 0, 0)), Action('wind'))
        self.assertEqual(world.ambient(location).rain, 0.0)
        world.entities['薄屋顶'].integrity = 0
        _advance(world, 1)
        self.assertAlmostEqual(world.ambient(location).rain, 0.6)

    def test_r01_08_smoke_and_wind_have_no_seam_step(self):
        world = _world((0, 0), (1, 0))
        _advance(world, 96, Action('wind', vector=(18, 0, 0)),
                 Action('wind', region=(1, 0), vector=(12, 0, 6)))
        add_smoke(world, (124, 2, 68), 1.0)
        _advance(world, 36)
        left = world.ambient((127.999, 2, 68))
        right = world.ambient((128.001, 2, 68))
        np.testing.assert_allclose(left.wind, right.wind, atol=0.005)
        self.assertAlmostEqual(left.smoke, right.smoke, places=3)
        self.assertGreater(world.chunks[(1, 0)].smoke.sum(), 0.1)
        self.assertEqual(set(world.chunks), {(0, 0), (1, 0)})

    def test_r02_01_light_and_temperature_follow_a_full_day(self):
        world = _world()
        self.assertEqual(world.day_ticks, 34560)
        world.day_ticks = 240
        point = (60, 2, 68)
        _advance(world, 1)
        night = world.ambient(point)
        _advance(world, 119)
        noon = world.ambient(point)
        _advance(world, 120)
        next_night = world.ambient(point)
        self.assertAlmostEqual(night.light, 0.05, places=3)
        self.assertAlmostEqual(noon.light, 1.0, places=4)
        self.assertAlmostEqual(noon.temp - night.temp, 8.0, places=2)
        self.assertAlmostEqual(next_night.temp, night.temp, places=2)

    def test_r02_02_local_rain_ramps_and_fades_across_a_24m_band(self):
        world = _world((0, 0), (1, 0))
        location = (60, 2, 68)
        local_rain = Action('weather', vector=(0.6, 0, 0), region=(0, 0))
        _advance(world, 1, local_rain)
        self.assertGreater(world.ambient(location).rain, 0)
        self.assertLess(world.ambient(location).rain, 0.03)
        _advance(world, 23)
        self.assertLess(world.ambient(location).rain, 0.55)
        _advance(world, 48)
        self.assertAlmostEqual(world.ambient(location).rain, 0.6)
        gradient = [world.ambient((x, 2, 68)).rain for x in (108, 124, 128, 132, 148)]
        self.assertEqual(sorted(gradient, reverse=True), gradient)
        self.assertAlmostEqual(gradient[0], 0.6)
        self.assertAlmostEqual(gradient[2], 0.3)
        self.assertAlmostEqual(gradient[-1], 0.0)

    def test_r02_03_macro_wind_differs_between_distant_regions(self):
        world = WorldState(WorldKey(169))
        world.chunk((0, 0))
        world.chunk((250, 0))
        _advance(world, 72)
        west = world.ambient((60, 750, 68)).wind
        east = world.ambient((32060, 750, 68)).wind
        self.assertGreater(hypot(*(a - b for a, b in zip(west, east))), 0.25)

    def test_r06_04_publishes_the_same_smooth_three_axis_wind(self):
        world = _world()
        point = (60, 2, 68)
        _advance(world, 96, Action('wind', vector=(2, 0, 0)))
        mild = _speed(world, point)
        _advance(world, 1, Action('wind', vector=(20, 3, 0)))
        changing = _speed(world, point)
        _advance(world, 60)
        strong = world.ambient(point).wind
        self.assertLess(abs(mild - 2), 0.5)
        self.assertLess(mild, changing)
        self.assertLess(changing, 5)
        self.assertGreater(strong[0], 19)
        self.assertGreater(strong[1], 2)
        np.testing.assert_allclose(strong, world.chunks[(0, 0)].wind[1, 8, 7])

    def test_r02_04_ridge_deflects_and_shelters_while_valley_accelerates(self):
        exposed, ridge, valley = (_world() for _ in range(3))
        _rock(ridge, '山脊', (48, 8, 64), (4, 8, 16))
        _rock(valley, '南坡', (64, 8, 52), (24, 8, 2))
        _rock(valley, '北坡', (64, 8, 76), (24, 8, 2))
        for world in (exposed, ridge, valley):
            _advance(world, 72, Action('wind', vector=(15, 0, 0)))
        point = (60, 2, 68)
        self.assertGreater(_speed(exposed, point), 14)
        self.assertLessEqual(_speed(ridge, point), 4)
        self.assertGreater(_speed(valley, point), 18)
        redirected = ridge.ambient((36, 2, 68)).wind
        self.assertGreater(hypot(redirected[1], redirected[2]), 1.0)

    def test_r02_04_heightfield_can_create_a_leeward_zone(self):
        world = _world()
        world.chunks[(0, 0)].height[:, 10:15] = (0, 8, 16, 8, 0)
        _advance(world, 72, Action('wind', vector=(15, 0, 0)))
        self.assertLessEqual(_speed(world, (60, 2, 68)), 4.0)
        self.assertGreater(_speed(world, (100, 2, 68)), 13.0)

    def test_r02_04_oblique_wind_queries_terrain_at_signed_chunk_edges(self):
        world = _world((-1, 0), (0, 0))
        world.chunks[(0, 0)].height[8, 8] = 2.0
        _advance(world, 72, Action('wind', vector=(-6.0, 0.0, -10.392304845)))
        np.testing.assert_allclose(world.ambient((4, 2, 68)).wind,
                                   (-6.0, 0.0, -10.392304845), atol=0.5)

    def test_r02_05_altitude_shelter_and_near_water_affect_temperature(self):
        world = _world()
        _rock(world, '洞顶', (36, 12, 68), (16, 2, 16))
        world.chunks[(0, 0)].water_depth[16:18, 16:18] = 1.0
        world.tick = world.day_ticks // 2 - 1
        _advance(world, 1)
        dry = world.ambient((92, 2, 68)).temp
        elevated = world.ambient((92, 500, 68)).temp
        cave = world.ambient((36, 2, 68)).temp
        pond = world.ambient((68, 2, 68)).temp
        self.assertAlmostEqual(dry - elevated, 3, delta=0.16)
        self.assertLess(abs(cave - 16), abs(pond - 16))
        self.assertLess(pond, dry)

    def test_r02_06_sun_and_wind_dry_humid_air_faster(self):
        warm = _world()
        cold = _world()
        warm.tick = warm.day_ticks // 2
        for world, wind in ((warm, (20, 0, 0)), (cold, (0, 0, 0))):
            world.chunks[(0, 0)].humidity.fill(0.93)
            _advance(world, 120, Action('wind', vector=wind))
        self.assertLess(warm.ambient((60, 2, 68)).humidity + 0.10,
                        cold.ambient((60, 2, 68)).humidity)

    def test_r02_07_ordinary_rain_for_43200_steps_never_produces_lightning(self):
        world = _world()
        strikes = _advance(world, 43200, Action('weather', vector=(0.6, 0, 0)))
        self.assertAlmostEqual(world.ambient((60, 2, 68)).rain, 0.6)
        self.assertEqual(strikes, [])

    def test_r02_07_lightning_requires_both_thresholds_and_is_reproducible(self):
        dry_storm, near_zero, thunderstorm, replay = (_world() for _ in range(4))
        self.assertEqual(_advance(dry_storm, 1200, Action('weather', vector=(0.1, 1, 0))), [])
        self.assertEqual(_advance(near_zero, 1200, Action('weather', vector=(1, 0.05, 0))), [])
        strength = Action('weather', vector=(0.95, 0.95, 0))
        strikes = _advance(thunderstorm, 1200, strength)
        self.assertGreater(len(strikes), 0)
        self.assertEqual(strikes, _advance(replay, 1200, strength))

    def test_r02_08_cool_wet_pond_grows_fog_then_wind_clears_it(self):
        still, windy = _world(), _world()
        point = (60, 2, 68)
        for world in (still, windy):
            chunk = world.chunks[(0, 0)]
            chunk.base_temp = 12.0
            chunk.base_humidity = 0.80
            chunk.humidity.fill(0.90)
            chunk.water_depth[12:20, 12:20] = 1.0
            _advance(world, 360, Action('wind', vector=(0, 0, 0)))
            self.assertGreater(world.ambient(point).fog, 0.20)
        _advance(still, 480)
        _advance(windy, 480, Action('wind', vector=(12, 0, 0)))
        self.assertGreater(still.ambient(point).fog, 0.20)
        self.assertLess(windy.ambient(point).fog, 0.10)

    def test_r06_03_existing_smoke_rises_turns_with_wind_and_washes_out(self):
        dry, rainy = _world(), _world()
        origin = (60, 2, 68)
        for world, rain in ((dry, 0), (rainy, 1)):
            _advance(world, 96, Action('wind', vector=(15, 0, 0)),
                     Action('weather', vector=(rain, 0, 0)))
            add_smoke(world, origin, 1.0)
            _advance(world, 24)
        x_before, z_before = _smoke_center(dry)
        self.assertGreater(x_before, origin[0] + 10)
        self.assertGreater(dry.chunks[(0, 0)].smoke[2].sum(), 0.02)
        for world in (dry, rainy):
            _advance(world, 48, Action('wind', vector=(0, 0, 15)))
        x_after, z_after = _smoke_center(dry)
        self.assertGreater(z_after - z_before, 2 * (x_after - x_before))
        self.assertLess(rainy.chunks[(0, 0)].smoke.sum(), dry.chunks[(0, 0)].smoke.sum() * 0.6)

    def test_r06_03_smoke_does_not_cross_the_rock_between_air_cells(self):
        open_air, walled = _world(), _world()
        _rock(walled, '风道岩墙', (64, 8, 68), (1, 8, 24))
        origin, far_side = (60, 2, 68), (68, 2, 68)
        for world in (open_air, walled):
            _advance(world, 72, Action('wind', vector=(18, 0, 0)))
            add_smoke(world, origin, 1.0)
            _advance(world, 12)
        self.assertGreater(open_air.ambient(far_side).smoke, 0.30)
        self.assertLess(walled.ambient(far_side).smoke, 0.01)
        self.assertGreater(walled.ambient(origin).smoke, 0.30)

    def test_r06_03_smoke_leaves_the_top_of_a_narrow_solid_source(self):
        world = _world()
        world.add(Entity('松木', 'dry_wood', (60, 1, 60), static=True, half=(0.5, 1, 0.5)))
        _advance(world, 72, Action('wind', vector=(20, 0, 0)))
        self.assertEqual(world.ambient((60, 2, 60)).roof, 0.0)
        add_smoke(world, (60, 1.75, 60), 1.0)
        _advance(world, 24)
        initial_x, initial_z = _smoke_center(world)
        self.assertGreater(initial_x, 60.1)
        _advance(world, 48, Action('wind', vector=(0, 0, 20)))
        self.assertGreater(_smoke_center(world)[1], initial_z + 0.1)

    def test_r06_07_artificial_light_and_sound_respect_rock_cover(self):
        world = _world()
        _rock(world, '岩墙', (68, 7, 68), (2, 7, 12))
        torch = (60, 2, 68)
        shaded = (76, 2, 68)
        unshaded = (44, 2, 68)
        _advance(world, 1)
        night = world.ambient(shaded).light
        add_light(world, torch, 1.0, radius=24.0)
        self.assertGreater(world.ambient(torch).light, 0.8)
        self.assertGreater(world.ambient(unshaded).light, night * 3)
        self.assertAlmostEqual(world.ambient(shaded).light, night)
        self.assertLess(sound_level(world, torch, shaded, 10.0),
                        sound_level(world, torch, unshaded, 10.0) * 0.35)
        self.assertLess(sound_level(world, torch, unshaded, 10.0),
                        sound_level(world, torch, (52, 2, 68), 10.0))
        _advance(world, 1)
        self.assertAlmostEqual(world.ambient(torch).light, night)

    def test_stationary_light_reuses_rays_and_invalidates_a_moved_blocker(self):
        from unittest.mock import patch
        from worldmodel.sim import stage_a_environment

        world = _world()
        wall = _rock(world, '测试岩墙', (68, 7, 68), (2, 7, 12))
        if wall is None:
            wall = world.entities['测试岩墙']
        _advance(world, 1)
        torch = (60., 2., 68.)
        shaded = (76., 2., 68.)
        dark = world.ambient(shaded).light
        with patch.object(stage_a_environment, '_light_factors', wraps=stage_a_environment._light_factors) as rays:
            add_light(world, torch, 1.)
            first = rays.call_count
            self.assertGreater(first, 0)
            add_light(world, torch, .8)
            self.assertEqual(rays.call_count, first)
            self.assertEqual(world.ambient(shaded).light, dark)
            wall.pos = (100., 7., 68.)
            add_light(world, torch, 1.)
            self.assertGreater(rays.call_count, first)
            self.assertGreater(world.ambient(shaded).light, dark)

            # 当步地形变形后，下一步的空气格位置也会更新。
            world.chunks[0, 0].height.fill(.5)
            add_light(world, torch, .5)
            before_geometry_sync = rays.call_count
            _advance(world, 1)
            add_light(world, torch, .5)
            self.assertGreater(rays.call_count, before_geometry_sync)

    def test_flat_ground_point_light_skips_underground_rays_and_keeps_every_visible_cell(self):
        from unittest.mock import patch
        from worldmodel.sim import stage_a_environment
        from worldmodel.sim.environment_geometry import geometry_for
        from worldmodel.sim.geometry import line_blocked

        world = _world()
        _rock(world, '岩墙', (68, 7, 68), (2, 7, 12))
        _advance(world, 1)
        torch = (60., 2., 68.)
        chunk = world.chunks[0, 0]
        points = geometry_for(world).grids[0, 0].points
        distances = np.sqrt(np.sum((points - torch) ** 2, axis=-1))
        expected = chunk.light.copy()
        for index in zip(*np.nonzero(distances < 24.)):
            if not line_blocked(world, torch, tuple(points[index])):
                expected[index] = min(1., expected[index] + (1. - distances[index] / 24.) ** 2)

        with patch.object(stage_a_environment, 'line_blocked', wraps=line_blocked) as terrain_rays:
            add_light(world, torch, 1.)
        np.testing.assert_array_equal(chunk.light, expected)
        self.assertEqual(terrain_rays.call_count, 0)

    def test_r10_04_timed_weather_and_summed_wind_ease_back_to_climate(self):
        world = _world()
        point = (60, 2, 68)
        _advance(world, 72)
        baseline = _speed(world, point)
        _advance(world, 90, Action('wind', vector=(30, 0, 0), source='甲', duration=90),
                 Action('wind', vector=(25, 0, 0), source='乙', duration=90),
                 Action('weather', vector=(0.6, 0.0, 0.0), duration=90))
        windy, rainy = _speed(world, point), world.ambient(point).rain
        self.assertGreater(windy, 40)
        self.assertLessEqual(windy, 45.001)
        samples = []
        for _ in range(72):
            _advance(world, 1)
            samples.append((_speed(world, point), world.ambient(point).rain))
        speeds, rains = zip((windy, rainy), *samples)
        self.assertGreater(samples[0][0], windy * 0.85)
        self.assertGreater(samples[0][1], rainy * 0.85)
        self.assertTrue(all(a >= b for a, b in zip(speeds, speeds[1:])))
        self.assertTrue(all(a >= b for a, b in zip(rains, rains[1:])))
        self.assertAlmostEqual(samples[-1][0], baseline, delta=2.0)
        self.assertAlmostEqual(samples[-1][1], 0, places=6)
