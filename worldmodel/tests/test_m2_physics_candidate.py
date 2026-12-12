from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from worldmodel.exams.m2_grader import m2_seed_for
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
from worldmodel.schema.protocol import Action
from worldmodel.schema.units import DT
from worldmodel.schema.world_state import Entity, WorldKey
from worldmodel.tests.test_m2_motion import session


class M2PhysicsCandidateTests(unittest.TestCase):
    def test_recipe_replays_all_response_routes_and_isolates_probe_layouts(self):
        from worldmodel.ml import m2_physics_candidate

        reports = []
        for split in ("training", "development"):
            key = WorldKey(m2_seed_for(split, 7))
            layout, config = m2_physics_candidate.physics_configuration(split, key.seed)
            frames = m2_physics_candidate.physics_frames(key, config)
            self.assertEqual(frames, m2_physics_candidate.physics_frames(key, config))
            features = np.asarray([frame["features"] for frame in frames])
            targets = np.asarray([frame["targets"] for frame in frames])
            self.assertEqual(features.shape[1], len(m2_physics_candidate.PHYSICS_FEATURES))
            self.assertEqual(targets.shape, (len(features), len(m2_physics_candidate.PHYSICS_TARGETS)))
            self.assertTrue(np.isfinite(features).all() and np.isfinite(targets).all())
            modes = [m2_physics_candidate.PHYSICS_FEATURES.index(name)
                     for name in ("medium_response", "ocean_swim", "sword_flight")]
            self.assertTrue((features[:, modes].sum(axis=1) == 1.).all())
            self.assertTrue((features[:, modes].sum(axis=0) > 0.).all())
            self.assertTrue((targets[features[:, modes[1]] == 1., -1] > 0.).any())
            self.assertTrue((targets[features[:, modes[2]] == 1., -1] > 0.).any())
            capacity, load, wind = (m2_physics_candidate.PHYSICS_FEATURES.index(name)
                                    for name in ("capacity_kg", "control_mass_kg", "control_medium_x_mps"))
            flight = features[features[:, modes[2]] == 1.]
            np.testing.assert_array_equal(np.unique(flight[:, capacity]), (95., 125., 185.))
            self.assertTrue((flight[:, load] > 70.).all())
            self.assertTrue((np.abs(flight[:, wind]) > 0.).all())
            changed = features[:, m2_physics_candidate.PHYSICS_FEATURES.index("control_velocity_x_mps")]
            self.assertGreater(np.max(np.abs(changed)), 25.)
            reports.append((layout, set(map(tuple, config["positions"]))))
        self.assertNotEqual(reports[0][0], reports[1][0])
        self.assertTrue(reports[0][1].isdisjoint(reports[1][1]))

    def test_loaded_weight_controls_swimming_and_preserves_the_motion_budget(self):
        sim, player = session((5504., -30., 1152.), floor=-160., stance="swimming")
        trace = self.enable_candidate(sim, (0.3, 0., 0., 0., 0., .05))
        sim.step((Action("dive", "player", vector=(0., -1., 0.)),))

        self.assertEqual(player.stance, "swimming")
        self.assertAlmostEqual(np.linalg.norm(player.vel), .05, places=5)
        self.assertLess(player.vel[1], 0.)
        self.assertEqual(trace.summary()["routes"]["B"]["rows"], 1)
        self.assertEqual(trace.summary()["step_activation"]["samples"][0]["tick"], 1)

        too_fast, diver = session((5504., -30., 1152.), floor=-160., stance="swimming")
        self.enable_candidate(too_fast, (0.3, 0., 0., 0., 0., 10.))
        too_fast.step((Action("dive", "player", vector=(0., -1., 0.)),))
        self.assertAlmostEqual(np.linalg.norm(diver.vel), 9. * DT, places=7)

    def test_surfacing_uses_air_response_even_with_immersed_feet(self):
        sim, player = session((5510., -.04, 1159.), floor=-160., stance="swimming")
        player.vel = (0., 2., 0.)
        chunk = sim.world.chunk((43, 9))
        chunk.base_water_depth.fill(160.)
        chunk.water_depth.fill(160.)
        trace = self.enable_candidate(sim, (0.3, 0., 40., 5., 1., .05))

        sim.step((Action("move", "player", vector=(0., 1., 0.)),))
        self.assertGreater(player.pos[1], 0.)
        sim.step()

        self.assertEqual(player.stance, "airborne")
        self.assertLess(player.acc[1], 0.)
        self.assertEqual(trace.summary()["routes"]["B"]["rows"], 2)

    def test_player_motion_queries_the_selected_generator_ocean(self):
        from worldmodel.chunks.generator_ref import generate_chunk

        class SignedOcean:
            def __call__(self, key, coord):
                return generate_chunk(key, coord)

            def sea_at(self, _key, _point):
                return {"sea_surface_m": 0., "sea_depth_m": 80., "submerged": True,
                        "deep_current_mps": (-2., 0.)}

        sim, player = session((5510., -30., 1159.), floor=-80., stance="swimming")
        sim.world.generator = SignedOcean()
        sim.step()

        self.assertEqual(player.stance, "swimming")
        self.assertLess(player.vel[0], 0.)

    def test_candidate_preserves_load_rejection_and_ceiling(self):
        sim, player = session((64., 1998., 64.), stance="flying", equipment="flying_sword")
        trace = self.enable_candidate(sim, (0.3, 0., 0., 0., 0., 60.))
        ascend = Action("fly", "player", vector=(0., 1., 0.))
        for _ in range(3):
            sim.step((ascend,))
        self.assertEqual(trace.summary()["routes"]["B"]["rows"], 3)
        self.assertLessEqual(player.pos[1] + player.half[1], 2000.)
        self.assertLess(sim.world.cultivation_practice.mana, 100.)

        sim.world.add(Entity("pack", "rock", player.pos, mass=128., container_id="player"))
        mana = sim.world.cultivation_practice.mana
        sim.step((ascend,))
        self.assertEqual(player.stance, "airborne")
        self.assertEqual(sim.world.cultivation_practice.mana, mana)

    def test_one_medium_batch_per_step_preserves_independent_impulses(self):
        sim, _ = session((64., 18., 64.), m2=False, stance="airborne")
        for index, speed in enumerate((8., -8., 0.)):
            sim.world.add(Entity(f"air-{index}", "cloth", (36. + 4. * index, 18., 42.), mass=1.,
                                 vel=(speed, 0., 0.)))
        trace = self.enable_candidate(sim, (.3, .8, 0., 0., 0., 0.))

        sim.step()

        stats = trace.summary()["routes"]["B"]
        self.assertEqual(stats["rows"], 4)
        self.assertEqual(stats["calls"], 1)
        self.assertLess(sim.world.entities["air-0"].vel[0], 8.)
        self.assertGreater(sim.world.entities["air-1"].vel[0], -8.)
        self.assertAlmostEqual(sim.world.entities["air-2"].vel[0], 0., delta=.1)

    def test_release_keeps_fragment_trajectories_exact_while_controlling_other_bodies(self):
        from worldmodel.ml.m2_backends import candidate_service
        from worldmodel.ml.m2_physics_candidate import PHYSICS_FEATURES, PHYSICS_TARGETS
        from worldmodel.runtime.service import SimulationService

        config = ExpertConfig('B', len(PHYSICS_FEATURES), len(PHYSICS_TARGETS), 8, 3, 3, 8)
        weights = {name: np.zeros(shape, np.float32) for name, shape in config.parameter_shapes.items()}
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'B.safetensors'
            M2Predictor(config, weights, target_mean=(.15, 4., 0., 0., 0., 0.)).save(path)
            candidate, trace = candidate_service({'B': path}, allow_partial=True)
        reference = SimulationService()
        start = {'op': 'start', 'ruleset': 'm2', 'seed': 86, 'flat_ground': 0., 'active_radius': 0,
                 'position': [64., .875, 64.], 'm2_entities': [
                     {'id': f'm2:{name}', 'kind': kind, 'material': 'rock', 'pos': [24., 3., z],
                      'mass': 12., 'vel': [15., 0., 0.]}
                     for name, kind, z in [('stone', 'projectile', 14.), ('chip', 'rock_fragment', 22.),
                                           ('shard', 'debris', 28.), ('loose', 'object', 36.)]
                 ]}
        for service in (candidate, reference):
            self.addCleanup(service.close)
            service.handle(start)
            service.handle({'op': 'step', 'ticks': 4})
        actual, expected = (service._simulator.world.entities for service in (candidate, reference))
        for name in ('m2:stone', 'm2:chip', 'm2:shard'):
            with self.subTest(name=name):
                np.testing.assert_allclose(actual[name].pos, expected[name].pos, atol=1e-12, rtol=0.)
        self.assertNotEqual(actual['m2:loose'].pos, expected['m2:loose'].pos)
        self.assertGreater(trace.summary()['routes']['B']['calls'], 0)

    def enable_candidate(self, sim, outputs):
        from worldmodel.ml.m2_physics_candidate import PHYSICS_FEATURES, PhysicsCandidate

        config = ExpertConfig("B", len(PHYSICS_FEATURES), len(outputs), 8, 3, 3, 8)
        weights = {name: np.zeros(shape, dtype=np.float32) for name, shape in config.parameter_shapes.items()}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "b.safetensors"
            M2Predictor(config, weights, target_mean=outputs).save(path)
            trace = CandidateTrace({"B": path})
        sim.set_stages((sim.stages[0], PhysicsCandidate(trace), *sim.stages[2:]))
        return trace
