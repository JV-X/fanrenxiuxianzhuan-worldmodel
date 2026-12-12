from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService, serve


class M2ReferenceRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def request(self, **payload):
        output = StringIO()
        serve(self.service, StringIO(json.dumps(payload)), output)
        return json.loads(output.getvalue())

    def send(self, **payload):
        reply = self.request(**payload)
        self.assertTrue(reply["ok"], reply.get("error"))
        return reply

    def test_m1_rejects_reference_extension(self):
        self.send(op="start", flat_ground=0, active_radius=0)
        self.assertFalse(self.request(op="start", flat_ground=0, active_radius=0, m2_world={})["ok"])
        self.assertFalse(self.request(op="step", m2_actions=[])["ok"])
        self.assertEqual(self.send(op="snapshot")["snapshot"]["tick"], 0)

    def test_invalid_scene_action_does_not_change_time_or_manual_ledger(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, m2_world={})
        reply = self.request(op="step", m2_actions=[{"kind": "unknown"}], m2_events=[
            {"kind": "spawn_item", "identity": "m2:item", "region": [0, 0], "event_id": "item"},
        ])
        self.assertFalse(reply["ok"])
        self.assertEqual(self.send(op="snapshot")["snapshot"]["tick"], 0)
        self.assertIsNone(self.send(op="m2_identity", identity="m2:item")["state"])

    def test_scene_save_schema_and_m2_queries(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, m2_world={})
        expected = self.send(op="m2_state")["scene"]
        self.assertEqual(expected, {})
        with TemporaryDirectory() as directory:
            path = Path(directory, "scene.json")
            self.send(op="save", path=str(path))
            payload = json.loads(path.read_text())
            self.assertEqual(payload["save_version"], 4)
            self.assertEqual(payload["world"]["cultivation_runtime"], {})
            self.send(op="start", flat_ground=0, active_radius=0)
            self.assertFalse(self.request(op="m2_state")["ok"])
            self.send(op="load", path=str(path), active_radius=0)
            self.assertEqual(self.send(op="m2_state")["scene"], expected)
            del payload["world"]["cultivation_runtime"]
            path.write_text(json.dumps(payload))
            self.assertFalse(self.request(op="load", path=str(path), active_radius=0)["ok"])
            self.assertEqual(self.send(op="m2_state")["scene"], expected)

    def test_cast_on_real_generated_scene_operand_changes_natural_world_and_uses_mana(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=[4, 1, 6],
                  m2_practice={"realm": 4, "mana": 700},
                  m2_world={"magic": {}}, m2_entities=[
                      {"id": "m2:target", "material": "flesh", "pos": [10, 1, 6], "static": True},
                  ])
        result = self.send(op="step", m2_actions=[
            {"kind": "cast", "spell": "blue_ice_flame", "target": "m2:target", "strength": 0.8},
        ])["snapshot"]
        self.assertTrue(result["m2_results"][0]["applied"])
        target = next(entity for entity in result["entities"] if entity["id"] == "m2:target")
        self.assertLess(target["temp"], 20)
        self.assertLess(result["cultivation"]["mana"], 700)
        self.assertGreater(self.send(op="m2_state", domain="magic")["scene"]["targets"]["m2:target"]["frozen"], 0)

    def test_m2_geography_uses_eight_weights_in_chunk_and_query_after_load(self):
        self.send(op="start", ruleset="m2", m2_world={"geography": True}, active_radius=0)
        chunk = self.send(op="chunk_data", coord=[0, 0])["chunk"]
        self.assertEqual(len(chunk["biome_weights"][0][0]), 8)
        self.assertIn("shenshou-valley", {row["id"] for row in chunk["landmarks"]})
        query = self.send(op="m2_geography", position=[64, 0, 64])
        self.assertEqual(len(query["geography"]["biome_weights"]), 8)
        with TemporaryDirectory() as directory:
            path = str(Path(directory, "m2.json"))
            self.send(op="save", path=path)
            self.send(op="load", path=path)
        self.assertEqual(self.send(op="chunk_data", coord=[0, 0])["chunk"]["biome_weights"], chunk["biome_weights"])

    def test_breakthrough_costs_mana_and_records_unique_milestone(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, m2_world={},
                  m2_practice={"realm": 3, "mana": 500, "progress": 1},
                  m2_field={"base_spirit": 0.8})
        first = self.send(op="step", m2_actions=[{"kind": "breakthrough"}, {"kind": "breakthrough"}])["snapshot"]
        self.assertEqual(first["cultivation"]["realm"], 4)
        self.assertEqual(first["cultivation"]["mana"], 200)
        self.assertEqual(first["cultivation"]["mana_cap"], 1200)
        self.assertEqual(first["cultivation"]["progress"], 0)
        self.assertTrue(first["m2_results"][0]["applied"])
        self.assertFalse(first["m2_results"][1]["applied"])
        omens = [event for event in first["events"] if event["kind"] == "nascent_soul_omen"]
        self.assertEqual(len(omens), 1)
        self.assertEqual(omens[0]["tick"], first["tick"])
        self.assertEqual(len(first["transients"]), 1)
        cleared = self.send(op="step", ticks=120)["snapshot"]
        self.assertFalse(any(event["kind"] == "nascent_soul_omen" for event in cleared["transients"]))
        milestone = self.send(op="m2_identity", identity="m2:player-breakthrough:4")["state"]
        self.assertEqual(milestone, {"kind": "milestone", "region": [0, 0], "tick": 1})

    def test_insufficient_local_spirit_refuses_breakthrough_without_cost(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, m2_world={},
                  m2_practice={"realm": 3, "mana": 500, "progress": 1},
                  m2_field={"base_spirit": 0.01})
        result = self.send(op="step", m2_actions=[{"kind": "breakthrough"}])["snapshot"]
        self.assertEqual(result["cultivation"]["realm"], 3)
        self.assertEqual(result["cultivation"]["mana"], 500)
        self.assertEqual(result["m2_results"][0]["reason"], "spirit_too_low")

    def test_city_perm_denial_prevents_takeoff_via_normal_moves(self):
        from worldmodel.chunks.m2_geography import LANDMARKS

        x, z = LANDMARKS["celestial-sacred-mountain"].center_xz
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, m2_world={"society": {}},
                  position=[x, 1, z])
        response = self.send(op="step", actions=[{"kind": "fly", "target": "player", "vector": [0, 1, 0]}])
        self.assertNotEqual(response["snapshot"]["player"]["stance"], "flying")
        self.assertFalse(response["snapshot"]["m2_results"][0]["accepted"])

    def test_windup_resumes_after_save_and_deducts_mana_only_on_release(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=[4, 1, 6],
                  m2_practice={"realm": 4, "mana": 700}, m2_world={"magic": {}}, m2_entities=[
                      {"id": "m2:target", "material": "flesh", "pos": [10, 1, 6], "static": True},
                  ])
        action = {"kind": "begin_cast", "spell": "blue_ice_flame", "target": "m2:target", "strength": 0.8}
        started = self.send(op="step", m2_actions=[action])["snapshot"]
        self.assertEqual(started["m2_results"][0]["phase"], "windup")
        self.assertEqual(started["cultivation"]["mana"], 700)
        with TemporaryDirectory() as directory:
            path = str(Path(directory, "m2-queued.json"))
            self.send(op="save", path=path)
            self.send(op="load", path=path, active_radius=0)
            resolved = self.send(op="step", ticks=2)["snapshot"]
        self.assertEqual(resolved["m2_results"][0]["phase"], "released")
        self.assertLess(resolved["cultivation"]["mana"], 700)
        self.assertFalse(self.send(op="m2_state", domain="casting")["scene"].get("pending"))

    def test_service_allows_subclass_step_with_original_signature(self):
        class LegacyService(SimulationService):
            def step(self, request):
                return super().step(request)

        self.service = LegacyService()
        self.addCleanup(self.service.close)
        self.send(op="start", flat_ground=0, active_radius=0)
        result = self.send(op="step")
        self.assertEqual(result["snapshot"]["tick"], 1)

    def test_windup_and_instant_cast_share_formation_blocking(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=[6, 1, 6],
                  m2_practice={"realm": 4, "mana": 700}, m2_world={"magic": {}, "relics": {
                      "items": {"m2:stone": {"kind": "spirit_stone"}},
                      "formations": {"m2:wall": {"position": [7, 1, 6], "half": [0.2, 2, 2],
                                                  "channels": {"physical": 1}, "cost": 1}},
                  }}, m2_entities=[{"id": "m2:target", "material": "flesh", "pos": [10, 1, 6], "static": True}])
        self.send(op="step", m2_events=[
            {"kind": "spawn_creature", "identity": "m2:player", "event_id": "p", "region": [0, 0]},
            {"kind": "spawn_item", "identity": "m2:stone", "event_id": "s", "region": [0, 0]},
            {"kind": "transfer_item", "identity": "m2:stone", "event_id": "give", "holder": "m2:player"},
        ], m2_actions=[
            {"kind": "feed_formation", "actor": "m2:player", "formation": "m2:wall", "stone": "m2:stone"},
            {"kind": "set_formation", "actor": "m2:player", "formation": "m2:wall", "enabled": True},
        ])
        self.send(op="teleport", position=[4, 1, 6])
        cast = {"spell": "blue_ice_flame", "target": "m2:target", "strength": 0.8}
        instant = self.send(op="step", m2_actions=[dict(cast, kind="cast")])["snapshot"]
        self.assertEqual(instant["m2_results"][0]["reason"], "blocked")
        self.send(op="step", m2_actions=[dict(cast, kind="begin_cast", windup_ticks=1)])
        resolved = self.send(op="step")["snapshot"]
        self.assertEqual(resolved["m2_results"], [])
        self.assertEqual(resolved["cultivation"]["mana"], 700)

    def test_invalid_entity_shape_is_rejected_before_opening_a_new_world(self):
        self.send(op="start", flat_ground=0, active_radius=0)
        self.send(op="step")
        base = {"id": "m2:test", "material": "rock", "pos": [66, 1, 64]}
        for field, value in (("kind", ["character"]), ("attached_to", ["parent"]),
                             ("container_id", ["container"]), ("support_parent", ["platform"]),
                             ("static", "true"), ("solid", 1)):
            with self.subTest(field=field):
                bad = self.request(op="start", ruleset="m2", flat_ground=0, active_radius=0,
                                   m2_entities=[base | {field: value}])
                self.assertFalse(bad["ok"])
                self.assertEqual(self.send(op="snapshot")["snapshot"]["tick"], 1)

    def test_registered_player_item_follows_normal_cross_chunk_movement(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=[127.75, 2, 64],
                  m2_world={})
        first = self.send(op="step", m2_events=[
            {"kind": "spawn_creature", "identity": "m2:player", "event_id": "p", "region": [0, 0]},
            {"kind": "spawn_item", "identity": "m2:tripod", "event_id": "s", "region": [0, 0]},
            {"kind": "transfer_item", "identity": "m2:tripod", "event_id": "give", "holder": "m2:player"},
        ])["snapshot"]
        self.assertEqual(first["current_chunk"], [0, 0])
        moved = self.send(op="step", actions=[
            {"kind": "waypoint", "target": "player", "vector": [1, 0, 0], "amount": 55},
        ])["snapshot"]
        self.assertEqual(moved["current_chunk"], [1, 0])
        self.assertEqual(self.send(op="m2_identity", identity="m2:tripod")["state"]["region"], [1, 0])
        old = self.send(op="m2_identity", identity="m2:tripod", at_tick=1)["state"]
        self.assertEqual(old["region"], [0, 0])

    def test_load_rejects_saved_ecology_with_missing_global_identity(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, m2_world={
            "ecology": {"creatures": [{"id": "m2:migrant", "position": [120, 1, 64]}]},
        })
        self.send(op="step")
        with TemporaryDirectory() as directory:
            path = Path(directory, "ecology.json")
            self.send(op="save", path=str(path))
            payload = json.loads(path.read_text())
            payload["records"]["cultivation"] = []
            path.write_text(json.dumps(payload))
            self.assertFalse(self.request(op="load", path=str(path), active_radius=0)["ok"])
        self.assertTrue(self.send(op="m2_identity", identity="m2:migrant")["state"]["alive"])

    def test_thin_wood_penetration_is_preserved_when_relic_domain_is_enabled(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=[4, 1, 6],
                  m2_practice={"realm": 4, "mana": 700}, m2_world={"magic": {}, "relics": {}}, m2_entities=[
                      {"id": "m2:dowel", "material": "dry_wood", "pos": [7, 1, 6], "half": [.05, 1, 1],
                       "mass": 1, "static": True},
                      {"id": "m2:target", "material": "flesh", "pos": [10, 1, 6], "static": True},
                  ])
        result = self.send(op="step", m2_actions=[
            {"kind": "cast", "spell": "metal", "target": "m2:target", "strength": 1},
        ])["snapshot"]["m2_results"][0]
        self.assertTrue(result["applied"])
        self.assertGreater(result["damage"], 0)

    def test_destroyed_array_disc_removes_occlusion_before_the_next_action(self):
        player, disc, eye, target = "m2:player", "m2:disc", "m2:array", "m2:target"
        start, end = [4, 1, 6], [10, 1, 6]
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=start,
                  m2_practice={"realm": 2, "mana": 60}, m2_world={
                      "magic": {}, "player_sense": {},
                      "relics": {"items": {disc: {"kind": "array_disc"}}, "formations": {eye: {
                          "position": [6.5, 1, 6], "half": [.5, 1, 1], "energy": 20,
                          "illusion": True, "disc": disc,
                          "channels": {"physical": 1, "visible": 1, "spirit": 1},
                      }}},
                  }, m2_entities=[{"id": target, "material": "flesh", "pos": end, "static": True}])
        opened = self.send(op="step", m2_events=[
            {"kind": "spawn_creature", "identity": player, "event_id": "operator", "region": [0, 0]},
            {"kind": "spawn_item", "identity": disc, "event_id": "disc", "region": [0, 0]},
            {"kind": "transfer_item", "identity": disc, "event_id": "install", "holder": player},
        ], m2_actions=[{"kind": "set_formation", "actor": player, "formation": eye, "enabled": True}])
        self.assertTrue(opened["snapshot"]["m2_results"][0]["applied"])
        cast = {"kind": "cast", "spell": "fire", "target": target, "strength": .25}
        probe = {"kind": "probe_spirit"}
        damage = {"kind": "damage_relic", "actor": player, "item": disc, "amount": 1}
        frame = self.send(op="step", m2_actions=[cast, probe, damage, cast, probe])["snapshot"]
        results = frame["m2_results"]
        before, after = [result for result in results if result.get("spell") == "fire"]
        self.assertEqual(before["reason"], "blocked")
        self.assertTrue(after["applied"], after)
        obscured, clear = [result["clues"] for result in results if result.get("kind") == "probe_spirit"]
        self.assertEqual(obscured, [])
        self.assertEqual([clue["identity"] for clue in clear], [target])
        self.assertEqual(results[2]["durability"], 0)
        self.assertEqual(results[3], {"kind": "formation_disc_lost", "formation": eye})
        self.assertEqual(sum(result.get("kind") == "formation_disc_lost" for result in results), 1)
        signals = self.send(op="m2_state", domain="signals", formation_paths=[[start, end]])["scene"]
        self.assertEqual(signals["formation_fronts"], {})
        self.assertEqual(signals["formation_illusions"], {})
        path, = signals["formation_paths"]
        self.assertEqual([path[key] for key in ("physical", "visible", "spirit")], [0, 0, 0])

    def test_ice_status_and_temperature_agree_for_present_and_offscreen_targets(self):
        def route(leave):
            self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=[4, 1, 6],
                      m2_practice={"realm": 4, "mana": 700}, m2_world={"magic": {}}, m2_entities=[
                          {"id": "m2:target", "material": "flesh", "pos": [10, 1, 6], "static": True},
                      ])
            self.send(op="step", m2_actions=[{"kind": "cast", "spell": "ice",
                                              "target": "m2:target", "strength": 0.1}])
            if leave:
                self.send(op="teleport", position=[260, 1, 6])
            end = self.send(op="step", ticks=60)["snapshot"]
            if leave:
                end = self.send(op="teleport", position=[4, 1, 6])["snapshot"]
            state = self.send(op="m2_state", domain="magic")["scene"]["targets"]["m2:target"]
            target = next(entity for entity in end["entities"] if entity["id"] == "m2:target")
            return state["frozen"], target["temp"]

        present, away = route(False), route(True)
        self.assertEqual(present[0], 0.)
        self.assertEqual(away, present)

    def test_dead_actor_controls_are_filtered_and_one_final_state_is_reported(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, m2_world={}, m2_entities=[
            {"id": "m2:corpse", "material": "flesh", "kind": "character", "pos": [72, .5, 64], "health": 0},
        ])
        step = self.send(op="step", actions=[
            {"kind": "waypoint", "target": "m2:corpse", "vector": [1, 0, 0], "amount": 55},
        ])["snapshot"]
        corpse = next(entity for entity in step["entities"] if entity["id"] == "m2:corpse")
        self.assertAlmostEqual(corpse["pos"][0], 72., places=4)
        self.assertNotEqual(corpse["stance"], "flying")
        signals = self.send(op="m2_state", domain="signals")["scene"]
        self.assertEqual(signals["entities"]["m2:corpse"]["action"], "death")
        self.assertEqual(signals["entities"]["m2:corpse"]["death"], 1.)

    def test_field_signals_keep_thresholded_colors_and_original_strengths(self):
        self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, m2_world={},
                  m2_field={"base_spirit": .7, "sources": [
                      {"kind": "miasma", "position": [64, 1, 64], "radius": 16, "strength": .01},
                  ]})
        sample = self.send(op="m2_environment", positions=[[64, 1, 64]], signals=True)["field"][0]
        self.assertEqual(sample["miasma"], .01)
        self.assertEqual(sample["signals"]["miasma"]["strength"], 0.)
        self.assertEqual(sample["signals"]["spirit"], {"strength": .7, "color": "cyan"})
        alternate = self.send(op="m2_environment", positions=[[64, 1, 64]], signals=True,
                              thresholds={"miasma": .01, "spirit": .8})["field"][0]
        self.assertEqual(alternate["signals"]["miasma"]["strength"], .01)
        self.assertEqual(alternate["signals"]["spirit"]["strength"], 0.)
        self.assertFalse(self.request(op="m2_environment", positions=[[64, 1, 64]], signals=True,
                                      thresholds={"spirit": True})["ok"])

    def test_geography_save_keeps_legacy_land_profile_for_unvisited_ocean_chunks(self):
        from worldmodel.chunks.generator_ref import generate_chunk
        from worldmodel.schema.world_state import WorldKey

        start = self.send(op="start", ruleset="m2", active_radius=0, seed=78,
                          m2_world={"geography": True})["snapshot"]
        with TemporaryDirectory() as directory:
            path = Path(directory, "pre-bathymetry.json")
            self.send(op="save", path=str(path))
            data = json.loads(path.read_text())
            self.assertIs(data["world"]["cultivation_runtime"].pop("geography_seafloor"), True)
            path.write_text(json.dumps(data))
            self.send(op="load", path=str(path), active_radius=0)
            ocean = self.send(op="teleport", position=[5500, 30, 1151])["snapshot"]
            coord = ocean["current_chunk"]
            actual = self.send(op="chunk_data", coord=coord)["chunk"]
            expected = generate_chunk(WorldKey(start["seed"]), tuple(coord))
            self.assertEqual(actual["height"], expected.height.tolist())
            legacy_sea = self.send(op="m2_geography", position=[5500, -20, 1151])["geography"]
            self.assertGreater(legacy_sea["sea_depth_m"], 20)
            self.assertTrue(legacy_sea["submerged"])
            self.send(op="save", path=str(path))
            saved = json.loads(path.read_text())
            self.assertIs(saved["world"]["cultivation_runtime"]["geography_seafloor"], False)
