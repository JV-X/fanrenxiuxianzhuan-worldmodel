from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import mlx.core as mx
import numpy as np

from stage2.layouts import generate_layout
from stage2.simulator import resume_step, run
from stage4.combat import combat_cases
from stage4.neural_world_data import ACTIVE, ENTITY_IDS, EVENT, FIRE, GraphCodec, INDEX, STEPS
from stage4.neural_world_model import NeuralWorldF
from stage4.neural_world_rollout import feedback_samples, group_regressions
from stage4.neural_world_runtime import NeuralTransition, integrate_motion
from stage4.world_cases import world_cases
from stage4.world_runtime import WorldSession


class ReplacementTests(unittest.TestCase):
    def test_group_guard_counts_even_one_regression(self):
        self.assertEqual(group_regressions({"trees": 2., "weather": 5.}, {"trees": 3., "weather": 1.}),
                         {"trees": 1.})

    def test_resumed_reference_uses_current_state_and_retains_world_tick(self):
        initial = generate_layout("test-reference-resume", 12, {"rain": 0.})
        region = initial["entities"]["pine-1"]["region"]
        actions = [{"kind": "set_weather", "scope": "region", "region_id": region, "goal": "rain", "tick": 1}]
        reference = run(initial, actions, 25)
        before, after = reference["snapshots"][-2:]
        resumed, _ = resume_step({**initial, **before}, ())
        self.assertEqual(resumed, after)
        altered = {**initial, **before, "entities": {**before["entities"], "pine-1": {
            **before["entities"]["pine-1"], "moisture": .15,
        }}}
        rerun, _ = resume_step(altered, ())
        self.assertEqual(rerun["tick"], 25)
        self.assertAlmostEqual(rerun["entities"]["pine-1"]["moisture"],
                               .15 + after["weather"][region]["rain"] * .18 / 24)

    def test_feedback_does_not_train_a_jump_to_an_unrelated_teacher_state(self):
        initial = generate_layout("test-feedback-replay", 12, {"rain": .6, "wet_pines": True})
        reference = run(initial, (), 2)
        step = WorldSession.step

        def perturbed(session, actions, *, publish):
            output = step(session, actions, publish=publish)
            if session.world["tick"] == 1:
                session.world["entities"]["pine-1"]["moisture"] = .15
            return output

        with patch.object(WorldSession, "step", perturbed):
            _, second = feedback_samples(NeuralWorldF(consistent=True), initial, (), reference, horizon=2)
        j = INDEX["pine-1"]
        self.assertAlmostEqual(second["state"][j, 10], .15)
        self.assertAlmostEqual(second["delta"][j, 10] * STEPS[j, 10], .6 * .18 / 24, places=6)

    def test_fire_publishes_from_committed_phase_and_ends_once(self):
        initial = generate_layout("test-fire-phase", 11, {})
        session = WorldSession(NeuralWorldF(consistent=True), initial)
        transition: NeuralTransition = session.transition
        encoded = transition.codec.inputs(session.world, (), 1)
        state = encoded["state"]
        state[FIRE, :11] = encoded["context"][FIRE, 34:45]
        flags = encoded["bits"] > 0
        flags[INDEX["fire-fox-2"], ACTIVE] = True
        session.world["entities"]["fox-1"]["phase"] = "casting"
        events = []

        def record(kind, _ids, **fields):
            events.append((kind, fields["source"]))

        transition._fire(session.world, state, flags, 1, initial["entities"]["han-li"]["position"], record)
        self.assertEqual(events, [("fire_started", "fox-1")])
        session.world["entities"]["fox-1"]["phase"] = "recovering"
        for tick in (2, 3):
            transition._fire(session.world, state, flags, tick, initial["entities"]["han-li"]["position"], record)
        self.assertEqual(events, [("fire_started", "fox-1"), ("fire_ended", "fox-1")])

    def test_lethal_cast_commits_before_following_summon(self):
        initial = generate_layout("test-death-before-summon", 20, {})
        initial["entities"]["mo-jiao"]["injury"] = .95
        model = NeuralWorldF(consistent=True)
        model.patrol_rate = mx.ones((4, 2))
        session = WorldSession(model, initial)
        original = session.transition._network

        def lethal(inputs):
            outputs = {key: value.copy() for key, value in original(inputs).items()}
            dragon = INDEX["mo-jiao"]
            outputs["events"][:, EVENT["lightning"]] = -5.
            outputs["events"][dragon, EVENT["lightning"]] = 5.
            outputs["damage"][dragon, 1] = .2
            return outputs

        with patch.object(session.transition, "_network", lethal):
            result = session.step([{"kind": "cast", "spell": "lightning", "target": "mo-jiao"},
                                   {"kind": "summon", "target": "mo-jiao"}])
        kinds = {"spell_hit", "entity_death", "summon_rejected"}
        events = [event for event in result["events"] if event["kind"] in kinds]
        self.assertEqual([event["kind"] for event in events], ["spell_hit", "entity_death", "summon_rejected"])
        self.assertEqual(events[-1]["details"]["reason"], "dead")

    def test_weather_cases_include_first_tick_and_later_rain_for_same_world(self):
        weather = [case for case in world_cases("dev", 3, 7101, expanded=True) if case["group"] == "weather"]
        self.assertEqual(len(weather), 3)
        regions = set()
        for case in weather:
            immediate, = case["branches"]["local"]
            later, = case["branches"]["local_late"]
            self.assertEqual(immediate["tick"], 1)
            self.assertGreater(later["tick"], 1)
            self.assertEqual(immediate["region_id"], later["region_id"])
            regions.add(immediate["region_id"])
        self.assertEqual(regions, {"pine_valley", "wetland", "ridge"})

    def test_weather_delta_is_local_and_zero_at_its_target(self):
        initial = generate_layout("test-local-weather", 10, {"rain": 0.})
        frame = run(initial, [], 0)["snapshots"][0]
        actions = [{"kind": "set_weather", "scope": "global", "goal": "rain"}]
        sample = GraphCodec(initial).inputs(frame, actions, 1)
        changed = {name: value.copy() for name, value in sample.items()}
        changed["coords"][:len(ENTITY_IDS)] += 2.
        changed["state"][:len(ENTITY_IDS)] += 1.
        model = NeuralWorldF(consistent=True)
        model.patrol_rate = mx.ones((4, 2))
        weather = slice(len(ENTITY_IDS), FIRE.start)
        batch = lambda row: {key: mx.array(value[None]) for key, value in row.items()}
        left = np.array(model(batch(sample))["delta"][0, weather, :7])
        right = np.array(model(batch(changed))["delta"][0, weather, :7])
        np.testing.assert_array_equal(left, right)
        quiet = GraphCodec(initial).inputs(frame, (), 1)
        np.testing.assert_array_equal(np.array(model(batch(quiet))["delta"][0, weather, :7]), 0.)

    def test_patrol_integrates_bounded_speed_toward_its_waypoint(self):
        initial = generate_layout("test-kinematics", 13, {"rain": 0.})
        actor = initial["entities"]["fox-1"]
        start = np.asarray(actor["position"])
        goal = start + np.array([0., 0., 5.])
        xyz = np.array(integrate_motion(initial, actor, (30., 3., 8.), goal=goal, limit=1.75, ground_patrol=True))
        self.assertAlmostEqual(xyz[0], start[0], places=6)
        self.assertAlmostEqual(xyz[2] - start[2], 1.75 / 24, places=6)

    def test_multiple_weather_commands_share_target_in_order(self):
        initial = generate_layout("test-ordered-weather", 4, {"rain": 0.})
        before = run(initial, [], 0)["snapshots"][0]
        actions = [{"kind": "set_weather", "scope": "global", "goal": "rain", "tick": 1},
                   {"kind": "set_weather", "scope": "global", "wind": [1, 2, 3], "tick": 1}]
        inputs = GraphCodec(initial).inputs(before, actions, 1)
        feed = inputs["context"][INDEX["pine_valley"]]
        self.assertAlmostEqual(float(feed[14]), .6)
        np.testing.assert_array_equal(feed[18:21], [.125, .25, .375])

    def test_mid_window_restores_weather_queued_by_earlier_hit(self):
        initial = next(combat_cases("demo", 1, 8))["initial"]
        actions = [{"tick": 1, "kind": "shortcut", "request_id": 1, "template": [
            {"kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": .95},
            {"kind": "wait_for_hit", "spell": "sword_qi", "target": "fox-1", "cast_index": 0},
            {"kind": "set_weather", "scope": "global", "goal": "rain"},
        ]}]
        reference = run(initial, actions, 2)
        self.assertTrue(any(action["kind"] == "set_weather" for action in reference["applied_actions"]))
        row, = feedback_samples(NeuralWorldF(), initial, actions, reference, start=1, horizon=1)
        self.assertEqual(row["context"][INDEX["pine_valley"], 21], 1)
        self.assertAlmostEqual(float(row["context"][INDEX["pine_valley"], 14]), .6)

    def test_numpy_load_checks_schema_and_tracks_mlx(self):
        from stage4.portable_neural_world import PortableNeuralWorldF

        with self.assertRaisesRegex(ValueError, "权重"):
            PortableNeuralWorldF({})
        world = generate_layout("test-numpy-weights", 202, {"rain": .3})
        frame = run(world, (), 0)["snapshots"][0]
        inputs = {key: value[None] for key, value in GraphCodec(world, consistent=True).inputs(frame, (), 1).items()}
        model = NeuralWorldF(consistent=True)
        with TemporaryDirectory() as folder:
            name = Path(folder) / "weights.safetensors"
            model.save_weights(str(name))
            portable = PortableNeuralWorldF.load(name)
        self.assertEqual(model.rules_version, portable.rules_version)
        actual = portable.inference_numpy(inputs)
        expected = model({key: mx.array(value) for key, value in inputs.items()})
        for key in expected:
            np.testing.assert_allclose(actual[key], np.asarray(expected[key]), atol=3e-4, rtol=2e-5)
