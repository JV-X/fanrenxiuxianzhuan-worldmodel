import unittest
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from worldmodel.ml.m2_wet_fire_acceptance import evaluate


class WetFireAcceptanceTests(unittest.TestCase):
    def test_paced_report_keeps_wall_and_thread_samples_for_the_same_steps(self):
        result = evaluate(ticks=192, seed_indices=(100_071,), modes=("present",), paced=True)
        route = result["scenarios"][0]["routes"]["present"]
        self.assertEqual(route["step_latency"]["count"], 192)
        self.assertEqual(route["step_thread_cpu"]["count"], 192)
        self.assertEqual(route["start_lag"]["count"], 192)
        self.assertTrue(all(row["thread_cpu_ms"] > 0 for row in route["slowest_steps"]))

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("clang++"), "需要 macOS 原生构建工具")
    def test_native_water_preserves_two_hotspots_and_legacy_cold_readback(self):
        from worldmodel.ml.m2_water_native import NativeWater, build
        from worldmodel.runtime.service import SimulationService
        from worldmodel.sim import stage_c_matter

        with TemporaryDirectory() as directory:
            solver = NativeWater(build(Path(directory) / "m2-water.dylib"))

            def matter(world, context):
                stage_c_matter.step(world, context, move=solver)

            def factory():
                return SimulationService(backends={"C": {"native-water-test": matter}},
                                         default_backends={"C": "native-water-test"})

            result = evaluate(ticks=720, seed_indices=(100_071,), legacy_fallback=True, service_factory=factory)
        for mode in ("away", "split", "cold"):
            route = result["scenarios"][0]["routes"][mode]
            self.assertTrue(route["same_water_crossings"])
            self.assertTrue(route["same_fire_events"])
            self.assertTrue(route["same_important_entity_states"])
            self.assertTrue(all(error == 0. for error in route["maximum_surface_errors"].values()))
        self.assertTrue(route["legacy_fallback"]["same_water_depth_and_entity_state"])

    def test_two_hotspots_keep_water_and_fire_history_after_cold_load(self):
        result = evaluate(ticks=240, seed_indices=(100_071,), modes=("present", "cold"), legacy_fallback=True)

        scenario, = result["scenarios"]
        self.assertTrue(scenario["reference_exercises_interactions"])
        self.assertTrue(scenario["routes"]["cold"]["all_hotspots_left_window"])
        self.assertEqual(scenario["routes"]["cold"]["step_latency"]["count"], 240)
        self.assertEqual(scenario["routes"]["cold"]["cold_first_return_latency"]["count"], 2)
        self.assertEqual(scenario["routes"]["cold"]["cold_load_and_return_latency"]["count"], 2)
        self.assertTrue(scenario["routes"]["cold"]["same_water_crossings"])
        self.assertTrue(scenario["routes"]["cold"]["same_fire_events"])
        fallback = scenario["routes"]["cold"]["legacy_fallback"]
        self.assertTrue(fallback["same_water_and_fire"])
        self.assertTrue(fallback["same_water_depth_and_entity_state"])
        self.assertFalse(result["gates"]["legacy_fallback_water_fire_and_state"])
        self.assertFalse(result["gates"]["full_600_second_suite"])
