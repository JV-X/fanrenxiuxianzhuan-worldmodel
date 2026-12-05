import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from motion_probe import summarize_landmarks


class MotionProbeTest(unittest.TestCase):
    def test_out_of_frame_and_missing_feet_count_as_unusable(self):
        clear = [dict(x=0.5, y=0.5, visibility=1.0, presence=1.0) for _ in range(33)]
        hidden = [point.copy() for point in clear]
        hidden[27]["y"] = 1.01
        hidden[28]["visibility"] = 0.49

        metrics = summarize_landmarks([clear, hidden, [], clear], 0.5)

        self.assertEqual(metrics["detected_frames"], 3)
        self.assertEqual(metrics["groups"]["feet"]["usable_frames"], 2)
        self.assertEqual(metrics["groups"]["feet"]["longest_unusable_run_frames"], 2)
        self.assertEqual(metrics["groups"]["arms"]["usable_frames"], 3)
