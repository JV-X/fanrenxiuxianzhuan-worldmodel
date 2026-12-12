from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from worldmodel.exams.m2_grader import m2_seed_for
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
from worldmodel.ml.m2_timeskip_candidate import T_FEATURES, T_TARGETS, TimeskipCandidate
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.units import TICK_RATE
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator


class M2TimeskipCandidateTests(unittest.TestCase):
    def test_recipe_replays_reference_with_independent_layouts_and_time_windows(self):
        from worldmodel.ml.m2_timeskip_candidate import timeskip_configuration, timeskip_frames

        layouts, positions = [], []
        for split in ("training", "development"):
            seed = m2_seed_for(split, 7)
            layout, configuration = timeskip_configuration(split, seed)
            rows = timeskip_frames(WorldKey(seed), configuration)
            features = np.asarray([row["features"] for row in rows])
            targets = np.asarray([row["targets"] for row in rows])
            self.assertEqual(features.shape, (len(rows), len(T_FEATURES)))
            self.assertEqual(targets.shape, (len(rows), len(T_TARGETS)))
            self.assertTrue(np.isfinite(features).all() and np.isfinite(targets).all())
            modes = [T_FEATURES.index(name) for name in ("quiet_entity", "still_surface", "still_ice_rate")]
            self.assertTrue((features[:, modes].sum(axis=1) == 1.).all())
            self.assertTrue((features[:, modes].sum(axis=0) > 0.).all())
            horizons = np.expm1(features[:, T_FEATURES.index("log_elapsed_seconds")])
            for seconds in (2., 45., 120., 300., 600.):
                self.assertTrue(np.isclose(horizons[features[:, modes[1]] == 1.], seconds).any())
            rates = targets[features[:, modes[2]] == 1., T_TARGETS.index("still_ice_m_per_s_per_c")]
            self.assertLess(rates.min(), 0.)
            self.assertGreater(rates.max(), 0.)
            layouts.append(layout)
            positions.append(set(map(tuple, configuration["positions"])))
        self.assertNotEqual(*layouts)
        self.assertTrue(positions[0].isdisjoint(positions[1]))

    def test_loaded_t_weight_changes_returning_pond_and_reports_actual_calls(self):
        start_ice, slow_ice, slow_model, slow_trace = self.run_pond(ice_rate=.001)
        _, fast_ice, fast_model, fast_trace = self.run_pond(ice_rate=.003)
        self.assertGreater(slow_model.statistics["learned_ice_ticks"], 0)
        self.assertGreater(fast_model.statistics["learned_ice_ticks"], 0)
        self.assertGreater(slow_ice, start_ice)
        self.assertAlmostEqual(fast_ice - start_ice, 3. * (slow_ice - start_ice), places=6)
        for trace in (slow_trace, fast_trace):
            self.assertGreater(trace.summary()["routes"]["T"]["rows"], 0)

    def test_load_without_player_proof_keeps_close_solid_player_and_water_exact(self):
        _, _, model, trace = self.run_pond(ice_rate=.007, peer_x=134.)
        self.assertEqual(model.statistics["learned_ice_ticks"], 0)
        self.assertEqual(model.statistics["scheduler_ticks"], 48)
        self.assertEqual(trace.summary()["executed_clusters"], [])

    def test_fixed_river_current_next_to_cold_pond_keeps_learning_enabled(self):
        initial, end, model, trace = self.run_pond(ice_rate=.002, river_neighbor=True)
        self.assertGreater(model.statistics["learned_ice_ticks"], 0)
        self.assertGreater(end, initial)
        self.assertGreater(trace.summary()["routes"]["T"]["rows"], 0)

    def test_fixed_fast_water_cannot_accumulate_ice_below_freezing(self):
        model, _ = self.candidate(still_ice_m_per_s_per_c=.003)
        world = WorldState(WorldKey(8070450532247929400), flat_ground=0.)
        river = world.chunk((0, 0))
        river.base_temp = -8.
        river.water_depth[12, 12:14] = river.base_water_depth[12, 12:14] = .5
        river.water_flow[12, 12, 0] = .9
        simulator = Simulator(world)
        for _ in range(72):
            simulator.step()
        fast_ice, slow_ice = river.ice[12, 12:14].copy()

        self.assertTrue(model.advance_gap(world, simulator.records, world.tick + 48))
        self.assertEqual(river.ice[12, 12], fast_ice)
        self.assertGreater(river.ice[12, 13], slow_ice)
        np.testing.assert_array_equal(river.water_flow[12, 12], (.9, 0.))

    def test_m1_and_mobile_water_stay_on_causal_replay(self):
        for ruleset, mobile in (("m1", False), ("m2", True)):
            with self.subTest(ruleset=ruleset, mobile=mobile):
                _, _, model, trace = self.run_pond(ice_rate=.007, ruleset=ruleset, mobile=mobile)
                self.assertEqual(model.statistics["learned_ice_ticks"], 0)
                self.assertEqual(model.statistics["scheduler_ticks"], 48)
                self.assertEqual(trace.summary()["executed_clusters"], [])

    def test_static_weight_on_thin_ice_keeps_the_break_event(self):
        events = []
        _, terminal, model, trace = self.run_pond(ice_rate=.04, load_ice=events)
        self.assertEqual(model.statistics["learned_ice_ticks"], 0)
        self.assertEqual(model.statistics["scheduler_ticks"], 48)
        self.assertEqual(trace.summary()["executed_clusters"], [])
        self.assertLess(terminal, .8)
        self.assertIn("ice_break", {event.kind for event in events})

    def test_legacy_pond_without_neighbor_snapshots_still_requires_isolation_proof(self):
        model, trace = self.candidate(still_ice_m_per_s_per_c=.03)
        world = WorldState(WorldKey(8070450532247929404), flat_ground=0.)
        home = (0, 0)
        pond = world.chunk(home)
        pond.base_temp = -9.
        pond.water_depth[12, 12] = pond.base_water_depth[12, 12] = .5
        pond.ice[12, 12] = .08
        simulator = Simulator(world, time_skip=model)
        simulator.records.cultivation = CultivationLedger()
        for _ in range(72):
            simulator.step()
        simulator.unload(home)
        for _ in range(48):
            simulator.step()
        self.assertEqual(simulator.records.offscreen[home].neighbors, ())
        self.assertIsNone(simulator.records.offscreen[home].isolated_player_through)
        with TemporaryDirectory() as directory:
            save = Path(directory, "legacy.json")
            simulator.save(save)
            Simulator.load(save, time_skip=model).restore(home)
        self.assertEqual(model.statistics["scheduler_ticks"], 48)
        self.assertEqual(trace.summary()["executed_clusters"], [])

    def test_quiet_object_prediction_updates_heat_without_moving_or_duplicating(self):
        model, trace = self.candidate(object_temperature_change_c=-5.)
        world = WorldState(WorldKey(8070450532247929401), flat_ground=0.)
        stone = Entity("m2:resting-stone", "rock", (25., .5, 30.), static=True, mass=72., temp=50.)
        world.add(stone)
        simulator = Simulator(world, time_skip=model)
        simulator.records.cultivation = CultivationLedger()
        for _ in range(72):
            simulator.step()
        initial = stone.temp
        initial_heat = stone.heat_energy
        simulator.unload((0, 0))
        for _ in range(48):
            simulator.step()
        simulator.restore((0, 0))

        found, = world.entities.values()
        self.assertAlmostEqual(found.temp, initial - 5.)
        self.assertLess(found.heat_energy, initial_heat)
        self.assertEqual((found.id, found.pos, found.vel, found.integrity, found.health),
                         (stone.id, stone.pos, (0., 0., 0.), 1., 100.))
        self.assertEqual(simulator.records.crossings, ())
        self.assertEqual(world.tick, 120)
        self.assertGreater(trace.summary()["routes"]["T"]["rows"], 0)

    def test_weight_cannot_dry_permanently_wet_soil_or_overheat_passive_water(self):
        model, _ = self.candidate(soil_moisture_change=-4., surface_water_change_c=90.)
        world = WorldState(WorldKey(8070450532247929402), flat_ground=0.)
        pond = world.chunk((0, 0))
        pond.base_temp = 12.
        pond.water_depth[10:14, 10:14] = pond.base_water_depth[10:14, 10:14] = .5
        pond.water_temp[10:14, 10:14] = 5.
        simulator = Simulator(world, time_skip=model)
        simulator.records.cultivation = CultivationLedger()
        for _ in range(72):
            simulator.step()
        moisture = pond.soil_wetness[12, 12]
        simulator.unload((0, 0))
        for _ in range(48):
            simulator.step()
        arrived = simulator.restore((0, 0))
        self.assertGreater(model.statistics["learned_ticks"], 0)
        self.assertGreaterEqual(arrived.soil_wetness[12, 12], moisture)
        self.assertLess(arrived.water_temp[12, 12], 20.)

    def candidate(self, **responses):
        config = ExpertConfig("T", len(T_FEATURES), len(T_TARGETS), 8, 3, 3, 8)
        weights = {name: np.zeros(shape, dtype=np.float32) for name, shape in config.parameter_shapes.items()}
        output = np.zeros(len(T_TARGETS), dtype=np.float32)
        for name, value in responses.items():
            output[T_TARGETS.index(name)] = value
        with TemporaryDirectory() as directory:
            path = Path(directory, "t.safetensors")
            M2Predictor(config, weights, target_mean=output).save(path)
            trace = CandidateTrace({"T": path})
        return TimeskipCandidate(trace), trace

    def run_pond(self, ice_rate, *, peer_x=192., ruleset="m2", mobile=False, load_ice=None, river_neighbor=False):
        model, trace = self.candidate(still_ice_m_per_s_per_c=ice_rate)
        world = WorldState(WorldKey(8070450532247929400), flat_ground=0.)
        pond = world.chunk((0, 0))
        pond.base_temp = -8.
        pond.water_depth[10:14, 10:14] = pond.base_water_depth[10:14, 10:14] = .5
        pond.ice[10:14, 10:14] = .05
        if river_neighbor:
            river = world.chunk((1, 0))
            river.water_depth[5, 5] = river.base_water_depth[5, 5] = .7
            river.water_flow[5, 5, 0] = .9
        if load_ice is not None:
            pond.water_depth[10:14, 10:14] = pond.base_water_depth[10:14, 10:14] = 1.6
        world.add(Entity("player", "flesh", (peer_x, .875, 64.), kind="player"))
        sim = Simulator(world, time_skip=model)
        if ruleset == "m2":
            sim.records.cultivation = CultivationLedger()
        for _ in range(72):
            sim.step()
        if mobile:
            pond.water_depth[11, 11] += .04
        if load_ice is not None:
            records_stage = sim.stages[3]

            def collect_events(world, context):
                records_stage(world, context)
                load_ice.extend(context.events)

            sim.set_stages((*sim.stages[:3], collect_events))
            world.add(Entity("ice-load", "rock", (50., 2.1, 50.), static=True, mass=2000.))
        initial = sim.world.chunks[0, 0].ice[12, 12]
        sim.unload((0, 0))
        for _ in range(2 * TICK_RATE):
            sim.step()
        terminal = sim.restore((0, 0)).ice[12, 12]
        return initial, terminal, model, trace
