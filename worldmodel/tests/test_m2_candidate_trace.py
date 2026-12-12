from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor


def _checkpoint(path, cluster):
    config = ExpertConfig(cluster, 1, 1, context=1, families=3, experts_per_family=3, width=2)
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

    def test_checkpoint_cluster_must_match_the_supplied_cluster(self):
        from worldmodel.ml.m2_candidate_trace import CandidateTrace

        path = self.root / "a.safetensors"
        _checkpoint(path, "A")
        with self.assertRaisesRegex(ValueError, "A.*B"):
            CandidateTrace({"B": path})


if __name__ == "__main__":
    unittest.main()
