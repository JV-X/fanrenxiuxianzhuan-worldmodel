import unittest

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.schema.world_state import WorldKey
from worldmodel.tests import test_service


class S3ProtocolTests(unittest.TestCase):
    def test_queries(self):
        client = test_service.RuntimeProtocolTests()
        self.addCleanup(client.doCleanups)
        process = client.launch()
        before_start = client.send(process, "chunk_data", coord=[0, 0])
        assert not before_start["ok"]
        initial = client.request(process, "start", seed=4611686020453509204, active_radius=1)
        reply = client.send(process, "chunk_data", id=17, coord=[-1, 0])
        assert reply["ok"], reply
        assert reply["id"] == 17 and "snapshot" not in reply
        data = reply["chunk"]
        expected = generate_chunk(WorldKey(initial["seed"]), (-1, 0))
        assert data["coord"] == [-1, 0]
        assert data["height"] == expected.height.tolist()
        assert data["base_water_depth"] == expected.water_depth.tolist()
        assert data["water_flow"] == expected.water_flow.tolist()
        assert data["biome_weights"] == expected.biome_weights.tolist()
        assert [item["id"] for item in data["objects"]] == [item.id for item in expected.objects]
        east = client.send(process, "chunk_data", coord=[0, 0])["chunk"]
        assert [row[-1] for row in data["height"]] == [row[0] for row in east["height"]]

        wind = client.send(process, "local_ambient", id=18, positions=[initial["player"]["pos"]])
        assert wind["ok"], wind
        assert wind["id"] == 18 and wind["tick"] == initial["tick"]
        assert wind["ambient"] == [initial["ambient"]]
        for op, arguments in (
            ("chunk_data", {"coord": [20, 20]}),
            ("chunk_data", {"coord": [True, 0]}),
            ("local_ambient", {"positions": [[3000, 0, 3000]]}),
            ("local_ambient", {"positions": [[0, 0, 0]] * 17}),
        ):
            assert not client.send(process, op, **arguments)["ok"]
        assert client.request(process, "snapshot") == initial

    def test_playtest_starts_with_the_locked_candidate_and_can_switch(self):
        import json
        from pathlib import Path
        import subprocess
        import sys

        weights = Path("assets/training/s2")
        if sys.platform != "darwin" or not (weights / "stage-a-r6/stage-a-native.dylib").is_file():
            self.skipTest("无本地 Apple Silicon 正式权重")
        commands = (
            {"op": "start", "seed": 4611686020453509204, "active_radius": 0},
            {"op": "step", "actions": [{"kind": "waypoint", "target": "player",
                                       "vector": [0., 0., -1.], "amount": 55}]},
            {"op": "switch_module", "stage": "A", "backend": "reference"},
            {"op": "switch_module", "stage": "A", "backend": "weather"},
        )
        result = subprocess.run(
            [sys.executable, "-m", "worldmodel.runtime.s3_playtest", "--weights", str(weights)],
            input="".join(json.dumps(item) + "\n" for item in commands),
            encoding="utf-8", capture_output=True, timeout=30, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        snapshots = [json.loads(line)["snapshot"] for line in result.stdout.splitlines()]
        modules = dict(A="weather", B="forces", C="matter", D="reference", G="terrain", T="fast")
        self.assertEqual(snapshots[0]["modules"], modules)
        self.assertEqual(snapshots[0]["seed"], 4611686020453509204)
        self.assertEqual(snapshots[1]["tick"], 1)
        self.assertEqual(snapshots[2]["modules"], {**modules, "A": "reference"})
        self.assertEqual(snapshots[3]["modules"], modules)
        self.assertEqual(snapshots[1]["player"], snapshots[3]["player"])
