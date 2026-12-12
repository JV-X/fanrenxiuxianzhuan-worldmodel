import json
from functools import partial
from io import StringIO
from pathlib import Path
import platform
import shutil
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService, serve
from worldmodel.schema.units import DAY_TICKS, chunk_at


CENTER = [5532, 8, 1196]
NEAR_EDGE = [5548, 8, 1196]
EDGE = [5556, 8, 1196]
OUTSIDE = [5564, 8, 1196]
AWAY = [5884, 8, 1196]
STORM = {"center": CENTER, "radius": 24, "start_tick": 2, "end_tick": 9, "peak": .8}


class SeaWeatherTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def send(self, op, *, ok=True, **payload):
        output = StringIO()
        serve(self.service, StringIO(json.dumps(dict(op=op, **payload))), output)
        result = json.loads(output.getvalue())
        self.assertEqual(result["ok"], ok, result.get("error"))
        return result

    def start(self, *storms, position=CENTER, active_radius=0, ok=True):
        result = self.send("start", ok=ok, ruleset="m2", seed=91, active_radius=active_radius, flat_ground=0,
                           position=position, m2_world={"sea_weather": {"storms": list(storms)}})
        return result.get("snapshot")

    def local(self, *positions):
        return self.send("local_ambient", positions=positions)["ambient"]

    def sea(self, *positions):
        return self.send("m2_environment", positions=positions)["field"]

    def test_phase_follows_eastward_position_and_world_clock(self):
        # Without position, time or modulo the corresponding comparison fails.
        west, east = [-4, 8, 28], [4, 8, 28]
        self.start(position=west)
        old = self.sea(west)[0]
        self.send("step", ticks=4)
        current = self.sea(west)[0]
        self.send("teleport", position=east)
        later_east = self.sea(east)[0]
        self.assertGreater(old["star_phase"], .99)
        self.assertLess(current["star_phase"], .01)
        self.assertAlmostEqual((current["star_phase"] - old["star_phase"]) % 1, 4 / DAY_TICKS)
        self.assertGreater(later_east["star_phase"], current["star_phase"])

    def test_storm_changes_live_wind_and_rain_only_during_its_window_and_inside_radius(self):
        points = CENTER, NEAR_EDGE, EDGE, OUTSIDE
        self.start()
        self.send("step", ticks=2)
        dry = self.local(*points)
        self.start(STORM)
        self.send("step")
        before = self.local(*points)
        self.assertTrue(all(sample["rain"] == sample["storm"] == 0 for sample in before))
        self.send("step")
        active, readings = self.local(*points), self.sea(*points)
        self.assertEqual([readings[index]["sea_storm_intensity"] for index in (0, 2, 3)], [.8, 0, 0])
        self.assertGreater(active[0]["rain"], active[1]["rain"])
        self.assertGreater(active[1]["rain"], 0)
        self.assertNotEqual(active[0]["wind"], dry[0]["wind"])
        self.assertEqual([active[2], active[3]], [dry[2], dry[3]])
        self.send("step", ticks=6)
        self.assertGreater(self.local(CENTER)[0]["rain"], .5)
        self.send("step")
        self.assertEqual(self.local(CENTER)[0]["rain"], 0)
        self.assertEqual(self.sea(CENTER)[0]["sea_storm_intensity"], 0)

    def test_storm_survives_a_save_while_its_chunk_is_offscreen(self):
        initial = self.start(STORM)
        self.send("step", ticks=6)
        present = self.local(CENTER)[0], self.sea(CENTER)[0]
        self.start(STORM)
        self.send("step")
        away = self.send("teleport", position=AWAY)["snapshot"]
        self.assertNotIn(initial["current_chunk"], away["active_chunks"])
        with TemporaryDirectory() as temp:
            path = Path(temp, "weather.json")
            self.send("save", path=str(path))
            records = json.loads(path.read_text(encoding="utf-8"))["records"]
            self.assertTrue(records["offscreen"])
            self.send("load", path=str(path))
            self.send("step", ticks=5)
            returned = self.send("teleport", position=CENTER)["snapshot"]
        self.assertEqual(returned["tick"], 6)
        self.assertEqual((self.local(CENTER)[0], self.sea(CENTER)[0]), present)

    def test_overlap_uses_stronger_storm_in_both_orders_and_crosses_chunk_seam(self):
        left, right = [5503.999, 8, 1196], [5504.001, 8, 1196]
        center = [5504, 8, 1196]
        strong = {**STORM, "center": center, "peak": 1}
        weak = {**strong, "peak": .6}
        observations = []
        for storms in ((weak, strong), (strong, weak)):
            self.start(*storms, position=center, active_radius=1)
            self.send("step", ticks=2)
            a, b = self.local(left, right)
            self.assertGreater(a["rain"], .9)
            self.assertAlmostEqual(a["rain"], b["rain"], places=7)
            self.assertEqual(self.sea(center)[0]["sea_storm_intensity"], 1)
            observations.append(self.local(center)[0])
        self.assertEqual(*observations)

    def test_candidate_schedule_updates_outer_storm_on_expiry_tick(self):
        outer_center = [CENTER[0] + 256, CENTER[1], CENTER[2]]
        outer = chunk_at(outer_center[0], outer_center[2])
        self.start({**STORM, "center": outer_center}, active_radius=2)
        self.send("step", ticks=STORM["end_tick"])
        self.assertIn(outer, self.service._simulator.world.scheduled_chunks())

    def test_gap_that_starts_in_a_storm_clears_actual_rain_after_expiry(self):
        from worldmodel.sim.timeskip_ref import restore

        def climate_gap(world, records, end):
            # 模拟只处理稳定天气时段的快进算子，保留起点的雨场。
            world.tick = end
            return True

        self.start(STORM)
        self.service._simulator.time_skip = partial(restore, advance_gap=climate_gap)
        self.send("step", ticks=STORM["end_tick"] - 1)
        self.assertGreater(self.local(CENTER)[0]["rain"], .5)
        self.send("teleport", position=AWAY)
        self.send("step", ticks=8)
        self.send("teleport", position=CENTER)
        self.assertEqual(self.local(CENTER)[0]["rain"], 0)

    def test_invalid_storms_are_rejected_before_replacing_the_world(self):
        self.start()
        self.send("step")
        for changes in ({"radius": 0}, {"end_tick": 2}, {"peak": 1.01}, {"peak": True}):
            with self.subTest(changes=changes):
                self.start({**STORM, **changes}, ok=False)
        self.assertEqual(self.send("snapshot")["snapshot"]["tick"], 1)

    def test_native_weather_inputs_include_local_storms_with_no_m1_override(self):
        if platform.system() != "Darwin" or shutil.which("clang") is None:
            self.skipTest("需要本机 Darwin C 工具链")
        from worldmodel.ml.model_stage_a import _fill_fields
        from worldmodel.ml.stage_a_native import NativeWindow, build
        from worldmodel.sim.environment_geometry import geometry_for

        self.start(STORM)
        self.send("step", ticks=2)
        world = self.service._simulator.world
        geometry = geometry_for(world)
        coord, = world.chunks
        with TemporaryDirectory() as folder:
            native = NativeWindow(build(Path(folder) / "stage_a.dylib"))
            rows, _ = native.collect(world, geometry, [coord], .05, -1., None)
        native_peak = rows[..., 6].max()
        _fill_fields(rows[0], world, geometry, coord, world.chunks[coord], .05, -1., None)
        self.assertAlmostEqual(float(native_peak), .8)
        self.assertEqual(native_peak, rows[..., 6].max())
