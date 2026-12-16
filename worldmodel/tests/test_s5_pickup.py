"""下载包中可走近拾取的剧情物件，按玩家与物件中心的三维距离结算。"""

from math import dist
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from worldmodel.runtime.s5_campaign import GREEN_VIAL, SWORD_SET, TRAVEL_PERMIT
from worldmodel.runtime.service import SimulationService


class StoryPickupTests(TestCase):
    def test_nearby_story_item_survives_save_and_can_be_thrown(self):
        for item, origin in (
            (GREEN_VIAL, [64., .875, 64.]),
            (SWORD_SET, [4748., .875, 1164.]),
            (TRAVEL_PERMIT, [4734., .875, 1113.]),
        ):
            with self.subTest(item=item), TemporaryDirectory() as tmp:
                service = SimulationService()
                self.addCleanup(service.close)
                frame = service.handle({'op': 'start', 'ruleset': 'm2', 's5_campaign': True,
                                        'flat_ground': 0., 'position': origin, 'active_radius': 0})
                prop = next(e for e in frame['entities'] if e['id'] == item)
                self.assertTrue(prop['static'])
                self.assertIn(prop['kind'], ('object', 'container'))
                x, _, z = prop['pos']
                pickup = {'kind': 'pickup', 'target': item, 'source': 'player'}
                service.handle({'op': 'teleport', 'position': [x + 2.1, .875, z]})
                service.handle({'op': 'step', 'actions': [pickup]})
                self.assertIsNone(service.query({'op': 'm2_identity', 'identity': item})['state']['holder'])
                near = service.handle({'op': 'teleport', 'position': [x + 1.5, .875, z]})
                self.assertLess(dist(near['player']['pos'], prop['pos']), 2.)
                service.handle({'op': 'step', 'actions': [pickup]})
                path = str(Path(tmp) / '手持物品.json')
                service.handle({'op': 'save', 'path': path})
                loaded = service.handle({'op': 'load', 'path': path})
                carried = [e['id'] for e in loaded['entities'] if e['attached_to'] == 'player']
                self.assertEqual(carried, [item])
                self.assertEqual(service.query({'op': 'm2_identity', 'identity': item})['state']['holder'], 'm2:player')
                service.handle({'op': 'step', 'actions': [
                    {'kind': 'throw', 'target': item, 'vector': [1., .35, 0.], 'amount': 20.},
                ]})
                self.assertIsNone(service.query({'op': 'm2_identity', 'identity': item})['state']['holder'])
