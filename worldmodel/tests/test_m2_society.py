import json
import unittest

from worldmodel.runtime.service import SimulationService
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.units import chunk_at
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim import m2_society
from worldmodel.sim.m2_society import Society, validate_action


class SocietyTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(1), flat_ground=0)
        self.world.tick = 1
        self.world.cultivation_practice = CultivationPractice()
        self.ledger = CultivationLedger()
        self.society = Society.from_dict({})
        self.player = self.add_entity("player", (384, 1, 128), kind="player")

    def add_entity(self, identity, position, **values):
        entity = Entity(identity, "rock", position, **values)
        self.world.add(entity)
        return entity

    def configure(self, **data):
        self.society = Society.from_dict(data)

    def act(self, kind, **fields):
        return self.society.apply(self.world, self.ledger, {"kind": kind, **fields})

    def advance(self, tick):
        self.world.tick = tick
        return self.society.advance(self.world, self.ledger)

    def world_record(self, kind, entity):
        tick = self.world.tick
        event = {"event_id": f"{kind}:{entity.id}", "kind": kind, "identity": entity.id}
        if kind == "spawn_creature":
            event["region"] = chunk_at(entity.pos[0], entity.pos[2])
        self.ledger.commit(tick, self.ledger.prepare(tick, [event]))

    def test_mortal_stays_at_the_foot_and_maximum_reaches_eighty_one(self):
        self.player.pos = (6272, 1, 1152)
        self.assertTrue(self.act("city_reside", layer=0)["accepted"])
        self.assertFalse(self.act("city_reside", layer=1)["accepted"])
        self.assertFalse(self.society.check_flight(self.world, self.ledger)["accepted"])
        for realm, maximum in ((1, 20), (2, 40), (3, 60), (4, 81)):
            with self.subTest(realm=realm):
                self.world.cultivation_practice = CultivationPractice(realm, 1)
                self.assertTrue(self.act("city_reside", layer=maximum)["accepted"])
                self.assertTrue(self.society.check_flight(self.world, self.ledger)["accepted"])
                if maximum < 81:
                    self.assertFalse(self.act("city_reside", layer=maximum + 1)["accepted"])
        with self.assertRaises(ValueError):
            self.act("city_reside", layer=82)

    def test_market_checks_trader_identity_and_stops_at_boundary(self):
        self.assertFalse(self.act("market_trade")["accepted"])
        self.configure(actors={"player": {"trader": True}})
        self.assertTrue(self.act("market_trade")["accepted"])
        self.world.cultivation_practice = CultivationPractice(2, 10)
        self.assertFalse(self.society.check_flight(self.world, self.ledger)["accepted"])
        self.player.pos = (700, 1, 128)
        self.assertTrue(self.act("market_trade")["accepted"])
        self.assertTrue(self.society.check_flight(self.world, self.ledger)["accepted"])

    def test_market_offense_requires_sight_and_penalty_is_once_per_visit(self):
        self.configure(actors={"guard": {"faction": "market", "enforces": ["tainan_market"]}})
        guard = self.add_entity("guard", (396, 1, 128))
        wall = self.add_entity("wall", (390, 1, 128), half=(1, 2, 2), static=True)
        no_evidence = self.act("market_trade")
        self.assertFalse(no_evidence["accepted"])
        self.assertNotIn("case", no_evidence)
        del self.world.entities[wall.id]
        first = self.act("market_trade")["case"]
        self.assertEqual(first["reporter"], "guard")
        self.assertEqual(first["count"], 1)
        self.assertEqual(self.ledger.inspect(first["event_id"], 1)["kind"], "milestone")
        self.world.tick = 2
        again = self.act("market_trade")
        self.assertEqual(again["case"], first)
        self.assertFalse(again["new_case"])
        self.player.pos = (700, 1, 128)
        self.advance(3)
        self.player.pos = (384, 1, 128)
        self.world.tick = 4
        second = self.act("market_trade")["case"]
        self.assertEqual(second["count"], 2)
        self.assertNotEqual(second["event_id"], first["event_id"])
        self.assertEqual(self.society.to_dict()["state"]["pursuits"][guard.id]["player"]["position"], [384, 1, 128])

    def test_flight_preflight_is_pure_and_crossing_the_border_triggers_a_single_case(self):
        self.configure(actors={"guard": {"enforces": ["tainan_market"]}})
        self.add_entity("guard", (396, 1, 128))
        self.player.pos = (700, 1, 128)
        self.assertIsNone(self.society.flight_restriction(self.world))
        self.player.pos = (384, 1, 128)
        decision = self.society.flight_restriction(self.world)
        self.assertEqual(decision, ("tainan_market", "market_flight_restricted"))
        self.assertEqual(self.ledger.to_data(), [])
        self.player.stance = "flying"
        events = self.advance(1)
        self.assertEqual([event["kind"] for event in events], ["law_penalty"])
        self.assertEqual(self.player.stance, "airborne")
        self.assertEqual(self.advance(2), [])
        self.assertEqual(self.ledger.inspect(events[0]["event_id"], 2)["tick"], 1)

    def test_unlisted_character_loses_flight_when_crossing_the_market_boundary(self):
        service = SimulationService()
        self.addCleanup(service.close)
        service.handle({"op": "start", "ruleset": "m2", "active_radius": 0, "flat_ground": 0,
                        "position": [320, 1, 126], "m2_world": {"society": {}}, "m2_entities": [
                            {"id": "m2:guest", "kind": "character", "material": "flesh", "pos": [329.8, 8, 126]},
                        ]})
        arrival = service.handle({"op": "step", "actions": [
            {"kind": "waypoint", "target": "m2:guest", "vector": [1, 0, 0], "amount": 55},
        ]})
        guest = next(entity for entity in arrival["entities"] if entity["id"] == "m2:guest")
        self.assertGreater(guest["pos"][0], 332)
        self.assertEqual(guest["stance"], "airborne")
        following = service.handle({"op": "step"})
        guest = next(entity for entity in following["entities"] if entity["id"] == "m2:guest")
        self.assertNotEqual(guest["stance"], "flying")

    def test_flying_equipment_is_exempt_from_city_flight_law(self):
        self.configure(actors={"m2:sword": {"faction": "market"}})
        sword = self.add_entity("m2:sword", (6272, 8, 1152), kind="flying_sword", stance="flying")
        self.assertIsNone(self.society.flight_restriction(self.world, sword.id))
        self.assertEqual(self.advance(1), [])
        self.assertEqual(sword.stance, "flying")
        self.assertEqual(self.ledger.to_data(), [])

    def test_hostile_witness_relay_is_scoped_and_death_ends_pursuit(self):
        self.configure(actors={
            "scout": {"faction": "tiannan"}, "ally": {"faction": "tiannan"},
            "player": {"faction": "mulan"}, "neutral": {"faction": "market"},
        })
        scout = self.add_entity("scout", (390, 1, 128))
        self.add_entity("ally", (390, 1, 130))
        self.add_entity("neutral", (390, 1, 132))
        seen = self.act("report_hostility", witness=scout.id, target="player")
        self.assertTrue(seen["accepted"])
        self.assertEqual(self.society.relation("tiannan", "mulan"), -1)
        self.assertEqual(self.society.relation("mulan", "tiannan"), -1)
        self.assertEqual(self.society.relation("market", "mulan"), 0)
        pursuits = self.society.to_dict()["state"]["pursuits"]
        self.assertEqual(set(pursuits), {"scout", "ally"})
        self.assertEqual(pursuits["ally"]["player"]["position"], [384, 1, 128])
        self.player.pos = (500, 1, 128)
        self.assertFalse(self.act("report_hostility", witness=scout.id, target="player")["accepted"])
        self.assertEqual(self.society.to_dict()["state"]["pursuits"], pursuits)
        scout.health = 0
        self.advance(2)
        self.assertNotIn("scout", self.society.to_dict()["state"]["pursuits"])

    def test_city_ward_passes_enforcement_evidence_through_an_obstruction(self):
        self.configure(actors={"guard": {"enforces": ["tianxing_city"]}, "visitor": {"faction": "market"}})
        self.player.pos = (6272, 1, 1152)
        self.add_entity("guard", (6284, 1, 1152))
        self.add_entity("visitor", (6283, 1, 1152))
        self.add_entity("wall", (6278, 1, 1152), half=(1, 2, 2), static=True)
        case = self.act("city_reside", layer=1)["case"]
        self.assertEqual(case["reporter"], "m2:tianxing-ward")
        pursuits = self.society.to_dict()["state"]["pursuits"]
        self.assertEqual(set(pursuits), {"guard"})
        self.assertEqual(pursuits["guard"]["player"]["position"], [6272, 1, 1152])

    def test_event_windows_are_half_open_replay_safe_and_preserve_admission(self):
        self.configure(windows={"blood_trial": {"opens": 2, "closes": 5, "period": 10},
                                "xutian": {"opens": 3, "closes": 6, "period": 12}})
        self.player.pos = (896, 1, 552)
        self.assertFalse(self.act("enter_event", event="blood_trial")["accepted"])
        self.assertEqual([event['kind'] for event in self.advance(2)], ["blood_trial_open"])
        admission = self.act("enter_event", event="blood_trial")
        self.assertTrue(admission["accepted"])
        self.assertFalse(self.act("enter_event", event="blood_trial")["new_admission"])
        self.assertEqual(self.advance(2), [])
        self.assertEqual([event["kind"] for event in self.advance(3)], ["xutian_appearance"])
        self.assertFalse(self.act("enter_event", event="xutian")["accepted"])
        self.player.pos = (6144, -30, 2248)
        self.assertFalse(self.act("enter_event", event="xutian")["accepted"])
        self.player.pos = (6144, 1, 2248)
        xutian = self.act("enter_event", event="xutian")
        self.assertTrue(xutian["accepted"])
        self.society = Society.from_dict(json.loads(json.dumps(self.society.to_dict())))
        self.ledger = CultivationLedger.from_data(self.ledger.to_data(), self.world.tick)
        self.assertEqual(self.advance(3), [])
        self.assertEqual([event["kind"] for event in self.advance(5)], ["blood_trial_close"])
        self.assertEqual([event["kind"] for event in self.advance(6)], ["xutian_close"])
        self.assertFalse(self.act("enter_event", event="xutian")["accepted"])
        self.assertEqual(self.ledger.inspect(xutian["event_id"], 6)["tick"], 3)
        self.assertEqual([event["kind"] for event in self.advance(12)], ["blood_trial_open"])

    def test_war_does_not_resolve_before_border_contact(self):
        attacker = self.add_entity("m2:demonic-vanguard", (1810, 1, 896))
        self.add_entity("m2:seven-sects-guard", (1920, 1, 896))
        self.assertEqual(self.advance(1), [])
        attacker.health = 0
        self.assertEqual(self.advance(2), [])
        self.assertIsNone(self.ledger.inspect("m2:demonic-invasion-resolved", 2))

    def test_alliance_override_prevents_an_invasion(self):
        self.configure(relations=[["seven_sects", "demonic_path", .75]])
        self.add_entity("m2:demonic-vanguard", (1924, 1, 896))
        self.add_entity("m2:seven-sects-guard", (1920, 1, 896))
        self.assertEqual(self.advance(1), [])
        self.assertEqual(self.society.relation("demonic_path", "seven_sects"), .75)

    def test_stale_registration_does_not_make_an_old_corpse_enter_battle(self):
        attacker = self.add_entity("m2:demonic-vanguard", (1810, 1, 896))
        self.add_entity("m2:seven-sects-guard", (1920, 1, 896))
        self.world_record("spawn_creature", attacker)
        self.assertEqual(self.advance(1), [])
        attacker.health = 0
        self.assertEqual(self.advance(2), [])
        attacker.pos = (1924, 1, 896)
        self.assertEqual(self.advance(3), [])

    def test_invasion_changes_border_control_after_the_defender_falls(self):
        self.add_entity("m2:demonic-vanguard", (1924, 1, 896))
        defender = self.add_entity("m2:seven-sects-guard", (1920, 1, 896))
        self.assertEqual([e["kind"] for e in self.advance(1)], ["demonic_invasion_contact"])
        defender.health = 0
        resolved = self.advance(2)
        self.assertEqual([e["kind"] for e in resolved], ["demonic_defender_fallen", "demonic_invasion_resolved"])
        self.assertEqual(resolved[-1]["controller"], "demonic_path")

    def test_same_step_deaths_precede_the_one_huanglong_report(self):
        vanguard = self.add_entity("m2:mulan-vanguard", (3320, 1, 2560))
        eye = self.add_entity("m2:qianyin-array-eye", (3328, 1, 2560))
        for entity in (vanguard, eye):
            self.world_record("spawn_creature", entity)
        start = self.advance(1)
        self.assertEqual([event["kind"] for event in start], ["huanglong_vanguard_entered"])
        self.world.tick = 2
        for entity in (vanguard, eye):
            self.world_record("kill_creature", entity)
            del self.world.entities[entity.id]
        resolved = self.advance(2)
        self.assertEqual([event["kind"] for event in resolved],
                         ["huanglong_eye_destroyed", "huanglong_vanguard_fallen", "huanglong_battle_resolved"])
        self.assertEqual(len({event["event_id"] for event in resolved}), 3)
        self.assertEqual(resolved[-1]["controller"], "tiannan")
        self.assertTrue(resolved[-1]["array_breached"])
        self.assertEqual(self.ledger.inspect("m2:huanglong-battle-resolved", 2)["tick"], 2)
        self.society = Society.from_dict(json.loads(json.dumps(self.society.to_dict())))
        self.assertEqual(self.advance(3), [])

    def test_public_actions_cannot_forge_evidence_or_set_a_result(self):
        for action in ({"kind": "report_hostility", "witness": "scout", "target": "player", "position": [1, 1, 1]},
                       {"kind": "set_battle_result", "event": "huanglong"},
                       {"kind": "enter_event", "event": "huanglong"}):
            with self.subTest(action=action), self.assertRaises(ValueError):
                validate_action(action)

    def test_raw_ledger_validation_can_identify_reserved_milestones(self):
        for identity in ("m2:blood-trial-open:0", "m2:xutian-close:3", "m2:xutian-admission:1:player",
                         "m2:law:tainan_market:market_flight_restricted:player:1", "m2:huanglong-battle-resolved",
                         "m2:huanglong-eye-destroyed", "m2:demonic-invasion-contact"):
            self.assertTrue(m2_society.owned_identity(identity), identity)
        self.assertFalse(m2_society.owned_identity("m2:mulan-vanguard"))
        self.assertFalse(m2_society.owned_identity("m2:fish"))
