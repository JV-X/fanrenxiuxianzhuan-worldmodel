import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService, serve


def event(event_id, kind, identity, **payload):
    if "holder" in payload:
        payload["holder"] = "m2:" + payload["holder"]
    return dict(event_id=event_id, kind=kind, identity="m2:" + identity, **payload)


class CultivationLedgerProtocolTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)
        self.request(op="start", ruleset="m2", flat_ground=0, active_radius=0)

    def request(self, **request):
        reply = StringIO()
        serve(self.service, StringIO(json.dumps(request)), reply)
        return json.loads(reply.getvalue())

    def send(self, **request):
        reply = self.request(**request)
        self.assertTrue(reply["ok"], reply.get("error"))
        return reply

    def advance(self, *events, ticks=1):
        return self.send(op="step", m2_events=list(events), ticks=ticks)["snapshot"]["tick"]

    def identity(self, name, **query):
        return self.send(op="m2_identity", identity="m2:" + name, **query)["state"]

    def seed_hunt(self):
        self.advance(event("e1", "spawn_creature", "mo-jiao", region=[0, 0]),
                     event("e2", "spawn_item", "tripod", region=[0, 0]),
                     event("e3", "transfer_item", "tripod", holder="mo-jiao"))

    def test_living_carrier_then_offscreen_death_preserves_history_through_save(self):
        self.seed_hunt()
        migrated_at = self.advance(event("e4", "move_creature", "mo-jiao", region=[2, -1]))
        self.assertEqual(self.identity("tripod"),
                         {"kind": "item", "region": [2, -1], "holder": "m2:mo-jiao"})
        death_at = self.advance(event("e5", "kill_creature", "mo-jiao"))
        self.assertEqual(self.identity("mo-jiao"),
                         {"kind": "creature", "region": [2, -1], "alive": False})
        self.assertEqual(self.identity("tripod"), {"kind": "item", "region": [2, -1], "holder": None})
        self.assertEqual(self.identity("tripod", at_tick=migrated_at)["holder"], "m2:mo-jiao")
        self.assertEqual(self.identity("tripod", at_tick=1)["region"], [0, 0])
        self.assertIsNone(self.identity("tripod", at_tick=0))
        self.assertFalse(self.request(op="m2_identity", identity="m2:tripod", at_tick=death_at + 1)["ok"])
        with TemporaryDirectory() as root:
            path = str(Path(root, "world.json"))
            self.send(op="save", path=path)
            self.send(op="start", active_radius=0, flat_ground=0)
            self.assertFalse(self.request(op="m2_identity", identity="m2:mo-jiao")["ok"])
            self.send(op="load", path=path, active_radius=0)
            self.send(op="teleport", position=[260, 1, -71], active_radius=0)
            self.assertEqual(self.identity("tripod"), {"kind": "item", "region": [2, -1], "holder": None})
            self.assertFalse(self.identity("mo-jiao")["alive"])
            self.assertEqual(self.identity("mo-jiao", at_tick=migrated_at)["region"], [2, -1])
            self.assertFalse(self.request(op="step", m2_events=[
                event("e6", "spawn_creature", "mo-jiao", region=[0, 0]),
            ])["ok"])

    def test_invalid_second_event_rolls_back_first_and_does_not_advance_world(self):
        self.seed_hunt()
        snapshot = self.send(op="snapshot")["snapshot"]
        failed = self.request(op="step", m2_events=[
            event("walk", "move_creature", "mo-jiao", region=[2, -1]),
            event("give", "transfer_item", "tripod", holder="missing"),
        ])
        self.assertFalse(failed["ok"])
        self.assertEqual(self.send(op="snapshot")["snapshot"], snapshot)
        self.assertEqual(self.identity("mo-jiao")["region"], [0, 0])
        self.advance(event("walk", "move_creature", "mo-jiao", region=[3, 0]))
        self.assertEqual(self.identity("tripod")["region"], [3, 0])

    def test_retry_is_idempotent_even_after_a_later_death(self):
        self.seed_hunt()
        move = event("move", "move_creature", "mo-jiao", region=[2, -1])
        self.advance(move)
        self.advance(event("death", "kill_creature", "mo-jiao"))
        self.advance(move)
        self.assertEqual(self.identity("mo-jiao")["alive"], False)
        self.assertFalse(self.request(op="step", m2_events=[dict(move, region=[2, 0])])["ok"])
        self.assertFalse(self.request(op="step", m2_events=[
            event("move-after-death", "move_creature", "mo-jiao", region=[2, 0]),
        ])["ok"])

    def test_unique_item_cannot_transfer_to_another_chunk(self):
        self.seed_hunt()
        self.advance(event("rival", "spawn_creature", "cultivator", region=[3, 0]))
        self.assertFalse(self.request(op="step", m2_events=[
            event("transfer", "transfer_item", "tripod", holder="cultivator"),
        ])["ok"])
        self.advance(event("rival-moves", "move_creature", "cultivator", region=[0, 0]),
                     event("transfer", "transfer_item", "tripod", holder="cultivator"))
        self.assertEqual(self.identity("tripod")["holder"], "m2:cultivator")

    def test_milestone_is_permanent_and_cannot_be_reissued_with_new_id(self):
        mark = event("m1", "milestone", "huanglong-breached", region=[3, 0])
        first = self.advance(mark, ticks=3) - 2
        self.advance(mark)
        self.assertFalse(self.request(op="step", m2_events=[dict(mark, event_id="m2")])["ok"])
        self.assertEqual(self.identity("huanglong-breached"),
                         {"kind": "milestone", "region": [3, 0], "tick": first})

    def test_old_save_retains_original_protocol_and_rejects_cultivation_events(self):
        original = self.send(op="start", flat_ground=0, active_radius=0)["snapshot"]
        with TemporaryDirectory() as root:
            path = Path(root, "m1.json")
            self.send(op="save", path=str(path))
            old = json.loads(path.read_text())
            self.assertNotIn("cultivation", old["records"])
            self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0)
            restored = self.send(op="load", path=str(path), active_radius=0)["snapshot"]
            self.assertEqual(restored, original)
            self.assertFalse(self.request(op="step", m2_events=[
                event("e1", "spawn_creature", "mo-jiao", region=[0, 0]),
            ])["ok"])
            self.assertEqual(self.send(op="snapshot")["snapshot"]["tick"], 0)

    def test_load_rejects_a_cultivation_event_from_a_future_tick(self):
        self.seed_hunt()
        with TemporaryDirectory() as root:
            path = Path(root, "m2.json")
            self.send(op="save", path=str(path))
            saved = json.loads(path.read_text())
            saved["records"]["cultivation"][-1][0] = 20
            path.write_text(json.dumps(saved))
            self.assertFalse(self.request(op="load", path=str(path), active_radius=0)["ok"])
            self.assertEqual(self.identity("tripod")["holder"], "m2:mo-jiao")

    def test_ten_minute_identity_timeline_agrees_across_three_visit_patterns(self):
        origin = [64, 1, 64]
        destination = [192, 1, 64]
        distant = [704, 1, 64]

        def run(pattern):
            self.send(op="start", seed=752, ruleset="m2", flat_ground=0,
                      active_radius=0, position=origin)
            self.seed_hunt()
            tick = 1

            def advance_to(target, *events):
                nonlocal tick
                goal = target - 1 if events else target
                while tick < goal:
                    tick = self.advance(ticks=min(goal - tick, 240))
                if events:
                    tick = self.advance(*events)

            if pattern != "stay":
                self.send(op="teleport", position=distant)
            advance_to(3601, event("cross", "move_creature", "mo-jiao", region=[1, 0]))
            if pattern == "stay":
                self.send(op="teleport", position=destination)
            advance_to(7201)
            if pattern == "split":
                self.assertEqual(self.send(op="teleport", position=destination)
                                 ["snapshot"]["current_chunk"], [1, 0])
                self.assertEqual(self.identity("tripod")["holder"], "m2:mo-jiao")
                self.send(op="teleport", position=distant)
            advance_to(10801, event("death", "kill_creature", "mo-jiao"))
            advance_to(14401)
            self.assertEqual(self.send(op="teleport", position=destination)
                             ["snapshot"]["current_chunk"], [1, 0])
            return [self.identity(name, at_tick=when) for when in (1, 7201, 14401)
                    for name in ("mo-jiao", "tripod")]

        expected = [
            {"kind": "creature", "region": [0, 0], "alive": True},
            {"kind": "item", "region": [0, 0], "holder": "m2:mo-jiao"},
            {"kind": "creature", "region": [1, 0], "alive": True},
            {"kind": "item", "region": [1, 0], "holder": "m2:mo-jiao"},
            {"kind": "creature", "region": [1, 0], "alive": False},
            {"kind": "item", "region": [1, 0], "holder": None},
        ]
        for pattern in ("stay", "away", "split"):
            with self.subTest(pattern=pattern):
                self.assertEqual(run(pattern), expected)

    def test_m2_save_distinguishes_cultivation_state_from_older_versions(self):
        self.seed_hunt()
        with TemporaryDirectory() as root:
            path = Path(root, "m2.json")
            self.send(op="save", path=str(path))
            saved = json.loads(path.read_text())
            self.assertEqual(saved["save_version"], 3)
            saved["save_version"] = 1
            path.write_text(json.dumps(saved))
            self.assertFalse(self.request(op="load", path=str(path), active_radius=0)["ok"])
            saved["save_version"] = 3
            del saved["records"]["cultivation"]
            path.write_text(json.dumps(saved))
            self.assertFalse(self.request(op="load", path=str(path), active_radius=0)["ok"])

    def test_m1_entity_key_cannot_be_registered_in_the_m2_namespace(self):
        rogue = dict(event("e1", "spawn_creature", "decoy", region=[2, -1]), identity="player")
        self.assertFalse(self.request(op="step", m2_events=[rogue])["ok"])
        self.assertEqual(self.send(op="snapshot")["snapshot"]["player"]["id"], "player")

    def test_restoring_actual_m1_offscreen_chunk_does_not_replay_m2_identity_events(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0)
        self.send(op="step", actions=[{"kind": "weather", "region": [0, 0], "vector": [.5, 0, 0]}],
                  m2_events=[event("e1", "spawn_creature", "mo-jiao", region=[0, 0]),
                             event("e2", "spawn_item", "tripod", region=[0, 0]),
                             event("e3", "transfer_item", "tripod", holder="mo-jiao")])
        self.send(op="teleport", position=[900, 1, 64])
        with TemporaryDirectory() as root:
            path = Path(root, "offscreen.json")
            self.send(op="save", path=str(path))
            self.assertIn([0, 0], [coord for coord, _ in json.loads(path.read_text())["records"]["offscreen"]])
        self.advance(event("e4", "move_creature", "mo-jiao", region=[1, 0]),
                     event("e5", "kill_creature", "mo-jiao"))
        self.send(op="teleport", position=[64, 1, 64])
        self.assertEqual(self.identity("tripod"), {"kind": "item", "region": [1, 0], "holder": None})
        self.assertEqual(self.identity("tripod", at_tick=1)["holder"], "m2:mo-jiao")
