import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from safetensors.numpy import save_file

from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, Surface, WorldKey, WorldState
from worldmodel.sim import stage_b_physics as physics


def _world(entity):
    world = WorldState(WorldKey(seed_for(SeedPool.DEVELOPMENT, 1_210_000)), flat_ground=0.)
    world.add(entity)
    return world


class StageBTests(unittest.TestCase):
    def test_zero_model_has_no_wind_or_water_contribution(self):
        from worldmodel.ml.model_stage_b import StageB

        entity = Entity("crate", "dry_wood", (64., 1., 64.), vel=(1., 1., 0.))
        surface = Surface(0., (0., 1., 0.), 3., (6., 5.), 0., .4, "soil")
        response = StageB(lambda features: np.zeros((len(features), 5))).response(
            entity, surface, surface, (6., 7., 8.), entity.mass, .5, False,
        )
        self.assertEqual(response.grip, 0.)
        self.assertEqual(response.air, (0., 0., 0.))
        self.assertEqual(response.water, (0., 0., 0.))
        self.assertEqual(response.flow, (0., 0., 0.))

    def test_candidate_uses_model_output_but_keeps_gravity_and_commanded_speed(self):
        from worldmodel.ml.model_stage_b import StageB

        calls = []

        def model(features):
            calls.append(features)
            return np.broadcast_to([.5, .5, 0., 0., 0.], (len(features), 5))

        step = StageB(model)
        crate = Entity("crate", "dry_wood", (64., 8., 64.), mass=20.)
        world = _world(crate)
        world.chunk((0, 0)).wind[:] = (6., 0., 0.)
        with patch.object(physics, "_air_acceleration", side_effect=AssertionError("候选使用了参考气动力")):
            step(world, StepContext())
        self.assertEqual(len(calls), 1)
        self.assertGreater(crate.vel[0], 0.)
        self.assertLess(crate.vel[1], 0.)

        flyer = Entity("player", "flesh", (64., 50., 64.), kind="player")
        world = _world(flyer)
        step(world, StepContext(actions=(Action("waypoint", target="player", vector=(1., 0., 0.), amount=55.),)))
        self.assertEqual(flyer.vel, (55., 0., 0.))
        self.assertAlmostEqual(flyer.pos[0], 64. + 55. * physics.DT)
        self.assertEqual(len(calls), 1)

    def test_in_water_network_replaces_reference_lift_drag_and_grip(self):
        from worldmodel.ml.model_stage_b import StageB

        def model(features):
            return np.broadcast_to([.2, 0., 22., 6., 1.], (len(features), 5))

        crate = Entity("crate", "dry_wood", (64., 1.2, 64.), mass=40.)
        world = _world(crate)
        chunk = world.chunk((0, 0))
        chunk.water_depth[:] = 2.6
        chunk.water_flow[:] = (4.5, 0.)
        error = AssertionError("候选调用了参考受力")
        with (patch.object(physics, "_water_coefficients", side_effect=error),
              patch.object(physics, "_friction", side_effect=error)):
            StageB(model)(world, StepContext())
        self.assertGreater(crate.vel[0], 0.)
        self.assertGreater(crate.vel[1], 0.)

    def test_invalid_checkpoint_is_rejected(self):
        from worldmodel.ml.model_stage_b import StageB

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "wrong.safetensors"
            save_file({}, path, metadata={"format": "wrong"})
            with self.assertRaisesRegex(ValueError, "阶段 B"):
                StageB.load(path)

    def test_bench_checks_provenance_and_all_five_outputs(self):
        from worldmodel.ml.model_stage_b_data import make_bench

        data, audit = make_bench(64, 64)
        self.assertEqual(audit["seed_overlaps"], 0)
        self.assertEqual(audit["layout_family_overlaps"], 0)
        self.assertEqual(data["development"].targets.shape, (64, 5))
        self.assertTrue(np.all(data["development"].targets.max(axis=0) > 0))

    def test_dry_air_does_not_depend_on_irrelevant_water_geometry(self):
        from worldmodel.ml.model_stage_b import features

        close = Entity("near", "cloth", (64., .04, 64.), half=(.45, .03, .6), mass=.5)
        high = Entity("high", "cloth", (64., 36., 64.), half=close.half, mass=close.mass)
        surface = Surface(0., (0., 1., 0.), 0., (0., 0.), 0., 0., "soil")
        args = (surface, surface, (0., 12., 0.), close.mass, 0.)
        self.assertEqual(
            features(close, *args, air_normalized=True, medium_relative=True),
            features(high, *args, air_normalized=True, medium_relative=True),
        )

    def test_checkpoint_single_row_matches_batched_cpu_predictions(self):
        from worldmodel.ml.model_stage_b import CHANNELS, EXPERTS, FEATURE_COUNT, MODEL_FORMAT, StageB
        from worldmodel.ml.moe_layers import SparseMoE

        rng = np.random.default_rng(42)
        width, outputs = 16, len(CHANNELS)
        dimensions = {"router.weight": (EXPERTS, FEATURE_COUNT), "router.bias": (EXPERTS,),
                      "encode.weight": (EXPERTS, FEATURE_COUNT, width), "encode.bias": (EXPERTS, width),
                      "hidden.weight": (EXPERTS, width, width), "hidden.bias": (EXPERTS, width),
                      "decode.weight": (EXPERTS, width, outputs), "decode.bias": (EXPERTS, outputs)}
        weights = {name: rng.normal(0., .3, shape).astype(np.float16) for name, shape in dimensions.items()}
        weights.update(input_mean=rng.uniform(-1., 1., FEATURE_COUNT).astype(np.float32),
                       input_scale=rng.uniform(.5, 2., FEATURE_COUNT).astype(np.float32),
                       output_scale=rng.uniform(.5, 2., outputs).astype(np.float32))
        inputs = rng.normal(0., 1., (64, FEATURE_COUNT)).astype(np.float32)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "weights.safetensors"
            save_file(weights, path, metadata={"format": MODEL_FORMAT, "width": str(width)})
            candidate = StageB.load(path)
            batched = candidate.predict(inputs)
            with patch.object(SparseMoE, "predict_cpu", side_effect=AssertionError("单行调用分组推理")):
                single = np.concatenate([candidate.predict(row[None, :]) for row in inputs], axis=0)
        np.testing.assert_allclose(single, batched, atol=1e-6, rtol=1e-5)
