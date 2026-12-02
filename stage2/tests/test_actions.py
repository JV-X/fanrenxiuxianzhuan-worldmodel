import unittest

from stage2.actions import apply_action, update_motion


def entity(kind, position, **changes):
    return {
        "kind": kind, "position": list(position), "region": "pine_valley", "alive": True,
        "injury": 0.0, "phase": "patrol", "velocity": [0.0, 0.0, 0.0], **changes,
    }


def scene(ground=None):
    heights = ground or [[0.0] * 7 for _ in range(7)]
    return {
        "world_id": "actions-test", "tick": 0, "seed": 15,
        "terrain": {
            "origin_xz": [-15.0, -15.0], "spacing": 5.0, "heights": heights,
            "region_ids": [["pine_valley"] * 7 for _ in range(7)],
        },
        "regions": {"pine_valley": {"center": [0.0, 0.0, 0.0]}},
        "entities": {"han-li": entity("player", (0.0, 1.0, 3.0))},
    }


class MotionTests(unittest.TestCase):
    def setUp(self):
        self.events = []

    def emit(self, kind, ids, **details):
        self.events.append((kind, ids, details))

    def step(self, world, count=1):
        for _ in range(count):
            world["tick"] += 1
            update_motion(world, self.emit)

    def test_keyboard_rotation_does_not_move_stationary_player(self):
        world = scene()
        player = world["entities"]["han-li"]
        apply_action(world, {"kind": "steer", "yaw": 1.57079632679}, self.emit)
        self.step(world, 4)
        self.assertEqual(player["position"], [0.0, 1.0, 3.0])
        self.assertAlmostEqual(player["direction"][0], 1.0)
        apply_action(world, {"kind": "steer", "throttle": 1, "lift": 1}, self.emit)
        self.step(world, 10)
        self.assertGreater(player["position"][0], 0.3)
        self.assertGreater(player["position"][1], 1.3)
        self.assertAlmostEqual(player["position"][2], 3.0)
        apply_action(world, {"kind": "steer", "throttle": 0, "lift": 0, "brake": True}, self.emit)
        self.step(world, 12)
        self.assertEqual(player["velocity"], [0.0, 0.0, 0.0])

    def test_keyboard_throttle_respects_initial_facing(self):
        world = scene()
        player = world["entities"]["han-li"]
        player["direction"] = [0.0, 0.0, 1.0]
        apply_action(world, {"kind": "steer", "throttle": 1}, self.emit)
        self.step(world, 4)
        self.assertEqual(player["direction"], [0.0, 0.0, 1.0])
        self.assertGreater(player["position"][2], 3.0)

    def test_actions_preserve_player_identity_when_entity_id_changes(self):
        world = scene()
        player = world["entities"].pop("han-li")
        player["role"] = "han-li"
        world["entities"]["traveler"] = player
        world["entities"]["fox-1"] = entity("fire_fox", (2.0, 1.25, -2.0))
        apply_action(world, {"kind": "steer", "strafe": -1}, self.emit)
        self.step(world, 6)
        self.assertLess(player["position"][0], 0.0)
        apply_action(world, {
            "kind": "cast", "spell": "sword_qi", "target": "fox-1", "action_id": "renamed",
        }, self.emit)
        self.assertIn(["traveler", "fox-1"], [ids for kind, ids, _ in self.events if kind == "spell_hit"])

    def test_high_speed_sweep_crosses_fire_despite_clear_endpoints_and_then_recovers(self):
        world = scene()
        creatures = world["entities"]
        creatures["fox-1"] = entity("fire_fox", (-3.0, 0.55, 0.0), phase="casting", fire_aim=[3.0, 1.0, 0.0])
        creatures["han-li"]["position"] = [0.0, 1.0, 1.75]
        creatures["han-li"]["velocity"] = [0.0, 0.0, -84.0]
        apply_action(world, {"kind": "steer", "velocity": [0.0, 0.0, -84.0]}, self.emit)
        self.step(world)
        self.assertLess(creatures["han-li"]["position"][2], -1.2)
        injury = creatures["han-li"]["injury"]
        self.assertGreater(injury, 0.01)
        start = next(event for event in self.events if event[0] == "fire_contact")
        self.assertEqual(start[1], ["han-li", "fox-1"])
        self.step(world, 8)
        self.assertLess(creatures["han-li"]["injury"], injury)
        self.assertEqual(sum(kind == "fire_contact_ended" for kind, _, _ in self.events), 1)

    def test_climb_avoids_same_fire(self):
        world = scene()
        creatures = world["entities"]
        creatures["fox-1"] = entity("fire_fox", (-3.0, 0.55, 0.0), phase="casting", fire_aim=[3.0, 1.0, 0.0])
        creatures["han-li"]["position"] = [0.0, 3.5, 1.75]
        creatures["han-li"]["velocity"] = [0.0, 0.0, -84.0]
        apply_action(world, {"kind": "steer", "velocity": [0.0, 0.0, -84.0]}, self.emit)
        self.step(world)
        self.assertEqual(creatures["han-li"]["injury"], 0.0)
        self.assertNotIn("fire_contact", [kind for kind, _, _ in self.events])

    def test_ground_and_air_beasts_act_independently(self):
        world = scene()
        creatures = world["entities"]
        creatures.update({
            "fox-1": entity("fire_fox", (-4.0, 0.55, 0.0), patrol_points=[[-2.0, 0.55, 0.0]]),
            "fox-2": entity("fire_fox", (-4.0, 0.55, 4.0), patrol_points=[[-2.0, 0.55, 4.0]]),
            "crow-1": entity("fire_crow", (4.0, 4.0, 0.0), patrol_points=[[0.0, 6.0, 0.0]]),
            "crow-2": entity("fire_crow", (4.0, 4.0, 4.0), patrol_points=[[0.0, 6.0, 4.0]]),
        })
        self.step(world, 24)
        for key in ("fox-1", "fox-2"):
            self.assertGreater(creatures[key]["position"][0], -4.0)
            self.assertAlmostEqual(creatures[key]["position"][1], 0.55)
        for key in ("crow-1", "crow-2"):
            self.assertLess(creatures[key]["position"][0], 4.0)
            self.assertGreater(creatures[key]["position"][1], 4.0)

    def test_multiple_fire_streams_include_wet_and_dry_trees(self):
        world = scene()
        creatures = world["entities"]
        creatures.update({
            "fox-1": entity("fire_fox", (-4.0, 0.55, 0.0), phase="casting", fire_aim=[5.0, 1.0, 0.0]),
            "crow-1": entity("fire_crow", (-4.0, 3.6, -4.0), phase="casting", fire_aim=[5.0, 3.8, -4.0]),
            "pine-1": entity("pine", (-1.0, 0.0, 0.0), moisture=0.05, heat=0.0, burning=False, scorched=False),
            "pine-2": entity("pine", (2.0, 0.0, 0.0), moisture=0.98, heat=0.0, burning=False, scorched=False),
            "pine-3": entity("pine", (-1.0, 0.0, 8.0), moisture=0.05, heat=0.0, burning=False, scorched=False),
        })
        self.step(world, 24)
        self.assertEqual(set(world["fire_streams"]), {"fire-fox-1", "fire-crow-1"})
        self.assertTrue(creatures["pine-1"]["burning"])
        self.assertTrue(creatures["pine-1"]["scorched"])
        self.assertGreater(creatures["pine-1"]["heat"], 0.0)
        self.assertFalse(creatures["pine-2"]["burning"])
        self.assertFalse(creatures["pine-3"]["burning"])
        self.assertEqual([ids for kind, ids, _ in self.events if kind == "pine_ignited"], [["pine-1"]])
        self.step(world, 72)
        self.assertEqual(creatures["pine-1"]["heat"], 3.0)
        self.step(world, 63)
        self.assertTrue(any(kind == "fire_ended" and ids == ["fox-1"] for kind, ids, _ in self.events))


