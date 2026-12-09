from collections import Counter
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.asset_pipeline.s4_crowd_catalog import RECIPES, PROFILES, FACTIONS

ROOT = Path(__file__).resolve().parents[3]
SHORT_TUNIC_RUNNER = ROOT / "tools/asset_pipeline/tests/s4_crowd/run_short_tunic.py"
SHORT_TUNIC_INPUTS = ROOT / "tools/asset_pipeline/tests/s4_crowd/short_tunic/inputs.json"


def load_short_tunic_runner():
    spec = importlib.util.spec_from_file_location("s4_short_tunic_runner", SHORT_TUNIC_RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CrowdCatalogTests(unittest.TestCase):
    def test_catalog_has_120_distinct_locally_assemblable_clothes_faces_and_bodies(self):
        self.assertEqual(len(RECIPES), 120)
        self.assertEqual(len({recipe.key for recipe in RECIPES}), 120)
        outfits = {(row.profile, row.faction, row.face, row.hair, row.accessory, row.trim)
                   for row in RECIPES}
        self.assertEqual(len(outfits), 120)
        self.assertEqual(Counter(item.body_type for item in PROFILES.values()), {"男": 2, "女": 2})
        self.assertEqual({row.faction for row in RECIPES}, set(FACTIONS))
        self.assertEqual({row.hair for row in RECIPES}, {"topknot", "crown", "pony"})
        self.assertEqual({row.accessory for row in RECIPES}, {"satchel", "talisman", "beads"})


class CrowdShortTunicRunnerTests(unittest.TestCase):
    def test_prepare_accepts_single_mesh_mother_model_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary)
            source = workspace / "source"
            source.mkdir()
            levels = []
            source_levels = (("LOD0", 3000), ("LOD1", 1500), ("LOD2", 700))
            for index, (name, triangles) in enumerate(source_levels):
                payload = f"female-model-replaced-with-male-{index}".encode()
                (source / f"{name}.glb").write_bytes(payload)
                levels.append({"asset": name, "sourceSha256": sha256(payload).hexdigest(),
                               "triangles": triangles})
            inputs = workspace / "inputs.json"
            inputs.write_text(json.dumps({"skinNames": ["S4_Base"], "levels": levels}), encoding="utf-8")
            output = workspace / "validation"
            result = subprocess.run(
                [sys.executable, str(SHORT_TUNIC_RUNNER), "--prepare", "--source", str(source),
                 "--inputs", str(inputs), "--output", str(output)],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            staged = json.loads((output / "inputs.json").read_text(encoding="utf-8"))
            self.assertEqual(staged["skinNames"], ["S4_Base"])
            self.assertEqual(staged["levels"], levels)

    def test_report_accepts_full_body_collision_fit(self):
        runner = load_short_tunic_runner()
        inputs = json.loads(SHORT_TUNIC_INPUTS.read_text(encoding="utf-8"))
        inputs["skinNames"] = ["S4_Base"]
        level = {"asset": "LOD0", "sourceSha256": "model", "triangles": 3000}
        inputs["levels"] = [level]
        motions = [{**motion, "samples": motion.get("samples", 0)} for motion in inputs["motions"]]
        surface = {
            "slopeDegrees": 0.0,
            "gaits": [{"action": motion["action"], "samples": motion["samples"], "penetrated": 0,
                       "supportGap": 0, "minimumHeight": 0.0, "maximumHeight": 0.01,
                       "shoeTravel": 0.5} for motion in inputs["motions"][:3]],
            "fall": {"bodies": 12, "fittedShapes": 12, "boots": 2, "simulatedSteps": 360,
                     "finalContacts": 8, "handoffSeconds": .752, "handoffShift": 0,
                     "handoffAngle": 0, "inheritedSpeed": 1, "hipsDrop": .9, "restAngle": 5,
                     "lowestDuring": -.01, "lowestRest": -.01},
        }
        report = {"graphics": "Null", "standalone": False, "motions": motions,
                  "levels": [{"asset": "LOD0", "sourceSha256": "model", "triangles": 3000,
                              "surfaces": [surface, {**surface, "slopeDegrees": 13.0}]}]}
        runner.check_report(report, inputs, metal=False)
        report["graphics"] = "Metal"
        report["standalone"] = True
        for current_surface in report["levels"][0]["surfaces"]:
            current_surface["fall"]["picture"] = "LOD0-hit-rest.png"
            for gait in current_surface["gaits"]:
                gait["pictures"] = [f"LOD0-{gait['action']}-{index}.png" for index in range(3)]
        runner.check_report(report, inputs, metal=True)
        report["levels"][0]["surfaces"][0]["gaits"][1]["pictures"].pop()
        with self.assertRaisesRegex(ValueError, "姿态图"):
            runner.check_report(report, inputs, metal=True)
