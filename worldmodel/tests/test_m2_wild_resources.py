"""经服务核对繁殖与妖兽临死时的持久账本。"""

import json
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.runtime.service import SimulationService, serve


class WildResourceTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def request(self, op, *, accepted=True, **payload):
        reply = StringIO()
        serve(self.service, StringIO(json.dumps({"op": op, **payload}, allow_nan=False)), reply)
        result = json.loads(reply.getvalue())
        self.assertEqual(result["ok"], accepted, result)
        return result

    def start(self, ecology, *, accepted=True):
        return self.request("start", ruleset="m2", active_radius=0, flat_ground=0, position=[28, .875, 34],
                            m2_world={"ecology": ecology}, accepted=accepted)

    def state(self):
        return self.request("m2_state", domain="ecology")["scene"]

    def identity(self, identity, **extra):
        return self.request("m2_identity", identity=identity, **extra)["state"]

    def roundtrip(self, configure=None, *, accepted=True):
        with TemporaryDirectory() as directory:
            path = Path(directory, "world.json")
            self.request("save", path=str(path))
            if configure is not None:
                data = json.loads(path.read_text(encoding="utf-8"))
                configure(data)
                path.write_text(json.dumps(data), encoding="utf-8")
            self.request("load", path=str(path), active_radius=0, accepted=accepted)

    def test_automatic_birth_respects_cadence_free_nest_space_and_population_cap(self):
        self.start({
            "creatures": [
                {"id": "m2:parent-a", "species": "fox", "position": [30, 1, 34], "speed": 0},
                {"id": "m2:parent-b", "species": "fox", "position": [30.1, 1, 34], "speed": 0},
            ],
            "resources": [{"id": "m2:fox-nest", "kind": "nest", "position": [30, 1, 34], "capacity": 6}],
            "species": {"fox": {"breeding": {
                "nests": ["m2:fox-nest"], "start_tick": 3, "end_tick": 10, "interval_ticks": 2,
                "population_capacity": 4,
            }}},
        })
        self.request("step", ticks=2)
        self.assertEqual(len(self.state()["creatures"]), 2)
        self.request("step")
        first, = [row for row in self.state()["creatures"] if row["id"] not in {"m2:parent-a", "m2:parent-b"}]
        self.assertIsNone(self.identity(first["id"], at_tick=2))
        self.assertEqual(self.identity(first["id"]), {"kind": "creature", "region": [0, 0], "alive": True})
        self.roundtrip()
        self.request("step")
        self.assertEqual(len(self.state()["creatures"]), 3)
        self.request("step", ticks=5)
        children = [row for row in self.state()["creatures"] if row["id"] not in {"m2:parent-a", "m2:parent-b"}]
        self.assertEqual(len(children), 2)
        self.assertEqual({row["born_at"] for row in children}, {3, 5})
        self.assertEqual({row["species"] for row in children}, {"fox"})
        self.assertEqual(len({row["id"] for row in children}), 2)

    def test_drop_uses_the_species_configuration_and_persists_once_on_load(self):
        self.start({
            "creatures": [
                {"id": "m2:doomed", "species": "horned", "position": [30, 1, 34], "speed": 0, "health": .1, "poison": 1},
                {"id": "m2:unconfigured", "species": "unknown", "position": [36, 1, 34], "speed": 0, "health": .1, "poison": 1},
            ],
            "species": {"horned": {"drops": {"core": 1, "horn": 2}}},
        })
        self.assertEqual(self.state().get("drops", {}), {})
        self.request("step")
        seen = self.state()["drops"]
        self.assertEqual({entry["kind"]: entry["quantity"] for entry in seen.values()}, {"core": 1, "horn": 2})
        for identity, entry in seen.items():
            self.assertEqual(entry["creature"], "m2:doomed")
            self.assertEqual(entry["death_tick"], 1)
            self.assertIsNone(self.identity(identity, at_tick=0))
            self.assertEqual(self.identity(identity), {"kind": "item", "holder": None, "region": [0, 0]})
        self.roundtrip()
        self.request("step", ticks=3)
        self.assertEqual(self.state()["drops"], seen)

        def erase_drop(save):
            save["records"]["cultivation"] = [
                row for row in save["records"]["cultivation"] if row[1]["identity"] not in seen
            ]

        self.roundtrip(erase_drop, accepted=False)
        self.assertEqual(self.state()["drops"], seen)

    def test_live_prey_cannot_start_with_a_carcass_using_its_generated_identity(self):
        self.start({
            "creatures": [{"id": "m2:live-prey", "position": [30, 1, 34]}],
            "resources": [{"id": "m2:live-prey:remains", "kind": "food", "position": [30, 1, 34]}],
        }, accepted=False)
