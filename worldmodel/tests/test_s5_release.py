import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from worldmodel.runtime.s5_release import ACCEPTANCE_CHECKS, accepted_weights, verify_loaded_weights
from worldmodel.runtime.service import SimulationService


class ReleaseBindingTests(TestCase):
    def test_receipt_requires_every_check_and_all_six_weights(self):
        checksums = {key: {"sha256": f"{index:064x}", "bytes": 100 + index}
                     for index, key in enumerate("GABCDT", 1)}
        gates = {key: {"status": "passed"} for key in ACCEPTANCE_CHECKS}
        gates["candidate_binding"]["checksums"] = checksums
        receipt = {"stage": "S5-4", "mode": "candidate", "status": "passed", "candidate": gates}
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "S5-4验收.json"
            with self.assertRaises(FileNotFoundError):
                accepted_weights(path)
            path.write_text(json.dumps(receipt))
            bound = accepted_weights(path)
            verify_loaded_weights(bound, checksums)
            with self.assertRaisesRegex(ValueError, "A"):
                verify_loaded_weights(bound, checksums | {"A": checksums["B"]})
            del checksums["G"]
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, "六簇"):
                accepted_weights(path)
            gates["cold_pond"]["status"] = "failed"
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, "11 项"):
                accepted_weights(path)
            gates["unexpected"] = gates.pop("cold_pond")
            gates["unexpected"]["status"] = "passed"
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, "11 项"):
                accepted_weights(path)

    def test_ecology_projection_only_reports_the_current_window(self):
        service = SimulationService()
        self.addCleanup(service.close)
        opened = service.handle({"op": "start", "ruleset": "m2", "flat_ground": 0., "active_radius": 0,
                                 "m2_world": {"ecology": {"creatures": [
                                     {"id": "m2:local", "position": [60., .875, 64.]},
                                     {"id": "m2:distant", "position": [320., .875, 64.]},
                                 ]}}})
        self.assertIn('ecology', opened['m2_observation_domains'])
        query = {'op': 'm2_state', 'domain': 'ecology'}
        whole = service.query(query)['scene']['creatures']
        near = service.query(query | {'visible_only': True})['scene']['creatures']
        self.assertEqual(len(whole), 2)
        self.assertEqual([row['id'] for row in near], ['m2:local'])
        service.handle({'op': 'teleport', 'position': [320., .875, 64.]})
        near = service.query(query | {'visible_only': True})['scene']['creatures']
        self.assertEqual([row['id'] for row in near], ['m2:distant'])
