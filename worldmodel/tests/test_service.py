from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
import unittest


def marker_stage(world, _context):
    world.entities["player"].health = 42
    print("marker stage 已运行")


def elevated_generator(key, coord):
    from worldmodel.chunks.generator_ref import generate_chunk

    terrain = generate_chunk(key, coord)
    return replace(terrain, height=terrain.height * 0 + 71., objects=())


def marker_time_skip(world, records, coord, run_tick):
    from worldmodel.sim.timeskip_ref import restore

    chunk = restore(world, records, coord, run_tick)
    world.entities["player"].health = 31.
    return chunk


class RuntimeProtocolTests(unittest.TestCase):
    def test_periodic_schedule_is_reserved_for_small_single_tick_windows(self):
        from contextlib import nullcontext
        from unittest.mock import MagicMock, patch
        from worldmodel.runtime.service import SimulationService

        service = SimulationService(candidate_trace=MagicMock())
        self.addCleanup(service.close)
        with patch("worldmodel.runtime.service.step_schedule", return_value=nullcontext()) as schedule:
            for radius, expected in ((2, False), (1, True)):
                service.handle({"op": "start", "flat_ground": 0., "active_radius": radius})
                service.handle({"op": "step"}, defer_offscreen_replay=True)
                schedule.assert_called_with(expected)
            service.handle({"op": "step", "ticks": 2}, defer_offscreen_replay=True)
            schedule.assert_called_with(False)

    def test_exploration_prepares_the_next_column_before_entering_it(self):
        from worldmodel.chunks.generator_ref import generate_chunk
        from worldmodel.runtime.service import SimulationService

        prepared = Event()

        def record_preparation(key, coord):
            result = generate_chunk(key, coord)
            if coord == (3, 0):
                prepared.set()
            return result

        with_service = SimulationService(backends={"G": {"recording": record_preparation}})
        self.addCleanup(with_service.close)
        with_service.start({"seed": 757, "position": [64., 100., 64.],
                            "generator_backend": "recording"})
        self.assertTrue(prepared.wait(timeout=1), "尚未跨区时应已预备下一列的地块")

    def test_start_warms_air_geometry_cache_without_advancing_world_state(self):
        from worldmodel.runtime.service import SimulationService

        service = SimulationService()
        self.addCleanup(service.close)
        service.start({"seed": 757, "position": [64., 100., 64.]})
        world = service._simulator.world
        geometry = world.environment_cache.get("air_geometry")
        self.assertIsNotNone(geometry)
        self.assertEqual(set(geometry.grids), set(world.chunks))
        self.assertEqual(world.tick, 0)
        self.assertTrue(all(not chunk.rain.any() for chunk in world.chunks.values()))

    def launch(self, *args):
        process = subprocess.Popen(
            [sys.executable, "-m", "worldmodel.runtime.service", *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.addCleanup(self.close, process)
        return process

    def close(self, process):
        try:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
            self.assertEqual(process.returncode, 0, process.stderr.read())
        finally:
            process.stdout.close()
            process.stderr.close()

    def read(self, process):
        line = process.stdout.readline()
        self.assertTrue(line, process.stderr.read() if process.poll() is not None else "")
        return json.loads(line)

    def send(self, process, op, **fields):
        process.stdin.write(json.dumps({"op": op, **fields}) + "\n")
        process.stdin.flush()
        return self.read(process)

    def request(self, process, op, **fields):
        reply = self.send(process, op, **fields)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["op"], op)
        if "id" in fields:
            self.assertEqual(reply["id"], fields["id"])
        return reply["snapshot"]

    def test_step_times_report_each_tick_through_the_regular_protocol(self):
        process = self.launch("--step-timings")
        start = self.send(process, "start", seed=757, flat_ground=0, active_radius=0)
        self.assertTrue(start["ok"])
        self.assertNotIn("step_ns", start)
        step = self.send(process, "step", ticks=2)
        self.assertTrue(step["ok"])
        self.assertEqual(step["snapshot"]["tick"], 2)
        self.assertEqual(len(step["step_ns"]), 2)
        self.assertTrue(all(type(value) is int and value > 0 for value in step["step_ns"]))
        again = self.send(process, "snapshot")
        self.assertNotIn("step_ns", again)
        self.assertEqual(again["snapshot"], step["snapshot"])

    def test_process_start_step_save_load_and_resume(self):
        process = self.launch()
        with TemporaryDirectory() as directory:
            save_path = str(Path(directory) / "世界存档.json")
            initial = self.request(
                process, "start", id="开局", seed=757, flat_ground=0, active_radius=0
            )
            self.assertEqual(initial["tick"], 0)
            self.assertEqual(initial["tick_rate"], 24)
            self.assertEqual(initial["player"]["id"], "player")
            self.assertEqual(initial["active_chunks"], [[0, 0]])
            self.assertTrue(initial["collision_ready"])
            self.assertIn("wind", initial["ambient"])
            self.assertIn("water_depth", initial["surface"])

            for tick in range(1, 241):
                advanced = self.request(process, "step")
                self.assertEqual(advanced["tick"], tick)
            self.assertIn("wind", advanced["render"]["player"])
            self.assertIn("acceleration", advanced["render"]["player"])
            self.assertIn("events", advanced)
            self.assertIn("transients", advanced)

            self.request(process, "save", path=save_path)
            expected = self.request(process, "step")
            resumed = self.request(process, "load", path=save_path)
            self.assertEqual(resumed["tick"], 240)
            self.assertEqual(resumed["player"], advanced["player"])
            self.assertEqual(self.request(process, "step"), expected)

    def test_teleport_updates_active_chunks_and_retains_world_clock(self):
        process = self.launch()
        initial = self.request(process, "start", seed=19)
        self.assertEqual(self.request(process, "step")["tick"], 1)
        jumped = self.request(process, "teleport", position=[-576, 100, 704])
        self.assertEqual(jumped["tick"], 1)
        self.assertEqual(jumped["player"]["pos"], [-576, 100, 704])
        self.assertEqual(jumped["player"]["vel"], [0, 0, 0])
        self.assertEqual(jumped["current_chunk"], [-5, 5])
        self.assertEqual(len(jumped["active_chunks"]), 25)
        self.assertNotIn([0, 0], jumped["active_chunks"])
        self.assertTrue(jumped["collision_ready"])

        returned = self.request(process, "teleport", position=initial["player"]["pos"])
        self.assertEqual(returned["tick"], 1)
        self.assertEqual(returned["current_chunk"], [0, 0])
        self.assertEqual(len(returned["active_chunks"]), 25)
        self.assertTrue(returned["collision_ready"])
        self.assertEqual(
            {entity["id"] for entity in initial["entities"]},
            {entity["id"] for entity in returned["entities"]},
        )

    def test_player_stays_online_when_stepping_back_into_unloaded_chunk(self):
        process = self.launch()
        self.request(process, "start", seed=4, flat_ground=0, active_radius=0,
                     position=[127.75, 8., 64.])
        for direction, expected_chunk in ((1, [1, 0]), (-1, [0, 0])):
            state = self.request(
                process, "step",
                actions=[{"kind": "waypoint", "target": "player",
                          "vector": [direction, 0, 0], "amount": 55}],
            )
            self.assertEqual(state["current_chunk"], expected_chunk)
            self.assertEqual(state["active_chunks"], [expected_chunk])
            self.assertEqual(state["player"]["id"], "player")

    def test_module_switch_executes_registered_backend_and_preserves_state(self):
        process = self.launch(
            "--backend", "B:marker=worldmodel.tests.test_service:marker_stage"
        )
        self.request(process, "start", seed=27, flat_ground=0, active_radius=0)
        before = self.request(process, "step")
        switched = self.request(process, "switch_module", stage="B", backend="marker")
        self.assertEqual(switched["tick"], before["tick"])
        self.assertEqual(switched["player"], before["player"])
        self.assertEqual(
            switched["modules"],
            {"A": "reference", "B": "marker", "C": "reference", "D": "reference",
             "G": "reference", "T": "reference"},
        )
        self.assertEqual(self.request(process, "step")["player"]["health"], 42)
        refused = self.send(process, "switch_module", stage="B", backend="unregistered")
        self.assertFalse(refused["ok"])
        self.assertEqual(self.request(process, "snapshot")["modules"]["B"], "marker")
        restored = self.request(
            process, "switch_module", stage="B", backend="reference"
        )
        self.assertEqual(restored["modules"]["B"], "reference")
        self.assertEqual(self.request(process, "step")["player"]["health"], 42)

    def test_flat_world_and_preloaded_collision_share_ground_height(self):
        process = self.launch()
        initial = self.request(process, "start", seed=757, flat_ground=-7, active_radius=0)
        moved = self.request(process, "teleport", position=[192., 40., 64.])
        for state in (initial, moved):
            self.assertEqual(state["surface"]["height"], -7.)
            self.assertEqual(state["base_collision_height"], -7.)

    def test_freshly_loaded_chunk_has_current_daylight_on_teleport(self):
        process = self.launch()
        self.request(process, "start", seed=757, flat_ground=0, active_radius=0)
        current = self.request(process, "step")
        self.assertLess(current["ambient"]["light"], .2)
        moved = self.request(process, "teleport", position=[704., .875, 64.])
        self.assertEqual(moved["tick"], current["tick"])
        self.assertEqual(moved["ambient"]["light"], current["ambient"]["light"])

    def test_generator_is_bound_on_start_and_remembered_across_service_processes(self):
        backend = "G:elevated=worldmodel.tests.test_service:elevated_generator"
        process = self.launch("--backend", backend)
        original = self.request(process, "start", seed=757, active_radius=0)
        queued = self.request(process, "switch_module", stage="G", backend="elevated")
        self.assertEqual(queued["surface"], original["surface"])
        self.assertEqual(queued["modules"]["G"], "reference")
        self.assertEqual(queued["next_generator"], "elevated")
        opened = self.request(process, "start", seed=757, active_radius=0)
        self.assertEqual(opened["surface"]["height"], 71.)
        self.assertEqual(opened["base_collision_height"], 71.)
        self.assertEqual(opened["player"]["pos"][1], 71.875)
        self.assertEqual(opened["modules"]["G"], "elevated")
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "候选地图.json")
            self.request(process, "save", path=path)
            unavailable = self.launch()
            self.assertFalse(self.send(unavailable, "load", path=path)["ok"])
            reopened_process = self.launch("--backend", backend)
            reopened = self.request(reopened_process, "load", path=path, active_radius=0)
            self.assertEqual(reopened["modules"]["G"], "elevated")
            far = self.request(reopened_process, "teleport", position=[1344., 100., 64.])
            self.assertEqual(far["surface"]["height"], 71.)
            self.assertEqual(far["base_collision_height"], 71.)
            self.request(process, "start", seed=757, active_radius=0, generator_backend="reference")
            self.request(process, "save", path=path)
            legacy = json.loads(Path(path).read_text(encoding="utf-8"))
            del legacy["runtime"]
            Path(path).write_text(json.dumps(legacy), encoding="utf-8")
            reopened = self.request(process, "load", path=path, active_radius=0)
            self.assertEqual(reopened["modules"]["G"], "reference")
            self.assertEqual(reopened["surface"], original["surface"])

    def test_saved_stage_selection_survives_runtime_restart(self):
        backend = "B:marker=worldmodel.tests.test_service:marker_stage"
        process = self.launch("--backend", backend)
        self.request(process, "start", seed=757, flat_ground=0, active_radius=0)
        self.request(process, "switch_module", stage="B", backend="marker")
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "后端配置.json")
            self.request(process, "save", path=path)
            restarted = self.launch("--backend", backend)
            loaded = self.request(restarted, "load", path=path, active_radius=0)
            self.assertEqual(loaded["modules"]["B"], "marker")
            self.assertEqual(self.request(restarted, "step")["player"]["health"], 42.)
            unavailable = self.launch()
            original = self.request(unavailable, "start", seed=27, flat_ground=0, active_radius=0)
            self.assertFalse(self.send(unavailable, "load", path=path)["ok"])
            self.assertEqual(self.request(unavailable, "snapshot"), original)

    def test_time_skip_switch_runs_selected_backend_on_next_restore(self):
        process = self.launch(
            "--backend", "T:marker=worldmodel.tests.test_service:marker_time_skip"
        )
        self.request(process, "start", seed=757, flat_ground=0, active_radius=0)
        self.request(process, "step", actions=[
            {"kind": "weather", "region": [0, 0], "vector": [.6, 0., 0.]}
        ])
        self.request(process, "teleport", position=[640., 8., 64.])
        switched = self.request(process, "switch_module", stage="T", backend="marker")
        self.assertEqual(switched["modules"]["T"], "marker")
        self.assertEqual(switched["player"]["health"], 100.)
        self.request(process, "step")
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "离屏存档.json")
            self.request(process, "save", path=path)
            self.request(process, "load", path=path)
            restored = self.request(process, "teleport", position=[64., 8., 64.])
            self.assertEqual(restored["player"]["health"], 31.)

    def test_invalid_requests_are_recoverable_and_do_not_mutate_world(self):
        process = self.launch()
        self.assertFalse(self.send(process, "step", id=1)["ok"])
        self.request(process, "start", seed=8, flat_ground=0, active_radius=0)
        saved = self.request(process, "snapshot")
        for invalid, fields in (
            ("start", {"seed": True}),
            ("step", {"ticks": False}),
            ("step", {"ticks": 241}),
            ("step", {"actions": [{"kind": "move"}, {"kind": "weather", "vector": ["rain"]}]}),
            ("teleport", {"position": [1, True, 3]}),
            ("switch_module", {"stage": "E", "backend": "reference"}),
            ("unknown", {}),
        ):
            with self.subTest(op=invalid, fields=fields):
                rejected = self.send(process, invalid, id=101, **fields)
                self.assertFalse(rejected["ok"])
                self.assertEqual(rejected["id"], 101)
                self.assertEqual(self.request(process, "snapshot"), saved)
        with TemporaryDirectory() as directory:
            missing = str(Path(directory) / "missing.json")
            self.assertFalse(self.send(process, "load", path=missing)["ok"])
            self.assertEqual(self.request(process, "snapshot"), saved)
        for invalid in ('{"op":"start","seed":NaN}', '{"id":1e999,"op":"start"}', "{"):
            process.stdin.write(invalid + "\n")
            process.stdin.flush()
            self.assertFalse(self.read(process)["ok"])
        self.assertEqual(self.request(process, "step", ticks=2)["tick"], 2)


if __name__ == "__main__":
    unittest.main()
