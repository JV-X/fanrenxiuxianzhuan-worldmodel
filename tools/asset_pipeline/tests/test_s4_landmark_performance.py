import csv
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tools.asset_pipeline.s4_landmark_performance import verify_foreground, verify_performance


class LandmarkPerformanceTest(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.output = Path(self.folder.name)
        self.manifest = {"breakage": True, "forbiddenTransition": True, "starSeaTransition": True,
                         "cityGateTransition": True}
        self.result = {"status": "PASS", "performanceOnly": True, "graphicsDevice": "Metal",
                       "standalonePlayer": True, "activeBiomeCount": 8, "activeLandmarkCount": 15,
                       "walks": [{"pass": True, "timing": {"frames": 1}} for _ in range(16)],
                       "flight": {"pass": True, "cityTiming": {"frames": 1}, "cloudTiming": {"frames": 1}}}
        self.samples = [("walk", route, 8, 1) for route in range(1, 17)]
        self.samples += [("city-flight", 0, 8, 1), ("cloud-flight", 0, 8, 1)]

    def verify(self, *, wall_timing_only=False, counter_frequency=0):
        with (self.output / "route-frame-timing.csv").open("w", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(("section", "route", "wall_ms", "focused", "timing_cpu_hz"))
            writer.writerows((*sample, counter_frequency) for sample in self.samples)
        verify_performance(self.manifest, self.result, self.output, wall_timing_only=wall_timing_only)

    def test_foreground_requires_focus_for_the_entire_process(self):
        valid = {"focusStarted": True, "focusFinished": True, "focusLosses": 0,
                 "unfocusedRunFrames": 0}
        verify_foreground(valid)
        for field, value in (("focusStarted", False), ("focusFinished", False),
                             ("focusLosses", 1), ("unfocusedRunFrames", 1)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "失焦"):
                verify_foreground({**valid, field: value})
        with self.assertRaisesRegex(ValueError, "失焦"):
            verify_foreground({"walks": self.result["walks"]})

    def test_full_run_without_images_is_accepted(self):
        self.verify()

    def test_one_second_frame_in_flight_is_rejected(self):
        self.samples[-2] = ("city-flight", 0, 1004, 1)
        with self.assertRaisesRegex(ValueError, "900"):
            self.verify()

    def test_flight_cannot_be_omitted_or_unfocused(self):
        self.samples.pop()
        with self.assertRaisesRegex(ValueError, "完整"):
            self.verify()
        self.samples.append(("cloud-flight", 0, 8, 0))
        with self.assertRaisesRegex(ValueError, "失焦"):
            self.verify()

    def test_images_from_the_measured_process_are_rejected(self):
        (self.output / "flight.png").touch()
        with self.assertRaisesRegex(ValueError, "截图"):
            self.verify()

    def test_wall_only_rejects_a_player_still_collecting_engine_counters(self):
        self.verify(wall_timing_only=True)
        with self.assertRaisesRegex(ValueError, "计数"):
            self.verify(wall_timing_only=True, counter_frequency=1_000_000)
