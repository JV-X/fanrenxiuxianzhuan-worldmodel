import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from tools.asset_pipeline import s4_secondary_assets as admission


class SecondaryAdmissionContract(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name)
        self.manifest = {"levels": [], "humanMotions": []}
        self.report = {"pass": True, "standalonePlayer": True, "graphicsDevice": "Metal",
                       "width": 1920, "height": 1080, "levels": [], "overview": "overview.png"}
        self.report["overviewSha256"] = self.png("overview.png")
        for asset, *_ in admission.ASSETS:
            for lod in range(3):
                model = f"{asset}-lod{lod}"
                entry = {"asset": asset, "lod": lod, "file": f"{model}.glb", "sha256": model,
                         "triangles": 100 - 30 * lod}
                self.manifest["levels"].append(entry)
                shot = f"{model}.png"
                shot_hash = self.png(shot)
                motions = []
                for name in admission.moves_for(asset):
                    filename = f"{model}-{name}.png"
                    motions.append({"name": name, "degrees": 10, "visiblePixels": 2000,
                                    "pavilionTravel": .07, "pavilionDegrees": 2.0,
                                    "screenshot": filename, "screenshotSha256": self.png(filename)})
                row = {**entry, "pass": True, "loaded": True, "skins": 1, "bones": 21,
                       "visiblePixels": 50000, "shaderErrors": 0,
                       "textureWidth": 4096, "textureHeight": 4096, "screenshot": shot, "screenshotSha256": shot_hash,
                       "motions": motions}
                if asset == admission.BEAST:
                    row.update(pavilionVisiblePixels=1500, pavilionMountError=0.0001,
                               pavilionMountAngle=0, pavilionScaleError=0, pavilionTravel=0.05)
                self.report["levels"].append(row)
        self.inputs = json.dumps(self.manifest).encode()
        self.report["inputsSha256"] = admission.digest(self.inputs)

    def png(self, name):
        template = self.output / "overview.png"
        if template.exists():
            (self.output / name).write_bytes(template.read_bytes())
        else:
            Image.new("RGB", (1920, 1080)).save(template)
        return admission.digest((self.output / name).read_bytes())

    def test_rejects_reused_receipt_from_other_input(self):
        self.report["inputsSha256"] = "different"
        with self.assertRaisesRegex(ValueError, "指纹"):
            admission.verify_admission(self.inputs, self.report, self.output)

    def test_rejects_invisible_pavilion(self):
        self.report["levels"][-1]["pavilionVisiblePixels"] = 0
        with self.assertRaisesRegex(ValueError, "背亭"):
            admission.verify_admission(self.inputs, self.report, self.output)

    def test_rejects_near_model_repeated_as_far_model(self):
        self.report["levels"][2]["triangles"] = self.report["levels"][0]["triangles"]
        with self.assertRaisesRegex(ValueError, "面数"):
            admission.verify_admission(self.inputs, self.report, self.output)

    def test_rejects_truncated_screenshot_with_correct_dimensions(self):
        path = self.output / self.report["levels"][0]["screenshot"]
        path.write_bytes(path.read_bytes()[:24])
        with self.assertRaisesRegex(ValueError, "实拍"):
            admission.verify_admission(self.inputs, self.report, self.output)

    def test_accepts_three_models_at_each_level(self):
        admission.verify_admission(self.inputs, self.report, self.output)
