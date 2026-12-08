import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService, serve


class CultivationEnvironmentProtocolTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def request(self, **request):
        reply = StringIO()
        serve(self.service, StringIO(json.dumps(request)), reply)
        return json.loads(reply.getvalue())

    def send(self, **request):
        reply = self.request(**request)
        self.assertTrue(reply["ok"], reply.get("error"))
        return reply

    def test_closest_spirit_source_matches_at_both_sides_of_streamed_boundary(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=[127, 1, 64],
                  m2_field={"sources": [{"kind": "spirit", "position": [128, 1, 64],
                                         "radius": 10, "strength": 0.8}]})
        west = self.send(op="m2_environment", positions=[[127.999, 1, 64], [118, 1, 64]])
        self.assertEqual(west["tick"], 0)
        self.assertAlmostEqual(west["field"][0]["spirit"], 0.89992)
        self.assertEqual(west["field"][1]["spirit"], 0.1)
        self.send(op="teleport", position=[129, 1, 64])
        east = self.send(op="m2_environment", positions=[[128.001, 1, 64]])
        self.assertAlmostEqual(east["field"][0]["spirit"], west["field"][0]["spirit"])

    def test_saved_world_keeps_field_and_midnight_starts_with_moonlight(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0,
                  m2_field={"base_spirit": 0.25, "sources": [
                      {"kind": "ghost", "position": [64, 1, 64], "radius": 32, "strength": 0.7},
                  ]})
        old = self.send(op="m2_environment", positions=[[64, 1, 64]])
        self.assertEqual(old["field"][0],
                         {"spirit": 0.25, "demonic": 0, "malice": 0, "miasma": 0, "ghost": 0.7, "moonlight": 1})
        with TemporaryDirectory() as root:
            path = Path(root, "field.json")
            self.send(op="save", path=str(path))
            self.send(op="start", flat_ground=0, active_radius=0)
            self.send(op="load", path=str(path), active_radius=0)
            self.assertEqual(self.send(op="m2_environment", positions=[[64, 1, 64]]), old)
            previous = json.loads(path.read_text())
            self.assertEqual(previous["save_version"], 3)
            del previous["world"]["cultivation_field"]
            path.write_text(json.dumps(previous))
            self.assertFalse(self.request(op="load", path=str(path), active_radius=0)["ok"])
            previous["save_version"] = 2
            del previous["world"]["cultivation_practice"]
            path.write_text(json.dumps(previous))
            self.send(op="load", path=str(path), active_radius=0)
            self.assertEqual(self.send(op="m2_environment", positions=[[64, 1, 64]])["field"][0]["spirit"], 0.1)
            self.assertEqual(self.send(op="snapshot")["snapshot"]["cultivation"]["realm"], 0)

    def test_m1_and_invalid_configs_cannot_use_m2_fields(self):
        self.send(op="start", flat_ground=0, active_radius=0)
        self.assertFalse(self.request(op="m2_environment", positions=[[64, 1, 64]])["ok"])
        self.assertFalse(self.request(op="start", m2_field={"base_spirit": 0.3})["ok"])
        self.assertFalse(self.request(op="start", ruleset="m2", m2_field={"base_spirit": -1})["ok"])
        self.assertEqual(self.send(op="snapshot")["snapshot"]["tick"], 0)
        self.assertNotIn("ruleset", self.send(op="snapshot")["snapshot"])

    def test_daylight_yields_no_moonlight(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0)
        with TemporaryDirectory() as root:
            path = Path(root, "field.json")
            self.send(op="save", path=str(path))
            data = json.loads(path.read_text())
            data["world"]["tick"] = data["world"]["day_ticks"] // 2
            path.write_text(json.dumps(data))
            self.send(op="load", path=str(path), active_radius=0)
            self.assertEqual(self.send(op="m2_environment", positions=[[64, 1, 64]])["field"][0]["moonlight"], 0)

    def test_meditation_uses_location_travel_interrupts_and_respects_capacity(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0,
                  m2_practice={"realm": 1}, m2_field={"base_spirit": 0.0, "sources": [
                      {"kind": "spirit", "position": [64, 1, 64], "radius": 20, "strength": 1.0},
                  ]})
        first = self.send(op="step", meditate=True, ticks=24)["snapshot"]["cultivation"]
        self.assertEqual(first["mana_cap"], 100)
        self.assertGreater(first["mana"], 3.9)
        self.assertLessEqual(first["mana"], 4.0)
        self.assertGreater(first["progress"], 0)
        self.send(op="teleport", position=[112, 0.875, 64])
        at_plain = self.send(op="step", ticks=24)["snapshot"]["cultivation"]
        self.assertEqual(at_plain["mana"], first["mana"])
        moving = self.send(op="step", actions=[{"kind": "move", "target": "player", "vector": [1, 0, 0]}])
        self.assertFalse(moving["snapshot"]["cultivation"]["meditating"])

        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0,
                  m2_practice={"realm": 1, "mana": 99.5}, m2_field={"base_spirit": 1})
        capped = self.send(op="step", meditate=True, ticks=24)["snapshot"]["cultivation"]
        self.assertEqual(capped["mana"], 100)

    def test_meditation_rejects_invalid_requests_without_advancing(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0)
        self.assertFalse(self.request(op="step", meditate="true")["ok"])
        self.assertFalse(self.request(op="start", ruleset="m2", m2_practice={"realm": 1, "mana": 101})["ok"])
        current = self.send(op="snapshot")["snapshot"]
        self.assertEqual(current["tick"], 0)
        self.assertEqual(current["cultivation"]["realm"], 0)
        self.assertEqual(current["cultivation"]["mana_cap"], 0)
        self.assertEqual(self.send(op="step", meditate=True, ticks=2)["snapshot"]["cultivation"]["mana"], 0.0)

    def test_meditation_state_roundtrips_and_natural_flight_cancels_it(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0,
                  m2_practice={"realm": 2})
        prior = self.send(op="step", meditate=True, ticks=2)["snapshot"]["cultivation"]
        with TemporaryDirectory() as root:
            path = str(Path(root, "practice.json"))
            self.send(op="save", path=path)
            self.send(op="start", flat_ground=0, active_radius=0)
            self.assertFalse(self.request(op="step", meditate=True)["ok"])
            loaded = self.send(op="load", path=path, active_radius=0)["snapshot"]["cultivation"]
            self.assertEqual(loaded, prior)
            flown = self.send(op="step", actions=[{"kind": "fly", "target": "player", "vector": [1, 0, 0]}])
            self.assertFalse(flown["snapshot"]["cultivation"]["meditating"])
            self.assertEqual(flown["snapshot"]["cultivation"]["mana"], prior["mana"])

    def test_roof_blocks_moonlight_on_start_and_does_not_clear_overcast(self):
        from worldmodel.runtime.s3_layout import decorate

        self.service = SimulationService(decorate_generators=decorate)
        self.addCleanup(self.service.close)
        self.send(op="start", ruleset="m2", active_radius=0)
        chunk = self.send(op="chunk_surface", coord=[0, 0])["chunk"]
        xs = [48, 52, 56, 60, 64, 68, 72]
        positions = [[x, chunk["height"][17][x // 4] + 1, 68] for x in xs]
        clear = self.send(op="m2_environment", positions=positions)["field"]
        self.assertEqual(clear[0]["moonlight"], 0)
        self.assertEqual(clear[-1]["moonlight"], 1)

        self.send(op="step", ticks=240, actions=[
            {"kind": "weather", "vector": [1, 0, 0], "duration": 480},
        ])
        overcast = self.send(op="m2_environment", positions=positions)["field"]
        self.assertTrue(all(point["moonlight"] == 0 for point in overcast), overcast)

    def test_dry_storm_reduces_moonlight(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0)
        self.send(op="step", ticks=240, actions=[
            {"kind": "weather", "vector": [0, 1, 0], "duration": 480},
        ])
        self.assertEqual(self.send(op="m2_environment", positions=[[64, 1, 64]])
                         ["field"][0]["moonlight"], 0)

    def test_reading_a_new_tick_zero_save_does_not_refresh_weather_twice(self):
        from worldmodel.runtime.s3_layout import decorate

        self.service = SimulationService(decorate_generators=decorate)
        self.addCleanup(self.service.close)
        self.send(op="start", ruleset="m2", active_radius=0)
        height = self.send(op="chunk_surface", coord=[0, 0])["chunk"]["height"][14][22]
        query = {"op": "local_ambient", "positions": [[88, height + 1, 56]]}
        before = self.send(**query)
        with TemporaryDirectory() as root:
            path = str(Path(root, "m2.json"))
            self.send(op="save", path=path)
            self.send(op="load", path=path, active_radius=0)
            self.assertEqual(self.send(**query), before)
