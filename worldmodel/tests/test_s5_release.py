import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from worldmodel.runtime.s5_release import ACCEPTANCE_CHECKS, accepted_weights, verify_loaded_weights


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
