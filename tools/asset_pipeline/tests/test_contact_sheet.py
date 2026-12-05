import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image


SCRIPT = Path(__file__).resolve().parents[1] / "contact_sheet.py"


class ContactSheetTest(unittest.TestCase):
    def test_frames_are_extracted_in_order_and_indexed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            video = root / "sample.mkv"
            sheet = root / "sheet.jpg"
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
            result = subprocess.run(
                [
                    sys.executable, str(SCRIPT), str(video), str(sheet),
                    "--episode", "14", "0.25", "1.25",
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            index = json.loads(sheet.with_suffix(".json").read_text())
            self.assertEqual(index["episode"], 14)
            self.assertEqual(
                [(item["cell"], item["seconds"], item["timecode"]) for item in index["frames"]],
                [("A", 0.25, "00:00:00.250"), ("B", 1.25, "00:00:01.250")],
            )
            with Image.open(sheet) as image:
                red = image.getpixel((128, 50))
                blue = image.getpixel((384, 50))
            self.assertGreater(red[0], red[2] + 100)
            self.assertGreater(blue[2], blue[0] + 100)

            result = subprocess.run(
                [
                    sys.executable, str(SCRIPT), str(video), str(root / "bad.jpg"),
                    "--episode", "14", "2",
                ],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("视频时长", result.stderr)
            self.assertFalse((root / "bad.jpg").exists())

            result = subprocess.run(
                [
                    sys.executable, str(SCRIPT), str(video), str(root / "duplicate.jpg"),
                    "--episode", "14", "0.25", "0.250",
                ],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("重复", result.stderr)
            self.assertFalse((root / "duplicate.jpg").exists())


if __name__ == "__main__":
    unittest.main()
