import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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
