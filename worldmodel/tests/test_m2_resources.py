import json
import unittest

from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.protocol import Event
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_resources import Resources, validate_action
from worldmodel.sim.m2_runtime import CultivationRuntime


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(2, 1), flat_ground=0)
        self.world.cultivation_field = CultivationField.from_dict({"base_spirit": 1})
        self.world.cultivation_practice = CultivationPractice.from_dict({"realm": 1, "mana": 93})
        self.world.add(Entity("player", "flesh", (4, 2, 4), kind="player", health=85))
        self.player = self.world.entities["player"]
        self.chunk = self.world.chunk((0, 0))
        self.chunk.soil_wetness.fill(.8)
        self.chunk.light.fill(1.)
        self.ledger = CultivationLedger()

    def tick(self, state, count=1):
        for _ in range(count):
            self.world.tick += 1
            state.advance(self.world, self.ledger)

    def action(self, state, kind, target, **fields):
        return state.apply(self.world, self.ledger, {"kind": kind, "target": target, **fields})

    def roundtrip(self, state):
        return Resources.from_dict(json.loads(json.dumps(state.to_dict())))

    def give_bottle(self):
        events = [
            {"event_id": "a", "kind": "spawn_creature", "identity": "m2:player", "region": [0, 0]},
            {"event_id": "b", "kind": "spawn_item", "identity": "m2:bottle", "region": [0, 0]},
            {"event_id": "c", "kind": "transfer_item", "identity": "m2:bottle", "holder": "m2:player"},
        ]
        self.ledger.commit(self.world.tick, self.ledger.prepare(self.world.tick, events))

    def test_growth_samples_each_environment_before_maturity(self):
        state = Resources.from_dict({"plants": {
            "m2:herb": {"position": [4, 2, 4], "growth_ticks": 4},
            "m2:dry": {"position": [8, 2, 4], "growth_ticks": 4, "site_suitability": .5},
        }})
        self.assertFalse(self.action(state, "harvest_herb", "m2:herb")["ok"])
        self.tick(state, 2)
        self.assertAlmostEqual(state.to_dict()["plants"]["m2:herb"]["progress"], .5)
        self.assertAlmostEqual(state.to_dict()["plants"]["m2:dry"]["progress"], .25)

        # 移出活跃窗口后，旧区块的干湿样本继续逐步结算。
        self.world.offscreen_coords = {(0, 0)}
        self.world.remember_passive(self.world.chunks.pop((0, 0)))
        self.chunk.light.fill(0.)
        self.tick(state, 2)
        self.assertNotIn((0, 0), self.world.chunks)
        self.assertAlmostEqual(state.to_dict()["plants"]["m2:herb"]["progress"], .5)
        self.assertFalse(self.action(state, "harvest_herb", "m2:herb")["ok"])

    def test_harvest_deducts_once_and_regrowth_has_a_new_identity_after_reload(self):
        state = Resources.from_dict({"plants": {"m2:herb": {
            "position": [4, 2, 4], "growth_ticks": 1, "regrow_ticks": 2, "progress": 1,
        }}})
        self.assertTrue(self.action(state, "harvest_herb", "m2:herb")["ok"])
        state = self.roundtrip(state)
        self.assertFalse(self.action(state, "harvest_herb", "m2:herb")["ok"])
        self.assertEqual(state.to_dict()["inventory"]["spirit_herb"], 1)
        self.tick(state, 3)
        identity = state.to_dict()["plants"]["m2:herb"]["identity"]
        self.assertNotEqual(identity, "m2:herb")
        self.assertFalse(self.action(state, "harvest_herb", "m2:herb")["ok"])
        self.assertTrue(self.action(state, "harvest_herb", identity)["ok"])
        self.assertEqual(state.to_dict()["inventory"]["spirit_herb"], 2)

    def test_moonlight_uses_current_sky_clock_and_capacity(self):
        state = Resources.from_dict({"bottle": {"identity": "m2:bottle", "charge_ticks": 2}})
        self.world.day_ticks = 24
        self.tick(state)
        self.give_bottle()
        self.assertEqual(state.to_dict()["bottle"]["charge"], 0)

        self.chunk.roof.fill(1)
        self.tick(state)
        self.assertEqual(state.to_dict()["bottle"]["charge"], 0)
        self.chunk.roof.fill(0)
        self.tick(state)
        charge = state.to_dict()["bottle"]["charge"]
        self.assertGreater(charge, 0)
        state.advance(self.world, self.ledger)
        self.assertEqual(state.to_dict()["bottle"]["charge"], charge)
        self.tick(state, 2)
        before_day = state.to_dict()["bottle"]["charge"]
        self.tick(state, 13)
        self.assertEqual(state.to_dict()["bottle"]["charge"], before_day)
        self.tick(state, 48)
        self.assertEqual(state.to_dict()["bottle"]["charge"], 1)
        self.assertEqual(state.to_dict()["bottle"]["drops_generated"], 1)
        self.assertEqual(state.to_dict()["bottle"]["drops"], 1)

    def test_green_liquid_checks_holder_and_target_before_consumption(self):
        state = Resources.from_dict({
            "bottle": {"identity": "m2:bottle", "charge_ticks": 1},
            "plants": {"m2:herb": {"position": [4, 2, 4], "progress": .9}},
        })
        self.tick(state)
        self.give_bottle()
        self.tick(state, 2)
        self.assertFalse(self.action(state, "apply_green_liquid", "m2:unknown")["ok"])
        self.assertEqual(state.to_dict()["bottle"]["drops"], 1)
        raw = {"event_id": "d", "kind": "transfer_item", "identity": "m2:bottle", "region": [0, 0]}
        self.ledger.commit(self.world.tick, self.ledger.prepare(self.world.tick, [raw]))
        self.assertFalse(self.action(state, "apply_green_liquid", "m2:herb")["ok"])
        raw = {"event_id": "e", "kind": "transfer_item", "identity": "m2:bottle", "holder": "m2:player"}
        self.ledger.commit(self.world.tick, self.ledger.prepare(self.world.tick, [raw]))

        self.assertTrue(self.action(state, "apply_green_liquid", "m2:herb")["ok"])
        state = self.roundtrip(state)
        self.assertEqual(state.to_dict()["plants"]["m2:herb"]["progress"], 1.)
        self.assertEqual(state.to_dict()["bottle"]["drops"], 0)
        self.assertFalse(self.action(state, "apply_green_liquid", "m2:herb")["ok"])

    def test_use_pill_checks_stock_cooldown_and_alive_player(self):
        state = Resources.from_dict({"inventory": {"mana_pill": 1, "healing_pill": 1}})
        self.assertTrue(self.action(state, "use_pill", "mana_pill")["ok"])
        self.assertEqual(self.world.cultivation_practice.mana, 100)
        self.assertFalse(self.action(state, "use_pill", "healing_pill")["ok"])
        state = self.roundtrip(state)
        self.tick(state, 48)
        self.assertFalse(self.action(state, "use_pill", "mana_pill")["ok"])
        self.player.health = 0
        self.assertFalse(self.action(state, "use_pill", "healing_pill")["ok"])
        self.assertEqual(state.to_dict()["inventory"]["healing_pill"], 1)
        self.assertEqual(self.player.health, 0)

    def test_disabled_pill_is_not_consumed(self):
        state = Resources.from_dict({"inventory": {"healing_pill": 1}, "disabled_pills": ["healing_pill"]})
        self.assertFalse(self.action(state, "use_pill", "healing_pill")["ok"])
        self.assertEqual(state.to_dict()["inventory"]["healing_pill"], 1)
        self.assertEqual(self.player.health, 85)

    def test_pill_cannot_heal_player_recorded_as_dead(self):
        state = Resources.from_dict({"inventory": {"healing_pill": 1}})
        self.tick(state)
        self.give_bottle()
        death = {"event_id": "player-death", "kind": "kill_creature", "identity": "m2:player"}
        self.ledger.commit(self.world.tick, self.ledger.prepare(self.world.tick, [death]))
        self.assertFalse(self.action(state, "use_pill", "healing_pill")["ok"])
        self.assertEqual(state.to_dict()["inventory"]["healing_pill"], 1)

    def test_furnace_uses_entire_temperature_window_after_reload(self):
        state = Resources.from_dict({
            "inventory": {"spirit_herb": 3},
            "furnaces": {"m2:furnace": {"position": [4, 2, 4], "temperature": 230}},
        })
        for in_window, quality, produces in ((48, 1., 1), (24, .5, 1), (0, 0., 0)):
            with self.subTest(in_window=in_window):
                self.assertTrue(self.action(state, "set_furnace_heat", "m2:furnace", temperature=230)["ok"])
                self.assertTrue(self.action(state, "start_alchemy", "m2:furnace", recipe="mana_pill")["ok"])
                self.assertFalse(self.action(state, "start_alchemy", "m2:furnace", recipe="mana_pill")["ok"])
                initial_pills = state.to_dict()["inventory"].get("mana_pill", 0)
                self.tick(state, in_window)
                self.assertTrue(self.action(state, "set_furnace_heat", "m2:furnace", temperature=400)["ok"])
                state = self.roundtrip(state)
                self.tick(state, 48 - in_window)
                result = state.to_dict()["furnaces"]["m2:furnace"]["last_batch"]
                self.assertEqual(result["ingredients"], {"spirit_herb": 1})
                self.assertEqual(result["quality"], quality)
                self.assertEqual(result["quantity"], produces)
                self.assertEqual(state.to_dict()["inventory"].get("mana_pill", 0), initial_pills + produces)
        self.assertEqual(state.to_dict()["inventory"]["spirit_herb"], 0)

    def test_mining_caps_yield_and_cannot_refill_on_reload(self):
        state = Resources.from_dict({
            "veins": {"m2:vein": {"position": [4, 2, 4], "stock": 3, "quality": .5, "minimum_strength": 3}},
            "tools": {"m2:bad": {"strength": 2, "durability": 1}, "m2:pick": {"strength": 6, "durability": 2}},
        })
        self.assertFalse(self.action(state, "mine_vein", "m2:vein", tool="m2:bad", amount=10)["ok"])
        self.assertEqual(self.action(state, "mine_vein", "m2:vein", tool="m2:pick", amount=10)["quantity"], 3)
        state = self.roundtrip(state)
        self.assertFalse(self.action(state, "mine_vein", "m2:vein", tool="m2:pick", amount=10)["ok"])
        self.assertEqual(state.to_dict()["inventory"]["spirit_ore"], 3)
        self.assertEqual(state.to_dict()["tools"]["m2:pick"]["durability"], 1)

    def test_time_gap_cannot_retroactively_apply_new_environment(self):
        state = Resources.from_dict({"plants": {"m2:herb": {"position": [4, 2, 4], "growth_ticks": 90}}})
        self.tick(state)
        self.world.tick += 25
        with self.assertRaises(ValueError):
            state.advance(self.world, self.ledger)
        self.assertEqual(state.to_dict()["last_tick"], 1)

    def test_tiny_missing_charge_cannot_produce_dose_under_opaque_roof(self):
        state = Resources.from_dict({"bottle": {"identity": "m2:bottle", "charge": 1. - 5e-13}})
        self.tick(state)
        self.give_bottle()
        self.chunk.roof.fill(1.)
        self.tick(state)
        self.assertEqual(state.to_dict()["bottle"]["drops"], 0)

    def test_spoilage_uses_each_temperature_and_keeps_degraded_quality_after_reload(self):
        state = Resources.from_dict({"perishables": {
            "m2:unsealed": {"position": [4, 2, 4], "decay_ticks": 12},
            "m2:sealed": {"position": [4, 2, 4], "decay_ticks": 12, "sealed": True},
        }})
        self.chunk.temp.fill(36.)
        self.chunk.humidity.fill(1.)
        self.tick(state, 6)
        lots = state.to_dict()["perishables"]
        self.assertLess(lots["m2:unsealed"]["quality"], lots["m2:sealed"]["quality"])
        self.assertNotEqual(lots["m2:unsealed"]["color"], lots["m2:sealed"]["color"])
        self.assertTrue(self.action(state, "seal_goods", "m2:unsealed", sealed=True)["ok"])
        state = self.roundtrip(state)
        self.chunk.temp.fill(1.)
        self.chunk.humidity.fill(0.)
        self.tick(state, 6)
        cold_quality = state.to_dict()["perishables"]["m2:unsealed"]["quality"]
        self.assertLess(cold_quality, lots["m2:unsealed"]["quality"])
        self.assertGreater(cold_quality, lots["m2:unsealed"]["quality"] - .05)

    def test_partial_temperature_window_makes_a_weaker_pill(self):
        state = Resources.from_dict({
            "inventory": {"spirit_herb": 1},
            "furnaces": {"m2:furnace": {"position": [4, 2, 4], "temperature": 230}},
        })
        self.assertTrue(self.action(state, "start_alchemy", "m2:furnace", recipe="mana_pill")["ok"])
        self.tick(state, 24)
        self.assertTrue(self.action(state, "set_furnace_heat", "m2:furnace", temperature=100)["ok"])
        self.tick(state, 24)
        state = self.roundtrip(state)
        self.world.cultivation_practice.mana = 0.
        self.assertTrue(self.action(state, "use_pill", "mana_pill")["ok"])
        self.assertEqual(self.world.cultivation_practice.mana, 12.5)

    def test_non_finite_temperature_and_oversized_tool_are_rejected(self):
        with self.assertRaises(ValueError):
            validate_action({"kind": "set_furnace_heat", "target": "m2:furnace", "temperature": float("nan")})
        with self.assertRaises(ValueError):
            Resources.from_dict({"tools": {"m2:tool": {"strength": 10**400, "durability": 1}}})

    def test_offscreen_growth_reads_clock_and_weather_before_return(self):
        state = Resources.from_dict({"plants": {"m2:herb": {"position": [4, 2, 4], "growth_ticks": 60}}})
        self.world.day_ticks = 24
        self.world.offscreen_coords = {(0, 0)}
        self.world.remember_passive(self.world.chunks.pop((0, 0)))
        self.chunk.light.fill(0.)
        self.chunk.soil_wetness.fill(0.)
        self.tick(state, 10)
        self.assertEqual(state.to_dict()["plants"]["m2:herb"]["progress"], 0.)
        self.world.weather.rain = 1.
        self.tick(state, 3)
        rainy_growth = state.to_dict()["plants"]["m2:herb"]["progress"]
        self.assertGreater(rainy_growth, 0.)
        self.world.weather.rain = 0.
        self.tick(state, 3)
        self.assertEqual(state.to_dict()["plants"]["m2:herb"]["progress"], rainy_growth)
        self.assertNotIn((0, 0), self.world.chunks)

    def test_living_roots_must_have_water_to_grow(self):
        state = Resources.from_dict({"trees": {
            "m2:healthy": {"position": [4, 2, 4], "growth_ticks": 4},
            "m2:injured": {"position": [4, 2, 4], "growth_ticks": 4, "root_health": .5},
        }})
        self.chunk.soil_wetness.fill(0.)
        self.tick(state)
        self.assertEqual(state.to_dict()["trees"]["m2:healthy"]["progress"], 0.)
        self.chunk.soil_wetness.fill(.8)
        self.tick(state)
        trees = state.to_dict()["trees"]
        self.assertAlmostEqual(trees["m2:healthy"]["progress"], .25)
        self.assertAlmostEqual(trees["m2:injured"]["progress"], .125)

    def test_burnout_leaves_old_trunk_and_dead_roots_cannot_resprout(self):
        position = (4, 2, 4)
        state = Resources.from_dict({"trees": {
            "m2:survivor": {"position": position, "progress": 1, "regrow_ticks": 2},
            "m2:dead-root": {"position": position, "progress": 1, "regrow_ticks": 2, "root_health": .2},
        }})
        for identity in ("m2:survivor", "m2:dead-root"):
            self.world.add(Entity(identity, "live_wood", position, static=True, integrity=0., fuel=0., char_level=1.))
        self.world.tick += 1
        burnout = Event(self.world.tick, "burnout", "m2:survivor", "m2:survivor", position)
        state.advance(self.world, self.ledger, natural_events=[burnout])
        state = self.roundtrip(state)
        self.tick(state, 4)
        trees = state.to_dict()["trees"]
        self.assertEqual(trees["m2:dead-root"]["char_scar"], 1.)
        self.assertEqual(trees["m2:dead-root"]["progress"], 0.)
        self.assertEqual(trees["m2:dead-root"]["identity"], "m2:dead-root")
        new_identity = trees["m2:survivor"]["identity"]
        self.assertNotEqual(new_identity, "m2:survivor")
        self.assertGreater(trees["m2:survivor"]["progress"], 0.)
        self.assertEqual(trees["m2:survivor"]["char_scar"], 1.)
        self.assertEqual(self.world.entities["m2:survivor"].integrity, 0.)
        self.assertIn(new_identity, self.world.entities)

    def test_burnout_event_leaves_scar_when_trunk_is_already_gone(self):
        state = Resources.from_dict({"trees": {"m2:gone": {"position": [4, 2, 4], "progress": 1}}})
        self.world.tick += 1
        event = Event(self.world.tick, "burnout", "m2:gone", "m2:gone", (4, 2, 4))
        state.advance(self.world, self.ledger, natural_events=[event])
        self.assertEqual(state.to_dict()["trees"]["m2:gone"]["char_scar"], 1.)
        self.assertEqual(state.to_dict()["trees"]["m2:gone"]["progress"], 0.)

    def test_market_trade_preserves_money_and_stock_as_price_reacts_to_fills(self):
        state = Resources.from_dict({"coins": 20, "markets": {"m2:stall": {
            "position": [4, 2, 4], "coins": 10, "stock": {"ore": 4}, "prices": {"ore": 3},
        }}})
        purchase = self.action(state, "exchange_goods", "m2:stall", item="ore", amount=2, side="buy")
        self.assertTrue(purchase["ok"])
        self.assertEqual(purchase["total"], 6)
        self.assertEqual(purchase["next_price"], 5)
        state = self.roundtrip(state)
        sale = self.action(state, "exchange_goods", "m2:stall", item="ore", amount=1, side="sell")
        self.assertTrue(sale["ok"])
        self.assertEqual(sale["total"], 5)
        data = state.to_dict()
        self.assertEqual(data["coins"], 19)
        self.assertEqual(data["markets"]["m2:stall"]["coins"], 11)
        self.assertEqual(data["inventory"]["ore"], 1)
        self.assertEqual(data["markets"]["m2:stall"]["stock"]["ore"], 3)

    def test_rejected_exchange_is_atomic_and_accepted_sale_cannot_lower_price_below_one(self):
        state = Resources.from_dict({"coins": 1, "inventory": {"ore": 2}, "markets": {"m2:stall": {
            "position": [4, 2, 4], "coins": 5, "stock": {"ore": 3}, "prices": {"ore": 1},
        }}})
        before = state.to_dict()
        for side, amount in (("buy", 2), ("sell", 3)):
            self.assertFalse(self.action(state, "exchange_goods", "m2:stall", item="ore", amount=amount, side=side)["ok"])
            self.assertEqual(state.to_dict(), before)
        sale = self.action(state, "exchange_goods", "m2:stall", item="ore", amount=2, side="sell")
        self.assertEqual(sale["next_price"], 1)
        self.assertEqual(state.to_dict()["markets"]["m2:stall"]["prices"]["ore"], 1)

    def test_tainan_stall_requires_same_zone_and_society_trader_permission(self):
        position = (437.5, 2, 130)
        self.player.pos = position
        state = Resources.from_dict({"coins": 10, "markets": {"m2:stall": {
            "position": position, "stock": {"ore": 1}, "prices": {"ore": 2},
        }}})
        args = {"item": "ore", "amount": 1, "side": "buy"}
        self.world.cultivation_runtime = CultivationRuntime.from_dict(self.world, {"society": {}})
        self.assertFalse(self.action(state, "exchange_goods", "m2:stall", **args)["ok"])
        self.assertEqual(state.to_dict()["coins"], 10)
        self.world.cultivation_runtime = CultivationRuntime.from_dict(self.world, {
            "society": {"actors": {"player": {"trader": True}}},
        })
        self.player.pos = (438.5, 2, 130)
        self.assertFalse(self.action(state, "exchange_goods", "m2:stall", **args)["ok"])
        self.player.pos = position
        self.assertTrue(self.action(state, "exchange_goods", "m2:stall", **args)["ok"])

    def test_herbs_and_meditation_share_same_air_cell_supply(self):
        state = Resources.from_dict({"plants": {
            "m2:one": {"position": [4, 2, 4], "growth_ticks": 1},
            "m2:two": {"position": [5, 2, 4], "growth_ticks": 1},
            "m2:elsewhere": {"position": [12, 2, 4], "growth_ticks": 1},
        }})
        self.world.tick += 1
        state.breathe(self.world, self.ledger, 1.)
        state.advance(self.world, self.ledger)
        plants = state.to_dict()["plants"]
        self.assertAlmostEqual(plants["m2:one"]["progress"], 1. / 3)
        self.assertAlmostEqual(plants["m2:two"]["progress"], 1. / 3)
        self.assertAlmostEqual(self.world.cultivation_practice.mana, 93. + 1. / 18)
        self.assertEqual(plants["m2:elsewhere"]["progress"], 1.)

    def test_mature_herb_does_not_claim_spirit_from_its_neighbor(self):
        state = Resources.from_dict({"plants": {
            "m2:mature": {"position": [4, 2, 4], "progress": 1, "growth_ticks": 1},
            "m2:young": {"position": [5, 2, 4], "growth_ticks": 1},
        }})
        self.tick(state)
        self.assertEqual(state.to_dict()["plants"]["m2:young"]["progress"], 1.)
