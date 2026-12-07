import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from worldmodel.ml import model_timeskip_t_eval as evaluation


class LateHeatEvaluationTests(unittest.TestCase):
    def test_pass_requires_matching_events_and_original_entities(self):
        start_ids = ["beam", "receiver"]

        def scenario(_seed, index, route, _model, *, stages):
            tick = 90 + int(index == 0 and route == "away")
            after_ids = ["beam", "replacement"] if index == 1 and route == "split" else start_ids
            events = [(tick, "ignition")] if index != 2 else []
            return {"events": events, "entity_ids": after_ids, "initial_entity_ids": start_ids}

        with patch.object(evaluation, "late_heat_scene", side_effect=scenario), contextlib.redirect_stdout(io.StringIO()):
            result = evaluation.evaluate_late_heat(SimpleNamespace(heat_tail=0), None)

        self.assertFalse(result["passed"])
        first, second, third = (result["checks"][i] for i in range(3))
        self.assertFalse(first["event_ticks_equal"])
        self.assertTrue(first["entity_ids_equal"])
        self.assertTrue(second["entity_counts_equal"])
        self.assertFalse(second["entity_ids_equal"])
        self.assertFalse(third["active_route_ignites"])

    def test_cli_records_report_and_returns_failure_when_late_heat_diverges(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result.json"
            args = ["model_timeskip_t_eval", "candidate.safetensors", "--late-heat", "--stage-a",
                    "environment.safetensors", "--environment-device", "gpu", "--output", str(output)]
            with (patch("sys.argv", args), patch.object(evaluation.TimeSkipModel, "load"),
                  patch("worldmodel.ml.backends.register_checkpoints", return_value={}) as register,
                  patch.object(evaluation, "evaluate_late_heat", return_value={"passed": False})):
                self.assertEqual(evaluation.main(), 1)
            register.assert_called_once_with(["A:development=environment.safetensors"], environment_device="gpu")
            self.assertEqual(json.loads(output.read_text()), {"passed": False})


class PassiveContactTests(unittest.TestCase):
    def test_passive_contact_uses_learned_deltas_only_in_safe_air(self):
        from worldmodel.ml.model_timeskip_t import TimeInput, TimeSkipModel

        state = np.broadcast_to([90., .3, .1, 0., 1., 0., 1., 0.], (6, 8)).copy()
        condition = np.broadcast_to([20., .4, .8, 3., 0., 0., 20., .2, .3, 250., 5., 0., 0.], (6, 13)).copy()
        condition[1, 4] = .2
        condition[2, 5] = 1.
        state[3, 7] = 1.
        state[4, 0] = 260.
        condition[5, 0] = 270.
        raw = TimeInput(state, condition, np.full(6, 10))
        motion = SimpleNamespace(parameters=0, predict=lambda values: np.zeros_like(values.state))
        passive = SimpleNamespace(parameters=11, predict=lambda values: np.tile([.5, .4, .2], (len(values.state), 1)))
        model = TimeSkipModel(motion, motion, passive=passive)
        old = TimeSkipModel(motion, motion)
        candidate = model._predict_entity(raw)
        baseline = old._predict_entity(raw)

        np.testing.assert_allclose(candidate[0, :2], [57., .1])
        np.testing.assert_array_equal(candidate[0, 2:], baseline[0, 2:])
        np.testing.assert_array_equal(candidate[1:], baseline[1:])
        self.assertEqual(model.parameters, 11)

        invalid = motion.predict(raw)
        invalid[0, 0] = np.nan
        broken = SimpleNamespace(parameters=0, predict=lambda _values: invalid)
        with self.assertRaisesRegex(ValueError, "离屏 entity 输出"):
            TimeSkipModel(broken, motion, passive=passive)._predict_entity(raw)


class ImmersedContactTests(unittest.TestCase):
    def test_immersed_entity_sees_the_learned_water_temperature_at_interval_end(self):
        from worldmodel.ml.model_timeskip_t import TimeSkipModel
        from worldmodel.schema.world_state import Entity, WorldKey, WorldState
        from worldmodel.sim.engine import Simulator

        world = WorldState(WorldKey(85), flat_ground=0.)
        world.tick = 10
        world.weather.wind_target = world.weather.wind
        chunk = world.chunk((0, 0))
        chunk.base_water_depth[2, 2] = chunk.water_depth[2, 2] = 1.
        chunk.water_temp[2, 2] = 9.
        world.add(Entity('wet-rock', 'rock', (10., .8, 10.), static=True, temp=-4., wetness=.5))
        world.add(Entity('dry-rock', 'rock', (30., .8, 30.), static=True, temp=-3.))
        zero = SimpleNamespace(parameters=0, predict=lambda raw: np.zeros_like(raw.state))
        surface = SimpleNamespace(parameters=0, predict=lambda raw: np.tile([0., 0., 2.], (len(raw.state), 1)))
        seen = []

        def predict(raw, water_end):
            seen.extend(water_end.tolist())
            return np.tile([-100., -100., -100., 100., 1., .4], (len(raw.state), 1))

        immersion = SimpleNamespace(parameters=18, predict=predict)
        sim = Simulator(world, time_skip=TimeSkipModel(zero, surface, immersion=immersion))
        sim.unload((0, 0))
        world.tick = 80
        sim.restore((0, 0))

        wet = world.entities['wet-rock']
        self.assertEqual(seen, [11.])
        self.assertEqual(wet.temp, 11.)
        self.assertEqual(wet.wetness, 1.)
        self.assertEqual(wet.surface_ice, 0.)
        self.assertEqual(world.entities['dry-rock'].temp, -3.)
        self.assertEqual(sim.time_skip.statistics['learned_ticks'], 70)


class CapacityTrainingTests(unittest.TestCase):
    def test_capacity_initialization_retains_learned_contact_heads(self):
        from worldmodel.ml.model_timeskip_t_train import _initialize_capacity

        source = {"climate": np.zeros(85, np.float16), "passive.2.bias": np.ones(3, np.float16),
                  "wet.2.bias": np.ones(6, np.float16), "entity.2.bias": np.ones(8, np.float16),
                  "surface.2.bias": np.ones(3, np.float16)}
        retained = _initialize_capacity(source)
        self.assertEqual(retained.keys(), {"climate", "passive.2.bias", "wet.2.bias"})
        for name, values in retained.items():
            np.testing.assert_array_equal(values, source[name])
        surface_only = _initialize_capacity(source, surface_only=True)
        self.assertEqual(surface_only.keys(), retained.keys() | {"entity.2.bias"})

    def test_widened_network_starts_with_existing_behavior_and_trains_its_new_units(self):
        import mlx.core as mx
        import mlx.nn as nn
        import mlx.optimizers as optim

        from worldmodel.ml.model_timeskip_t_train import Predictor, _inherit

        with mx.stream(mx.cpu):
            old = Predictor(5, 3, 8)
            inputs = mx.array(np.random.default_rng(85).normal(size=(12, 5)).astype(np.float32))
            old_tensors = {f"entity.{index}.{part}": np.array(getattr(layer, part))
                           for index, layer in enumerate((old.first, old.second, old.third))
                           for part in ("weight", "bias")}
            expanded = Predictor(5, 3, 16)
            _inherit(expanded, old_tensors, "entity")
            np.testing.assert_allclose(np.asarray(expanded(inputs)), np.asarray(old(inputs)), atol=2e-7)
            optimizer = optim.Adam(.001)
            objective = nn.value_and_grad(expanded, lambda: mx.mean((expanded(inputs) - 1.).square()))
            _, gradient = objective()
            optimizer.update(expanded, gradient)
            self.assertTrue(np.any(np.asarray(expanded.third.weight[:, 8:]) != 0.))

    def test_focused_samples_include_isolated_fire_and_freeze_thaw_in_development(self):
        from worldmodel.ml.model_timeskip_t_data import build_datasets

        baseline, _, _ = build_datasets(8, 8, long_cases=False)
        train, dev, report = build_datasets(8, 8, long_cases=False, focused=True)
        self.assertEqual(report["seed_overlaps"], 0)
        self.assertEqual(report["layout_family_overlaps"], 0)
        for dataset in (train, dev):
            self.assertGreater(len(dataset["entity"].initial), len(baseline["entity"].initial))
            burning = dataset["entity"].initial[:, 7] == 1
            self.assertTrue(np.any(burning & (dataset["entity"].terminal[:, 4] < dataset["entity"].initial[:, 4])))
            surface = dataset["surface"]
            self.assertTrue(np.any(surface.terminal[:, 1] > surface.initial[:, 1]))
            self.assertTrue(np.any(surface.terminal[:, 1] < surface.initial[:, 1]))
        surface_only, _, _ = build_datasets(8, 8, long_cases=False, focused=True, surface_only=True)
        self.assertEqual(surface_only.keys(), {"surface"})
        np.testing.assert_array_equal(surface_only["surface"].terminal, train["surface"].terminal)

    def test_wide_surface_can_reuse_identical_rows_without_mixing_outputs(self):
        from worldmodel.ml.model_timeskip_t import DeltaNetwork, TimeInput

        class RecordingSurface(DeltaNetwork):
            def _run_layers(self, data):
                self.inputs_seen = len(data)
                return super()._run_layers(data)

        rng = np.random.default_rng(75)
        widths = (9, 512, 512, 3)
        layers = [(rng.normal(0., .025, (target, source)).astype(np.float32), np.zeros(target, np.float32))
                  for source, target in zip(widths[:-1], widths[1:], strict=True)]
        model = RecordingSurface("surface", np.zeros(9, np.float32), np.ones(9, np.float32), layers)
        state = rng.random((8, 3), dtype=np.float32)
        condition = rng.random((8, 5), dtype=np.float32)
        single = model.predict(TimeInput(state, condition, np.full(8, 240)))
        indices = rng.integers(0, 8, 512)
        repeated = model.predict(TimeInput(state[indices], condition[indices], np.full(512, 240)))
        self.assertEqual(model.inputs_seen, 8)
        np.testing.assert_allclose(repeated, single[indices], atol=1e-6)

    def test_surface_ice_cannot_increase_in_a_warm_interval_but_midnight_can_freeze(self):
        from worldmodel.ml.model_timeskip_t import TimeSkipModel
        from worldmodel.schema.world_state import WorldKey, WorldState

        def run(tick, air, water, duration, *, guard=True):
            world = WorldState(WorldKey(85), flat_ground=0.)
            world.tick = tick
            chunk = world.chunk((0, 0))
            chunk.temp.fill(air)
            chunk.water_temp[3, 3] = water
            chunk.base_water_depth[3, 3] = chunk.water_depth[3, 3] = .2
            ice_predictor = SimpleNamespace(parameters=0,
                                            predict=lambda raw: np.tile([0., .1, 0.], (len(raw.state), 1)))
            entities = SimpleNamespace(parameters=0, predict=lambda raw: np.zeros_like(raw.state))
            climate = np.zeros(85, dtype=np.float32)
            climate[0] = 4.
            skip = TimeSkipModel(entities, ice_predictor, climate, warm_ice_guard=guard)
            self.assertTrue(skip.advance_gap(world, SimpleNamespace(expire=lambda _tick: None), tick + duration))
            return chunk.ice[3, 3]

        self.assertEqual(run(7500, 10., 4., 1100), 0.)
        self.assertGreater(run(7500, 10., 4., 1100, guard=False), 0.)
        self.assertGreater(run(7500, 10., -2., 1100), 0.)
        self.assertGreater(run(34559 - 1200, .05, 4., 2400), 0.)
