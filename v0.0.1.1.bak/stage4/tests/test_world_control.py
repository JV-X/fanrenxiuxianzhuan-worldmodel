from copy import deepcopy
from math import pi
import unittest

import numpy as np

from stage2.layouts import ENTITY_KINDS, generate_layout
from stage4.world_control import WorldControl, flight_target


SLOTS = tuple(ENTITY_KINDS)


class WorldControlTests(unittest.TestCase):
    def setUp(self):
        self.world = generate_layout("world-control", 14, {"rain": 0.1})
        self.world["tick"] = 0
        self.events = []
        self.control = WorldControl(self.world)

    def apply(self, actions, tick=1):
        self.control.apply(self.world, actions, tick, self.emit)

    def emit(self, kind, entity_ids, **details):
        self.events.append((kind, entity_ids, details))

    def test_routes_persist_and_current_steer_cancels_only_the_player_route(self):
        entities = deepcopy(self.world["entities"])
        player = entities["han-li"]["position"]
        visitor = entities["nangong-wan"]["position"]
        actions = [
            {"kind": "navigate", "entity": "han-li", "destination": [player[0], player[1] + 4, player[2]],
             "speed": 12},
            {"kind": "navigate", "entity": "nangong-wan", "destination": [visitor[0] + 4, visitor[1], visitor[2]],
             "speed": 18, "auto_face": True},
            {"kind": "steer", "velocity": [120, 0, 0]},
        ]
        self.apply(actions)
        self.apply([], tick=2)

        self.assertEqual(set(self.control.routes), {"nangong-wan"})
        self.assertTrue(self.control.routes["nangong-wan"]["auto_face"])
        self.assertEqual(self.world["entities"]["han-li"]["flight_controls"]["velocity"], [96, 0, 0])
        hint = self.control.motion_hint(self.world)
        self.assertEqual(hint.shape, (10, 3))
        self.assertEqual(hint.dtype, np.float32)
        np.testing.assert_allclose(hint[SLOTS.index("han-li")], [96, 0, 0])
        np.testing.assert_allclose(hint[SLOTS.index("nangong-wan")], [18, 0, 0])
        self.assertEqual(self.world["entities"]["han-li"]["velocity"], entities["han-li"]["velocity"])
        self.assertEqual(self.world["entities"]["nangong-wan"], entities["nangong-wan"])

    def test_last_action_wins_and_route_hint_shrinks_near_its_destination(self):
        player = self.world["entities"]["han-li"]
        start = player["position"]
        destination = [start[0], start[1] + 0.125, start[2]]
        self.apply([
            {"kind": "steer", "throttle": 1, "yaw": pi / 2, "boost": True},
            {"kind": "navigate", "destination": destination, "speed": 18},
        ])
        np.testing.assert_allclose(self.control.motion_hint(self.world)[0], [0, 3, 0])
        self.world["entities"]["han-li"]["position"] = destination
        np.testing.assert_allclose(self.control.motion_hint(self.world)[0], [0, 0, 0])

        self.apply([{"kind": "steer", "lift": 0}], tick=2)
        np.testing.assert_allclose(self.control.motion_hint(self.world)[0], [72, 0, 0], atol=1e-6)
        self.apply([{"kind": "steer", "brake": True}], tick=3)
        np.testing.assert_allclose(self.control.motion_hint(self.world)[0], [0, 0, 0])

    def test_flight_target_can_use_calibrated_cruise_and_boost_speeds(self):
        self.apply([{"kind": "steer", "throttle": 0.5}])
        player = self.world["entities"]["han-li"]
        np.testing.assert_allclose(flight_target(player, cruise_speed=30), [0, 0, -15])

        self.apply([{"kind": "steer", "boost": True}], tick=2)
        player = self.world["entities"]["han-li"]
        np.testing.assert_allclose(flight_target(player, boost_speed=60), [0, 0, -30])

    def test_look_and_fire_aim_are_persistent_and_leave_prior_entities_intact(self):
        original_entities = self.world["entities"]
        aim = [15, 3, 2]
        self.apply([
            {"kind": "look", "direction": [0, 0, -4], "fov": 45},
            {"kind": "aim_fire", "source": "fox-1", "direction": [1, 0, 0]},
            {"kind": "aim_fire", "source": "fox-1", "aim": aim},
        ])
        aim[0] = 99
        self.apply([], tick=2)

        self.assertEqual(self.world["view"], {"direction": [0, 0, -1], "fov": 45, "range": 21})
        self.assertEqual(self.control.fire_aims, {"fox-1": {"aim": [15, 3, 2]}})
        fox = self.world["entities"]["fox-1"]
        self.assertEqual(fox["fire_aim"], [15, 3, 2])
        self.assertNotIn("fire_direction", fox)
        self.assertEqual(original_entities["fox-1"], {key: value for key, value in fox.items() if key != "fire_aim"})

    def test_weather_targets_follow_order_and_scope_without_advancing_actual_weather(self):
        original_weather = self.world["weather"]
        self.apply([
            {"kind": "set_weather", "scope": "global", "goal": "storm"},
            {"kind": "set_weather", "scope_ids": ["ridge", "ridge"], "goal": "stop_rain", "wind": [2, 0, -1]},
        ])
        ridge = self.world["weather"]["ridge"]
        self.assertEqual(ridge["target"], {"rain": 0, "thunder": 0, "cloud": 1, "light": 0.2, "wind": [2, 0, -1]})
        self.assertEqual(self.world["weather"]["wetland"]["target"]["rain"], 1.0)
        self.assertEqual([(kind, details["region_ids"]) for kind, _, details in self.events], [
            ("weather_set", list(self.world["regions"])), ("weather_set", ["ridge"]),
        ])
        self.apply([], tick=2)
        self.assertEqual(self.world["weather"]["ridge"]["target"]["rain"], 0.0)
        self.assertTrue(all("target" not in state for state in original_weather.values()))
        for region, previous in original_weather.items():
            self.assertEqual({k: v for k, v in self.world["weather"][region].items() if k != "target"}, previous)

    def test_current_weather_scope_uses_current_region_and_rejects_bad_fields_atomically(self):
        self.world["entities"]["han-li"]["region"] = "wetland"
        self.apply([
            {"kind": "set_weather", "scope": "current", "rain": 0.32},
            {"kind": "set_weather", "scope": "global", "rain": 0.8, "thunder": 1.01},
        ])
        self.assertEqual(self.world["weather"]["wetland"]["target"]["rain"], 0.32)
        self.assertEqual(self.world["weather"]["ridge"]["target"]["rain"], 0.1)
        self.assertEqual(self.events, [
            ("weather_set", [], {"region_ids": ["wetland"], "goal": None, "target": {"rain": 0.32}}),
            ("weather_rejected", [], {"reason": "invalid_value", "field": "thunder"}),
        ])
