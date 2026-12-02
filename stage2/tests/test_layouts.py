import copy
import unittest

from stage2.layouts import generate_layout, height_at, region_at, validate_layout


class LayoutTests(unittest.TestCase):
    def test_seed_reproduces_geometry_and_family_and_seed_change_it(self):
        first = generate_layout("valley-a", 31)
        self.assertEqual(first, generate_layout("valley-a", 31))
        for other in (generate_layout("valley-a", 32), generate_layout("valley-b", 31)):
            self.assertNotEqual(first["terrain"]["heights"], other["terrain"]["heights"])
            self.assertNotEqual(first["terrain"]["stream"], other["terrain"]["stream"])
            self.assertEqual([], validate_layout(other))

    def test_layout_family_holds_the_stream_bend_pattern_across_seeds(self):
        conditions = {"stream_direction": "east"}

        def bend_pattern(layout):
            points = layout["terrain"]["stream"]
            start, end = points[0], points[-1]
            pattern = []
            for point in points[1:-1]:
                ratio = (point[0] - start[0]) / (end[0] - start[0])
                offset = point[2] - (start[2] + ratio * (end[2] - start[2]))
                pattern.append(1 if offset > 0.01 else -1 if offset < -0.01 else 0)
            return tuple(pattern)

        patterns = set()
        for family in ("valley-a", "valley-b", "valley-c", "valley-d", "valley-e"):
            layouts = [generate_layout(family, seed, conditions) for seed in (4, 7, 9)]
            family_patterns = {bend_pattern(layout) for layout in layouts}
            self.assertEqual(1, len(family_patterns))
            patterns.update(family_patterns)
        self.assertGreater(len(patterns), 1)

    def test_queries_use_grid_coordinates_and_interpolate_height(self):
        layout = {"terrain": {
            "origin_xz": [-1, -1], "spacing": 2,
            "heights": [[0, 2], [4, 6]],
            "region_ids": [["valley", "ridge"], ["valley", "ridge"]],
        }}
        self.assertEqual(3.0, height_at(layout, [0, 88, 0]))
        self.assertEqual("ridge", region_at(layout, [0.5, 0, -1]))
        self.assertEqual("", region_at(layout, [2, 0, -1]))

    def test_accepts_opposite_ridge_sides_with_same_flow_direction(self):
        left = generate_layout("west", 123, {"ridge_side": "west", "stream_direction": "east"})
        right = generate_layout("west", 123, {"ridge_side": "east", "stream_direction": "east"})
        for side, layout in (("west", left), ("east", right)):
            self.assertEqual([], validate_layout(layout, {"ridge_side": side, "stream_direction": "east"}))
        self.assertLess(left["regions"]["ridge"]["center"][0], left["terrain"]["stream"][0][0])
        self.assertGreater(right["regions"]["ridge"]["center"][0], right["terrain"]["stream"][-1][0])
        self.assertTrue(any("ridge_side" in error for error in validate_layout(right, {"ridge_side": "west"})))

    def test_rejects_reversed_stream_even_if_geography_is_unchanged(self):
        conditions = {"stream_direction": "south"}
        layout = generate_layout("valley-a", 31, conditions)
        layout["terrain"]["stream"].reverse()
        self.assertTrue(any("stream_direction" in error for error in validate_layout(layout, conditions)))

    def test_rejects_isolated_ridge_with_connected_adjacency_metadata(self):
        layout = generate_layout("valley-a", 31)
        for z, row in enumerate(layout["terrain"]["region_ids"]):
            for x, region in enumerate(row):
                if region == "ridge":
                    layout["terrain"]["surfaces"][z][x] = "blocked"
        self.assertTrue(any("连通" in error for error in validate_layout(layout)))

    def test_stream_meeting_valley_keeps_an_accessible_valley_center(self):
        conditions = {"ridge_side": "east", "stream_direction": "east", "spawn_region": "wetland"}
        layout = generate_layout("terrain-12", 12, conditions)
        self.assertEqual("pine_valley", region_at(layout, layout["regions"]["pine_valley"]["center"]))
        self.assertEqual([], validate_layout(layout, conditions))

    def test_rejects_obstructed_spawn_point(self):
        layout = generate_layout("valley-a", 31)
        spawn = layout["entities"]["han-li"]
        spawn["position"][1] = height_at(layout, spawn["position"])
        self.assertTrue(any("出生点净空" in error for error in validate_layout(layout)))

    def test_distinguishes_omitted_rain_from_explicit_no_rain(self):
        layout = generate_layout("valley-a", 31, {"rain": 0, "recent_rain": True})
        self.assertGreaterEqual(layout["entities"]["pine-1"]["moisture"], 0.6)
        layout["weather"]["pine_valley"]["rain"] = 0.3
        self.assertEqual([], validate_layout(layout))
        self.assertTrue(any("rain" in error for error in validate_layout(layout, {"rain": 0})))

    def test_explicit_wet_trees_are_generated_and_checked(self):
        layout = generate_layout("dry", 4, {"rain": 0, "recent_rain": False, "wet_pines": True})
        self.assertEqual([], validate_layout(layout, {"wet_pines": True}))
        layout["entities"]["pine-1"]["moisture"] = 0.25
        self.assertTrue(any("wet_pines" in error for error in validate_layout(layout, {"wet_pines": True})))

    def test_recent_rain_requires_recorded_history_after_rain_stops(self):
        conditions = {"rain": 0, "recent_rain": True}
        layout = generate_layout("valley-a", 31, conditions)
        weather = layout["weather"]["pine_valley"]
        self.assertGreater(weather["rain_history"], 0)
        self.assertLess(weather["last_rain_tick"], 0)
        weather.update(rain_history=0, last_rain_tick=None)
        self.assertTrue(any("recent_rain" in error for error in validate_layout(layout, conditions)))

    def test_pine_heat_accepts_the_simulator_range(self):
        layout = generate_layout("valley-a", 31, {"entities": {"pine-1": {"heat": 2.25}}})
        self.assertEqual([], validate_layout(layout))
        layout["entities"]["pine-1"]["heat"] = 3.1
        self.assertTrue(any("pine-1" in error for error in validate_layout(layout)))

    def test_rejects_wrong_veil_and_reports_each_explicit_state_difference(self):
        conditions = {"entities": {"zi-ling": {"veiled": True}, "fox-1": {"phase": "charging"}}}
        layout = generate_layout("valley-a", 31, conditions)
        self.assertEqual([], validate_layout(layout, conditions))
        layout["entities"]["zi-ling"]["veiled"] = False
        layout["entities"]["fox-1"]["phase"] = "idle"
        errors = validate_layout(layout, conditions)
        self.assertTrue(any("zi-ling.veiled" in error for error in errors))
        self.assertTrue(any("fox-1.phase" in error for error in errors))

    def test_opposite_bank_is_rechecked_from_the_positions(self):
        conditions = {"spawn_region": "wetland", "entities": {"zi-ling": {"stream_bank": "opposite"}}}
        layout = generate_layout("valley-a", 31, conditions)
        self.assertEqual([], validate_layout(layout, conditions))
        player = layout["entities"]["han-li"]
        ling = layout["entities"]["zi-ling"]
        ling["position"] = copy.copy(player["position"])
        ling["region"] = player["region"]
        self.assertTrue(any("stream_bank" in error for error in validate_layout(layout, conditions)))

    def test_opposite_bank_condition_places_spawn_off_the_centerline(self):
        conditions = {"ridge_side": "north", "stream_direction": "north", "spawn_region": "pine_valley",
                      "entities": {"zi-ling": {"stream_bank": "opposite"}}}
        layout = generate_layout("terrain-12", 242, conditions)
        self.assertEqual([], validate_layout(layout, conditions))

    def test_checks_alive_and_three_dimensional_together_condition(self):
        layout = generate_layout("valley-a", 31, {"together": True})
        self.assertEqual([], validate_layout(layout, {"together": True}))
        dragon = layout["entities"]["mo-jiao"]
        dragon["position"][1] += 5
        self.assertTrue(any("together" in error for error in validate_layout(layout, {"together": True})))
        dragon["position"][1] -= 5
        dragon["alive"] = False
        self.assertTrue(any("together" in error for error in validate_layout(layout, {"together": True})))

    def test_checks_entering_valley_against_actual_initial_velocity(self):
        conditions = {"spawn_region": "pine_valley", "spawn_speed": 18, "entering_valley": True}
        layout = generate_layout("valley-a", 31, conditions)
        self.assertEqual([], validate_layout(layout, conditions))
        player = layout["entities"]["han-li"]
        player["velocity"] = [-speed for speed in player["velocity"]]
        self.assertTrue(any("entering_valley" in error for error in validate_layout(layout, conditions)))


if __name__ == "__main__":
    unittest.main()
