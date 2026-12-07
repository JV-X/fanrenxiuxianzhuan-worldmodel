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
                model = ContactModel(np.zeros(ENV_DIM + STATE_DIM + 2), np.ones(ENV_DIM + STATE_DIM + 2),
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

    def test_zero_network_causes_no_contact_evolution(self):
        import mlx.core as mx
        from worldmodel.ml.model_stage_c import ContactModel, ENV_DIM, STATE_DIM, OUTPUT_DIM

        model = ContactModel(np.zeros(ENV_DIM + STATE_DIM + 2), np.ones(ENV_DIM + STATE_DIM + 2), width=8)
        environment = mx.array([[12., .4, .9, 3., .8, .55, .45, 16., .09, .12, 1., 1., 1.]])
        state = mx.array([[.25, 380., .8, .001]])
        unchanged, no_steam = model.apply_prediction(environment, state, mx.zeros((1, OUTPUT_DIM)))
        np.testing.assert_array_equal(np.array(unchanged), np.array(state))
        self.assertEqual(no_steam.item(), 0.)
        changed, steam = model.apply_prediction(environment, state, mx.array([[.1, .1, .1, .1, .1, .1]]))
        self.assertTrue(np.all(np.array(changed) != np.array(state)))
        self.assertGreater(steam.item(), 0.)

    def test_retired_rate_checkpoint_and_channel_masks_are_rejected(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from safetensors.numpy import save_file
        from worldmodel.ml.backends import register_checkpoints
        from worldmodel.ml.model_stage_c import MODEL_FORMAT

        with TemporaryDirectory() as directory:
            file = Path(directory) / "retired.safetensors"
            for metadata in ({"format": "s2-contact-c-v2"}, {"format": MODEL_FORMAT, "learned_rates": "10010"}):
                with self.subTest(metadata=metadata):
                    save_file({}, file, metadata=metadata)
                    with self.assertRaisesRegex(ValueError, "旧版|通道"):
                        register_checkpoints([f"C:invalid={file}"], device="cpu")

    def test_cpu_grouped_inference_matches_mlx_for_deployed_weights(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        import mlx.core as mx

        from worldmodel.ml.contact_data import supplemental_contacts
        from worldmodel.ml.datasets import fit_normalizer
        from worldmodel.ml.model_stage_c import ContactModel, _features
        from worldmodel.ml.train import save_checkpoint

        data, audit = supplemental_contacts(training_count=64, development_count=64)
        self.assertEqual(audit["seed_overlaps"], 0)
        self.assertEqual(audit["layout_family_overlaps"], 0)
        with TemporaryDirectory() as directory, mx.stream(mx.cpu):
            file = Path(directory) / "contact.safetensors"
            train = data["training"]
            mean, scale = fit_normalizer(_features(train.environment[:, 0], train.prior[:, 0], np))
            mx.random.seed(1)
            save_checkpoint(ContactModel(mean, scale, width=16, device=mx.cpu), file)
            model = ContactModel.load(file, device=mx.cpu)
            data = data["development"]
            features, state = data.environment[:, 0], data.prior[:, 0]
            observed, steam = model.predict(features, state)
            expected, vapor, *_ = model.forward(mx.array(features), mx.array(state))
            np.testing.assert_allclose(observed, np.array(expected), atol=3e-4, rtol=1e-5)
            np.testing.assert_allclose(steam, np.array(vapor), atol=1e-5, rtol=1e-5)

    def test_projection_cannot_make_ice_from_dry_contact_or_steam_from_warmer_water(self):
        import mlx.core as mx

        from worldmodel.ml.model_stage_c import ContactModel, ENV_DIM, STATE_DIM, OUTPUT_DIM

        size = ENV_DIM + STATE_DIM + 2
        model = ContactModel(np.zeros(size), np.ones(size), width=8)
        environment = mx.array([
            [-5., .4, .9, 3., 0., 0., 0., 16., .09, .12, 0., 0., 1.],
            [12., .4, .9, 3., .8, .3, 0., 31., .09, .12, 0., 0., 1.],
        ])
        state = mx.array([[0., -2., 0., 0.], [0., 28., 0., 0.]])
        future, steam = model.apply_prediction(environment, state, mx.ones((2, OUTPUT_DIM)))
        self.assertEqual(future[0, 3].item(), 0.)
        self.assertEqual(steam[1].item(), 0.)

    def test_bundle_explicitly_registers_every_selected_component(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock, patch

        from worldmodel.ml.backends import register_checkpoints

        with TemporaryDirectory() as directory:
            base = Path(directory)
            file = base / "bundle.json"
            file.write_text(json.dumps({
                "format": "s2-stage-c-bundle-v1",
                "contact": "contact.safetensors",
                "transfer": "transfer",
                "wet_heat": "wet-heat.safetensors",
            }))
            with (patch("worldmodel.ml.model_stage_c.ContactModel.load", return_value=Mock()),
                  patch("worldmodel.ml.heat_transfer.HeatTransfer.load", return_value=Mock()) as transfer,
                  patch("worldmodel.ml.wet_heat.WetHeatModel.load", return_value=Mock()) as wet):
                candidate = register_checkpoints([f"C:direct={file}"])["C"]["direct"]
                transfer.assert_called_once_with(base / "transfer")
                wet.assert_called_once_with(base / "wet-heat.safetensors")
            self.assertEqual(candidate.components, ["entity_contact", "fire_spread", "contact_conduction", "wet_heat"])
            zero_contact = candidate.with_contact(Mock())
            self.assertIs(zero_contact.transfer, candidate.transfer)
            self.assertIs(zero_contact.wet_heat, candidate.wet_heat)

    def test_route_balance_moves_probability_toward_idle_experts_and_ignores_other_rows(self):
        import mlx.core as mx

        from worldmodel.ml.train import _world_route_penalty

        logits = mx.array([[3., 2., 1., 0.], [0., 1., 2., 3.]])
        selected = mx.array([[0, 1], [3, 2]])
        one_world_row = mx.array([True, False])
        all_rows = mx.array([True, True])
        penalty = _world_route_penalty(logits, selected, one_world_row)
        self.assertAlmostEqual(penalty.item(), 1.)
        self.assertAlmostEqual(_world_route_penalty(logits, selected, all_rows).item(), 0.)
        self.assertAlmostEqual(_world_route_penalty(logits, selected, ~all_rows).item(), 0.)
        gradient = np.array(mx.grad(
            lambda values: _world_route_penalty(values, selected, one_world_row)
        )(logits))
        self.assertTrue(np.all(gradient[0, :2] > 0.))
        self.assertTrue(np.all(gradient[0, 2:] < 0.))
        np.testing.assert_array_equal(gradient[1], np.zeros(4))

    def test_drying_teacher_cases_cover_multiple_materials_and_measure_first_dry_step(self):
        from worldmodel.ml.contact_data import drying_cases

        data, audit = drying_cases(training_count=8, development_count=8)
        self.assertEqual(audit["seed_overlaps"], 0)
        self.assertEqual(audit["layout_family_overlaps"], 0)
        dev = data["development"]
        self.assertGreaterEqual(len({case.material for case in dev}), 4)
        self.assertTrue(any(case.first_dry > 240 for case in dev if case.first_dry is not None))
        for case in dev:
            with self.subTest(material=case.material):
                self.assertGreater(case.first_dry, 0)
                self.assertTrue(np.all(case.environment[4:7] == 0))
                self.assertGreater(case.initial[0], .005)
                self.assertLessEqual(case.target_wetness[case.first_dry], .005)
                self.assertGreater(case.target_wetness[case.first_dry - 1], .005)

    def test_drying_checkpoint_changes_only_water_loss_without_new_water(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        import mlx.core as mx
        from worldmodel.ml.model_stage_c import ContactModel, DryingHead, ENV_DIM, STATE_DIM
        from worldmodel.ml.train import save_checkpoint

        width = ENV_DIM + STATE_DIM + 2
        environment = np.array([[15., .4, .3, 2., 0., 0., 0., 15., .09, .12, 0., 0., 1.]] * 2,
                               dtype=np.float32)
        environment[1, 4] = .5
        states = np.array([[.12, 15., 0., 0.], [.12, 15., 0., 0.]], dtype=np.float32)
        with TemporaryDirectory() as directory, mx.stream(mx.cpu):
            old_path = Path(directory) / "old.safetensors"
            new_path = Path(directory) / "new.safetensors"
            candidate = ContactModel(np.zeros(width), np.ones(width), width=8, device=mx.cpu)
            save_checkpoint(candidate, old_path)
            candidate.drying = DryingHead(np.zeros(width), np.ones(width))
            candidate.drying.network.update({
                "hidden": {"weight": mx.zeros((32, width)), "bias": mx.zeros(32)},
                "output": {"weight": mx.zeros((1, 32)), "bias": mx.array([2.])},
            })
            save_checkpoint(candidate, new_path)
            old = ContactModel.load(old_path, device=mx.cpu)
            new = ContactModel.load(new_path, device=mx.cpu)
            before, before_steam = old.predict(environment, states)
            after, after_steam = new.predict(environment, states)
            self.assertLess(after[0, 0], states[0, 0])
            np.testing.assert_array_equal(after[:, 1:], before[:, 1:])
            np.testing.assert_array_equal(after[1], before[1])
            np.testing.assert_array_equal(after_steam, before_steam)

    def test_expansion_preserves_active_predictions_and_initializes_trainable_new_features(self):
        import mlx.core as mx
        import mlx.nn as nn

        from worldmodel.ml.model_stage_c import ContactModel, DryingHead, ENV_DIM, STATE_DIM
        from worldmodel.ml.train import initialize_contact

        size = ENV_DIM + STATE_DIM + 2
        environment = mx.array([
            [15., .4, .3, 2., 0., 0., 0., 15., .09, .12, 0., 0., 1.],
            [25., .5, .3, 6., .8, 0., 0., 15., .09, .12, 0., 1., 1.],
        ])
        states = mx.array([[.12, 18., 0., 0.], [.12, 278., .8, 0.]])
        with mx.stream(mx.cpu):
            old = ContactModel(np.zeros(size), np.ones(size), width=8, device=mx.cpu)
            old.drying = DryingHead(np.zeros(size), np.ones(size))
            model = initialize_contact(old, 24, np.random.default_rng(5), mx.cpu)
            wet_old, steam_old, experts_old, *_ = old.forward(environment, states)
            wet_new, steam_new, experts_new, *_ = model.forward(environment, states)
            np.testing.assert_array_equal(np.array(experts_new), np.array(experts_old))
            np.testing.assert_allclose(np.array(wet_new), np.array(wet_old), atol=4e-6, rtol=1e-6)
            np.testing.assert_allclose(np.array(steam_new), np.array(steam_old), atol=1e-6)
            self.assertIs(model.drying, old.drying)
            params = model.network.parameters()
            self.assertTrue(np.any(np.array(params["hidden"]["weight"][:, :, 8:]) != 0.))
            _, gradients = nn.value_and_grad(
                model.network, lambda: model.forward(environment, states, training=True)[0].sum(),
            )()
            self.assertTrue(np.any(np.array(gradients["decode"]["weight"][:, 8:]) != 0.))
            with self.assertRaisesRegex(ValueError, "不能缩小"):
                initialize_contact(old, 4, np.random.default_rng(5), mx.cpu)