class SpellTests(unittest.TestCase):
    def setUp(self):
        self.world = scene()
        self.creatures = self.world["entities"]
        self.creatures["fox-1"] = entity("fire_fox", (0.0, 1.25, -2.0), phase="casting")
        self.creatures["fox-2"] = entity("fire_fox", (2.0, 1.25, -2.0), phase="charging")
        self.events = []

    def emit(self, kind, ids, **details):
        self.events.append((kind, ids, details))

    def cast(self, **changes):
        apply_action(self.world, {
            "kind": "cast", "spell": "sword_qi", "effort": 0.9,
            "action_id": "test-cast", **changes,
        }, self.emit)
        return next(event for event in reversed(self.events) if event[0] in ("spell_hit", "spell_miss"))

    def test_locked_target_matches_current_position(self):
        self.creatures["fox-1"]["position"][0] = -2.0
        kind, ids, details = self.cast(target="fox-1")
        self.assertEqual((kind, ids), ("spell_hit", ["han-li", "fox-1"]))
        self.assertEqual((details["action_id"], details["spell"], details["target"]), ("test-cast", "sword_qi", "fox-1"))
        self.assertEqual(self.creatures["fox-1"]["phase"], "recovering")
        self.assertEqual(self.creatures["fox-2"]["injury"], 0.0)

    def test_actual_ray_can_hit_different_target_than_locked_id(self):
        kind, _, details = self.cast(target="fox-2", aim_ray=[0.0, 0.0, -1.0])
        self.assertEqual(kind, "spell_hit")
        self.assertEqual((details["target"], details["requested_target"]), ("fox-1", "fox-2"))

    def test_empty_rays_and_invalid_targets_have_distinct_results(self):
        self.assertEqual(self.cast()[2]["reason"], "empty_aim")
        self.assertEqual(self.cast(direction=[0.0, 1.0, 0.0])[2]["reason"], "no_contact")
        self.creatures["fox-1"]["alive"] = False
        self.assertEqual(self.cast(target="fox-1")[2]["reason"], "target_invalid")
        self.assertEqual(self.cast(target="missing-fox")[2]["reason"], "target_invalid")
        self.assertTrue(all(details["target"] is None for kind, _, details in self.events if kind == "spell_miss"))

    def test_hill_blocks_locked_target(self):
        self.world["terrain"]["heights"][3] = [3.0] * 7
        kind, _, details = self.cast(target="fox-1")
        self.assertEqual((kind, details["reason"]), ("spell_miss", "occluded"))
        self.assertEqual(self.creatures["fox-1"]["injury"], 0.0)

    def test_targeted_lightning_damages_airborne_beast(self):
        self.creatures["crow-2"] = entity("fire_crow", (2.0, 5.0, -4.0), phase="casting")
        kind, _, details = self.cast(spell="lightning", target="crow-2")
        self.assertEqual((kind, details["spell"], details["target"]), ("spell_hit", "lightning", "crow-2"))
        self.assertGreater(self.creatures["crow-2"]["injury"], 0.3)
        self.assertNotIn("weather_lightning", [kind for kind, _, _ in self.events])

    def test_active_lightning_uses_tree_moisture(self):
        self.creatures["pine-1"] = entity("pine", (-2.0, 0.0, 0.0), moisture=0.05, heat=0.0, burning=False, scorched=False)
        self.creatures["pine-2"] = entity("pine", (2.0, 0.0, 0.0), moisture=0.98, heat=0.0, burning=False, scorched=False)
        self.cast(spell="lightning", target="pine-1")
        self.cast(spell="lightning", target="pine-2")
        self.assertTrue(self.creatures["pine-1"]["burning"])
        self.assertFalse(self.creatures["pine-2"]["burning"])
        self.assertEqual([ids for kind, ids, _ in self.events if kind == "pine_ignited"], [["pine-1"]])

    def test_light_hit_interrupts_charge_but_can_leave_fire_running(self):
        self.cast(target="fox-1", effort="light")
        self.cast(target="fox-2", effort="light")
        self.assertGreater(self.creatures["fox-1"]["injury"], 0.0)
        self.assertEqual(self.creatures["fox-1"]["phase"], "casting")
        self.assertEqual(self.creatures["fox-2"]["phase"], "recovering")

    def test_lethal_damage_records_ordinary_death(self):
        self.creatures["mo-jiao"] = entity("mo_jiao", (1.0, 1.25, -2.0), injury=0.95)
        self.world["tick"] = 41
        self.cast(target="mo-jiao")
        animal = self.creatures["mo-jiao"]
        self.assertFalse(animal["alive"])
        self.assertEqual((animal["death_cause"], animal["death_tick"]), ("ordinary", 41))
        self.assertEqual([event[2]["target_id"] for event in self.events if event[0] == "entity_death"], ["mo-jiao"])


if __name__ == "__main__":
    unittest.main()
