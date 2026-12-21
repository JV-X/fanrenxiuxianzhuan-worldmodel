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
