import unittest

import numpy as np

from stage4.data import ENTITY_SLOTS


FOX = ENTITY_SLOTS.index("fox-1")
PINE = ENTITY_SLOTS.index("pine-1")


def _world():
    return {
        "entities": {
            "fox-1": {"kind": "fire_fox", "position": [1.0, 2.0, 1.0], "phase": "charging",
                      "alive": True, "fire_direction": [0, 0, 1], "fire_reach": 5.0},
            "pine-1": {"kind": "pine", "position": [1.0, 0.0, 2.0], "alive": True},
        },
        "terrain": {"origin_xz": [0, 0], "spacing": 10, "heights": [[0, 0], [0, 0]],
                    "region_ids": [["pine_valley", "wetland"], ["pine_valley", "wetland"]]},
    }


class WorldFireTests(unittest.TestCase):
    def test_fire_geometry_and_active_mask_align_with_entity_slots(self):
        from stage4.world_fire import fire_arrays

        values, valid = fire_arrays({"fire_streams": {"fire-fox-1": {
            "source": "fox-1", "start": [1, 2, 3], "end": [4, 5, 6], "radius": 0.5,
            "effort": 1.5, "intended_end": [7, 8, 9], "started_tick": 1,
        }}})
        self.assertEqual(values.shape, (10, 12))
        self.assertEqual(values.dtype, np.float32)
        self.assertEqual(valid.dtype, np.bool_)
        np.testing.assert_array_equal(values[FOX], [1, 2, 3, 4, 5, 6, 0.5, 1.5, 1, 7, 8, 9])
        self.assertTrue(valid[FOX].all())
        self.assertFalse(values[PINE].any())
        self.assertEqual(np.flatnonzero(valid[PINE]).tolist(), [8])

    def test_smoke_uses_strongest_particle_then_newest_at_equal_density(self):
        from stage4.world_fire import smoke_arrays

        old = {"source_id": "pine-1", "position": [8, 3, 2], "density": 0.75}
        weaker = {"source_id": "pine-1", "position": [0, 1, 0], "density": 0.50}
        recent = {"source_id": "pine-1", "position": [2, 2, 1], "density": 0.75}
        values, valid = smoke_arrays({"smoke": {
            "smoke:pine-1:18": recent, "smoke:pine-1:19": weaker, "smoke:pine-1:6": old,
        }})
        self.assertEqual(values.shape, (10, 5))
        np.testing.assert_array_equal(values[PINE], [2, 2, 1, 0.75, 1])
        self.assertTrue(valid[PINE].all())
        self.assertEqual(np.flatnonzero(valid[FOX]).tolist(), [4])

    def test_packed_tracks_do_not_share_sources_across_ticks(self):
        from stage4.world_fire import packed_fire, packed_smoke

        fire_rows = np.array([[0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0.5, 1.5, 22]], np.float32)
        fire, fire_valid = packed_fire(fire_rows, np.ones_like(fire_rows, bool), ("fox-1",), offsets=[0, 0, 1, 1])
        np.testing.assert_array_equal(fire[:, FOX, 8], [0, 1, 0])
        np.testing.assert_array_equal(fire[1, FOX], [1, 2, 3, 4, 5, 6, 0.5, 1.5, 1, 7, 8, 9])
        self.assertTrue(fire_valid[1, FOX].all())

        smoke_rows = np.array([[0, 1, 8, 3, 2, 0.75, 5], [0, 1, 0, 1, 0, 0.5, 12],
                               [0, 1, 2, 2, 1, 0.75, 11], [0, 1, 4, 5, 6, 0.25, 13]], np.float32)
        smoke_valid = np.ones_like(smoke_rows, bool)
        smoke_valid[3, 4] = False
        smoke, valid = packed_smoke(smoke_rows, smoke_valid, ("pine-1",), offsets=[0, 3, 4])
        np.testing.assert_array_equal(smoke[:, PINE], [[2, 2, 1, 0.75, 1], [4, 5, 0, 0.25, 1]])
        np.testing.assert_array_equal(valid[:, PINE, 2], [True, False])

    def test_packed_track_rejects_out_of_order_offsets(self):
        from stage4.world_fire import packed_fire

        fire = np.zeros((2, 13), np.float32)
        with self.assertRaises(ValueError):
            packed_fire(fire, np.ones_like(fire, bool), ("fox-1",), offsets=[0, 2, 1, 2])

    def test_fire_publication_uses_prediction_and_preserves_start_tick(self):
        from stage4.world_fire import publish_fire

        values = np.zeros((10, 12), np.float32)
        values[FOX] = [1, 2, 3, 4, 5, 6, 0.5, 1.5, 1, 7, 8, 9]
        world = _world()
        events = []

        def emit(tick, kind, sources, **details):
            events.append((tick, kind, sources, details))

        first = publish_fire(values, {}, world, 2, emit)
        values[FOX, 3] = 11
        second = publish_fire(values, first, world, 3, emit)
        self.assertEqual(first["fire-fox-1"]["end"], [4, 5, 6])
        self.assertEqual(second["fire-fox-1"]["end"], [11, 5, 6])
        self.assertEqual(second["fire-fox-1"]["started_tick"], 2)
        values[FOX, 8] = 0
        self.assertEqual(publish_fire(values, second, world, 4, emit), {})
        self.assertEqual([event[:3] for event in events], [(2, "fire_started", ["fox-1"]), (4, "fire_ended", ["fox-1"])])
        self.assertEqual(events[0][3]["started_tick"], 2)
        self.assertEqual(events[1][3]["ended_tick"], 4)

    def test_same_tick_fire_starts_follow_source_id_then_ends(self):
        from stage4.world_fire import publish_fire

        world = _world()
        world["entities"].update({
            "fox-2": {"kind": "fire_fox"}, "crow-1": {"kind": "fire_crow"}, "crow-2": {"kind": "fire_crow"},
        })
        previous = {"fire-fox-2": {"source": "fox-2"}, "fire-crow-1": {"source": "crow-1"}}
        values = np.zeros((10, 12), np.float32)
        values[[FOX, ENTITY_SLOTS.index("crow-2")], 8] = 1
        events = []

        def emit(tick, kind, sources, **details):
            events.append((tick, kind, sources))

        publish_fire(values, previous, world, 3, emit)

        self.assertEqual(events, [
            (3, "fire_started", ["crow-2"]), (3, "fire_started", ["fox-1"]),
            (3, "fire_ended", ["crow-1"]), (3, "fire_ended", ["fox-2"]),
        ])

    def test_smoke_publication_keeps_source_and_identity_across_regions(self):
        from stage4.world_fire import publish_smoke

        values = np.zeros((10, 5), np.float32)
        world = _world()
        values[PINE] = [1, 2, 1, 0.75, 1]
        world["smoke"] = publish_smoke(values, world, 7)
        smoke_id = next(iter(world["smoke"]))
        self.assertEqual(world["smoke"][smoke_id]["region_id"], "pine_valley")
        world["entities"]["pine-1"]["alive"] = False
        values[PINE] = [9, 3, 1, 0.50, 1]
        smoke = publish_smoke(values, world, 8)
        self.assertEqual(smoke[smoke_id]["source_id"], "pine-1")
        self.assertEqual(smoke[smoke_id]["position"], [9, 3, 1])
        self.assertEqual(smoke[smoke_id]["region_id"], "wetland")
        values[PINE, 4] = 0
        self.assertEqual(publish_smoke(values, world, 9), {})

    def test_candidate_uses_latest_aim_and_terrain_even_when_charging(self):
        from stage4.world_fire import fire_candidates

        world = _world()
        aim = {"kind": "aim_fire", "source": "fox-1", "aim": [1, 0, 1]}
        forward = fire_candidates(world)
        downward = fire_candidates(world, [aim])
        np.testing.assert_allclose(forward[FOX, :6], [1, 2.45, 1, 1, 2.45, 6], atol=1e-6)
        np.testing.assert_allclose(downward[FOX, 3:6], [1, 0, 1], atol=0.025)
        np.testing.assert_allclose(downward[FOX, 9:], [1, -2.55, 1], atol=1e-6)
        self.assertEqual(downward[FOX, 8], 1)
        self.assertFalse(downward[PINE].any())
        self.assertEqual(world["entities"]["fox-1"]["fire_direction"], [0, 0, 1])
