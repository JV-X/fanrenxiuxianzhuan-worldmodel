from unittest import TestCase

from worldmodel.runtime.s5_campaign import GREEN_VIAL, PACK
from worldmodel.runtime.service import SimulationService


class GardenTests(TestCase):
    def test_bottle_to_herb_and_regrowth(self):
        s = SimulationService()
        self.addCleanup(s.close)
        f = s.handle(dict(op='start', ruleset='m2', s5_campaign=True, active_radius=0,
                          flat_ground=0., position=[64., .875, 64.]))
        self.assertIsNone(f['garden']['charge'])
        x, _, z = next(e['pos'] for e in f['entities'] if e['id'] == GREEN_VIAL)
        s.handle(dict(op='teleport', position=[x, .875, z]))
        f = s.handle(dict(op='step', m2_actions=[dict(kind='store_item', actor='m2:player',
                                                     container=PACK, item=GREEN_VIAL)]))
        self.assertIsNotNone(f['garden']['charge'])
        s.handle(dict(op='teleport', position=list(f['garden']['position'])))
        resources = s._simulator.world.cultivation_runtime.components['resources']
        plant = resources.plants['m2:story:hundred-herb-garden']
        plant.progress = .5
        plant.regrow_ticks = 4
        resources.bottle.drops = resources.bottle.drops_generated = 1
        resources.bottle.charge = 1.

        def use(kind):
            choices = s.query(dict(op='m2_state', domain='campaign'))['scene']['interactions']
            action = next(c['action'] for c in choices if c['action']['kind'] == kind)
            return s.handle(dict(op='step', m2_actions=[action]))['garden']

        grown = use('apply_green_liquid')
        self.assertEqual((grown['drops'], grown['progress']), (0, 1.))
        cut = use('harvest_herb')
        self.assertIsNotNone(cut['regrow_at'])
        self.assertEqual(cut['harvested'], 1)
        new = s.handle(dict(op='step', ticks=5))['garden']
        self.assertIsNone(new['regrow_at'])
        self.assertEqual(new['generation'], 1)
