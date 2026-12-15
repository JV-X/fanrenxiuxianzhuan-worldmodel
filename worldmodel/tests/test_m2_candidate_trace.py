from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor


def _checkpoint(path, cluster, *, step_shared_routes=False):
    config = ExpertConfig(cluster, 1, 1, context=1, families=3, experts_per_family=3, width=2,
                          step_shared_routes=step_shared_routes)
    weights = {name: np.zeros(shape, np.float32) for name, shape in config.parameter_shapes.items()}
    weights["shared.weight"][0, 0] = 1
    weights["family_router.weight"][:, 0] = [20, 0, -20]
    weights["family_encode.weight"][:, 0, 0] = 1
    weights["specialist_router.weight"][:, 0, :] = [20, 0, -20]
    weights["specialist_output.bias"][:, 0] = np.arange(9)
    M2Predictor(config, weights).save(path)
    return config


class M2CandidateTraceTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_discarded_forecast_counts_both_routes_without_forcing_live_choice(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / "a.safetensors"
        config = _checkpoint(path, "A", step_shared_routes=True)
        trace = CandidateTrace({"A": path})
        with trace.forecast_weather(3) as available:
            self.assertTrue(available)
            trace.predict("A", [[1.]], tick=3)
        live = trace.predict("A", [[-1.]], tick=3)
        np.testing.assert_array_equal(live, trace.fork().predict("A", [[-1.]], tick=3))
        self.assertFalse(trace.accept_weather(3))
        self.assertEqual(trace.summary()["step_activation"]["max_online_active_parameters"],
                         config.parameters_for_routes(3, 7))

    def test_records_hash_of_verified_loaded_bytes_and_actual_prediction(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / "g.safetensors"
        config = _checkpoint(path, "G")
        before = path.read_bytes()
        baseline = M2Predictor.load(path).predict([[1.], [-1.]])
        capture = CandidateTrace({"G": path})
        path.write_bytes(b"replaced after loading")
        predicted = capture.predict("G", [[1.], [-1.]], tick=7)
        np.testing.assert_array_equal(predicted, baseline)
        report = json.loads(capture.to_json())
        self.assertEqual(report["executed_clusters"], ["G"])
        self.assertEqual(report["checkpoints"]["G"]["sha256"], sha256(before).hexdigest())
        self.assertEqual(report["checkpoints"]["G"]["bytes"], len(before))
        self.assertEqual(report["checkpoints"]["G"]["parameters"], config.parameters)

    def test_repeated_world_tick_uses_union_across_calls_and_keeps_late_updates(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        a_path, g_path = self.root / "a.safetensors", self.root / "g.safetensors"
        air, geography = _checkpoint(a_path, "A"), _checkpoint(g_path, "G")
        capture = CandidateTrace({"G": g_path, "A": a_path})
        capture.predict("A", [[1.], [1.]], tick=8)
        capture.predict("A", [[1.]], tick=9)
        capture.predict("A", [[-1.]], tick=8)
        capture.predict("A", [[-1.]], tick=8)
        capture.predict("G", [[1.]], tick=8)

        both_routes = air.parameters_for_routes(3, 7)
        report = capture.summary()
        self.assertEqual(report["executed_clusters"], ["G", "A"])
        self.assertEqual(report["step_activation"]["ticks_observed"], 2)
        self.assertEqual(report["step_activation"]["max_active_parameters"], both_routes + geography.active_parameters_per_row)
        self.assertEqual(report["step_activation"]["max_online_active_parameters"], both_routes)
        self.assertEqual(report["step_activation"]["samples"], [
            {"tick": 8, "active_parameters": both_routes + geography.active_parameters_per_row,
             "online_active_parameters": both_routes, "by_cluster": {"G": geography.active_parameters_per_row, "A": both_routes}},
            {"tick": 9, "active_parameters": air.active_parameters_per_row,
             "online_active_parameters": air.active_parameters_per_row, "by_cluster": {"A": air.active_parameters_per_row}},
        ])
        air_route = report["routes"]["A"]
        self.assertEqual((air_route["calls"], air_route["rows"]), (4, 5))
        self.assertEqual(air_route["family_counts"], [3, 5, 2])
        self.assertEqual(air_route["expert_counts"], [[3, 3, 0], [3, 5, 2], [0, 2, 2]])
        self.assertEqual(len(capture.summary(sample_limit=1)["step_activation"]["samples"]), 1)

    def test_loading_or_empty_invalid_calls_create_no_execution_evidence(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / "t.safetensors"
        _checkpoint(path, "T")
        capture = CandidateTrace({"T": path})
        with self.assertRaises(ValueError):
            capture.predict("A", [[1.]], tick=1)
        with self.assertRaises(ValueError):
            capture.predict("T", [[1.]], tick=True)
        with self.assertRaises(ValueError):
            capture.predict("T", [[np.nan]], tick=1)
        self.assertEqual(capture.predict("T", np.empty((0, 1)), tick=2).shape, (0, 1))
        report = capture.summary()
        self.assertEqual(report["executed_clusters"], [])
        self.assertIn("T", report["checkpoints"])
        self.assertEqual(report["routes"], {})
        self.assertEqual(report["step_activation"], {
            "ticks_observed": 0, "max_active_parameters": None, "max_online_active_parameters": None, "samples": [],
        })

    def test_world_restart_and_catchup_use_the_actual_execution_tick(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / 'a.safetensors'
        config = _checkpoint(path, 'A')
        trace = CandidateTrace({'A': path})
        trace.begin_world()
        with trace.in_world_step(800):
            trace.predict('A', [[1.]], tick=50)
            trace.predict('A', [[-1.]], tick=51)
        trace.begin_world()
        trace.predict('A', [[1.]], tick=800)
        observed = trace.summary()['step_activation']
        self.assertEqual(observed['ticks_observed'], 2)
        self.assertEqual(observed['samples'][0]['tick'], 800)
        self.assertEqual(observed['samples'][0]['online_active_parameters'], config.parameters_for_routes(3, 7))
        self.assertEqual(observed['samples'][1]['online_active_parameters'], config.active_parameters_per_row)

    def test_production_step_reuses_first_route_for_later_calls_and_shadow_ticks(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / 'c.safetensors'
        config = _checkpoint(path, 'C', step_shared_routes=True)
        trace = CandidateTrace({'C': path})
        predictor = M2Predictor.load(path)
        free = predictor.predict([[1.], [-1.]])
        with trace.in_world_step(800):
            grouped = trace.predict('C', [[1.], [-1.]], tick=50)
            repeated = trace.predict('C', [[-1.]], tick=51)
        with trace.in_world_step(801):
            next_step = trace.predict('C', [[-1.]], tick=51)
        self.assertEqual(grouped[0, 0], free[0, 0])
        self.assertNotEqual(grouped[1, 0], free[1, 0])
        np.testing.assert_array_equal(repeated, grouped[1:])
        np.testing.assert_array_equal(next_step, free[1:])
        observed = trace.summary()
        self.assertEqual(observed['step_activation']['max_online_active_parameters'], config.active_parameters_per_row)
        self.assertEqual(observed['routes']['C']['family_counts'], [3, 4, 1])

    def test_same_anchor_matches_when_later_rows_move_or_split(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / 'a.safetensors'
        _checkpoint(path, 'A', step_shared_routes=True)
        trace = CandidateTrace({'A': path})
        unchanged = trace.predict('A', [[1.], [-1.], [.25]], tick=8)
        trace.predict('A', np.empty((0, 1)), tick=9)
        trace.predict('A', [[1.]], tick=9)
        reordered = trace.predict('A', [[.25], [-1.]], tick=9)
        changed = trace.predict('A', [[-1.], [.25]], tick=10)
        np.testing.assert_array_equal(unchanged[[2, 1]], reordered)
        self.assertNotEqual(unchanged[1, 0], changed[0, 0])

    def test_shared_route_reuses_immutable_evidence_across_ticks(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / "c.safetensors"
        config = _checkpoint(path, "C", step_shared_routes=True)
        trace = CandidateTrace({"C": path})
        trace.predict("C", [[1.], [-1.]], tick=1)
        trace.predict("C", [[1.]], tick=2)
        trace.predict("C", [[-1.]], tick=1)
        trace.predict("C", [[-1.]], tick=3)

        first, second, third = (trace._ticks[0, tick]["C"] for tick in (1, 2, 3))
        self.assertIs(first, second)
        self.assertIsNot(first, third)
        report = json.loads(trace.to_json(sample_limit=0))
        self.assertEqual(report["routes"]["C"]["calls"], 4)
        self.assertEqual(report["routes"]["C"]["rows"], 5)
        self.assertEqual(report["routes"]["C"]["family_counts"], [4, 5, 1])
        self.assertEqual(report["step_activation"]["ticks_observed"], 3)
        self.assertEqual(report["step_activation"]["max_online_active_parameters"], config.active_parameters_per_row)

    def test_direct_worlds_and_explicit_service_steps_do_not_share_routes(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace
        from worldmodel.schema.world_state import WorldKey, WorldState

        path = self.root / 'c.safetensors'
        _checkpoint(path, 'C', step_shared_routes=True)
        trace = CandidateTrace({'C': path})
        left, right = (WorldState(WorldKey(seed), flat_ground=0.) for seed in (1, 2))
        trace.begin_world()
        trace.begin_implicit_world(left)
        trace.predict('C', [[1.]], tick=7)
        with trace.in_world_step(7):
            trace.begin_implicit_world(left)
            service = trace.predict('C', [[-1.]], tick=7)
        trace.begin_implicit_world(right)
        independent = trace.predict('C', [[-1.]], tick=7)
        trace.begin_implicit_world(left)
        reused = trace.predict('C', [[-1.]], tick=7)
        np.testing.assert_array_equal(service, independent)
        self.assertNotEqual(independent[0, 0], reused[0, 0])
        observed = trace.summary()['step_activation']
        self.assertEqual(observed['ticks_observed'], 3)
        self.assertEqual({row['timeline'] for row in observed['samples']}, {1, 2, 3})

    def test_checkpoint_cluster_must_match_the_supplied_cluster(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / "a.safetensors"
        _checkpoint(path, "A")
        with self.assertRaisesRegex(ValueError, "A.*B"):
            CandidateTrace({"B": path})

    def test_service_rejects_an_older_online_checkpoint_that_cannot_guarantee_its_budget(self):
        from worldmodel.ml.m2_backends import candidate_service
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / 'c.safetensors'
        config = _checkpoint(path, 'C')
        with patch("worldmodel.ml.m2_candidate_trace.ONLINE_PARAMETER_LIMIT", config.active_parameters_per_row):
            with self.assertRaisesRegex(ValueError, "在线权重无法保证每步激活上限"):
                candidate_service({'C': path}, allow_partial=True)
            _checkpoint(path, 'C', step_shared_routes=True)
            CandidateTrace({'C': path}).check_online_budget()


if __name__ == "__main__":
    unittest.main()
