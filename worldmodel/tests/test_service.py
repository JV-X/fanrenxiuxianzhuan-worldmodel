import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


def marker_stage(world, _context):
    world.entities["player"].health = 42
    print("marker stage 已运行")


class RuntimeProtocolTests(unittest.TestCase):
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
            switched["modules"], {"A": "reference", "B": "marker", "C": "reference", "D": "reference"}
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
