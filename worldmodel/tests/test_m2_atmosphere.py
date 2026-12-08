import json
import math
import unittest

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import WorldKey, WorldState
from worldmodel.sim.m2_atmosphere import Atmosphere
from worldmodel.sim.stage_a_environment import step as step_weather


def pulse(kind, position, amount=.8, tick=1):
    return {"kind": kind, "position": list(position), "amount": amount, "tick": tick}


class AtmosphereTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(1), flat_ground=0.)
        self.chunk = self.world.chunk((0, 0))

    def advance(self, atmosphere):
        self.world.tick += 1
        atmosphere.step(self.world)

    def test_advects_across_unloaded_chunk_boundary_without_losing_inventory(self):
        west = (-4, 2, 4)
        west_chunk = self.world.chunk((-1, 0))
        west_chunk.wind[1, 0, -1] = [12, 0, 0]
        self.world.chunks.pop((0, 0))
        atmosphere = Atmosphere.from_dict({
            "pulses": [pulse("miasma", west), pulse("ghost", west, .4)],
            "settling": {"miasma": [0, 0], "ghost": [0, 0]},
        })

        self.advance(atmosphere)

        before = atmosphere.sample(self.world, west)
        after = atmosphere.sample(self.world, (4, 2, 4))
        behind = atmosphere.sample(self.world, (-12, 2, 4))
        self.assertAlmostEqual(after["miasma"], .05)
        self.assertAlmostEqual(after["ghost"], .025)
        self.assertAlmostEqual(before["miasma"] + after["miasma"], .8)
        self.assertAlmostEqual(before["ghost"] + after["ghost"], .4)
        self.assertEqual(behind["miasma"], 0)
        self.assertEqual(set(self.world.chunks), {(-1, 0)})

    def test_converging_flux_keeps_overflow_in_its_original_cells(self):
        self.chunk.wind[1, 0, 0] = [24, 0, 0]
        self.chunk.wind[1, 0, 2] = [-24, 0, 0]
        positions = [(4, 2, 4), (12, 2, 4), (20, 2, 4)]
        atmosphere = Atmosphere.from_dict({
            "pulses": [pulse("ghost", pos, strength) for pos, strength in zip(positions, [.8, .95, .8])],
            "settling": {"ghost": [0, 0]},
        })

        self.advance(atmosphere)

        actual = [atmosphere.sample(self.world, pos)["ghost"] for pos in positions]
        self.assertAlmostEqual(actual[0], .775)
        self.assertAlmostEqual(actual[1], 1.)
        self.assertAlmostEqual(actual[2], .775)
        self.assertAlmostEqual(sum(actual), 2.55)

    def test_vertical_wind_moves_energy_into_the_high_air_layer(self):
        self.chunk.wind[1, 0, 0] = [0, 9.12, 0]
        atmosphere = Atmosphere.from_dict({"pulses": [pulse("demonic", (4, 2, 4))]})

        self.advance(atmosphere)

        self.assertAlmostEqual(atmosphere.sample(self.world, (4, 40, 4))["demonic"], .008)
        self.assertAlmostEqual(atmosphere.sample(self.world, (4, 2, 4))["demonic"], .792)

    def test_rain_settles_miasma_at_its_receiver_without_adding_it_to_clean_cells(self):
        self.chunk.rain[1, 0, 2] = 1
        atmosphere = Atmosphere.from_dict({
            "pulses": [pulse("miasma", (4, 2, 4)), pulse("miasma", (20, 2, 4))],
            "settling": {"miasma": [.12, .6]},
        })

        self.advance(atmosphere)

        dry = atmosphere.sample(self.world, (4, 2, 4))["miasma"]
        wet = atmosphere.sample(self.world, (20, 2, 4))["miasma"]
        self.assertAlmostEqual(dry, .796)
        self.assertAlmostEqual(wet, .776)
        self.assertEqual(atmosphere.sample(self.world, (12, 2, 4))["miasma"], 0)

    def test_rain_settles_new_arrivals_on_the_step_they_cross_into_it(self):
        self.chunk.wind[1, 0, 0, 0] = 24
        self.chunk.rain[1, 0, 1] = 1
        atmosphere = Atmosphere.from_dict({
            "pulses": [pulse("miasma", (4, 2, 4))],
            "settling": {"miasma": [0, 2.4]},
        })

        self.advance(atmosphere)

        self.assertAlmostEqual(atmosphere.sample(self.world, (4, 2, 4))["miasma"], .7)
        self.assertAlmostEqual(atmosphere.sample(self.world, (12, 2, 4))["miasma"], .09)

    def test_m1_weather_action_changes_the_downwind_receiver(self):
        for direction in (-1, 1):
            with self.subTest(direction=direction):
                world = WorldState(WorldKey(1), flat_ground=0.)
                world.chunk((0, 0))
                atmosphere = Atmosphere.from_dict({
                    "pulses": [pulse("ghost", (12, 2, 4))],
                    "settling": {"ghost": [0, 0]},
                })

                world.tick = 1
                step_weather(world, StepContext((Action("wind", vector=(24 * direction, 0, 0)),)))
                atmosphere.step(world)

                self.assertGreater(atmosphere.sample(world, (12 + 8 * direction, 2, 4))["ghost"], 0)
                self.assertEqual(atmosphere.sample(world, (12 - 8 * direction, 2, 4))["ghost"], 0)

    def test_fixed_miasma_source_scales_with_humidity_and_stops_at_end_tick(self):
        dry, wet = (4, 2, 4), (20, 2, 4)
        self.chunk.humidity[1, 0, 0] = .2
        self.chunk.humidity[1, 0, 2] = .8
        atmosphere = Atmosphere.from_dict({
            "sources": [{"kind": "miasma", "position": list(pos), "strength": .6, "end_tick": 2}
                        for pos in (dry, wet)],
        })

        self.advance(atmosphere)
        first_dry = atmosphere.sample(self.world, dry)["miasma"]
        first_wet = atmosphere.sample(self.world, wet)["miasma"]
        self.assertGreater(first_dry, 0)
        self.assertAlmostEqual(first_wet, 4 * first_dry)

        self.advance(atmosphere)
        new_wet = atmosphere.sample(self.world, wet)["miasma"]
        self.assertGreaterEqual(new_wet, 0)
        self.assertLess(new_wet, first_wet)

    def test_barrier_blocks_only_its_channel_and_reflects_blocked_inventory(self):
        source, receiver = (4, 2, 4), (12, 2, 4)
        self.chunk.wind[1, 0, 0] = [24, 0, 0]
        atmosphere = Atmosphere.from_dict({
            "pulses": [pulse("miasma", source), pulse("ghost", source)],
            "settling": {"miasma": [0, 0], "ghost": [0, 0]},
            "barriers": [{"center": [8, 2, 4], "half": [1, 4, 4], "attenuation": {"ghost": 1}}],
        })

        self.advance(atmosphere)

        self.assertAlmostEqual(atmosphere.sample(self.world, receiver)["miasma"], .1)
        self.assertEqual(atmosphere.sample(self.world, receiver)["ghost"], 0)
        self.assertAlmostEqual(atmosphere.sample(self.world, source)["ghost"], .8)

    def test_wind_moving_away_from_outer_face_does_not_touch_barrier_inventory(self):
        source, receiver = (12, 2, 4), (20, 2, 4)
        self.chunk.wind[1, 0, 1, 0] = 24
        atmosphere = Atmosphere.from_dict({
            "pulses": [pulse("ghost", source)],
            "settling": {"ghost": [0, 0]},
            "barriers": [{"center": [8, 2, 4], "half": [4, 4, 4], "attenuation": {"ghost": 1}}],
        })

        self.advance(atmosphere)

        self.assertAlmostEqual(atmosphere.sample(self.world, receiver)["ghost"], .1)

    def test_terrain_ridge_blocks_surface_air_but_leaves_the_high_layer_open(self):
        self.chunk.height[:, 2] = 10
        self.chunk.wind[1:3, 0, 0, 0] = 24
        atmosphere = Atmosphere.from_dict({
            "pulses": [pulse("ghost", (4, 2, 4)), pulse("ghost", (4, 40, 4))],
            "settling": {"ghost": [0, 0]},
        })

        self.advance(atmosphere)

        self.assertEqual(atmosphere.sample(self.world, (12, 2, 4))["ghost"], 0)
        self.assertAlmostEqual(atmosphere.sample(self.world, (4, 2, 4))["ghost"], .8)
        self.assertAlmostEqual(atmosphere.sample(self.world, (12, 40, 4))["ghost"], .1)

    def test_m1_smoke_is_independent_from_yin_souls_and_monster_aura(self):
        position = (4, 2, 4)
        self.chunk.smoke[1, 0, 0] = .6
        atmosphere = Atmosphere.from_dict({
            "pulses": [pulse("yin_soul", position, .2), pulse("yao", position, .3)],
        })
        self.advance(atmosphere)

        self.assertEqual(atmosphere.sample(self.world, position)["smoke"], .6)
        self.chunk.smoke.fill(0)
        actual = atmosphere.sample(self.world, position)
        self.assertEqual(actual["smoke"], 0)
        self.assertEqual(actual["yin_soul"], .2)
        self.assertEqual(actual["yao"], .3)

    def test_reading_offscreen_smoke_uses_its_saved_m1_inventory(self):
        self.chunk.smoke[1, 0, 0] = .6
        self.world.chunks.pop((0, 0))
        self.world.offscreen_coords = {(0, 0)}
        self.world.passive_snapshot = {(0, 0): self.chunk}.get
        atmosphere = Atmosphere.from_dict({})

        self.assertEqual(atmosphere.sample(self.world, (4, 2, 4))["smoke"], .6)
        self.assertFalse(self.world.chunks)

    def test_temperature_volumes_respect_boundaries_and_range(self):
        self.chunk.temp.fill(20)
        atmosphere = Atmosphere.from_dict({
            "temperature_zones": [
                {"center": [4, 2, 4], "half": [4, 2, 4], "delta_c": -180},
                {"center": [12, 2, 4], "half": [4, 2, 4], "delta_c": 1300},
            ],
        })

        self.assertEqual(atmosphere.sample(self.world, (4, 2, 4))["temperature_c"], -100)
        self.assertEqual(atmosphere.sample(self.world, (8, 2, 4))["temperature_c"], 1200)
        self.assertEqual(atmosphere.sample(self.world, (16, 2, 4))["temperature_c"], 20)
        self.assertEqual(self.world.ambient((4, 2, 4)).temp, 20)

    def test_round_trip_preserves_inventory_and_does_not_reemit_a_pulse(self):
        position = (4, 2, 4)
        atmosphere = Atmosphere.from_dict({"pulses": [pulse("malice", position, .3), pulse("malice", position, .4, 2)]})
        self.advance(atmosphere)

        round_trip = Atmosphere.from_dict(json.loads(json.dumps(atmosphere.to_dict())))
        round_trip.step(self.world)
        self.assertEqual(round_trip.sample(self.world, position)["malice"], .3)

        self.world.tick = 2
        atmosphere.step(self.world)
        round_trip.step(self.world)
        self.assertEqual(round_trip.to_dict(), atmosphere.to_dict())
        self.assertAlmostEqual(round_trip.sample(self.world, position)["malice"], .7)

    def test_failed_terrain_read_keeps_pending_pulses_and_can_retry_same_step(self):
        available = False

        def terrain(key, coord):
            if coord == (1, 0) and not available:
                raise RuntimeError("terrain not available")
            return generate_chunk(key, coord)

        world = WorldState(WorldKey(1), generator=terrain)
        position = (124, 1000, 4)
        world.chunk((0, 0)).wind[3, 0, -1, 0] = 24
        atmosphere = Atmosphere.from_dict({"pulses": [pulse("demonic", position)]})
        before = atmosphere.to_dict()

        world.tick = 1
        with self.assertRaises(RuntimeError):
            atmosphere.step(world)
        self.assertEqual(atmosphere.to_dict(), before)

        available = True
        atmosphere.step(world)
        self.assertAlmostEqual(atmosphere.sample(world, position)["demonic"], .7)
        self.assertAlmostEqual(atmosphere.sample(world, (132, 1000, 4))["demonic"], .1)

    def test_inactive_atmosphere_does_not_allocate_or_load_chunks(self):
        atmosphere = Atmosphere.from_dict({})
        before = atmosphere.to_dict()

        self.advance(atmosphere)

        self.assertEqual(atmosphere.to_dict(), before)
        self.assertEqual(set(self.world.chunks), {(0, 0)})
        self.assertFalse(self.world.passive_chunks)

    def test_invalid_inputs_are_rejected_before_simulation(self):
        for data in (
            {"pulses": [pulse("ghost", (4, 2, 4), math.nan)]},
            {"pulses": [pulse("unknown", (4, 2, 4))]},
            {"pulses": [pulse("ghost", (4, 2, 4), -.1)]},
            {"pulses": [pulse("ghost", (4, 2, 4), tick=True)]},
            {"last_tick": 1, "pulses": [pulse("ghost", (4, 2, 4), tick=1)]},
            {"settling": {"ghost": [0, 25]}},
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                Atmosphere.from_dict(data)


if __name__ == "__main__":
    unittest.main()
