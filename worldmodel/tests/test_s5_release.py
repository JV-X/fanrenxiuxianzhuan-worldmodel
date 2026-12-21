import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from worldmodel.runtime.s5_release import ACCEPTANCE_CHECKS, accepted_weights, verify_loaded_weights
from worldmodel.runtime.service import SimulationService


class ReleaseBindingTests(TestCase):
    def test_ordinary_pavilion_beast_patrol_crosses_chunk_with_one_identity(self):
        from worldmodel.schema.units import chunk_at

        service = SimulationService()
        self.addCleanup(service.close)
        identity = 'm2:story:armored-pavilion-beast'
        service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True,
                        'seed': 4611686020453509204, 'position': [3324., 27., 2540.], 'active_radius': 1})
        query = {'op': 'm2_state', 'domain': 'ecology', 'visible_only': True}
        start = next(row for row in service.query(query)['scene']['creatures'] if row['id'] == identity)
        service.handle({'op': 'step'})
        history_at_start = service.query({'op': 'm2_identity', 'identity': identity})['state']
        for _ in range(2):
            service.handle({'op': 'step', 'ticks': 100})
            current = service.query({'op': 'm2_identity', 'identity': identity})['state']
            if current['region'] != history_at_start['region']:
                break
        self.assertNotEqual(current['region'], history_at_start['region'])
        shown = [row for row in service.query(query)['scene']['creatures'] if row['id'] == identity]
        self.assertEqual(len(shown), 1)
        self.assertEqual(chunk_at(shown[0]['position'][0], shown[0]['position'][2]), current['region'])
        self.assertEqual(chunk_at(start['position'][0], start['position'][2]), history_at_start['region'])

    def test_ordinary_yellow_maple_practice_post_has_elemental_transitions(self):
        from worldmodel.runtime.s5_campaign import PRACTICE_POST

        service = SimulationService()
        self.addCleanup(service.close)
        snapshot = service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True,
                                   'seed': 4611686020453509204, 'position': [1212.95, 39.07, 255.20],
                                   'active_radius': 1, 'm2_practice': {'realm': 3, 'mana': 600}})
        expected = 600.
        for spell, strength, cost in (('metal', .24, 12), ('wood', .24, 8), ('earth', .24, 10),
                                      ('fire', .47, 10), ('water', 1., 8)):
            started = service.handle({'op': 'step', 'm2_actions': [{'kind': 'begin_cast', 'spell': spell,
                                                                    'target': PRACTICE_POST, 'strength': strength}]})
            self.assertEqual(started['m2_results'][0]['phase'], 'windup')
            self.assertEqual(started['cultivation']['mana'], expected)
            snapshot = service.handle({'op': 'step', 'ticks': 2})
            result = snapshot['m2_results'][0]
            self.assertEqual(result['phase'], 'released')
            expected -= cost * strength
            self.assertAlmostEqual(snapshot['cultivation']['mana'], expected)
            target = next(entity for entity in snapshot['entities'] if entity['id'] == PRACTICE_POST)
            if spell == 'water':
                self.assertGreater(result['effects']['steam'], 0.)
                self.assertFalse(target['burning'])
            elif spell == 'fire':
                self.assertTrue(target['burning'])
            else:
                self.assertGreater(result['damage'], 0.)

    def test_campaign_player_can_equip_relic_after_picking_up_the_original(self):
        service = SimulationService()
        self.addCleanup(service.close)
        item = 'm2:story:golden-mother-child-blades-ep011'
        snapshot = service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True, 'flat_ground': 0,
                                   'position': [1228., .875, 260.], 'active_radius': 0,
                                   'm2_practice': {'realm': 3, 'mana': 300}})
        prop = next(row for row in snapshot['entities'] if row['id'] == item)
        x, _, z = prop['pos']
        service.handle({'op': 'teleport', 'position': [x, .875, z]})
        snapshot = service.handle({'op': 'step', 'actions': [{'kind': 'pickup', 'target': item, 'source': 'player'}]})
        owner = service.query({'op': 'm2_identity', 'identity': item})['state']
        self.assertEqual(owner['holder'], 'm2:player')
        options = service.query({'op': 'm2_state', 'domain': 'campaign'})['scene']['interactions']
        equip = next(row['action'] for row in options if row['action']['kind'] == 'equip_relic')
        self.assertEqual(equip['item'], item)
        before = snapshot['cultivation']['mana']
        equipped = service.handle({'op': 'step', 'm2_actions': [equip]})
        self.assertTrue(equipped['m2_results'][0]['applied'])
        self.assertEqual(before - equipped['cultivation']['mana'], 5.)
        retry = service.handle({'op': 'step', 'm2_actions': [equip]})
        self.assertFalse(retry['m2_results'][0]['applied'])
        self.assertEqual(equipped['cultivation']['mana'], retry['cultivation']['mana'])

    def test_yellow_dragon_front_contacts_and_resolves_from_ordinary_world(self):
        from worldmodel.chunks.m2_geography import LANDMARKS

        service = SimulationService()
        self.addCleanup(service.close)
        x, z = LANDMARKS['huanglong-defense'].center_xz
        service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True, 'flat_ground': 0,
                        'position': [x - 8., .875, z + 2.], 'active_radius': 1,
                        'm2_practice': {'realm': 4, 'mana': 1200}})
        identity = 'm2:mulan-vanguard'
        service.handle({'op': 'step'})
        contact = service.query({'op': 'm2_identity', 'identity': 'm2:huanglong-vanguard-entered'})['state']
        self.assertIsNotNone(contact)
        self.assertTrue(service.query({'op': 'm2_identity', 'identity': identity})['state']['alive'])
        for _ in range(3):
            service.handle({'op': 'step', 'm2_actions': [{'kind': 'cast', 'spell': 'blue_ice_flame',
                                                         'target': identity, 'strength': 1}]})
        battle = service.query({'op': 'm2_state', 'domain': 'society'})['scene']['state']['battles']['huanglong-defense']
        self.assertTrue(battle['attacker_fallen'])
        self.assertFalse(battle['array_breached'])
        self.assertEqual(battle['controller'], 'tiannan')
        self.assertFalse(service.query({'op': 'm2_identity', 'identity': identity})['state']['alive'])
        self.assertTrue(service.query({'op': 'm2_identity', 'identity': identity, 'at_tick': 1})['state']['alive'])

    def test_campaign_sword_case_registers_72_unique_blades_on_first_equip(self):
        service = SimulationService()
        self.addCleanup(service.close)
        item = 'm2:story:bamboo-cloud-swords-ep087'
        snapshot = service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True, 'flat_ground': 0,
                                   'position': [4750., .875, 1164.], 'active_radius': 0,
                                   'm2_practice': {'realm': 3, 'mana': 300}})
        prop = next(row for row in snapshot['entities'] if row['id'] == item)
        x, _, z = prop['pos']
        service.handle({'op': 'teleport', 'position': [x, .875, z]})
        service.handle({'op': 'step', 'actions': [{'kind': 'pickup', 'target': item, 'source': 'player'}]})
        equip = {'kind': 'equip_relic', 'actor': 'm2:player', 'item': item}
        form = {**equip, 'kind': 'form_sword_array'}
        snapshot = service.handle({'op': 'step', 'm2_actions': [equip, form]})
        equipped, formed = snapshot['m2_results']
        self.assertTrue(equipped['applied'])
        self.assertTrue(formed['complete'])
        blades = formed['swords']
        self.assertEqual(len(set(blades)), 72)
        self.assertEqual(snapshot['s5_sword_array']['swords'], blades)
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / '剑阵.json')
            service.handle({'op': 'save', 'path': path})
            restored = service.handle({'op': 'load', 'path': path})
            self.assertEqual(restored['s5_sword_array']['swords'], blades)
            replay = service.handle({'op': 'step', 'm2_actions': [equip, form]})['m2_results']
            self.assertFalse(replay[0]['applied'])
            self.assertEqual(replay[1]['swords'], blades)
            for blade in blades:
                state = service.query({'op': 'm2_identity', 'identity': blade})['state']
                self.assertEqual(state['holder'], 'm2:player')

    def test_accepted_runtime_keeps_the_selected_backends_when_loading_or_switching(self):
        from worldmodel.runtime.service import REFERENCE_BACKENDS

        stage_a = REFERENCE_BACKENDS['A']
        shipped = SimulationService(backends={'A': {'shipped': stage_a}}, default_backends={'A': 'shipped'},
                                    lock_backends=True)
        reference = SimulationService()
        self.addCleanup(shipped.close)
        self.addCleanup(reference.close)
        start = {'op': 'start', 'ruleset': 'm2', 'active_radius': 0, 'flat_ground': 0.}
        opened = shipped.handle(start)
        reference.handle(start)
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / '旧参考世界.json')
            reference.handle({'op': 'save', 'path': path})
            with self.assertRaisesRegex(ValueError, '存档.*模型'):
                shipped.handle({'op': 'load', 'path': path})
        with self.assertRaisesRegex(ValueError, '模型'):
            shipped.handle({'op': 'switch_module', 'stage': 'A', 'backend': 'reference'})
        self.assertEqual(shipped.snapshot()['modules'], opened['modules'])

    def test_receipt_requires_every_check_and_all_six_weights(self):
        checksums = {key: {"sha256": f"{index:064x}", "bytes": 100 + index}
                     for index, key in enumerate("GABCDT", 1)}
        gates = {key: {"status": "passed"} for key in ACCEPTANCE_CHECKS}
        gates["candidate_binding"]["checksums"] = checksums
        receipt = {"stage": "S5-4", "mode": "candidate", "status": "passed", "candidate": gates}
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "S5-4验收.json"
            with self.assertRaises(FileNotFoundError):
                accepted_weights(path)
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, "24 Hz"):
                accepted_weights(path)
            gates["main_loop_p99"]["realtime"] = False
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, "24 Hz"):
                accepted_weights(path)
            gates["main_loop_p99"]["realtime"] = True
            path.write_text(json.dumps(receipt))
            bound = accepted_weights(path)
            verify_loaded_weights(bound, checksums)
            with self.assertRaisesRegex(ValueError, "A"):
                verify_loaded_weights(bound, checksums | {"A": checksums["B"]})
            del checksums["G"]
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, "六簇"):
                accepted_weights(path)
            gates["cold_pond"]["status"] = "failed"
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, "11 项"):
                accepted_weights(path)
            gates["unexpected"] = gates.pop("cold_pond")
            gates["unexpected"]["status"] = "passed"
            path.write_text(json.dumps(receipt))
            with self.assertRaisesRegex(ValueError, "11 项"):
                accepted_weights(path)

    def test_ecology_projection_only_reports_the_current_window(self):
        service = SimulationService()
        self.addCleanup(service.close)
        opened = service.handle({"op": "start", "ruleset": "m2", "flat_ground": 0., "active_radius": 0,
                                 "m2_world": {"ecology": {"creatures": [
                                     {"id": "m2:local", "position": [60., .875, 64.]},
                                     {"id": "m2:distant", "position": [320., .875, 64.]},
                                 ]}}})
        self.assertIn('ecology', opened['m2_observation_domains'])
        query = {'op': 'm2_state', 'domain': 'ecology'}
        whole = service.query(query)['scene']['creatures']
        near = service.query(query | {'visible_only': True})['scene']['creatures']
        self.assertEqual(len(whole), 2)
        self.assertEqual([row['id'] for row in near], ['m2:local'])
        service.handle({'op': 'teleport', 'position': [320., .875, 64.]})
        near = service.query(query | {'visible_only': True})['scene']['creatures']
        self.assertEqual([row['id'] for row in near], ['m2:distant'])

    def test_campaign_opening_places_unique_item_and_restores_its_identity(self):
        service = SimulationService()
        self.addCleanup(service.close)
        opened = service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True, 'active_radius': 0})
        self.assertEqual(opened['cultivation']['realm'], 0)
        identity = 'm2:story:ep003-green-vial'
        self.assertIn(identity, [entity['id'] for entity in opened['entities']])
        actors = service.query({'op': 'm2_state', 'domain': 'ecology'})['scene']['creatures']
        extras = [actor for actor in actors if actor['id'].startswith('m2:crowd:')]
        self.assertEqual(len({actor['id'] for actor in extras}), 10)
        self.assertEqual({actor['faction'] for actor in extras}, {'yellow-maple', 'luoyun', 'ghost-spirit', 'mulan', 'star-palace'})
        constructs = {key for group in (service._simulator.world.entities, *service._simulator.campaign_placements.values(), *(
            row.entities for row in service._simulator.records.offscreen.values())) for key in group}
        self.assertIn('m2:story:hundred-herb-shed', constructs)
        self.assertIn('m2:story:huanglong-pillar', constructs)
        with TemporaryDirectory() as temporary:
            path = str(Path(temporary) / '开局.json')
            service.handle({'op': 'save', 'path': path})
            service.handle({'op': 'load', 'path': path})
            service.handle({'op': 'step'})
            state = service.query({'op': 'm2_identity', 'identity': identity})['state']
            self.assertEqual(state['kind'], 'item')
            self.assertIsNone(state['holder'])
            service.handle({'op': 'save', 'path': path})
            service.handle({'op': 'load', 'path': path})
            service.handle({'op': 'step'})
            ledger = service._simulator.records.cultivation
            self.assertEqual(sum(event['identity'] == identity for _, event in ledger.to_data()), 1)

    def test_unvisited_story_items_load_once_without_replaying_from_world_start(self):
        from worldmodel.runtime.s5_campaign import SWORD_SET

        service = SimulationService()
        self.addCleanup(service.close)
        service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True, 'flat_ground': 0, 'active_radius': 0})
        simulator = service._simulator
        coord, placement = next((coord, rows[SWORD_SET]) for coord, rows in simulator.campaign_placements.items()
                                if SWORD_SET in rows)
        self.assertNotIn(coord, simulator.records.offscreen)
        service.handle({'op': 'step', 'ticks': 4})
        origin = service.query({'op': 'm2_identity', 'identity': SWORD_SET, 'at_tick': 1})['state']
        self.assertEqual(origin['region'], coord)
        with TemporaryDirectory() as temporary:
            path = str(Path(temporary) / '远方原件.json')
            service.handle({'op': 'save', 'path': path})
            service.handle({'op': 'load', 'path': path})
            simulator = service._simulator
            simulator.time_skip = lambda *_: self.fail('从未进入的开局陈设触发了逐步回放')
            x, _, z = placement.pos
            arrival = service.handle({'op': 'teleport', 'position': [x, .875, z]})
        self.assertEqual(arrival['tick'], 4)
        self.assertEqual(sum(entity['id'] == SWORD_SET for entity in arrival['entities']), 1)
        self.assertNotIn(coord, simulator.campaign_placements)
        self.assertEqual(service.query({'op': 'm2_identity', 'identity': SWORD_SET})['state'], origin)

    def test_campaign_dais_reuses_held_permit_and_ruin_claims_once(self):
        from worldmodel.chunks.m2_geography import LANDMARKS
        from worldmodel.runtime.s5_campaign import RUIN, RUIN_CORE, SEA_PORTALS, TRAVEL_PERMIT, TRIPOD
        from worldmodel.runtime.self_test import SEED
        from worldmodel.schema.units import chunk_at

        service = SimulationService()
        self.addCleanup(service.close)
        opened = service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True, 'seed': SEED,
                                 'active_radius': 0, 'm2_practice': {'realm': 3, 'mana': 90.}})
        self.assertIn('campaign', opened['m2_observation_domains'])
        service.handle({'op': 'step'})
        relics = service.query({'op': 'm2_state', 'domain': 'relics'})['scene']

        def travel(position):
            return service.handle({'op': 'teleport', 'position': list(position)})

        def use(action):
            frame = service.handle({'op': 'step', 'm2_actions': [action]})
            return frame['m2_results'][-1], frame

        def interaction():
            choices = service.query({'op': 'm2_state', 'domain': 'campaign'})['scene']['interactions']
            return choices[0]['action']

        origin, destination = (relics['portals'][key]['position'] for key in SEA_PORTALS)
        travel(origin)
        refused, _ = use(interaction())
        self.assertFalse(refused['applied'])
        service.handle({'op': 'step', 'actions': [{'kind': 'pickup', 'target': TRAVEL_PERMIT, 'source': 'player'}]})
        self.assertFalse(service._chunks.collision_ready(destination[0], destination[2]))
        admitted, arrived = use(interaction())
        self.assertTrue(admitted['applied'], admitted)
        self.assertEqual(arrived['player']['pos'], destination)
        self.assertTrue(arrived['collision_ready'])
        self.assertTrue(arrived['collision_prefetched'])
        self.assertEqual(arrived['cultivation']['mana'], 78.)
        state = service.query({'op': 'm2_identity', 'identity': TRAVEL_PERMIT})['state']
        self.assertEqual(state['holder'], 'm2:player')
        returned, home = use(interaction())
        self.assertTrue(returned['applied'], returned)
        self.assertEqual(home['player']['pos'], origin)
        self.assertTrue(home['collision_ready'])
        self.assertTrue(home['collision_prefetched'])
        self.assertEqual(home['cultivation']['mana'], 66.)
        self.assertEqual(service.query({'op': 'm2_identity', 'identity': TRAVEL_PERMIT})['state']['holder'], 'm2:player')

        x, z = LANDMARKS['xutian-inner-hall'].entrance_xz
        ground, _ = service._simulator.world.make_chunk(chunk_at(x, z)).ground(x, z)
        before = travel((x, ground + .875, z))
        early, _ = use({'kind': 'enter_event', 'event': 'xutian'})
        self.assertFalse(early['accepted'])
        remaining = 480 - before['tick'] - 1
        while remaining > 0:
            batch = min(remaining, 240)
            service.handle({'op': 'step', 'ticks': batch})
            remaining -= batch
        admitted, _ = use({'kind': 'enter_event', 'event': 'xutian'})
        self.assertTrue(admitted['accepted'])
        for number, point in enumerate(relics['ruins'][RUIN]['gates'], 1):
            travel(point)
            result, _ = use(interaction())
            self.assertEqual(result['gate'], number)
        travel(relics['formations'][RUIN_CORE]['position'])
        result, broken = use(interaction())
        self.assertTrue(result['applied'])
        self.assertTrue(broken['tripod']['unsealed'])
        self.assertFalse(broken['tripod']['claimed'])
        claim = interaction()
        result, claimed = use(claim)
        self.assertEqual(result['item'], TRIPOD)
        self.assertTrue(claimed['tripod']['owned'])
        self.assertTrue(claimed['tripod']['claimed'])
        with TemporaryDirectory() as temp:
            path = str(Path(temp) / 'claim.json')
            service.handle({'op': 'save', 'path': path})
            loaded = service.handle({'op': 'load', 'path': path})
            self.assertEqual(loaded['tripod'], claimed['tripod'])
        hint = service.query({'op': 'm2_state', 'domain': 'campaign'})['scene']['interactions']
        self.assertEqual(hint, [])
        result, _ = use(claim)
        self.assertFalse(result['applied'])
