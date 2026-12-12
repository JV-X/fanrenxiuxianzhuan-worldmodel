from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns
import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.runtime.service import SimulationService
from worldmodel.schema.ledger import Crossing
from worldmodel.sim.engine import DEFAULT_STAGES


class StreamedWaterTests(unittest.TestCase):
    def water_route(self, leave, *, reload=False):
        service = SimulationService()
        self.addCleanup(service.close)
        service.handle({"op": "start", "ruleset": "m2", "flat_ground": 0., "active_radius": 0,
                        "position": [64., .875, 64.], "m2_entities": [
                            {"id": "m2:bank", "kind": "character", "material": "rock",
                             "pos": [110., .5, 84.], "static": True},
                        ]})
        snapshot = service.handle({"op": "teleport", "position": [192., .875, 64.],
                                   "active_radius": 0 if leave else 1})
        if leave:
            self.assertEqual(snapshot["active_chunks"], [(1, 0)])
        service.handle({"op": "step", "actions": [{"kind": "water", "position": [130., .5, 86.], "amount": 32.}]})
        if leave:
            self.assertIn((0, 0), service._simulator.world.chunks)
            with self.assertRaisesRegex(ValueError, '活动范围'):
                service.query({'op': 'chunk_surface', 'coord': [0, 0]})
        if reload:
            with TemporaryDirectory() as directory:
                path = str(Path(directory, "wet-seam.json"))
                service.handle({"op": "save", "path": path})
                service.close()
                service = SimulationService()
                self.addCleanup(service.close)
                service.handle({"op": "load", "path": path})
        service.handle({"op": "step", "ticks": 2})
        crossings = tuple(event for event in service._simulator.records.crossings if event.kind == "water")
        service.handle({"op": "teleport", "position": [64., .875, 64.], "active_radius": 0})
        return crossings, service._simulator.world.chunks[0, 0].water_depth

    def test_wet_seam_uses_same_tick_depth_after_leaving_and_reloading(self):
        expected, depth = self.water_route(False)
        self.assertEqual([event.tick for event in expected], [1])
        for reload in (False, True):
            with self.subTest(reload=reload):
                crossings, observed = self.water_route(True, reload=reload)
                self.assertEqual(crossings, expected)
                np.testing.assert_array_equal(observed, depth)

    def test_targeted_water_into_an_offscreen_seam_uses_its_registered_position(self):
        service = SimulationService()
        self.addCleanup(service.close)
        service.handle({'op': 'start', 'ruleset': 'm2', 'flat_ground': 0., 'active_radius': 0,
                        'position': [64., .875, 64.], 'm2_entities': [
                            {'id': 'm2:spill-marker', 'material': 'rock', 'pos': [126., .875, 86.], 'static': True},
                        ]})
        service._simulator.world.chunks[0, 0].height.fill(.5)
        service.handle({'op': 'teleport', 'position': [192., .875, 64.]})
        service.handle({'op': 'step', 'actions': [{'kind': 'water', 'target': 'm2:spill-marker', 'amount': 32.}]})
        events = service._simulator.records.crossings
        self.assertTrue(any(event.kind == 'water' and event.tick == 1
                            and event.from_region == (0, 0) and event.to_region == (1, 0) for event in events))

    def test_cold_read_reuses_work_done_while_a_fire_was_out_of_view(self):
        calls = []

        def count_replays(world, context):
            if context.replaying:
                calls.append(world.tick)
            DEFAULT_STAGES[2](world, context)

        def service():
            return SimulationService(backends={"C": {"counted": count_replays}}, default_backends={"C": "counted"})

        origin = [64., .875, 64.]
        away = [448., .875, 64.]
        first = service()
        self.addCleanup(first.close)
        first.handle({"op": "start", "ruleset": "m2", "flat_ground": 0., "active_radius": 0,
                      "position": origin, "m2_entities": [
                          {"id": "m2:log", "material": "dry_wood", "pos": [42., .5, 64.], "static": True,
                           "burning": True, "temp": 475., "fire_intensity": .9, "fuel": .013},
                      ]})
        first.handle({"op": "teleport", "position": away})
        first.handle({"op": "step", "ticks": 90})
        with TemporaryDirectory() as directory:
            path = str(Path(directory, "checkpoint.json"))
            first.handle({"op": "save", "path": path})
            first.close()
            second = service()
            self.addCleanup(second.close)
            second.handle({"op": "load", "path": path, "active_radius": 0})
        self.assertEqual(second._simulator.world.tick, 90)
        self.assertGreater(len(calls), 0)
        calls.clear()
        return_state = second.handle({"op": "teleport", "position": origin})
        self.assertEqual(return_state["tick"], 90)
        self.assertLess(len(calls), 8)
        self.assertEqual([event.tick for event in second._simulator.records.events.values()
                          if event.kind == "burnout"], [18])

    def test_new_crossing_waits_for_its_real_step_and_late_crossing_discards_checkpoint(self):
        service = SimulationService()
        self.addCleanup(service.close)
        service.handle({"op": "start", "ruleset": "m2", "flat_ground": 0., "active_radius": 0,
                        "position": [64., .875, 64.], "m2_entities": [
                            {"id": "m2:log", "material": "dry_wood", "pos": [52., .5, 64.], "static": True,
                             "burning": True, "temp": 475., "fire_intensity": .9, "fuel": .013},
                        ]})
        service.handle({"op": "teleport", "position": [448., .875, 64.]})
        simulator = service._simulator
        checkpoints = simulator.replay_checkpoints
        job = checkpoints.jobs[(0, 0)]
        current = Crossing(1, 'water', (-1, 0), (0, 0), (2., 0., 86.), .25, '21,-1', '21,0')
        simulator.records.record_crossing(current)
        service.handle({"op": "step"})
        self.assertEqual(job.world.tick, 1)
        self.assertGreater(job.world.chunks[0, 0].water_depth[21, 0], .24)

        past = Crossing(1, 'water', (-1, 0), (0, 0), (2., 0., 90.), .25, '22,-1', '22,0')
        simulator.records.record_crossing(past)
        service.handle({"op": "step"})
        self.assertNotIn((0, 0), checkpoints.jobs)
        service.handle({"op": "teleport", "position": [64., .875, 64.]})
        self.assertGreater(simulator.world.chunks[0, 0].water_depth[22, 0], .20)

    def test_delayed_valid_checkpoint_resumes_from_its_last_computed_step(self):
        replays = []

        def counted_matter(world, context):
            if context.replaying:
                replays.append(world.tick)
            DEFAULT_STAGES[2](world, context)

        service = SimulationService(backends={'C': {'counted': counted_matter}}, default_backends={'C': 'counted'})
        self.addCleanup(service.close)
        origin = [64., .875, 64.]
        service.handle({'op': 'start', 'ruleset': 'm2', 'flat_ground': 0., 'active_radius': 0, 'position': origin,
                        'm2_entities': [{'id': 'm2:log', 'material': 'dry_wood', 'pos': [42., .5, 64.],
                                         'static': True, 'burning': True, 'temp': 475.,
                                         'fire_intensity': .9, 'fuel': .013}]})
        service.handle({'op': 'teleport', 'position': [448., .875, 64.]})
        simulator = service._simulator
        checkpoints = simulator.replay_checkpoints
        job = checkpoints.jobs[(0, 0)]
        service.handle({'op': 'step', 'ticks': 36})
        completed = job.world.tick
        self.assertGreaterEqual(completed, 18)
        # 模拟其他热点占满活动步的检查点预算。
        with patch.object(checkpoints, 'pump'):
            service.handle({'op': 'step', 'ticks': 150})
        self.assertTrue(job.valid(simulator, (0, 0)))
        replays.clear()
        service.handle({'op': 'teleport', 'position': origin})
        self.assertEqual(replays, list(range(completed + 1, 187)))
        self.assertEqual([event.tick for event in simulator.records.events.values() if event.kind == 'burnout'], [18])

    def test_idle_replay_yields_to_new_requests_and_catches_up_without_advancing_live_clock(self):
        service = SimulationService()
        self.addCleanup(service.close)
        service.handle({'op': 'start', 'ruleset': 'm2', 'flat_ground': 0., 'active_radius': 0,
                        'position': [64., .875, 64.], 'm2_entities': [
                            {'id': 'm2:log', 'material': 'dry_wood', 'pos': [42., .5, 64.],
                             'static': True, 'burning': True, 'temp': 475., 'fire_intensity': .9, 'fuel': .013},
                        ]})
        service.handle({'op': 'teleport', 'position': [448., .875, 64.]})
        simulator = service._simulator
        checkpoints = simulator.replay_checkpoints
        job = checkpoints.jobs[(0, 0)]
        with patch.object(checkpoints, 'pump', wraps=checkpoints.pump) as pump:
            for _ in range(4):
                service.handle({'op': 'step'}, defer_offscreen_replay=True)
            pump.assert_not_called()
        service.advance_offscreen_idle(perf_counter_ns() + 50_000_000, interrupted=lambda: True)
        self.assertEqual(job.world.tick, 0)
        self.assertEqual(len(simulator.records.events), 0)
        for _ in range(4):
            service.advance_offscreen_idle(perf_counter_ns() + 50_000_000)
        self.assertEqual(simulator.world.tick, 4)
        self.assertEqual(job.world.tick, 4)
        self.assertIn((0, 0), simulator.records.offscreen)
        with patch.object(checkpoints, 'pump', wraps=checkpoints.pump) as pump:
            service.handle({'op': 'step', 'ticks': 2}, defer_offscreen_replay=True)
            self.assertEqual(pump.call_count, 2)
