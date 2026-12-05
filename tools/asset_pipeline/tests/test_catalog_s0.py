import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from tools.asset_pipeline import catalog_s0


SCRIPT = Path(__file__).resolve().parents[1] / "catalog_s0.py"


class CatalogHoldoutTest(unittest.TestCase):
    def test_same_millisecond_in_focused_contact_sheet_is_reserved(self):
        with tempfile.TemporaryDirectory() as folder:
            pilot = Path(folder)
            focus = pilot / "focused"
            focus.mkdir()
            (focus / "ep011-sword-flight.json").write_text(json.dumps({
                "episode": 11, "frames": [{"seconds": 613.2}],
            }))
            reviewed = catalog_s0.add_focused_moments(pilot, {11: set(), 12: set()})
            with self.assertRaisesRegex(ValueError, "联系表"):
                catalog_s0.check_holdout_moment("sword", 613.2004, reviewed[11])
            catalog_s0.check_holdout_moment("sword", 613.45, reviewed[11])
            catalog_s0.check_holdout_moment("other", 613.2, reviewed[12])


@unittest.skipUnless(shutil.which("ffmpeg"), "需要 ffmpeg")
class CatalogFrameTest(unittest.TestCase):
    def test_source_verification_rejects_a_different_correctly_hashed_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / "test.mkv"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-f", "lavfi",
                    "-i", "color=red:s=96x64:r=4:d=1",
                    "-f", "lavfi", "-i", "color=blue:s=96x64:r=4:d=1",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
                    "-c:v", "ffv1", str(video),
                ],
                check=True,
            )
            first = root / "first.jpg"
            first_result = self.run_catalog("extract", video, "0.25", first)
            self.assertEqual(first_result.returncode, 0, first_result.stderr)
            second = root / "second.jpg"
            second_result = self.run_catalog("extract", video, "1.25", second)
            self.assertEqual(second_result.returncode, 0, second_result.stderr)
            self.assertNotEqual(first.read_bytes(), second.read_bytes())
            digest = hashlib.sha256(first.read_bytes()).hexdigest()
            verified = self.run_catalog("verify-frame", video, "0.25", first, digest)
            self.assertEqual(verified.returncode, 0, verified.stderr)
            wrong_time = self.run_catalog("verify-frame", video, "1.25", first, digest)
            self.assertNotEqual(wrong_time.returncode, 0)
            self.assertIn("时间码重新抽帧", wrong_time.stderr)

    def run_catalog(self, *arguments):
        return subprocess.run(
            [sys.executable, str(SCRIPT), *map(str, arguments)],
            capture_output=True, text=True,
        )
