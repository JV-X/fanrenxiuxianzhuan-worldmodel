from copy import deepcopy
import unittest


def weather(rain=0.0, *, cloud=0.2, light=1.0, thunder=0.0, wind=(0, 0, 0)):
    actual = {"rain": rain, "cloud": cloud, "light": light, "thunder": thunder, "wind": list(wind)}
    return {**actual, "target": actual, "rain_history": 0.0, "last_rain_tick": None}


def smoke(tick, position, density):
    return {"id": f"smoke:pine-1:{tick}", "source_id": "pine-1", "region_id": "ridge",
            "position": position, "density": density}


def smoke_map(*particles):
    return {particle["id"]: particle for particle in particles}


class WorldAtmosphereTests(unittest.TestCase):
    def test_independent_calibration_cases_provide_weather_lightning_and_dry_and_wet_smoke_labels(self):
        from stage2.simulator import run
        from stage4.world_atmosphere import atmosphere_calibration_cases, atmosphere_rows, fit_atmosphere

        rows = []
        seeds = set()
        for case in atmosphere_calibration_cases():
            initial = case["initial"]
            seeds.add(initial["seed"])
            for actions in case["branches"].values():
                trace = run(initial, actions, case["duration_ticks"])
                frames = trace["snapshots"]
                for before, after in zip(frames, frames[1:]):
                    rows.extend(atmosphere_rows(before, after, trace["events"], after["tick"], seed=initial["seed"]))
        fitted = fit_atmosphere(rows)
        samples = fitted["samples"]

        self.assertGreater(len(seeds), 1)
        self.assertTrue(all(seed >> 54 == 1 for seed in seeds))
        self.assertTrue(all(count > 0 for count in samples["rates"].values()))
        self.assertTrue(0 < samples["lightning_positive"] < samples["lightning"])
        self.assertGreater(samples["smoke_wind"], 0)
        self.assertGreater(samples["smoke_emission"], 0)
        self.assertEqual(samples["smoke_rain_range"][0], 0.0)
        self.assertGreater(samples["smoke_rain_range"][1], 0.5)
        self.assertAlmostEqual(fitted["smoke"]["density_floor"], 0.2)

    def test_labeled_destination_drives_local_change_and_preserves_rain_memory_after_stopping(self):
        from stage4.world_atmosphere import advance_atmosphere, atmosphere_rows, fit_atmosphere

        before = {"weather": {"ridge": weather(cloud=0.4, light=0.8)}}
        after = {"weather": {"ridge": weather(0.125, cloud=0.65, light=0.55,
                                              thunder=0.25, wind=(0.25, -0.25, 0))}}
        after["weather"]["ridge"]["target"] = {"rain": 0.9, "cloud": 1.0, "light": 0.0,
                                                  "thunder": 1.0, "wind": [2, -1, 0]}
        after["weather"]["ridge"]["rain_history"] = 0.125 / 48
        weights = fit_atmosphere(atmosphere_rows(before, after, [], 1))

        ridge = deepcopy(after["weather"]["ridge"])
        ridge["rain"] = 0.4
        ridge["rain_history"] = 2.0
        ridge["target"]["rain"] = 0.0
        ridge["target"]["thunder"] = 0.0
        wetland = weather()
        world = {"seed": 9, "weather": {"ridge": ridge, "wetland": wetland}}
        advance_atmosphere(weights, world, 4, self.fail, dt_ticks=4)

        self.assertEqual(ridge["rain"], 0.0)
        self.assertEqual(ridge["last_rain_tick"], 3)
        self.assertAlmostEqual(ridge["rain_history"], 2.0 + (0.275 + 0.15 + 0.025) / 48)
        self.assertEqual(ridge["cloud"], 1.0)
        self.assertEqual(ridge["light"], 0.0)
        self.assertEqual(ridge["thunder"], 0.0)
        self.assertEqual(ridge["wind"], [1.25, -1, 0])
        self.assertEqual(wetland, weather())
        advance_atmosphere(weights, world, 5, self.fail)
        self.assertEqual(ridge["last_rain_tick"], 3)
        self.assertAlmostEqual(ridge["rain_history"], 2.0 + 0.45 / 48)

    def test_weather_lightning_uses_a_seeded_index_at_every_crossed_second(self):
        from stage4.world_atmosphere import advance_atmosphere, atmosphere_rows, fit_atmosphere

        frame = {"world_id": "storm:37", "weather": {"ridge": weather(1.0, thunder=1.0)}}
        positive = {24, 48, 72, 96, 120, 216, 240, 264}
        events = [{"tick": tick, "kind": "weather_lightning", "details": {"region_id": "ridge", "source": "weather"}}
                  for tick in positive]
        events.append({"tick": 144, "kind": "spell_hit", "details": {"region_id": "ridge", "spell": "lightning"}})
        rows = []
        for tick in range(24, 265, 24):
            rows.extend(atmosphere_rows(frame, frame, events, tick))
        weights = fit_atmosphere(rows)

        emitted = []
        world = {"seed": 42, "weather": deepcopy(frame["weather"])}
        advance_atmosphere(weights, world, 144, lambda *args, **details: emitted.append((args, details)), dt_ticks=144)

        self.assertEqual([args for args, _ in emitted],
                         [(tick, "weather_lightning", []) for tick in (48, 72, 96, 120, 144)])
        self.assertTrue(all(details == {"region_id": "ridge", "source": "weather", "intensity": 1.0}
                            for _, details in emitted))
        self.assertEqual(weights["samples"]["lightning_positive"], 8)

    def test_smoke_fits_release_cadence_then_drifts_and_decays_in_current_regional_weather(self):
        from stage4.world_atmosphere import advance_smoke, atmosphere_rows, fit_atmosphere

        pine = {"kind": "pine", "burning": True, "fire": 0.1, "position": [1, 1, 1], "region": "ridge"}
        dry = {"ridge": weather(wind=(2, 0, -4))}
        wet = {"ridge": weather(0.5, wind=(2, 0, -4))}
        before = {"weather": dry, "entities": {"pine-1": pine}, "smoke": smoke_map(smoke(1, [1, 3, 1], 0.3))}
        after_dry = {**before, "smoke": smoke_map(smoke(1, [1.0625, 3.03125, 0.875], 0.295),
                                                   smoke(6, [1.0625, 3.03125, 0.875], 0.345))}
        after_wet = {**after_dry, "weather": wet, "smoke": smoke_map(
            smoke(1, [1.125, 3.0625, 0.75], 0.285), smoke(6, [1.125, 3.0625, 0.75], 0.335),
            smoke(12, [1.0625, 3.03125, 0.875], 0.34),
        )}
        weights = fit_atmosphere(atmosphere_rows(before, after_dry, (), 6)
                                 + atmosphere_rows(after_dry, after_wet, (), 12))
        world = {"weather": wet, "entities": before["entities"],
                 "smoke": smoke_map(smoke(1, [1, 3, 1], 0.30), smoke(5, [1, 3, 1], 0.006)),
                 "terrain": {"origin_xz": [0, 0], "spacing": 2,
                             "region_ids": [["ridge", "ridge"], ["ridge", "ridge"]]}}

        advance_smoke(weights, world, 12, dt_ticks=2, weather_steps=(dry, wet))

        self.assertEqual(set(world["smoke"]), {"smoke:pine-1:1", "smoke:pine-1:12"})
        old, new = world["smoke"]["smoke:pine-1:1"], world["smoke"]["smoke:pine-1:12"]
        self.assertEqual(old["position"], [1.125, 3.0625, 0.75])
        self.assertAlmostEqual(old["density"], 0.285)
        self.assertEqual(new["position"], [1.0625, 3.03125, 0.875])
        self.assertAlmostEqual(new["density"], 0.34)

    def test_empty_labels_report_no_weather_lightning_or_smoke_and_preserve_existing_state(self):
        from stage4.world_atmosphere import advance_atmosphere, advance_smoke, fit_atmosphere

        weights = fit_atmosphere([])
        world = {"seed": 42, "weather": {"ridge": weather(0.6, thunder=1.0)},
                 "entities": {"pine-1": {"kind": "pine", "burning": True, "position": [0, 0, 0], "region": "ridge"}},
                 "smoke": smoke_map(smoke(1, [0, 1, 0], 0.4))}
        previous_smoke = deepcopy(world["smoke"])
        advance_atmosphere(weights, world, 24, self.fail)
        advance_smoke(weights, world, 24)

        self.assertEqual(weights["samples"]["lightning"], 0)
        self.assertEqual(weights["samples"]["smoke_emission"], 0)
        self.assertEqual(weights["samples"]["smoke_drift"], 0)
        self.assertEqual(world["smoke"], previous_smoke)
        self.assertAlmostEqual(world["weather"]["ridge"]["rain_history"], 0.025)
