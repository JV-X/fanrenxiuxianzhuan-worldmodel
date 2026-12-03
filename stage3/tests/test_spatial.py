import unittest
from math import dist, hypot

from stage2.layouts import generate_layout, validate_layout
from stage3.data import decode_world, encode_world


class SpatialDecodingTests(unittest.TestCase):
    def setUp(self):
        source = generate_layout("genesis-spatial-control", 17, {"spawn_region": "pine_valley", "ridge_side": "west"})
        self.prior = encode_world(source)

    def test_opposite_bank_and_behind_ridge_are_compared_from_actual_positions(self):
        for side in ("same", "opposite"):
            with self.subTest(side=side):
                conditions = {"spawn_region": "pine_valley", "entities": {
                    "zi-ling": {"stream_bank": side, "veiled": True},
                    "nangong-wan": {"behind_ridge": True}, "mo-jiao": {"behind_ridge": False},
                }}
                world = decode_world(self.prior, conditions, seed=6)
                self.assertEqual(validate_layout(world, conditions), [])

    def test_three_arrivals_keep_separate_identities_and_meet_on_first_step(self):
        from stage2.simulator import run

        conditions = {"spawn_region": "pine_valley", "together": True, "entities": {"mo-jiao": {"alive": True}}}
        world = decode_world(self.prior, conditions, seed=7)
        raw = decode_world(self.prior, {}, seed=7, spatial_constraints=False)
        self.assertEqual(world["terrain"], raw["terrain"])
        self.assertEqual(validate_layout(world, conditions), [])
        actors = world["entities"]
        self.assertGreaterEqual(dist(actors["mo-jiao"]["position"], actors["nangong-wan"]["position"]), 0.5)
        result = run(world, [], 1)
        self.assertTrue(any(event["kind"] == "mo_jiao_encounter" for event in result["events"]))

    def test_unreachable_meeting_is_rejected_in_the_candidate(self):
        conditions = {"spawn_region": "pine_valley", "together": True,
                      "entities": {"nangong-wan": {"behind_ridge": True}}}
        world = decode_world(self.prior, conditions, seed=9)
        self.assertTrue(any(error.startswith(("together", "nangong-wan.behind_ridge")) for error in
                            validate_layout(world, conditions)))

    def test_joint_meeting_can_move_the_player_within_the_requested_region(self):
        self.prior["entities"][0] = 0.3
        self.prior["entities"][2] = 0
        self.prior["entities"][6:9] = [0, 0, 1]
        conditions = {"spawn_region": "ridge", "together": True,
                      "entities": {"nangong-wan": {"behind_ridge": True}}}
        self.assertEqual(validate_layout(decode_world(self.prior, conditions, seed=9), conditions), [])

    def test_valid_model_position_is_preserved_when_explicit_region_matches(self):
        self.prior["entities"][0] = -0.75
        self.prior["entities"][2] = 0
        raw = decode_world(self.prior, {}, seed=11, spatial_constraints=False)
        conditions = {"spawn_region": "wetland"}
        self.assertEqual(validate_layout(raw, conditions), [])
        world = decode_world(self.prior, conditions, seed=11)
        self.assertEqual(world["entities"]["han-li"]["position"], raw["entities"]["han-li"]["position"])

    def test_explicit_speed_and_entering_direction_are_exactly_enforced(self):
        for direction in (True, False):
            conditions = {"spawn_region": "pine_valley", "entering_valley": direction, "spawn_speed": 18}
            world = decode_world(self.prior, conditions, seed=8)
            self.assertEqual(validate_layout(world, conditions), [])
            self.assertGreaterEqual(hypot(*world["entities"]["han-li"]["velocity"]), 18 - 1e-8)

    def test_small_positive_velocity_preserves_entering_heading_when_scaled(self):
        self.prior["entities"][0] = 0
        self.prior["entities"][2] = -1 / 3
        self.prior["entities"][3:6] = [0, 0, 1e-8]
        conditions = {"spawn_region": "pine_valley", "entering_valley": True, "spawn_speed": 18}
        self.assertEqual(validate_layout(decode_world(self.prior, conditions, seed=12), conditions), [])
