import json
import unittest

from worldmodel.schema.cultivation_ledger import CultivationEvent, CultivationLedger


def event(event_id, kind, identity="m2:herb", **fields):
    return {"event_id": event_id, "kind": kind, "identity": identity, **fields}


class ConsumeItemTests(unittest.TestCase):
    def setUp(self):
        self.ledger = CultivationLedger()
        self.spawn = event("spawn", "spawn_item", region=(0, 0))
        self.consume = event("use", "consume_item")

    def record(self, tick, *events):
        self.ledger.commit(tick, self.ledger.prepare(tick, list(events)))

    def test_consumed_item_preserves_last_location_and_previous_holder_after_reload(self):
        self.record(1, self.spawn,
                    event("actor", "spawn_creature", "m2:actor", region=(0, 0)),
                    event("take", "transfer_item", holder="m2:actor"))
        self.record(2, event("walk", "move_creature", "m2:actor", region=(2, -1)))
        self.record(3, event("enter", "move_creature", "m2:actor", region=(3, -1)),
                    self.consume,
                    event("leave", "move_creature", "m2:actor", region=(4, -1)))
        self.record(4, event("continue", "move_creature", "m2:actor", region=(5, -1)))
        reloaded = CultivationLedger.from_data(json.loads(json.dumps(self.ledger.to_data())), 4)

        for ledger in (self.ledger, reloaded):
            self.assertEqual(ledger.inspect("m2:herb", 2),
                             {"kind": "item", "region": (2, -1), "holder": "m2:actor"})
            for tick in (3, 4):
                self.assertEqual(ledger.inspect("m2:herb", tick),
                                 {"kind": "item", "region": (3, -1), "holder": None,
                                  "consumed": True})

    def test_consumed_item_rejects_new_use_transfer_and_registration(self):
        self.record(1, self.spawn, self.consume)
        for invalid in (
            event("use-again", "consume_item"),
            event("drop", "transfer_item", region=(0, 0)),
            event("spawn-again", "spawn_item", region=(0, 0)),
        ):
            with self.subTest(kind=invalid["kind"]), self.assertRaises(ValueError):
                self.record(2, invalid)

    def test_consumption_requires_an_existing_item(self):
        self.record(1, event("actor", "spawn_creature", "m2:actor", region=(0, 0)),
                    event("mark", "milestone", "m2:mark", region=(0, 0)))
        for identity in ("m2:missing", "m2:actor", "m2:mark"):
            with self.subTest(identity=identity), self.assertRaisesRegex(ValueError, "唯一物品"):
                self.record(2, event("use", "consume_item", identity))

    def test_same_event_id_is_idempotent_and_conflicting_content_rejected(self):
        self.record(1, self.spawn, self.consume, self.consume)
        self.record(2, self.consume)
        self.assertEqual(self.ledger.to_data(), [[1, self.spawn], [1, self.consume]])
        with self.assertRaisesRegex(ValueError, "已用于不同内容"):
            self.record(3, event("use", "consume_item", "m2:other"))

    def test_consumption_accepts_only_event_id_kind_and_identity(self):
        self.assertEqual(CultivationEvent.parse(self.consume).to_dict(), self.consume)
        for field in ({"region": (0, 0)}, {"holder": "m2:actor"}):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "字段不匹配"):
                CultivationEvent.parse({**self.consume, **field})
