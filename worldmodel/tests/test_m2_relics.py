import json
import unittest

from worldmodel.chunks.m2_geography import LANDMARKS
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.units import chunk_at
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_relics import Relics
from worldmodel.sim.m2_runtime import CultivationRuntime


class RelicsTests(unittest.TestCase):
    def setUp(self):
        self.relic_type = Relics
        self.world = WorldState(WorldKey(12), flat_ground=0)
        self.world.cultivation_practice = CultivationPractice(realm=2, mana=40)
        self.world.add(Entity("player", "flesh", (32, 1, 32), kind="player"))
        self.world.tick = 1
        self.ledger = CultivationLedger()
        self.write("spawn_creature", "m2:player", region=(0, 0))

    def write(self, kind, identity, **payload):
        rows = self.ledger.to_data()
        event = dict(kind=kind, identity=identity, event_id=f"test-{len(rows)}", **payload)
        self.ledger.commit(self.world.tick, self.ledger.prepare(self.world.tick, [event]))

    def item(self, name, owner="m2:player"):
        self.write("spawn_item", name, region=(0, 0))
        self.write("transfer_item", name, holder=owner)

    def use(self, kind, *, applied=True, **payload):
        result = self.relics.apply(self.world, self.ledger, dict(kind=kind, actor="m2:player", **payload))
        self.assertEqual(result["applied"], applied, result)
        return result

    def advance(self):
        self.world.tick += 1
        return self.relics.advance(self.world, self.ledger)

    def test_formation_only_spends_owned_stone_and_closes_when_charge_runs_out(self):
        self.write("spawn_creature", "m2:rival", region=(0, 0))
        self.item("m2:mine")
        self.item("m2:theirs", "m2:rival")
        self.relics = self.relic_type.from_dict({
            "items": {key: {"kind": "spirit_stone"} for key in ("m2:mine", "m2:theirs")},
            "formations": {"m2:ward": {"position": [32, 1, 32], "half": [1, 1, 1],
                                        "cost": 10, "channels": {"spirit": 1.0}}},
        })
        self.use("feed_formation", formation="m2:ward", stone="m2:theirs", applied=False)
        self.use("set_formation", formation="m2:ward", enabled=True, applied=False)
        self.use("feed_formation", formation="m2:ward", stone="m2:mine")
        self.use("feed_formation", formation="m2:ward", stone="m2:mine", applied=False)
        self.use("set_formation", formation="m2:ward", enabled=True)
        start, end = (29, 1, 32.85), (36, 1, 32.85)
        self.assertEqual(self.relics.occlusion(self.world, start, end),
                         {"physical": 0., "visible": 0., "spirit": 1.})
        self.advance()
        self.assertEqual(self.relics.occlusion(self.world, start, end)["spirit"], 1.)
        self.advance()
        self.assertEqual(self.relics.occlusion(self.world, start, end)["spirit"], 0.)
        self.assertTrue(self.ledger.inspect("m2:mine", self.world.tick)["consumed"])

    def test_formation_break_returns_limited_feedback_once_and_repair_needs_another_stone(self):
        self.item("m2:fuel")
        self.item("m2:repair")
        self.relics = self.relic_type.from_dict({
            "items": {key: {"kind": "spirit_stone"} for key in ("m2:fuel", "m2:repair")},
            "formations": {"m2:ward": {"position": [32, 1, 32], "half": [1, 1, 1],
                                        "channels": {"physical": 1.}, "feedback": .5}},
        })
        self.use("feed_formation", formation="m2:ward", stone="m2:fuel")
        self.use("set_formation", formation="m2:ward", enabled=True)
        event = self.use("break_formation", formation="m2:ward")
        self.assertEqual(event["feedback"], 10)
        self.assertEqual(self.world.entities["player"].health, 90.)
        self.use("break_formation", formation="m2:ward", applied=False)
        self.assertEqual(self.world.entities["player"].health, 90.)
        self.use("repair_formation", formation="m2:ward", stone="m2:fuel", applied=False)
        self.use("repair_formation", formation="m2:ward", stone="m2:repair")
        self.use("set_formation", formation="m2:ward", enabled=True, applied=False)

    def test_talisman_checks_target_before_spending_and_survives_state_reload(self):
        self.item("m2:attack")
        self.world.add(Entity("dummy", "flesh", (34, 1, 32)))
        self.relics = self.relic_type.from_dict({"items": {"m2:attack": {"kind": "talisman", "effect": "attack"}}})
        self.use("use_talisman", item="m2:attack", target="missing", applied=False)
        self.assertEqual(self.ledger.inspect("m2:attack", 1)["holder"], "m2:player")
        self.use("use_talisman", item="m2:attack", target="dummy")
        self.assertEqual(self.world.entities["dummy"].health, 80.)
        self.relics = self.relic_type.from_dict(json.loads(json.dumps(self.relics.to_dict())))
        self.use("use_talisman", item="m2:attack", target="dummy", applied=False)
        self.assertEqual(self.world.entities["dummy"].health, 80.)
        self.assertTrue(self.ledger.inspect("m2:attack", 1)["consumed"])

    def test_sword_array_uses_only_distinct_intact_owned_swords_of_its_own_set(self):
        swords = {f"m2:sword-{index}": {"kind": "sword", "set": "m2:swords"} for index in range(72)}
        for sword in ("m2:swords", *swords.keys(), "m2:other"):
            self.item(sword)
        self.relics = self.relic_type.from_dict({
            "items": {"m2:swords": {"kind": "sword_set", "realm": 2, "mana_cost": 5},
                      "m2:other": {"kind": "sword", "set": "m2:swords", "projection": True}, **swords},
        })
        self.use("equip_relic", item="m2:swords")
        self.assertEqual(self.world.entities["m2:swords"].attached_to, "player")
        self.assertEqual(self.world.cultivation_practice.mana, 35.)
        self.assertTrue(self.use("form_sword_array", item="m2:swords")["complete"])
        self.use("damage_relic", item="m2:sword-0", amount=1.)
        self.advance()
        self.assertEqual(self.relics.array_status(self.world, self.ledger, "m2:swords")["available"], 71)
        result = self.use("form_sword_array", item="m2:swords")
        self.assertFalse(result["complete"])
        self.assertEqual(result["available"], 71)
        self.use("nurture_relic", item="m2:sword-0", applied=False)

    def test_teleport_checks_auth_and_blockers_then_moves_cargo_and_charges_once(self):
        self.item("m2:cargo")
        self.world.add(Entity("m2:cargo", "metal", (32, 2, 32), attached_to="player"))
        self.world.add(Entity("blocked", "rock", (160, .5, 32), static=True))
        self.relics = self.relic_type.from_dict({"portals": {
            "m2:out": {"position": [32, 1, 32], "destination": "m2:in", "permit": "m2:pass", "cost": 7},
            "m2:in": {"position": [160, .5, 32], "destination": "m2:out", "permit": "m2:pass"},
        }})
        self.use("teleport", portal="m2:out", event_id="trip", applied=False)
        self.item("m2:pass")
        self.use("teleport", portal="m2:out", event_id="trip", applied=False)
        self.assertEqual(self.world.entities["player"].pos, (32, 1, 32))
        self.assertEqual(self.world.cultivation_practice.mana, 40.)
        del self.world.entities["blocked"]
        self.use("teleport", portal="m2:out", event_id="trip")
        self.assertEqual(self.world.entities["player"].pos, (160, .5, 32))
        self.assertEqual(self.world.entities["m2:cargo"].pos, (160, 1.5, 32))
        self.assertEqual(self.ledger.inspect("m2:cargo", 1), {
            "kind": "item", "region": (1, 0), "holder": "m2:player",
        })
        self.relics = self.relic_type.from_dict(json.loads(json.dumps(self.relics.to_dict())))
        self.use("teleport", portal="m2:out", event_id="trip", applied=False)
        self.assertEqual(self.world.cultivation_practice.mana, 33.)

    def test_teleport_rejects_a_linked_item_without_matching_ledger_ownership(self):
        self.item("m2:pass")
        self.write("spawn_item", "m2:loose", region=(0, 0))
        self.world.add(Entity("m2:loose", "metal", (32, 2, 32), attached_to="player"))
        self.relics = Relics.from_dict({"portals": {
            "m2:a": {"position": [32, 1, 32], "destination": "m2:b", "permit": "m2:pass", "cost": 7},
            "m2:b": {"position": [160, .5, 32], "destination": "m2:a", "permit": "m2:pass"},
        }})
        self.use("teleport", portal="m2:a", event_id="trip", applied=False)
        self.assertEqual(self.world.entities["m2:loose"].pos, (32., 2., 32.))
        self.assertEqual(self.world.cultivation_practice.mana, 40.)

    def test_storage_checks_volume_seals_and_parent_cycle_before_hiding_item(self):
        for item in ("m2:bag", "m2:pouch", "m2:too-big"):
            self.item(item)
        self.world.add(Entity("m2:bag", "dry_wood", (32, 1, 32), half=(.3, .3, .3), sealed=True))
        self.world.add(Entity("m2:pouch", "dry_wood", (32.4, 1, 32), half=(.2, .2, .2)))
        self.world.add(Entity("m2:too-big", "rock", (32, 1, 32)))
        self.relics = Relics.from_dict({"items": {
            "m2:bag": {"kind": "bag", "capacity": .1},
            "m2:pouch": {"kind": "bag", "capacity": 2.},
        }})
        self.use("store_item", container="m2:bag", item="m2:pouch", applied=False)
        self.world.entities["m2:bag"].sealed = False
        self.use("store_item", container="m2:bag", item="m2:too-big", applied=False)
        self.use("store_item", container="m2:bag", item="m2:pouch")
        pouch = self.world.entities["m2:pouch"]
        self.assertEqual(pouch.container_id, "m2:bag")
        self.assertFalse(pouch.solid)
        self.use("store_item", container="m2:pouch", item="m2:bag", applied=False)
        self.use("retrieve_item", container="m2:bag", item="m2:pouch")
        self.assertIsNone(pouch.container_id)
        self.assertTrue(pouch.solid)

    def test_nested_storage_moves_contents_with_their_container(self):
        for key in ("m2:bag", "m2:pouch", "m2:gem"):
            self.item(key)
        self.world.add(Entity("m2:bag", "dry_wood", (32, 1, 32), half=(.3, .3, .3)))
        self.world.add(Entity("m2:pouch", "dry_wood", (32.4, 1, 32), half=(.2, .2, .2)))
        self.world.add(Entity("m2:gem", "rock", (32.4, 1, 32), half=(.05, .05, .05)))
        self.relics = Relics.from_dict({"items": {
            "m2:bag": {"kind": "bag", "capacity": .1},
            "m2:pouch": {"kind": "bag", "capacity": .01},
        }})
        self.use("store_item", container="m2:pouch", item="m2:gem")
        self.use("store_item", container="m2:bag", item="m2:pouch")
        pouch, gem = (self.world.entities[key] for key in ("m2:pouch", "m2:gem"))
        self.assertEqual(pouch.pos, gem.pos)
        self.use("retrieve_item", container="m2:bag", item="m2:pouch")
        self.assertEqual(pouch.pos, gem.pos)
        self.assertEqual(gem.container_id, "m2:pouch")
        self.assertFalse(gem.solid)

    def test_wings_burst_requires_mount_airborne_state_and_cooldown(self):
        self.item("m2:wings")
        self.relics = Relics.from_dict({"items": {"m2:wings": {"kind": "wind_thunder_wings"}}})
        self.use("burst_wings", item="m2:wings", direction=[1, 0, 0], applied=False)
        self.use("equip_relic", item="m2:wings")
        self.use("burst_wings", item="m2:wings", direction=[1, 0, 0], applied=False)
        self.world.entities["player"].stance = "airborne"
        self.use("burst_wings", item="m2:wings", direction=[1, 0, 0])
        self.assertEqual(self.world.entities["player"].pos, (32.5, 1., 32.))
        self.use("burst_wings", item="m2:wings", direction=[1, 0, 0], applied=False)
        self.assertEqual(self.world.cultivation_practice.mana, 30.)
        self.use("detach_relic", item="m2:wings")
        self.world.tick += 40
        self.use("burst_wings", item="m2:wings", direction=[1, 0, 0], applied=False)

    def test_puppet_group_stops_on_out_of_range_or_energy_exhaustion(self):
        for key in ("m2:close", "m2:far"):
            self.item(key)
            self.world.add(Entity(key, "metal", (35, .5, 32), kind="puppet"))
        self.relics = Relics.from_dict({"puppets": {"m2:close": {"energy": 1}, "m2:far": {"energy": 5}}})
        self.use("order_puppets", puppets=["m2:close", "m2:far"], command="move", direction=[1, 0, 0])
        self.assertEqual(self.world.entities["m2:close"].vel, (3., 0., 0.))
        self.world.entities["m2:far"].pos = (100., .5, 32.)
        self.advance()
        self.assertEqual(self.world.entities["m2:close"].vel, (0., 0., 0.))
        self.assertEqual(self.world.entities["m2:far"].vel, (0., 0., 0.))
        self.use("order_puppets", puppets=["m2:close"], command="move", direction=[1, 0, 0], applied=False)

    def test_swarm_groups_keep_total_across_split_merge_and_recall_losses(self):
        self.item("m2:swarm")
        self.world.add(Entity("dummy", "flesh", (34, 1, 32)))
        self.relics = Relics.from_dict({"swarms": {"m2:swarm": {"groups": {"home": {"count": 20}}}}})
        self.assertEqual(self.use("split_swarm", swarm="m2:swarm", group="home", new_group="scout", count=5)["total"], 20)
        self.use("attach_swarm", swarm="m2:swarm", group="scout", target="dummy")
        self.assertEqual(self.use("recall_swarm", swarm="m2:swarm", group="scout", losses=2)["total"], 18)
        self.use("recall_swarm", swarm="m2:swarm", group="scout", losses=2, applied=False)
        self.use("split_swarm", swarm="m2:swarm", group="home", new_group="reserve", count=8)
        self.assertEqual(self.use("merge_swarm", swarm="m2:swarm", group="reserve", into="home")["total"], 18)

    def test_illusion_uses_power_and_signal_without_creating_physical_entities(self):
        self.item("m2:stone")
        self.relics = Relics.from_dict({"items": {"m2:stone": {"kind": "spirit_stone"}}, "formations": {
            "m2:illusion": {"position": [32, 1, 32], "half": [2, 2, 2], "channels": {"visible": .9},
                            "cost": 20, "illusion": True},
        }})
        self.use("feed_formation", formation="m2:illusion", stone="m2:stone")
        self.use("set_formation", formation="m2:illusion", enabled=True)
        self.assertEqual(self.relics.formation_at((32, 1, 32)), [
            {"formation": "m2:illusion", "illusion": True, "channels": {"physical": 0., "visible": .9, "spirit": 0.}},
        ])
        self.assertEqual(set(self.world.entities), {"player"})
        self.advance()
        self.assertEqual(self.relics.formation_at((32, 1, 32)), [])

    def test_soul_strike_respects_current_holder_and_only_hits_enemy_soul_once(self):
        self.item("m2:cry")
        self.write("spawn_creature", "m2:rival", region=(0, 0))
        self.world.add(Entity("plain", "flesh", (34, 1, 32)))
        self.world.add(Entity("foe", "flesh", (35, 1, 32), kind="yin_soul"))
        self.relics = Relics.from_dict({"items": {"m2:cry": {"kind": "cry_soul"}}})
        self.use("command_soul", item="m2:cry", target="plain", applied=False)
        self.use("command_soul", item="m2:cry", target="foe")
        self.use("command_soul", item="m2:cry", target="foe", applied=False)
        self.assertEqual(self.world.entities["foe"].health, 80.)
        self.write("transfer_item", "m2:cry", holder="m2:rival")
        self.advance()
        self.use("command_soul", item="m2:cry", target="foe", applied=False)

    def test_soul_strike_respects_owners_faction_and_explicit_treaties(self):
        self.item("m2:cry")
        for target in ("ally", "neutral", "friendly", "hostile"):
            self.world.add(Entity(target, "flesh", (33, 1, 32), kind="yin_soul"))
        self.world.cultivation_runtime = CultivationRuntime.from_dict(self.world, {
            "society": {
                "actors": {key: {"faction": faction} for key, faction in (
                    ("player", "home"), ("ally", "home"), ("neutral", "truce"),
                    ("friendly", "friend"), ("hostile", "enemy"),
                )},
                "relations": [["truce", "home", 0], ["home", "friend", .5], ["enemy", "home", -.5]],
            },
            "relics": {"last_tick": self.world.tick, "items": {"m2:cry": {"kind": "cry_soul"}}},
        })
        self.relics = self.world.cultivation_runtime.components["relics"]
        for target in ("ally", "neutral", "friendly"):
            with self.subTest(target=target):
                self.use("command_soul", item="m2:cry", target=target, applied=False)
                self.assertEqual(self.world.entities[target].health, 100.)
        self.use("command_soul", item="m2:cry", target="hostile")
        self.assertEqual(self.world.entities["hostile"].health, 80.)

    def test_ruin_requires_earlier_gates_and_broken_inner_core_for_unique_tripod(self):
        self.relics = Relics.from_dict({
            "formations": {"m2:core": {"position": [36, 1, 32], "half": [1, 1, 1], "channels": {}}},
            "ruins": {"m2:ruin": {"gates": [[32, 1, 32], [34, 1, 32], [36, 1, 32]],
                                  "inner_formation": "m2:core", "tripod": "m2:tripod"}},
        })
        self.use("pass_ruin_gate", ruin="m2:ruin", gate=2, applied=False)
        for gate, x in enumerate((32, 34, 36), start=1):
            self.world.entities["player"].pos = (x, 1, 32)
            self.use("pass_ruin_gate", ruin="m2:ruin", gate=gate)
        self.use("claim_ruin", ruin="m2:ruin", applied=False)
        self.use("break_formation", formation="m2:core")
        self.use("claim_ruin", ruin="m2:ruin")
        self.assertEqual(self.ledger.inspect("m2:tripod", 1)["holder"], "m2:player")
        self.use("reset_ruin", ruin="m2:ruin")
        self.relics = Relics.from_dict(json.loads(json.dumps(self.relics.to_dict())))
        for gate, x in enumerate((32, 34, 36), start=1):
            self.world.entities["player"].pos = (x, 1, 32)
            self.use("pass_ruin_gate", ruin="m2:ruin", gate=gate)
        self.use("claim_ruin", ruin="m2:ruin", applied=False)

    def test_ruin_gates_core_and_tripod_require_current_window_admission(self):
        x, z = LANDMARKS["xutian-inner-hall"].entrance_xz
        gates = ((x, 1, z), (x + 2, 1, z), (x + 4, 1, z))
        self.write("move_creature", "m2:player", region=chunk_at(x, z))
        self.world.cultivation_runtime = CultivationRuntime.from_dict(self.world, {
            "society": {"windows": {"xutian": {"opens": 2, "closes": 5, "period": 10}}},
            "relics": {
                "last_tick": self.world.tick,
                "formations": {"m2:core": {"position": gates[-1], "half": [1, 1, 1], "channels": {}}},
                "ruins": {"m2:ruin": {"gates": gates, "inner_formation": "m2:core", "tripod": "m2:tripod"}},
            },
        })
        society = self.world.cultivation_runtime.components["society"]
        self.relics = self.world.cultivation_runtime.components["relics"]
        player = self.world.entities["player"]

        def tick(number, location):
            self.world.tick = number
            player.pos = location
            society.advance(self.world, self.ledger)

        def admit():
            result = society.apply(self.world, self.ledger, {"kind": "enter_event", "event": "xutian"})
            self.assertTrue(result["accepted"], result)
            return result

        tick(2, gates[0])
        self.use("pass_ruin_gate", ruin="m2:ruin", gate=1, applied=False)
        first = admit()
        self.use("pass_ruin_gate", ruin="m2:ruin", gate=1)
        tick(5, gates[1])
        self.use("pass_ruin_gate", ruin="m2:ruin", gate=2, applied=False)
        tick(12, gates[1])
        self.use("pass_ruin_gate", ruin="m2:ruin", gate=2, applied=False)
        admit()
        self.use("pass_ruin_gate", ruin="m2:ruin", gate=2)
        tick(15, gates[2])
        self.use("pass_ruin_gate", ruin="m2:ruin", gate=3, applied=False)
        self.use("break_formation", formation="m2:core", applied=False)
        tick(22, gates[2])
        admit()
        self.use("pass_ruin_gate", ruin="m2:ruin", gate=3)
        self.use("break_formation", formation="m2:core")
        tick(25, gates[2])
        self.use("claim_ruin", ruin="m2:ruin", applied=False)
        self.use("reset_ruin", ruin="m2:ruin", applied=False)
        self.assertIsNone(self.ledger.inspect("m2:tripod", self.world.tick))
        self.assertEqual(self.ledger.inspect(first["event_id"], self.world.tick)["tick"], 2)
        tick(32, gates[2])
        admit()
        self.use("claim_ruin", ruin="m2:ruin")
        self.assertEqual(self.ledger.inspect("m2:tripod", self.world.tick)["holder"], "m2:player")
