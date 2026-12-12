from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService, serve


class RetreatTests(unittest.TestCase):
    PLACE = [5123, .875, -4213]
    AWAY = [5620, .875, -4213]
    ID = "m2:cave-npc"

    def request(self, service, *, op, ok=True, **payload):
        response = StringIO()
        serve(service, StringIO(json.dumps({"op": op, **payload})), response)
        result = json.loads(response.getvalue())
        if ok:
            self.assertTrue(result["ok"], result)
        return result

    def start(self, service, creatures, *, field=None, player=None, resources=None):
        scene = {"ecology": {"creatures": creatures}}
        if resources is not None:
            scene["resources"] = resources
        return self.request(service, op="start", seed=(14 << 59) | 335, ruleset="m2", flat_ground=0,
                            position=self.PLACE, active_radius=0, m2_world=scene,
                            m2_field=field or {"base_spirit": 1}, m2_practice=player or {})["snapshot"]

    def step(self, service, *actions, **options):
        return self.request(service, op="step", m2_actions=list(actions), **options)["snapshot"]

    def creatures(self, service):
        reply = self.request(service, op="m2_state", domain="ecology")
        return {row["id"]: row for row in reply["scene"]["creatures"]}

    def test_retreat_completes_once_in_active_offscreen_and_split_worlds(self):
        outputs = []
        for path in ("active", "offscreen", "split"):
            with self.subTest(path=path), TemporaryDirectory() as directory:
                service = SimulationService()
                self.addCleanup(service.close)
                start = self.start(service, [{"id": self.ID, "position": self.PLACE, "realm": 1,
                                              "mana": 60, "retreat_progress": .9995}])
                home = start["current_chunk"]
                retreat = {"kind": "set_retreat", "actor": self.ID, "enabled": True}
                promotion = {"kind": "breakthrough", "actor": self.ID, "realm": 2}
                self.assertTrue(self.step(service, retreat)["m2_results"][0]["applied"])
                if path != "active":
                    self.request(service, op="teleport", position=self.AWAY)
                early = self.step(service, promotion, ticks=2)
                self.assertEqual(home in early["active_chunks"], path == "active")
                self.assertEqual(early["m2_results"][0]["reason"], "requirements_not_met")
                before = self.creatures(service)[self.ID]
                self.assertAlmostEqual(before["retreat_progress"], .9995 + 2 / 7200, places=12)
                if path == "split":
                    self.request(service, op="teleport", position=self.PLACE)
                    self.request(service, op="teleport", position=self.AWAY)
                    file = str(Path(directory, "retreat.json"))
                    self.request(service, op="save", path=file)
                    self.request(service, op="load", path=file, active_radius=0)
                self.step(service, ticks=2)
                promoted = self.step(service, promotion, promotion)
                applied, repeated = promoted["m2_results"]
                self.assertTrue(applied["applied"])
                self.assertFalse(repeated["applied"])
                self.assertEqual(repeated["reason"], "already_recorded")
                result = self.creatures(service)[self.ID]
                self.assertAlmostEqual(result["mana"], 10 + 5 / 6, places=12)
                self.assertEqual((result["realm"], result["retreat_progress"]), (2, 0))
                milestone = self.request(service, op="m2_identity", identity="m2:retreat-breakthrough:cave-npc:2")["state"]
                self.assertEqual(milestone, {"kind": "milestone", "tick": promoted["tick"], "region": home})
                outputs.append((result["position"], result["mana"], result["retreat_progress"], milestone))
        self.assertEqual(len(outputs), 3)
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0], outputs[2])

    def test_retreat_breathing_shares_one_supply_with_player(self):
        service = SimulationService()
        self.addCleanup(service.close)
        fellow = "m2:fellow"
        self.start(service, [
            {"id": self.ID, "position": self.PLACE, "realm": 1},
            {"id": fellow, "position": [5124, .875, -4214], "realm": 1},
        ], player={"realm": 1})
        self.step(service, *({"kind": "set_retreat", "actor": actor, "enabled": True} for actor in (self.ID, fellow)))
        snapshot = self.step(service, meditate=True)
        npcs = self.creatures(service)
        amounts = [snapshot["cultivation"]["mana"], npcs[self.ID]["mana"], npcs[fellow]["mana"]]
        for amount in amounts:
            self.assertAlmostEqual(amount, 1 / 18, places=12)
        self.assertAlmostEqual(sum(amounts), 1 / 6, places=12)

    def test_retreat_and_player_share_supply_with_a_growing_herb(self):
        service = SimulationService()
        self.addCleanup(service.close)
        herb = "m2:retreat-herb"
        self.start(service, [{"id": self.ID, "position": self.PLACE, "realm": 1}], player={"realm": 1},
                   resources={"plants": {herb: {"position": [5122, .875, -4214], "growth_ticks": 1}}})
        self.step(service, {"kind": "set_retreat", "actor": self.ID, "enabled": True})
        with TemporaryDirectory() as directory:
            path = Path(directory, "garden.json")
            self.request(service, op="save", path=str(path))
            config = json.loads(path.read_text())
            world = config["world"]
            world["day_ticks"] = 4
            chunk, = world["chunks"]
            chunk.update(base_temp=16, base_humidity=.8, soil_wetness=.8)
            path.write_text(json.dumps(config))
            self.request(service, op="load", path=str(path), active_radius=0)

        def progress():
            state = self.request(service, op="m2_state", domain="resources")["scene"]
            return state["plants"][herb]["progress"]

        before = progress()
        settled = self.step(service, meditate=True)
        mature = progress() - before
        player = settled["cultivation"]["mana"]
        cultivator = self.creatures(service)[self.ID]["mana"]
        self.assertGreater(mature, 0)
        self.assertEqual(player, cultivator)
        self.assertAlmostEqual(6 * (player + cultivator) + mature, 1, places=12)

    def test_poison_interrupts_and_zero_spirit_pauses_retreat(self):
        service = SimulationService()
        self.addCleanup(service.close)
        hurt, dry = "m2:hurt", "m2:dry"
        near, far = [5125, .875, -4213], [5151, .875, -4213]
        self.start(service, [
            {"id": hurt, "position": near, "realm": 1, "poison": .2, "mana": 75},
            {"id": dry, "position": far, "realm": 1, "mana": 75},
        ], field={"base_spirit": 0, "sources": [{"kind": "spirit", "position": near, "radius": 5, "strength": 1}]})
        self.step(service, *({"kind": "set_retreat", "actor": actor, "enabled": True} for actor in (hurt, dry)))
        before = self.creatures(service)
        self.request(service, op="teleport", position=self.AWAY)
        self.step(service, ticks=3)
        after = self.creatures(service)
        self.assertLess(after[hurt]["health"], before[hurt]["health"])
        self.assertFalse(after[hurt]["retreating"])
        self.assertTrue(after[dry]["retreating"])
        self.assertEqual([after[actor]["retreat_progress"] for actor in (hurt, dry)], [0, 0])
        self.assertEqual([after[actor]["mana"] for actor in (hurt, dry)], [75, 75])

    def test_npc_nascent_soul_breakthrough_emits_one_omen(self):
        service = SimulationService()
        self.addCleanup(service.close)
        self.start(service, [{"id": self.ID, "position": self.PLACE, "realm": 3, "mana": 302,
                              "retreat_progress": 1, "retreating": True}])
        promotion = {"kind": "breakthrough", "actor": self.ID, "realm": 4}
        promoted = self.step(service, promotion, promotion)
        first, repeat = promoted["m2_results"]
        self.assertEqual(first["realm"], 4)
        self.assertEqual(repeat["reason"], "already_recorded")
        omens = [event for event in promoted["events"] if event["kind"] == "nascent_soul_omen"]
        self.assertEqual([(event["source"], event["target"], event["position"]) for event in omens],
                         [(self.ID, first["event_id"], self.PLACE)])
