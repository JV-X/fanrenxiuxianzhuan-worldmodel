import tempfile
import unittest
from pathlib import Path

import mlx.core as mx
import numpy as np

from stage2.layouts import generate_layout
from stage2.simulator import run
from stage4.neural_world_data import ACTIVE, ENTITY_IDS, EVENT, GraphCodec
from stage4.neural_world_model import NeuralWorldF
from stage4.world_runtime import WorldSession, roll_world


class NeuralWorldTests(unittest.TestCase):
    def setUp(self):
        self.initial = generate_layout("neural-world-test", 16, {"rain": 0.0})

    def test_current_action_is_encoded_before_the_next_state(self):
        action = {"kind": "summon", "target": "nangong-wan", "tick": 1}
        reference = run(self.initial, [action], 1)
        before, after = reference["snapshots"]
        codec = GraphCodec(self.initial)
        waiting = codec.inputs(before, (), 1)
        acting = codec.inputs(before, (action,), 1)
        np.testing.assert_array_equal(acting["state"], waiting["state"])
        actor = ENTITY_IDS.index("nangong-wan")
        self.assertGreater(float(np.abs(acting["context"][actor] - waiting["context"][actor]).sum()), 0)
        label = codec.targets(acting, before, after, reference["events"])
        self.assertEqual(label["events"][actor, EVENT["summon_arrival"]], 1)
        self.assertEqual(label["events"][ENTITY_IDS.index("mo-jiao"), EVENT["summon_arrival"]], 0)
        self.assertTrue(label["event_mask"][actor, EVENT["summon_arrival"]])

    def test_finite_prediction_survives_weight_reload(self):
        before = run(self.initial, (), 0)["snapshots"][0]
        values = GraphCodec(self.initial).inputs(before, (), 1)
        batch = {key: mx.array(value[None]) for key, value in values.items()}
        model = NeuralWorldF()
        expected = model(batch)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "world_f.safetensors"
            model.save_weights(str(path))
            actual = NeuralWorldF.load(path)(batch)
        for key, value in expected.items():
            np.testing.assert_array_equal(np.array(value), np.array(actual[key]))
            self.assertTrue(np.isfinite(np.array(actual[key])).all())
        self.assertTrue(values["bits"][0, ACTIVE])

    def test_closed_loop_publishes_without_reference_transitions(self):
        actions = [{"kind": "steer", "lift": 1, "tick": 1}]
        model = NeuralWorldF()
        result = roll_world(model, self.initial, actions, 4)
        self.assertEqual(result["rules_version"], "stage4-neural-world-v2")
        self.assertEqual([frame["tick"] for frame in result["snapshots"]], list(range(5)))
        self.assertEqual(result["applied_actions"], actions)
        self.assertEqual(result["step_schedule"]["fine_ticks"], 4)

    def test_reach_clearance_and_patrol_are_available_to_graph(self):
        before = run(self.initial, (), 0)["snapshots"][0]
        cast = {"kind": "cast", "spell": "sword_qi", "target": "fox-1"}
        short = GraphCodec(self.initial).inputs(before, ({**cast, "reach": 1.},), 1)
        long = GraphCodec(self.initial).inputs(before, ({**cast, "reach": 10.},), 1)
        self.assertFalse(np.array_equal(short["context"], long["context"]))
        route = {"kind": "navigate", "destination": [1, 12, 1], "speed": 6}
        short = GraphCodec(self.initial).inputs(before, ({**route, "terrain_clearance": .55},), 1)
        high = GraphCodec(self.initial).inputs(before, ({**route, "terrain_clearance": 4., "auto_face": True},), 1)
        self.assertFalse(np.array_equal(short["context"], high["context"]))
        waiting = GraphCodec(self.initial).inputs(before, (), 1)["context"].copy()
        before["entities"]["fox-1"]["patrol_points"] = [[40, 8, 40]]
        patrol = GraphCodec(self.initial).inputs(before, (), 1)["context"]
        self.assertFalse(np.array_equal(waiting, patrol))

    def test_invalid_look_does_not_consume_step_or_apply_steering(self):
        model = NeuralWorldF()
        session = WorldSession(model, self.initial)
        before = session.initial_frame()
        with self.assertRaisesRegex(ValueError, "镜头"):
            session.step([{"kind": "steer", "throttle": 1}, {"kind": "look", "direction": [0, 0, 0]}])
        self.assertEqual(session.initial_frame(), before)
        self.assertEqual(session.step()["snapshot"]["tick"], 1)


if __name__ == "__main__":
    unittest.main()
