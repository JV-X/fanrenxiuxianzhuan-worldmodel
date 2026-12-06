import importlib.util
import unittest

import numpy as np


@unittest.skipUnless(importlib.util.find_spec("mlx"), "需要 Apple Silicon 上的 MLX")
class ContactModelTests(unittest.TestCase):
    def test_sparse_router_chooses_exactly_two_experts_per_row_and_backpropagates(self):
        import mlx.core as mx
        import mlx.nn as nn

        from worldmodel.ml.moe_layers import SparseMoE

        model = SparseMoE(7, 3, width=24)
        features = mx.random.normal((5, 7))
        values, indices, balance = model(features)
        self.assertEqual(values.shape, (5, 3))
        self.assertEqual(indices.shape, (5, 2))
        self.assertTrue(np.all(np.diff(np.sort(np.array(indices), axis=1), axis=1) > 0))
        self.assertTrue(np.isfinite(balance.item()))

        def loss(data):
            output, _, auxiliary = model(data)
            return output.square().mean() + .05 * auxiliary

        _, grads = nn.value_and_grad(model, loss)(features)
        self.assertGreater(float(mx.abs(grads["router"]["weight"]).sum().item()), 0.)

    def test_candidate_uses_predictions_and_retains_water_and_fire_guards(self):
        from worldmodel.ml.model_stage_c import StageCContact
        from worldmodel.schema.protocol import StepContext
        from worldmodel.schema.world_state import Entity, WorldKey, WorldState

        class Stub:
            def predict(self, environment, state):
                prediction = state.copy()
                prediction[:, 0] = .6
                prediction[:, 1] = 1100.
                prediction[:, 2] = .95
                return prediction, np.zeros(len(state))

        world = WorldState(WorldKey(31), flat_ground=0.)
        wet = Entity("wet", "dry_wood", (6., .5, 6.), static=True, burning=True, fire_intensity=.8)
        dry = Entity("dry", "dry_wood", (18., .5, 18.), static=True, wetness=.7)
        for entity in (wet, dry):
            world.add(entity)
        chunk, row, col = world.surface_cell(6., 6.)
        chunk.water_depth[row, col] = chunk.base_water_depth[row, col] = 3.
        StageCContact(Stub())(world, StepContext())
        self.assertFalse(wet.burning)
        self.assertEqual(wet.fire_intensity, 0)
        self.assertLess(wet.temp, 100.)
        self.assertAlmostEqual(dry.wetness, .6)

    def test_fp16_checkpoint_registers_a_callable_with_service_hot_switch(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        import mlx.core as mx

        from worldmodel.ml.backends import register_checkpoints
        from worldmodel.ml.model_stage_c import ContactModel, ENV_DIM, STATE_DIM
        from worldmodel.ml.train import save_checkpoint
        from worldmodel.runtime.service import SimulationService

        with TemporaryDirectory() as directory:
            file = Path(directory) / "contact.safetensors"
            with mx.stream(mx.cpu):
                model = ContactModel(np.zeros(ENV_DIM + STATE_DIM), np.ones(ENV_DIM + STATE_DIM),
                                     width=24, device=mx.cpu)
                save_checkpoint(model, file)
            known = register_checkpoints([f"C:experimental={file}"], device="cpu")
            service = SimulationService(backends=known)
            self.addCleanup(service.close)
            service.start({"seed": 2, "active_radius": 0, "flat_ground": 0.})
            service.switch_module({"stage": "C", "backend": "experimental"})
            self.assertEqual(service.snapshot(service.step({"ticks": 1}))["modules"]["C"], "experimental")
            service.switch_module({"stage": "C", "backend": "reference"})
            self.assertEqual(service.snapshot(service.step({"ticks": 1}))["modules"]["C"], "reference")

    def test_empty_rollout_rows_leave_the_router_balance_unchanged(self):
        import mlx.core as mx

        from worldmodel.ml.moe_layers import SparseMoE

        model = SparseMoE(3, 1, width=8)
        valid = mx.array([[1., 2., 0.], [2., 0., 1.]])
        padded = mx.concatenate((valid, mx.full((4, 3), 100.)), axis=0)
        reference = model(valid)[2].item()
        measured = model(padded, mask=mx.array([True, True, False, False, False, False]))[2].item()
        self.assertAlmostEqual(measured, reference, places=6)

    def test_malformed_safetensors_fails_when_the_candidate_is_registered(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from worldmodel.ml.backends import register_checkpoints

        with TemporaryDirectory() as directory:
            file = Path(directory) / "invalid.safetensors"
            file.write_bytes(b"incomplete")
            with self.assertRaisesRegex(ValueError, "无法加载候选权重"):
                register_checkpoints([f"C:invalid={file}"], device="cpu")

    def test_dry_contact_has_no_steam_fire_suppression_or_reverse_air_exchange(self):
        import mlx.core as mx

        from worldmodel.ml.model_stage_c import project_rates

        dry_air = mx.array([[12., .4, .9, 3., 0., 0., 0., 16., .09, .12, 0., 1., 1.]])
        state = mx.array([[.25, 100., .8, .0]])
        future, steam = project_rates(dry_air, state, mx.array([[9., -9., 9., 9., 9.]]))
        wet, temp, fire, ice = future.tolist()[0]
        self.assertLess(wet, .25)
        self.assertLess(temp, 100.)
        self.assertGreater(temp, 12.)
        self.assertAlmostEqual(fire, .8)
        self.assertEqual(ice, 0.)
        self.assertEqual(steam.item(), 0.)

    def test_calibration_retains_rates_that_help_both_development_comparisons(self):
        from worldmodel.ml.calibrate_stage_c import supported_rates

        prior = dict.fromkeys(("wetness", "temp", "fire_intensity", "surface_ice", "steam"), 1.)
        single = {"wetness": .8, "temp": 1.1, "fire_intensity": .7, "surface_ice": 1.2, "steam": .8}
        rolled = {"wetness": .8, "temp": .9, "fire_intensity": .7, "surface_ice": .9, "steam": .8}
        report = {"variant": "rates", "baseline_type": "rate_prior",
                  "baseline": {"mae": prior}, "rollout_baseline": {"mae": prior},
                  "one_step": {"mae": single}, "rollout": {"mae": rolled}}
        self.assertEqual(supported_rates(report), (1, 0, 0, 1, 0))
