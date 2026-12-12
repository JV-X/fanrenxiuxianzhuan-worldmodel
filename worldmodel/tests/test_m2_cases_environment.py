from io import StringIO
import json
from pathlib import Path
import unittest

from worldmodel.exams.m2_cases_environment import SCENARIOS
from worldmodel.runtime.service import SimulationService, serve


class EnvironmentPaperTests(unittest.TestCase):
    def run_scenario(self, scenario, index, inputs):
        service = SimulationService()
        self.addCleanup(service.close)

        def request(*, op, **payload):
            if op == "start":
                payload.update(seed=(14 << 59) | index, ruleset="m2")
            reply = StringIO()
            serve(service, StringIO(json.dumps({"op": op, **payload})), reply)
            result = json.loads(reply.getvalue())
            self.assertTrue(result["ok"], result.get("error"))
            return result

        return SCENARIOS[scenario](request, inputs)

    def test_smoke_passes_spirit_wards_but_stops_at_a_solid_wall(self):
        manifest = Path(__file__).resolve().parents[1] / "exams/fixtures/m2/manifest.json"
        cases = json.loads(manifest.read_text(encoding="utf-8"))["papers"][1]["cases"]
        case = next(case for case in cases if case["id"] == "B-98")
        metrics = self.run_scenario("environment_haze", 98, case["inputs"])
        self.assertGreater(metrics.get("haze_smoke_crosses_spirit_wards", 0), .001)
        self.assertLess(metrics["haze_smoke_behind_wall"], .0001)

    def test_wind_reversal_conserves_two_independent_inventories(self):
        metrics = self.run_scenario("environment_wind", 91, {
            "start": {"position": [1772, 2, 2940], "active_radius": 0, "flat_ground": 0},
            "source": [1772, 2, 2940],
            "dose": {"miasma": .72, "ghost": .36},
            "first_tick": 10,
        })
        self.assertGreater(metrics["wind_north_miasma"], .01)
        self.assertGreater(metrics["wind_south_ghost"], .01)
        self.assertEqual(metrics["wind_upwind_max"], 0)
        self.assertLess(metrics["wind_inventory_error"], 1e-12)
        self.assertEqual(metrics["wind_ghost_behind_ward"], 0)
        self.assertGreater(metrics["wind_miasma_behind_ward"], .01)

    def test_saved_terrain_ridge_stops_only_air_below_the_rim(self):
        metrics = self.run_scenario("environment_ridge", 99, {
            "start": {"position": [-1172, 2, 2468], "active_radius": 0, "flat_ground": 0},
            "origin": [-1172, 2, 2468], "dose": {"miasma": .59, "ghost": .37},
            "first_tick": 10, "ridge_height": 12,
        })
        self.assertGreater(metrics["ridge_open_surface_arrival"], .01)
        self.assertEqual(metrics["ridge_blocked_surface_arrival"], 0)
        self.assertGreater(metrics["ridge_clear_upper_arrival"], .01)

    def test_rain_accelerates_settling_without_contaminating_clean_air(self):
        metrics = self.run_scenario("environment_rain", 92, {
            "start": {"position": [-2116, 2, 2756], "active_radius": 0, "flat_ground": 0},
            "source": [-2116, 2, 2756], "clean": [-2084, 2, 2788],
            "dose": {"miasma": .66, "ghost": .41},
            "first_tick": 16, "last_tick": 20,
        })
        self.assertLess(metrics["rain_initial_dose_error"], 1e-12)
        self.assertGreater(metrics["rain_miasma_added_loss"], .005)
        self.assertGreater(metrics["rain_ghost_added_loss"], .001)
        self.assertEqual(metrics["rain_clean_channel"], 0)

    def test_deep_water_force_disappears_above_surface_and_at_positive_collision_floor(self):
        metrics = self.run_scenario("environment_sea", 94, {
            "position": [5556, 0, 1196], "low_floor": -160, "high_floor": 6,
            "deep_y": -72, "air_y": 8, "ticks": 12,
        })
        self.assertGreater(metrics["sea_open_drift"], .1)
        self.assertLess(metrics["sea_air_drift"], .02)
        self.assertTrue(metrics["sea_crossed_down"])
        self.assertTrue(metrics["sea_crossed_up"])
        self.assertTrue(metrics["sea_false_depth_grounded"])

    def test_natural_star_sea_keeps_current_across_chunks_and_switches_force_at_surface(self):
        metrics = self.run_scenario("environment_sea", 94, {
            "position": [5556, 0, 1196], "low_floor": -160, "high_floor": 6,
            "deep_y": -72, "air_y": 8, "ticks": 12, "natural_position": [5503.88, 0, 1196],
        })
        self.assertLess(metrics["sea_native_bed"], -75)
        self.assertLess(metrics["sea_native_bed_map_error"], .01)
        self.assertLess(metrics["sea_native_waterline_error"], .1)
        self.assertTrue(metrics["sea_native_current_crosses_chunk"])
        self.assertGreater(metrics["sea_native_current_drift"], .1)
        self.assertTrue(metrics["sea_native_air_then_resubmerges"])

    def test_four_approaches_agree_on_biomes_and_natural_terrain_at_a_corner(self):
        inputs = {
            "start": {"position": [-1100, 70, 3100], "active_radius": 0, "m2_world": {"geography": True}},
            "stations": [[-1024, 70, 3072], [-1041, 70, 3080], [-1012, 70, 3080],
                         [-1012, 70, 3060], [-1008, 70, 3086]],
            "blend_probes": [[-1024.001, 70, 3080], [-1023.999, 70, 3080], [-1024, 70, 3080],
                             [-1012, 70, 3071.999], [-1012, 70, 3072.001]],
            "blueprints": {"ancient-battlefield": [1912, 70, 908], "holy-mountain": [6280, 160, 1108]},
        }
        maxima = []
        for seed_index in (90, 100):
            with self.subTest(seed_index=seed_index):
                metrics = self.run_scenario("environment_seam", seed_index, inputs)
                self.assertTrue(metrics["geo_eight_biomes"])
                self.assertTrue(metrics["geo_blueprint_classifications"])
                self.assertLess(metrics["geo_sum_error"], 1e-9)
                self.assertLess(metrics["geo_neighbor_weight_delta"], 1e-5)
                self.assertLess(metrics["geo_seam_height_delta"], .01)
                self.assertTrue(metrics["geo_reverse_entry"])
                maxima.append(metrics["geo_weight_maximum"])
        self.assertNotAlmostEqual(*maxima, places=5)

    def test_landmark_crops_each_footprint_and_only_gate_chunk_announces_story(self):
        metrics = self.run_scenario("environment_landmark", 96, {
            "start": {"position": [1900, 120, 800], "active_radius": 0, "m2_world": {"geography": True}},
            "left": [1900, 120, 800], "right": [1940, 120, 800], "gate": [1920, 120, 800],
            "outside": [2084, 120, 800], "outside_same_chunk": [1896, 120, 792],
            "landmark": "ancient-battlefield-ruins", "story_ids": ["m2:demonic-invasion-resolved"],
            "tiles": [
                {"station": [1900, 120, 820], "bounds": [1795, 800, 1920, 896]},
                {"station": [1940, 120, 820], "bounds": [1920, 800, 2045, 896]},
                {"station": [1900, 120, 936], "bounds": [1795, 896, 1920, 992]},
                {"station": [1940, 120, 936], "bounds": [1920, 896, 2045, 992]},
            ],
        })
        self.assertTrue(metrics["landmark_same_entrance"])
        self.assertTrue(metrics["landmark_footprint_crops_match"])
        self.assertTrue(metrics["landmark_exact_entrance_owner"])
        self.assertTrue(metrics["landmark_tile_outside_absent"])
        self.assertLess(metrics["landmark_four_tile_seam_delta"], .01)


if __name__ == "__main__":
    unittest.main()
