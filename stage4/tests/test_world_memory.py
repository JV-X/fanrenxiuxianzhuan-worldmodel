import unittest
from copy import deepcopy

from stage2.simulator import fingerprint
from stage4.world_memory import DeferredPines
from stage4.world_thermal import apply_thermal


_WEIGHTS = {
    "player": [0.46, -0.022],
    "wet": [1.2, -0.15, -0.8, -0.08],
    "heat": [100.0, -0.10, -0.42, -0.47],
    "burn": [0.22, -0.22, -0.075],
    "ignition": [0.95, 1.0],
    "ignition_strength": 0.45,
}


def _world():
    player = {"kind": "human", "position": [32.0, 0.0, 0.0], "region": "ridge", "alive": True,
              "injury": 0.0, "velocity": [0.0, 0.0, 0.0]}
    pine = {"kind": "pine", "position": [0.0, 0.0, 0.0], "region": "valley", "alive": True,
            "moisture": 0.2, "heat": 0.0, "fire": 0.0, "burning": False, "scorched": False,
            "velocity": [0.0, 0.0, 0.0]}
    return {"entities": {"han-li": player, "pine-1": pine}, "weather": {"valley": {}}}


def _thermal(world, weights, streams, tick, events, *, skip_pines=()):
    def emit(step, kind, ids, **details):
        events.append((step, kind, ids, details))

    position = world["entities"]["han-li"]["position"]
    apply_thermal(weights, world, position, streams, tick, emit, skip_pines=skip_pines)


class WorldMemoryTests(unittest.TestCase):
    def test_240_steps_preserve_wet_and_dry_snapshots_and_fire_wakeup(self):
        baseline, batched = _world(), _world()
        expected_events, actual_events = [], []
        memory = DeferredPines(interval=8)
        contact = {"fire-fox-1": {"source": "fox-1", "start": [-1.0, 1.1, 0.0], "end": [1.0, 1.1, 0.0],
                                  "radius": 0.8, "effort": 1.7}}
        batched_tree = batched["entities"]["pine-1"]
        checkpoints = {2, 39, 70, 100, 142, 175, 202, 240}

        for tick in range(1, 241):
            rain = 0.2 + (tick % 7) * 0.1 if tick < 75 or 150 < tick <= 202 else 0
            weather = {"rain": rain, "light": 0.07 * (tick % 13), "wind": [tick % 5, 0, 1]}
            baseline["weather"]["valley"] = batched["weather"]["valley"] = weather
            streams = contact if tick == 137 else {}
            visible_ids = ("pine-1",) if 175 <= tick <= 178 else ()
            previous = deepcopy(batched_tree)

            _thermal(baseline, _WEIGHTS, streams, tick, expected_events)
            deferred = memory.prepare(batched, tick, _WEIGHTS, streams, visible_ids=visible_ids)
            _thermal(batched, _WEIGHTS, streams, tick, actual_events, skip_pines=deferred)

            if tick == 1:
                self.assertEqual(deferred, {"pine-1"})
                self.assertEqual(batched_tree, previous)
            if tick in checkpoints or streams or visible_ids:
                memory.flush(batched)
                self.assertEqual(fingerprint(batched), fingerprint(baseline), tick)
            if tick == 175:
                self.assertNotIn("pine-1", deferred)
            self.assertEqual(actual_events, expected_events, tick)

        self.assertTrue(any(kind == "pine_ignited" for _, kind, _, _ in actual_events))
        self.assertTrue(any(kind == "pine_extinguished" for _, kind, _, _ in actual_events))
        self.assertGreater(memory.stats["pine_deferred_ticks"], 40)
        self.assertGreater(memory.stats["pine_moisture_commits"], 0)
        self.assertLess(memory.stats["pine_moisture_commits"], memory.stats["pine_deferred_updates"])

    def test_only_static_cold_pines_in_another_region_can_be_deferred(self):
        baseline = _world()
        baseline["weather"]["valley"] = {"rain": 0.2, "light": 0.0, "wind": [0, 0, 0]}
        variants = (
            ({"heat": 0.2}, {}, (), _WEIGHTS),
            ({"burning": True}, {}, (), _WEIGHTS),
            ({"fire": 0.2}, {}, (), _WEIGHTS),
            ({"velocity": [1.0, 0.0, 0.0]}, {}, (), _WEIGHTS),
            ({}, {"region": "valley"}, (), _WEIGHTS),
            ({}, {}, ("pine-1",), _WEIGHTS),
            ({}, {}, (), {**_WEIGHTS, "heat": [1.0, -0.10, -0.42, 0.47]}),
            ({}, {}, (), {**_WEIGHTS, "ignition": [0.95, -1.0]}),
        )
        for pine, player, moving, weights in variants:
            with self.subTest(pine=pine, player=player, moving=moving, weights=weights):
                world = deepcopy(baseline)
                world["entities"]["pine-1"].update(pine)
                world["entities"]["han-li"].update(player)
                self.assertFalse(DeferredPines().prepare(world, 1, weights, {}, moving_ids=moving))


if __name__ == "__main__":
    unittest.main()
