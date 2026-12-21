from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from worldmodel.runtime.s5_campaign import PACK, SWORD_SET
from worldmodel.runtime.service import SimulationService


class PackTests(TestCase):
    def setUp(self):
        self.s = SimulationService()
        self.addCleanup(self.s.close)
        f = self.s.handle(dict(op='start', ruleset='m2', s5_campaign=True, flat_ground=0,
                               position=[4750., .875, 1164.], active_radius=0,
                               m2_practice={'realm': 3, 'mana': 300}))
        x, _, z = next(e['pos'] for e in f['entities'] if e['id'] == SWORD_SET)
        self.s.handle(dict(op='teleport', position=[x, .875, z]))
        self.s.handle(dict(op='step'))

    def act(self, kind):
        action = dict(kind=kind, actor='m2:player', item=SWORD_SET)
        if kind.endswith('_item'):
            action['container'] = PACK
        return self.s.handle(dict(op='step', m2_actions=[action]))['m2_results'][0]

    def test_full_and_restore(self):
        with patch('worldmodel.runtime.s5_campaign.PACK_CAPACITY', .01):
            self.assertFalse(self.act('store_item')['applied'])
        self.assertIsNone(self.s.query(dict(op='m2_identity', identity=SWORD_SET))['state']['holder'])
        with patch('worldmodel.runtime.s5_campaign.PACK_CAPACITY', .64**3):
            self.assertTrue(self.act('store_item')['applied'])
        self.assertFalse(self.act('store_item')['applied'])
        with TemporaryDirectory() as folder:
            file = str(Path(folder)/'pack.json')
            self.s.handle(dict(op='save', path=file))
            for _ in range(2):
                frame = self.s.handle(dict(op='load', path=file))
                self.assertEqual([e['id'] for e in frame['entities'] if e['container_id']=='player'], [SWORD_SET])
        self.assertTrue(self.act('retrieve_item')['applied'])
        self.assertTrue(self.act('store_item')['applied'])
        self.assertTrue(self.act('equip_relic')['applied'])
        self.assertEqual(len(set(self.act('form_sword_array')['swords'])), 72)

    def test_release_returns_original_to_pack(self):
        self.assertTrue(self.act('store_item')['applied'])
        self.assertTrue(self.act('equip_relic')['applied'])
        self.assertTrue(self.act('form_sword_array')['applied'])
        with patch('worldmodel.runtime.s5_campaign.PACK_CAPACITY', .01):
            self.assertFalse(self.act('detach_relic')['applied'])
        sword = self.s._simulator.world.entities[SWORD_SET]
        self.assertEqual(sword.attached_to, 'player')
        self.assertTrue(self.act('detach_relic')['applied'])
        self.assertIsNone(sword.attached_to)
        self.assertEqual(sword.container_id, 'player')
        self.assertTrue(self.act('equip_relic')['applied'])
        self.assertEqual(len(set(self.act('form_sword_array')['swords'])), 72)

    def test_permit_and_swords_through_both_portals(self):
        from worldmodel.runtime.s5_campaign import SEA_PORTALS, TRAVEL_PERMIT

        self.assertTrue(self.act('store_item')['applied'])
        portals = self.s._simulator.world.cultivation_runtime.components['relics'].portals
        start = portals[SEA_PORTALS[0]]['position']
        self.s.handle(dict(op='teleport', position=list(start)))
        self.s.handle(dict(op='step'))
        pack = dict(kind='store_item', actor='m2:player', item=TRAVEL_PERMIT, container=PACK)
        result = self.s.handle(dict(op='step', m2_actions=[pack]))['m2_results'][0]
        self.assertTrue(result['applied'], result)
        for i, portal in enumerate(SEA_PORTALS):
            action = dict(kind='teleport', actor='m2:player', portal=portal, event_id=f's6:trip:{i}')
            frame = self.s.handle(dict(op='step', m2_actions=[action]))
            result = frame['m2_results'][0]
            self.assertTrue(result['applied'], result)
            self.assertCountEqual(result['moved'], ['player', SWORD_SET, TRAVEL_PERMIT])
            self.assertCountEqual([e['id'] for e in frame['entities'] if e['container_id'] == 'player'],
                                  [SWORD_SET, TRAVEL_PERMIT])

    def test_wing_burst_obeys_landmarks_and_keeps_mana(self):
        from unittest.mock import Mock
        from worldmodel.chunks.m2_geography import LANDMARKS

        x, z = LANDMARKS['spirit-abyss'].center_xz
        frame = self.s.handle(dict(op='teleport', position=[x, .875, z]))
        item = 'm2:story:wind-thunder-wings-ep132'
        u, _, v = next(e['pos'] for e in frame['entities'] if e['id'] == item)
        self.s.handle(dict(op='teleport', position=[u, .875, v]))
        for action in (dict(kind='store_item', container=PACK), dict(kind='equip_relic')):
            action.update(item=item, actor='m2:player')
            result = self.s.handle(dict(op='step', m2_actions=[action]))['m2_results'][0]
            self.assertTrue(result['applied'], result)

        world = self.s._simulator.world
        player = world.entities['player']
        player.stance = 'airborne'
        player.pos = (u, 3., v)
        choices = self.s.query(dict(op='m2_state', domain='campaign'))['scene']['interactions']
        action = next(c['action'] for c in choices if c['action']['kind'] == 'burst_wings')
        mana = world.cultivation_practice.mana
        relics = world.cultivation_runtime.components['relics']
        ledger = self.s._simulator.records.cultivation
        world.landmarks = Mock()
        world.landmarks.sweep.return_value = .3
        self.assertFalse(relics.apply(world, ledger, action)['applied'])
        self.assertEqual(world.cultivation_practice.mana, mana)
        self.assertEqual(player.pos, (u, 3., v))
        world.landmarks.sweep.return_value = 1.
        self.assertTrue(relics.apply(world, ledger, action)['applied'])
        self.assertLess(world.cultivation_practice.mana, mana)
        self.assertFalse(relics.apply(world, ledger, action)['applied'])
