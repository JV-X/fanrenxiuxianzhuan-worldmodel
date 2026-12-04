from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import mlx.core as mx
import numpy as np

from stage2.layouts import generate_layout
from stage2.simulator import resume_step, run
from stage4.combat import combat_cases
from stage4.neural_world_data import ACTIVE, ENTITY_IDS, EVENT, FIRE, GraphCodec, INDEX, PHASES, STEPS
from stage4.neural_world_model import NeuralWorldF
from stage4.neural_world_rollout import feedback_samples, group_regressions
from stage4.neural_world_runtime import NeuralTransition, integrate_motion
from stage4.world_cases import world_cases
from stage4.world_runtime import WorldSession


class ReplacementTests(unittest.TestCase):
    def test_ignition_boundary_is_fit_from_examples_on_both_sides(self):
        from stage4.neural_effects_train import fit_ignition_boundary

        initial = generate_layout("test-ignition-boundary", 79, {"rain": .25})
        boundary, counts = fit_ignition_boundary([initial])
        self.assertGreater(counts["ignited"], 0)
        self.assertGreater(counts["stayed_off"], 0)
        np.testing.assert_allclose(boundary, [.95, 1.], rtol=0., atol=2e-6)

    def test_scripted_route_uses_the_speed_in_the_action(self):
        from stage4.neural_effects import EFFECT_SHAPES

        initial = generate_layout("test-effects-route", 72, {})
        player = initial["entities"]["han-li"]
        player["position"][1] = max(map(max, initial["terrain"]["heights"])) + 10.
        destination = [player["position"][0], player["position"][1] + 10., player["position"][2]]
        action = {"kind": "navigate", "entity": "han-li", "speed": 12., "destination": destination}
        model = NeuralWorldF(consistent=True)
        model.patrol_rate = mx.ones((4, 2))
        model.phase_threshold = mx.zeros(2)
        for name, shape in EFFECT_SHAPES.items():
            setattr(model, name, mx.full(shape, .1))
        session = WorldSession(model, initial)
        original = session.transition._network

        def slower(inputs):
            output = original(inputs)
            output["route_fraction"][INDEX["han-li"]] = .999
            return output

        with patch.object(session.transition, "_network", slower):
            frame = session.step([action])["snapshot"]
        self.assertAlmostEqual(frame["entities"]["han-li"]["position"][1], player["position"][1] + .5)

    def test_unstruck_roles_and_pines_keep_unaffected_state(self):
        from stage4.neural_effects import EFFECT_SHAPES

        initial = generate_layout("test-effects-persistence", 40, {})
        model = NeuralWorldF(consistent=True)
        model.patrol_rate = mx.ones((4, 2))
        model.phase_threshold = mx.zeros(2)
        for name, shape in EFFECT_SHAPES.items():
            setattr(model, name, mx.full(shape, .1))
        session = WorldSession(model, initial)
        original = session.transition._network

        def drift(inputs):
            output = original(inputs)
            output["delta"][INDEX["zi-ling"], 9] = 40.
            output["phase"][INDEX["pine-1"], PHASES.index("casting")] = 100.
            return output

        with patch.object(session.transition, "_network", drift):
            session.step(())
        self.assertTrue(session.world["entities"]["zi-ling"]["alive"])
        self.assertEqual(session.world["entities"]["zi-ling"]["injury"], initial["entities"]["zi-ling"]["injury"])
        self.assertEqual(session.world["entities"]["pine-1"]["phase"], initial["entities"]["pine-1"]["phase"])

    def test_feedback_keeps_first_fire_contact_and_extinction(self):
        from stage4.neural_world_rollout import feedback_starts

        case = {"duration_ticks": 144}
        trace = {"events": [{"kind": "fire_contact", "tick": 30},
                            {"kind": "pine_ignited", "tick": 47},
                            {"kind": "pine_extinguished", "tick": 96}]}
        windows = feedback_starts(case, (), trace, 24)
        for tick in (30, 47, 96):
            self.assertIn(tick - 8, windows)

    def test_effect_weights_survive_both_model_loaders(self):
        from stage4.neural_effects import EFFECT_SHAPES
        from stage4.portable_neural_world import PortableNeuralWorldF

        model = NeuralWorldF(consistent=True)
        model.patrol_rate = mx.ones((4, 2))
        model.phase_threshold = mx.zeros(2)
        for name, shape in EFFECT_SHAPES.items():
            setattr(model, name, mx.full(shape, .125))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "effects.safetensors"
            model.save_weights(str(path))
            for restored in (NeuralWorldF.load(path), PortableNeuralWorldF.load(path)):
                self.assertEqual(restored.rules_version, "stage4-neural-world-v5")
                transition = restored.make_transition(generate_layout("test-effects-weights", 31, {}))
                self.assertEqual(transition.effects.player.tolist(), [.125, .125])

    def test_ordinary_rain_cannot_publish_lightning_with_effect_weights(self):
        from stage4.neural_effects import LearnedEffects

        initial = generate_layout("test-effects-rain", 10, {"rain": .6})
        world = WorldSession(NeuralWorldF(consistent=True), initial).world
        transition = NeuralTransition(NeuralWorldF(consistent=True), initial)
        transition.effects = LearnedEffects(np.zeros((2, 2)), np.zeros(2), np.zeros(4),
                                            np.zeros(3), np.zeros(3), np.ones(1), np.zeros(1), np.zeros(9), np.zeros(4))
        encoded = transition.codec.inputs(world, (), 24)
        encoded["context"][:, 33] = 0.
        events = []
        transition._weather(world, encoded["state"], np.ones((len(INDEX), len(EVENT))), 24,
                            lambda kind, *args, **kwargs: events.append(kind), context=encoded["context"])
        self.assertNotIn("weather_lightning", events)

    def test_same_step_contact_heats_tree_and_burning_drives_extinction(self):
        from stage4.neural_effects import LearnedEffects

        initial = generate_layout("test-effects-contact", 21, {"rain": 0.})
        world = WorldSession(NeuralWorldF(consistent=True), initial).world
        player = world["entities"]["han-li"]
        tree = world["entities"]["pine-1"]
        player["position"] = [0., 1.1, 0.]
        player["injury"] = .1
        tree.update(position=[0., 0., 0.], moisture=0., heat=.9, fire=0., burning=False)
        effects = LearnedEffects(np.zeros((2, 2)), np.array([.46, -.022]),
                                 np.array([1., -.1, -.42, -.47]), np.array([.22, -.22, -.075]),
                                 np.array([.95, 1., .25]), np.zeros(1), np.zeros(1), np.zeros(9), np.zeros(4))
        streams = {"fire-crow-1": {"source": "crow-1", "start": [-2., 1.1, 0.],
                                  "end": [2., 1.1, 0.], "radius": 1., "effort": 2.}}
        events = []
        emit = lambda kind, ids, **details: events.append((kind, ids))
        effects.advance_fire(world, player["position"], streams, 1, emit)
        self.assertGreater(player["injury"], .1)
        self.assertEqual(player["fire_exposure"], 2.)
        self.assertTrue(tree["burning"])
        self.assertEqual(tree["fire"], .25)
        self.assertIn(("fire_contact", ["han-li", "crow-1"]), events)
        self.assertIn(("pine_ignited", ["pine-1"]), events)
        tree.update(heat=.1, fire=.001)
        effects.advance_fire(world, player["position"], {}, 2, emit)
        self.assertEqual(tree["fire"], 0.)
        self.assertFalse(tree["burning"])
        self.assertIn(("pine_extinguished", ["pine-1"]), events)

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
