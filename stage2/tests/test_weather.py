from copy import deepcopy
import random
import unittest

from stage2.weather import apply_weather, initialize_weather, update_weather


def make_world():
    return {
        "tick": 0,
        "seed": 17,
        "regions": {"pine_valley": {}, "wetland": {}, "ridge": {}},
        "player_region": "pine_valley",
        "entities": {},
        "weather": {"pine_valley": {"rain": 0.0, "light": 1.0}},
    }


def pine(entity_id, region_id, moisture, position=(0.0, 0.0, 0.0), **state):
    return {
        "id": entity_id,
        "kind": "pine",
        "region_id": region_id,
        "position": list(position),
        "moisture": moisture,
        "heat": 0.0,
        "burning": False,
        "scorched": False,
        **state,
    }


class WeatherTests(unittest.TestCase):
    def setUp(self):
        self.world = make_world()
        self.events = []
        initialize_weather(self.world)

    def emit(self, kind, entity_ids, **details):
        self.events.append({"kind": kind, "entity_ids": entity_ids, **details})

    def apply(self, **action):
        apply_weather(self.world, {"kind": "set_weather", **action}, self.emit)

    def advance(self, ticks):
        for _ in range(ticks):
            self.world["tick"] += 1
            update_weather(self.world, self.emit)

    def add_tree(self, entity_id, region_id, moisture=0.25, **state):
        tree = pine(entity_id, region_id, moisture, **state)
        self.world["entities"][entity_id] = tree
        return tree

    def test_explicit_regional_initial_weather_is_preserved(self):
        initial = make_world()
        initial["weather"]["pine_valley"].update(
            rain=0.42, cloud=0.52, wind=[2.0, 0.0, -1.0]
        )
        initialize_weather(initial)
        self.assertEqual(set(initial["weather"]), {"pine_valley", "wetland", "ridge"})
        valley = initial["weather"]["pine_valley"]
        self.assertEqual(valley["rain"], 0.42)
        self.assertEqual(valley["wind"], [2.0, 0.0, -1.0])
        self.assertEqual(valley["light"], 1.0)
        initial["tick"] += 1
        update_weather(initial, self.emit)
        self.assertEqual(valley["rain"], 0.42)

    def test_current_rain_rises_gradually_and_stays_local(self):
        self.apply(scope="current", goal="heavy_rain")
        self.assertEqual(self.world["weather"]["pine_valley"]["rain"], 0.0)
        self.advance(1)
        first_rain = self.world["weather"]["pine_valley"]["rain"]
        self.assertGreater(first_rain, 0.0)
        self.assertLess(first_rain, 0.9)
        self.advance(72)
        self.assertGreater(self.world["weather"]["pine_valley"]["rain"], first_rain)
        self.assertEqual(self.world["weather"]["wetland"]["rain"], 0.0)
        self.assertEqual(self.world["weather"]["ridge"]["rain"], 0.0)

    def test_bound_current_and_named_scopes_follow_their_region(self):
        self.world["player_region"] = "ridge"
        self.apply(scope="current", region_id="pine_valley", goal="rain")
        self.apply(scope="region", region_id="wetland", goal="rain")
        self.advance(48)
        self.assertGreater(self.world["weather"]["pine_valley"]["rain"], 0.0)
        self.assertGreater(self.world["weather"]["wetland"]["rain"], 0.0)
        self.assertEqual(self.world["weather"]["ridge"]["rain"], 0.0)

    def test_current_scope_falls_back_to_han_li_position(self):
        del self.world["player_region"]
        self.world["entities"]["han-li"] = {"kind": "player", "region": "ridge"}
        self.apply(scope="current", goal="rain")
        self.advance(1)
        self.assertGreater(self.world["weather"]["ridge"]["rain"], 0.0)
        self.assertEqual(self.world["weather"]["pine_valley"]["rain"], 0.0)

    def test_filtered_scope_ids_and_explicit_rain_intensity(self):
        self.apply(scope="global", scope_ids=["ridge", "ridge"], rain=0.35)
        self.advance(48)
        self.assertAlmostEqual(self.world["weather"]["ridge"]["rain"], 0.35)
        self.assertEqual(self.world["weather"]["pine_valley"]["rain"], 0.0)
        self.assertEqual(self.events[0]["region_ids"], ["ridge"])

    def test_malformed_goal_fails_without_applying_partial_targets(self):
        before = deepcopy(self.world["weather"])
        self.apply(scope="global", goal=["storm"], rain=0.6)
        self.assertEqual(self.world["weather"], before)
        self.assertEqual(self.events[0]["kind"], "weather_rejected")

    def test_global_rain_wets_each_region_at_its_own_initial_moisture(self):
        valley_tree = self.add_tree("valley", "pine_valley", 0.2)
        ridge_tree = self.add_tree("ridge-tree", "ridge", 0.4)
        self.apply(scope="global", goal="rain")
        self.advance(48)
        self.assertGreater(valley_tree["moisture"], 0.2)
        self.assertGreater(ridge_tree["moisture"], 0.4)
        self.assertGreater(ridge_tree["moisture"], valley_tree["moisture"])
        self.assertTrue(all(state["rain"] > 0 for state in self.world["weather"].values()))

    def test_clear_leaves_residual_moisture_then_drives_drying(self):
        tree = self.add_tree("pine", "pine_valley")
        self.apply(scope="current", goal="heavy_rain")
        self.advance(96)
        wet_moisture = tree["moisture"]
        self.assertGreater(wet_moisture, 0.25)
        self.apply(scope="current", goal="clear")
        self.advance(1)
        self.assertGreaterEqual(tree["moisture"], wet_moisture)
        self.advance(96)
        after_rain = tree["moisture"]
        self.assertGreater(after_rain, 0.25)
        self.advance(96)
        self.assertLess(tree["moisture"], after_rain)

    def test_stop_rain_preserves_cloud_and_regional_rain_history(self):
        self.apply(scope="current", goal="rain")
        self.advance(72)
        valley = self.world["weather"]["pine_valley"]
        cloud = valley["cloud"]
        self.assertGreater(valley["rain_history"], 0.0)
        self.assertEqual(valley["last_rain_tick"], 72)
        self.apply(scope="current", goal="stop_rain")
        self.advance(72)
        self.assertEqual(valley["rain"], 0.0)
        self.assertEqual(valley["cloud"], cloud)
        history = valley["rain_history"], valley["last_rain_tick"]
        self.advance(24)
        self.assertEqual((valley["rain_history"], valley["last_rain_tick"]), history)
        self.assertEqual(self.world["weather"]["ridge"]["rain_history"], 0.0)

    def test_sunlight_and_wind_independently_accelerate_drying(self):
        still_shade = self.add_tree("shade", "pine_valley", 0.75)
        sunlight = self.add_tree("sun", "wetland", 0.75)
        windy = self.add_tree("wind", "ridge", 0.75)
        self.apply(scope="region", region_id="pine_valley", light=0.0, wind=[0, 0, 0])
        self.apply(scope="region", region_id="wetland", light=1.0, wind=[0, 0, 0])
        self.apply(scope="region", region_id="ridge", light=0.0, wind=[4, 0, 0])
        self.advance(96)
        self.assertLess(sunlight["moisture"], still_shade["moisture"])
        self.assertLess(windy["moisture"], still_shade["moisture"])
        self.assertLess(still_shade["moisture"], 0.75)

    def test_plain_rain_never_produces_weather_lightning(self):
        self.apply(scope="global", goal="heavy_rain")
        self.advance(960)
        self.assertFalse([event for event in self.events if event["kind"] == "weather_lightning"])

    def test_storm_lightning_is_local_and_independent_of_other_random_draws(self):
        self.apply(scope="current", goal="storm")
        checkpoint = deepcopy(self.world)
        self.advance(960)
        expected = [event for event in self.events if event["kind"] == "weather_lightning"]
        self.assertTrue(expected)
        self.assertTrue(all(event["region_id"] == "pine_valley" for event in expected))
        self.assertTrue(all(event["entity_ids"] == [] for event in expected))
        self.world = checkpoint
        self.events.clear()
        original_random = random.getstate()
        try:
            for _ in range(960):
                random.random()
                self.advance(1)
        finally:
            random.setstate(original_random)
        self.assertEqual(self.events, expected)

    def test_wind_carries_smoke_across_the_rain_boundary(self):
        self.world["terrain"] = {
            "origin_xz": [0, 0],
            "spacing": 2,
            "region_ids": [["pine_valley", "ridge"], ["pine_valley", "ridge"]],
        }
        self.add_tree("burning", "pine_valley", position=(0.5, 0.0, 0.5), burning=True)
        self.apply(scope="region", region_id="pine_valley", wind=[4, 0, 0], rain=0.6)
        self.advance(48)
        self.assertTrue(any(
            smoke["source_id"] == "burning" and smoke["region_id"] == "ridge"
            for smoke in self.world["smoke"].values()
        ))
        self.assertEqual(self.world["weather"]["ridge"]["rain"], 0.0)

    def test_weather_leaves_fire_state_to_the_fire_simulator(self):
        intact = self.add_tree("intact", "pine_valley", 0.1)
        burning = self.add_tree("burning", "pine_valley", 0.6, heat=1.1, burning=True)
        self.apply(scope="global", goal="storm")
        self.advance(60)
        self.assertGreater(intact["moisture"], 0.1)
        self.assertEqual((intact["heat"], intact["burning"], intact["scorched"]), (0.0, False, False))
        self.assertEqual((burning["heat"], burning["burning"], burning["scorched"]), (1.1, True, False))


if __name__ == "__main__":
    unittest.main()
