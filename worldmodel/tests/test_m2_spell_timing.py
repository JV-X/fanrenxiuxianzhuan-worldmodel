import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService, serve


POSITION = [127, .875, 63]
REMOTE = [230, .875, 63]


class SpellTimingProtocolTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def request(self, *, ok=True, **request):
        reply = StringIO()
        serve(self.service, StringIO(json.dumps(request)), reply)
        result = json.loads(reply.getvalue())
        self.assertEqual(result["ok"], ok, result.get("error"))
        return result

    def start(self, *, mana=100):
        return self.request(op="start", ruleset="m2", active_radius=0, flat_ground=0, position=POSITION,
                            m2_practice={"realm": 1, "mana": mana}, m2_world={"magic": {}, "player_sense": {}},
                            m2_field={"base_spirit": .1, "sources": [
                                {"kind": "spirit", "position": POSITION, "radius": 8, "strength": .1},
                            ]})["snapshot"]

    def cast(self, source, strength, duration=4, **changes):
        return {"kind": "cast_field", "source_id": source, "channel": "spirit", "position": POSITION,
                "radius": 8, "strength": strength, "duration_ticks": duration} | changes

    def step(self, *actions, ticks=1):
        return self.request(op="step", m2_actions=list(actions), ticks=ticks)["snapshot"]

    def field(self):
        return self.request(op="m2_environment", positions=[POSITION], signals=True)["field"][0]

    def test_pressure_request_in_same_step_only_charges_and_applies_once(self):
        beginning = self.start()
        pressure = {"kind": "exert_spirit_pressure"}
        outcome = self.step(pressure, pressure)
        self.assertEqual(beginning["cultivation"]["mana"] - outcome["cultivation"]["mana"], 6)
        self.assertEqual([result["applied"] for result in outcome["m2_results"]], [True, False])
        self.assertEqual(outcome["m2_results"][1]["mana_spent"], 0)

    def test_same_source_uses_strongest_request_and_one_fee_independent_of_order(self):
        attempts = [self.cast("m2:ward", .3), self.cast("m2:ward", .55), self.cast("m2:ward", .55)]
        for order in (attempts, list(reversed(attempts))):
            with self.subTest(order=order):
                before = self.start()
                after = self.step(*order)
                self.assertAlmostEqual(self.field()["spirit"], .75)
                self.assertEqual(before["cultivation"]["mana"] - after["cultivation"]["mana"], 5.5)
                self.assertEqual(len(after["m2_results"]), 1)
                self.assertEqual(after["m2_results"][0]["mana_spent"], 5.5)
                events = [event for event in after["events"] if event["kind"] == "spell_field"]
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["target"], "m2:ward")
                self.assertEqual(events[0]["strength"], .55)

    def test_overlap_and_reload_remove_only_the_expired_source(self):
        self.start()
        self.assertAlmostEqual(self.field()["spirit"], .2)
        step = self.step(self.cast("m2:early", .6, 3), self.cast("m2:late", .55, 6))
        self.assertEqual(self.field()["spirit"], 1.)
        self.assertEqual(self.field()["signals"]["spirit"]["strength"], 1.)
        self.assertEqual(step["tick"], 1)
        self.request(op="teleport", position=REMOTE)
        self.step(ticks=2)
        with TemporaryDirectory() as root:
            path = str(Path(root, "mid-spell.json"))
            self.request(op="save", path=path)
            loaded = self.request(op="load", path=path, active_radius=0)["snapshot"]
        self.assertEqual(loaded["tick"], 3)
        self.assertFalse(any(event["kind"] == "spell_field" for event in loaded["events"]))
        after_early = self.step()
        self.assertEqual([event["target"] for event in after_early["transients"]], ["m2:late"])
        self.request(op="teleport", position=POSITION)
        self.assertAlmostEqual(self.field()["spirit"], .75)
        rerun = self.step(self.cast("m2:late", 1., 20))
        self.assertFalse(rerun["m2_results"][0]["applied"])
        self.assertEqual(rerun["m2_results"][0]["mana_spent"], 0.)
        self.assertEqual(rerun["events"], [])
        self.assertAlmostEqual(self.field()["spirit"], .75)
        self.step(ticks=2)
        self.assertAlmostEqual(self.field()["spirit"], .2)
        self.assertEqual(self.request(op="snapshot")["snapshot"]["transients"], [])
        self.assertNotIn("temporary_fields", self.request(op="m2_state", domain="magic")["scene"])

    def test_failed_cast_cannot_fall_back_to_a_cheaper_duplicate(self):
        before = self.start(mana=4.)
        after = self.step(self.cast("m2:costly", .3), self.cast("m2:costly", .8))
        self.assertEqual(after["cultivation"], before["cultivation"])
        self.assertEqual(after["events"], [])
        self.assertEqual(len(after["m2_results"]), 1)
        self.assertEqual(after["m2_results"][0]["reason"], "insufficient_mana")
        self.assertAlmostEqual(self.field()["spirit"], .2)

    def test_conflicting_source_geometry_rejects_whole_step(self):
        before = self.start()
        self.request(op="step", m2_actions=[self.cast("m2:wrong", .35),
                                            self.cast("m2:wrong", .5, radius=6)], ok=False)
        after = self.request(op="snapshot")["snapshot"]
        self.assertEqual(before["tick"], after["tick"])
        self.assertEqual(before["cultivation"], after["cultivation"])

    def test_legacy_magic_state_and_cast_json_shapes_still_work(self):
        legacy = {"targets": {}, "recent_tick": None, "recent": []}
        self.request(op="start", ruleset="m2", active_radius=0, flat_ground=0, position=POSITION,
                     m2_practice={"realm": 1, "mana": 100}, m2_world={"magic": legacy},
                     m2_entities=[{"id": "m2:target", "material": "flesh", "static": True, "pos": [123, .875, 63]}])
        with TemporaryDirectory() as root:
            path = str(Path(root, "legacy-magic.json"))
            self.request(op="save", path=path)
            self.request(op="load", path=path, active_radius=0)
        self.assertEqual(self.request(op="m2_state", domain="magic")["scene"], legacy)
        cast = {"kind": "cast", "spell": "water", "target": "m2:target", "strength": .5}
        result, = self.step(cast)["m2_results"]
        self.assertTrue(result["applied"])
        self.assertEqual(result["mana_spent"], 4.)
