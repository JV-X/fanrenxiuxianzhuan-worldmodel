"""验证破阵事件通过真实服务持久落账。"""

import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService, serve


class HistoryBoundaryTests(unittest.TestCase):
    def setUp(self):
        def rejecting_physics(world, context):
            raise ValueError("测试用物理后端拒绝本步")

        service = SimulationService(backends={"B": {"rejecting_physics": rejecting_physics}})
        self.addCleanup(service.close)

        def request(op, ok=True, **payload):
            reply = StringIO()
            serve(service, StringIO(json.dumps({"op": op, **payload})), reply)
            data = json.loads(reply.getvalue())
            self.assertEqual(data["ok"], ok, data)
            return data

        self.request = request

    def test_formation_break_is_append_only_across_repair_and_reload(self):
        request = self.request
        position, away, region = [292, .875, 98], [-300, .875, 123], [2, 0]
        ward, stone = "m2:history-ward", "m2:history-stone"
        request("start", ruleset="m2", active_radius=0, flat_ground=0, position=position,
                m2_world={"relics": {"items": {stone: {"kind": "spirit_stone"}}, "formations": {ward: {
                    "position": position, "half": [1, 1, 1], "channels": {}, "energy": 8, "feedback": .5,
                }}}})
        request("step", m2_events=[
            {"kind": "spawn_creature", "identity": "m2:player", "event_id": "born", "region": region},
            {"kind": "spawn_item", "identity": stone, "event_id": "stone", "region": region},
            {"kind": "transfer_item", "identity": stone, "event_id": "pocket", "holder": "m2:player"},
        ])
        breaking = {"kind": "break_formation", "actor": "m2:player", "formation": ward}
        broken = request("step", m2_actions=[breaking, breaking])["snapshot"]
        first, repeated = broken["m2_results"]
        self.assertEqual(first["event_id"], f"relic:break:{ward}:0")
        self.assertEqual(first["feedback"], 4.)
        self.assertFalse(repeated["applied"])
        identity = f"m2:{first['event_id']}"
        mark = {"kind": "milestone", "tick": broken["tick"], "region": region}
        self.assertEqual(request("m2_identity", identity=identity)["state"], mark)
        self.assertIsNone(request("m2_identity", identity=identity, at_tick=broken["tick"] - 1)["state"])

        with TemporaryDirectory() as directory:
            save = str(Path(directory, "formation.json"))
            request("teleport", position=away)
            request("save", path=save)
            request("load", path=save, active_radius=0)
        self.assertEqual(request("m2_identity", identity=identity)["state"], mark)
        request("teleport", position=position)
        frame = request("step", m2_actions=[breaking])["snapshot"]
        self.assertFalse(frame["m2_results"][0]["applied"])
        self.assertEqual(frame["player"]["health"], 96.)
        request("step", ok=False, m2_events=[{
            "kind": "milestone", "identity": f"m2:relic:break:{ward}:1", "event_id": "forged", "region": region,
        }])
        frame = request("step", m2_actions=[
            {"kind": "repair_formation", "actor": "m2:player", "formation": ward, "stone": stone}, breaking,
        ])["snapshot"]
        repair, second = frame["m2_results"]
        self.assertTrue(repair["applied"])
        self.assertEqual(second["event_id"], f"relic:break:{ward}:1")
        self.assertEqual(request("m2_identity", identity=identity)["state"], mark)
        self.assertEqual(request("m2_identity", identity=f"m2:{second['event_id']}")["state"],
                         {**mark, "tick": frame["tick"]})

    def test_registered_throw_changes_custody_once_and_can_be_picked_up_in_next_chunk(self):
        request = self.request
        relic, far = "m2:cast-bronze", "m2:far-bronze"
        origin, next_chunk = [5, 4], [6, 4]
        player = [766.5, .875, 575.5]
        request("start", ruleset="m2", active_radius=1, flat_ground=0, position=player, m2_entities=[{
            "id": identity, "pos": position, "kind": "relic", "material": "metal", "half": [.2, .2, .2], "mass": 1,
        } for identity, position in ((relic, [767.3, .875, 575.5]), (far, [766.5, .875, 578.1]))])
        request("step", m2_events=[
            {"kind": kind, "event_id": f"spawn:{identity}", "identity": identity, "region": origin}
            for kind, identity in (("spawn_creature", "m2:player"), ("spawn_item", relic), ("spawn_item", far))
        ], actions=[{"kind": "pickup", "source": "player", "target": far}])
        self.assertIsNone(request("m2_identity", identity=far)["state"]["holder"])
        denied = next(row for row in request("snapshot")["snapshot"]["entities"] if row["id"] == far)
        self.assertIsNone(denied["attached_to"])
        picked = request("step", actions=[{"kind": "pickup", "source": "player", "target": relic}])["snapshot"]
        self.assertEqual(request("m2_identity", identity=relic)["state"]["holder"], "m2:player")
        command = {"kind": "throw", "source": "player", "target": relic, "vector": [24, 0, 0]}
        thrown = request("step", actions=[command, command])["snapshot"]
        body = next(row for row in thrown["entities"] if row["id"] == relic)
        self.assertIsNone(body["attached_to"])
        self.assertGreater(body["pos"][0], 768.)
        self.assertEqual(request("m2_identity", identity=relic)["state"],
                         {"kind": "item", "region": next_chunk, "holder": None})
        self.assertEqual(request("m2_identity", identity=relic, at_tick=picked["tick"])["state"],
                         {"kind": "item", "region": origin, "holder": "m2:player"})
        request("teleport", position=[body["pos"][0] + .8, .875, body["pos"][2]], active_radius=0)
        request("step", actions=[{"kind": "pickup", "source": "player", "target": relic}])
        self.assertEqual(request("m2_identity", identity=relic)["state"],
                         {"kind": "item", "region": next_chunk, "holder": "m2:player"})
        with TemporaryDirectory() as directory:
            path = Path(directory, "thrown.json")
            request("save", path=str(path))
            history = json.loads(path.read_text(encoding="utf-8"))["records"]["cultivation"]
        transfers = [row for tick, row in history if tick == thrown["tick"] and row["kind"] == "transfer_item"]
        self.assertEqual(len(transfers), 1)

    def test_registered_relic_releases_on_physical_death_and_stays_on_revisit(self):
        request = self.request
        identity = "m2:dead-carriers-talisman"
        player, region, away = [721.3, .875, 579.1], [5, 4], [1519.2, .875, 822.7]
        item_position = [722.2, .22, 579.1]
        request("start", ruleset="m2", active_radius=0, flat_ground=0, position=player, m2_entities=[{
            "id": identity, "pos": item_position, "kind": "relic", "material": "metal", "half": [.2, .2, .2], "mass": 1,
        }])
        request("step", m2_events=[
            {"kind": "spawn_creature", "identity": "m2:player", "event_id": "life", "region": region},
            {"kind": "spawn_item", "identity": identity, "event_id": "talisman", "region": region},
        ], actions=[{"kind": "pickup", "source": "player", "target": identity}])
        self.assertEqual(request("m2_identity", identity=identity)["state"]["holder"], "m2:player")
        hit = {"kind": "lightning", "target": "player", "position": player, "amount": 500}
        request("step", actions=[hit])
        dead = request("step", actions=[hit])["snapshot"]
        self.assertEqual(dead["player"]["health"], 0.)
        self.assertIsNone(next(row for row in dead["entities"] if row["id"] == identity)["attached_to"])
        self.assertEqual(request("m2_identity", identity=identity)["state"],
                         {"kind": "item", "region": region, "holder": None})
        request("teleport", position=away)
        settled = request("step", ticks=8)["snapshot"]
        self.assertNotIn(identity, [row["id"] for row in settled["entities"]])
        found = request("teleport", position=player)["snapshot"]
        self.assertEqual(sum(row["id"] == identity for row in found["entities"]), 1)

    def test_rejected_pickup_stays_rejected_when_the_neighbor_replays(self):
        request = self.request
        item = "m2:neighbor-held-at-rest"
        here, there = [767.3, .875, 874.2], [769.1, .875, 874.2]
        request("start", ruleset="m2", active_radius=1, flat_ground=0, position=here, m2_entities=[{
            "id": item, "pos": there, "kind": "relic", "material": "metal", "half": [.2, .2, .2],
            "static": True, "mass": 1,
        }])
        request("step", m2_events=[
            {"kind": "spawn_creature", "identity": "m2:player", "event_id": "player", "region": [5, 6]},
            {"kind": "spawn_item", "identity": item, "event_id": "neighbor-item", "region": [6, 6]},
        ])
        request("teleport", position=here, active_radius=0)
        denied = request("step", actions=[{"kind": "pickup", "source": "player", "target": item}])["snapshot"]
        self.assertNotIn(item, [row["id"] for row in denied["entities"]])
        returned = request("teleport", position=[770.6, .875, 874.2])["snapshot"]
        body = next(row for row in returned["entities"] if row["id"] == item)
        self.assertIsNone(body["attached_to"])
        self.assertEqual(body["pos"], there)
        self.assertIsNone(request("m2_identity", identity=item)["state"]["holder"])

    def test_held_family_stays_active_at_the_previous_side_of_a_chunk_seam(self):
        request = self.request
        item, child = "m2:seam-carried-box", "m2:seam-box-cargo"
        request("start", ruleset="m2", active_radius=0, flat_ground=0, position=[127.95, .875, 32],
                m2_entities=[
                    {"id": item, "pos": [126.8, .875, 32], "kind": "relic", "material": "metal", "mass": 1},
                    {"id": child, "pos": [126.8, .95, 32], "material": "metal", "container_id": item, "solid": False},
                ])
        request("step", actions=[{"kind": "pickup", "target": item, "source": "player"}], m2_events=[
            {"kind": "spawn_creature", "identity": "m2:player", "event_id": "seam-player", "region": [0, 0]},
            {"kind": "spawn_item", "identity": item, "event_id": "seam-box", "region": [0, 0]},
        ])
        moving = {"kind": "move", "target": "player", "vector": [1, 0, 0]}
        request("step", actions=[moving])
        crossed = request("step", actions=[moving])["snapshot"]
        self.assertEqual(crossed["active_chunks"], [[1, 0]])
        family = {row["id"]: row for row in crossed["entities"]}
        self.assertLess(family[item]["pos"][0], 128.)
        self.assertEqual(family[item]["attached_to"], "player")
        self.assertEqual(family[child]["container_id"], item)
        self.assertEqual(request("m2_identity", identity=item)["state"]["region"], [1, 0])
        with TemporaryDirectory() as directory:
            path = str(Path(directory, "held-family.json"))
            request("save", path=path)
            request("load", path=path, active_radius=0)
        request("step", actions=[{"kind": "throw", "target": item, "source": "player", "vector": [-12, 0, 0]}])
        self.assertEqual(request("m2_identity", identity=item)["state"],
                         {"kind": "item", "region": [0, 0], "holder": None})
        returned = request("teleport", position=[125.6, .875, 32])["snapshot"]
        bodies = {row["id"]: row for row in returned["entities"]}
        self.assertIsNone(bodies[item]["attached_to"])
        self.assertEqual(bodies[child]["container_id"], item)

    def test_manual_events_cannot_release_or_consume_a_physically_held_item(self):
        request = self.request
        item, rival = "m2:initially-carried-orb", "m2:nearby-recipient"
        request("start", ruleset="m2", active_radius=0, flat_ground=0, position=[126.9, .875, 32],
                m2_entities=[{"id": item, "pos": [128.1, .875, 32], "kind": "relic", "material": "metal",
                              "attached_to": "player", "mass": 1}])
        initial_owner = {"kind": "transfer_item", "identity": item, "event_id": "original-owner", "holder": "m2:player"}
        registered = request("step", m2_events=[
            {"kind": kind, "identity": identity, "event_id": f"register:{identity}", "region": [0, 0]}
            for kind, identity in (("spawn_item", item), ("spawn_creature", "m2:player"), ("spawn_creature", rival))
        ] + [initial_owner])["snapshot"]
        self.assertEqual(next(row["attached_to"] for row in registered["entities"] if row["id"] == item), "player")
        request("step", m2_events=[initial_owner])
        before = request("snapshot")["snapshot"]
        for attempt in ({"kind": "transfer_item", "holder": rival},
                        {"kind": "transfer_item", "region": [0, 0]}, {"kind": "consume_item"}):
            with self.subTest(attempt=attempt):
                request("step", ok=False, m2_events=[{
                    "kind": "milestone", "identity": "m2:atomic-custody-mark", "event_id": "atomic-mark", "region": [0, 0],
                }, {"identity": item, "event_id": "unauthorized-custody", **attempt}])
                self.assertEqual(request("snapshot")["snapshot"], before)
                self.assertIsNone(request("m2_identity", identity="m2:atomic-custody-mark")["state"])
                self.assertEqual(request("m2_identity", identity=item)["state"]["holder"], "m2:player")
        request("step", actions=[{"kind": "drop", "target": item, "source": "player"}])
        dropped = request("m2_identity", identity=item)["state"]
        self.assertIsNone(dropped["holder"])
        request("step", m2_events=[{"kind": "consume_item", "identity": item, "event_id": "consume-released"}])
        self.assertTrue(request("m2_identity", identity=item)["state"]["consumed"])

    def test_replayed_item_crossing_uses_its_original_step_before_live_delivery(self):
        request = self.request
        item = "m2:offline-border-bead"
        request("start", ruleset="m2", active_radius=0, flat_ground=0, position=[100, .875, 32], m2_entities=[{
            "id": item, "pos": [127.1, .22, 32], "vel": [8, 0, 0], "kind": "relic",
            "material": "metal", "half": [.2, .2, .2], "mass": 1,
        }])
        request("step", m2_events=[
            {"kind": kind, "identity": identity, "event_id": f"birth:{identity}", "region": [0, 0]}
            for kind, identity in (("spawn_item", item), ("spawn_creature", "m2:player"))
        ])
        request("teleport", position=[299, .875, 32])
        request("step")
        events = [
            {"kind": "milestone", "identity": f"m2:other-event-{index}",
             "event_id": f"other-event-{index}", "region": [2, 0]}
            for index in range(2)
        ]
        request("step", m2_events=events)
        request("step", ticks=2)
        request("teleport", position=[100, .875, 32])
        before = {"kind": "item", "region": [0, 0], "holder": None}
        moved = {**before, "region": [1, 0]}
        self.assertEqual(request("m2_identity", identity=item, at_tick=2)["state"], before)
        self.assertEqual(request("m2_identity", identity=item, at_tick=3)["state"], moved)
        self.assertEqual(request("m2_identity", identity=item)["state"], moved)
        with TemporaryDirectory() as directory:
            save = Path(directory, "before-delivery.json")
            request("save", path=str(save))
            archive = json.loads(save.read_text())
            ledger = archive["records"]["cultivation"]
            self.assertEqual([event["event_id"] for tick, event in ledger if tick == 3],
                             ["other-event-0", "other-event-1", f"runtime:carry:3:cross:{item}"])
            request("load", path=str(save), active_radius=0)
            self.assertEqual(request("m2_identity", identity=item, at_tick=3)["state"], moved)
            archive["records"]["cultivation"] = [row for row in ledger if row[1]["kind"] != "move_item"]
            save.write_text(json.dumps(archive))
            request("load", path=str(save), active_radius=0)
            self.assertEqual(request("m2_identity", identity=item, at_tick=3)["state"], moved)
            request("save", path=str(save))
            self.assertEqual(json.loads(save.read_text())["records"]["cultivation"], ledger)
        arriving = request("teleport", position=[129.8, .875, 32])["snapshot"]
        self.assertNotIn(item, [row["id"] for row in arriving["entities"]])
        delivered = request("step")["snapshot"]
        self.assertEqual(sum(row["id"] == item for row in delivered["entities"]), 1)
        self.assertEqual(request("m2_identity", identity=item)["state"], moved)
        self.assertEqual(request("m2_identity", identity=item, at_tick=delivered["tick"] - 1)["state"], moved)
        frame = request("step", actions=[{"kind": "pickup", "target": item, "source": "player"}])["snapshot"]
        self.assertEqual(next(row["attached_to"] for row in frame["entities"] if row["id"] == item), "player")
        self.assertEqual(request("m2_identity", identity=item)["state"]["holder"], "m2:player")

    def test_entering_previously_unloaded_area_publishes_the_replayed_item(self):
        request = self.request
        item = "m2:two-unloaded-chunks-bead"
        here, there = [100, .875, 32], [130, .875, 32]
        request("start", ruleset="m2", active_radius=1, flat_ground=0, position=here,
                m2_entities=[
                    {"id": item, "pos": [127.1, .22, 32], "vel": [8, 0, 0], "kind": "relic",
                     "material": "metal", "half": [.2, .2, .2], "mass": 1},
                    {"id": "m2:preloaded-neighbor-post", "pos": [153, .5, 33], "material": "rock", "static": True},
                ])
        request("teleport", position=here, active_radius=0)
        request("step", m2_events=[
            {"kind": kind, "identity": identity, "event_id": f"birth:{identity}", "region": [0, 0]}
            for kind, identity in (("spawn_item", item), ("spawn_creature", "m2:player"))
        ])
        request("teleport", position=[299, .875, 32])
        request("step", ticks=4)
        request("teleport", position=here)
        before = {"kind": "item", "region": [0, 0], "holder": None}
        moved = {**before, "region": [1, 0]}
        self.assertEqual(request("m2_identity", identity=item, at_tick=2)["state"], before)
        self.assertEqual(request("m2_identity", identity=item, at_tick=3)["state"], moved)
        delivered = request("teleport", position=there)["snapshot"]
        self.assertEqual(sum(row["id"] == item for row in delivered["entities"]), 1)
        self.assertEqual(request("m2_identity", identity=item)["state"], moved)
        self.assertEqual(request("m2_identity", identity=item, at_tick=delivered["tick"] - 1)["state"], moved)
        frame = request("step", actions=[{"kind": "pickup", "target": item, "source": "player"}])["snapshot"]
        self.assertEqual(next(row["attached_to"] for row in frame["entities"] if row["id"] == item), "player")

    def test_manually_registered_loose_items_must_match_their_real_region(self):
        request = self.request
        item = "m2:position-is-not-a-manual-projection"
        request("start", ruleset="m2", active_radius=0, flat_ground=0, position=[110, .875, 32],
                m2_entities=[{"id": item, "pos": [111, .2, 32], "material": "metal", "static": True}])
        event = {"kind": "spawn_item", "identity": item, "event_id": "register-loose", "region": [1, 0]}
        request("step", ok=False, m2_events=[event])
        self.assertEqual(request("snapshot")["snapshot"]["tick"], 0)
        self.assertIsNone(request("m2_identity", identity=item)["state"])
        virtual = {**event, "identity": "m2:a-pure-ledger-item", "event_id": "virtual"}
        request("step", m2_events=[{**event, "region": [0, 0]}, virtual])
        request("step", ok=False, m2_events=[{**event, "kind": "move_item", "event_id": "move-by-hand"}])
        self.assertEqual(request("m2_identity", identity=item)["state"]["region"], [0, 0])
        self.assertEqual(request("m2_identity", identity=virtual["identity"])["state"]["region"], [1, 0])

    def test_owned_unmounted_item_keeps_one_original_in_its_physical_region(self):
        request = self.request
        item = "m2:owned-item-left-at-home"
        home, away = [100, .875, 32], [299, .875, 32]
        request("start", ruleset="m2", active_radius=0, flat_ground=0, position=home, m2_entities=[{
            "id": item, "pos": [110, .2, 32], "kind": "relic", "material": "metal", "static": True,
        }])
        request("step", m2_events=[
            {"kind": "spawn_creature", "identity": "m2:player", "event_id": "player-at-home", "region": [0, 0]},
            {"kind": "spawn_item", "identity": item, "event_id": "item-at-home", "region": [0, 0]},
            {"kind": "transfer_item", "identity": item, "event_id": "item-owner", "holder": "m2:player"},
        ])
        frame = request("teleport", position=away)["snapshot"]
        self.assertNotIn(item, [row["id"] for row in frame["entities"]])
        request("step", m2_events=[
            {"kind": "move_creature", "identity": "m2:player", "event_id": "owner-abroad", "region": [2, 0]},
        ])
        state = request("m2_identity", identity=item)["state"]
        self.assertEqual(state, {"kind": "item", "region": [2, 0], "holder": "m2:player"})
        with TemporaryDirectory() as directory:
            path = str(Path(directory, "owned-unmounted.json"))
            request("save", path=path)
            request("load", path=path, active_radius=0)
        frame = request("teleport", position=home)["snapshot"]
        original, = [row for row in frame["entities"] if row["id"] == item]
        self.assertEqual(original["pos"], [110., .2, 32.])
        self.assertIsNone(original["attached_to"])
        self.assertEqual(request("m2_identity", identity=item)["state"], state)

    def test_outdated_replayed_item_does_not_return_after_a_new_owner_or_consumption(self):
        request = self.request
        item = "m2:offline-conflict-bead"
        for change in ({"kind": "transfer_item", "holder": "m2:offline-new-owner"}, {"kind": "consume_item"}):
            with self.subTest(change=change):
                request("start", ruleset="m2", active_radius=1, flat_ground=0, position=[100, .875, 32],
                        m2_entities=[
                            {"id": item, "pos": [127.1, .22, 32], "vel": [8, 0, 0], "kind": "relic",
                             "material": "metal", "half": [.2, .2, .2], "mass": 1},
                            {"id": "m2:post-in-destination", "pos": [153, .5, 33], "material": "rock", "static": True},
                        ])
                request("step", m2_events=[
                    {"kind": kind, "identity": identity, "event_id": f"birth:{identity}", "region": [0, 0]}
                    for kind, identity in (("spawn_item", item), ("spawn_creature", "m2:player"),
                                           ("spawn_creature", "m2:offline-new-owner"))
                ])
                request("teleport", position=[380, .875, 32], active_radius=0)
                request("step", ticks=4)
                request("step", m2_events=[{"identity": item, "event_id": "supersede", **change}])
                updated = request("m2_identity", identity=item)["state"]
                request("teleport", position=[100, .875, 32])
                frame = request("teleport", position=[129.8, .875, 32])["snapshot"]
                self.assertNotIn(item, [row["id"] for row in frame["entities"]])
                after = request("step")["snapshot"]
                self.assertNotIn(item, [row["id"] for row in after["entities"]])
                state = request("m2_identity", identity=item)["state"]
                self.assertEqual({k: v for k, v in state.items() if k != "region"},
                                 {k: v for k, v in updated.items() if k != "region"})
                self.assertEqual(request("m2_identity", identity=item, at_tick=3)["state"],
                                 {"kind": "item", "region": [0, 0], "holder": None})

    def test_failed_physics_does_not_publish_prepared_events(self):
        request = self.request
        identity = "m2:real-step-only"
        milestone = {"kind": "milestone", "identity": identity, "event_id": "prepared-story", "region": [0, 0]}
        request("start", ruleset="m2", active_radius=0, flat_ground=0)
        request("switch_module", stage="B", backend="rejecting_physics")
        request("step", ok=False, m2_events=[milestone])
        failed_tick = request("snapshot")["snapshot"]["tick"]
        self.assertIsNone(request("m2_identity", identity=identity)["state"])
        request("switch_module", stage="B", backend="reference")
        published = request("step", m2_events=[milestone])["snapshot"]["tick"]
        self.assertEqual(request("m2_identity", identity=identity)["state"]["tick"], published)
        self.assertIsNone(request("m2_identity", identity=identity, at_tick=failed_tick)["state"])
