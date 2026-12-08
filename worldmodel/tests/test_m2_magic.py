import json
import unittest

from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.units import SURFACE_CELL_M
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_magic import MagicState, advance_magic, apply_magic, validate_magic


class MagicTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(53), flat_ground=0.)
        self.chunk = self.world.chunk((0, 0))
        self.practice = CultivationPractice(realm=4, mana=700.)
        self.world.cultivation_practice = self.practice
        self.world.magic_state = MagicState.from_dict({})
        self.player = self.add('player', 'flesh', (4., 1., 6.))

    def add(self, name, material='flesh', pos=(10., 1., 6.), **kwargs):
        obj = Entity(name, material, pos, **kwargs)
        self.world.add(obj)
        return obj

    def cast(self, spell, target, strength=1., **kwargs):
        return apply_magic(self.world, dict(kind='cast', spell=spell, target=target.id, strength=strength, **kwargs))

    def test_invalid_shape_leaves_world_unchanged(self):
        target = self.add('target')
        action = dict(kind='cast', spell='fire', target=target.id, strength=.5)
        for invalid in ({'strength': True}, {'strength': float('nan')}, {'strength': -1}, {'strength': 1.1},
                        {'spell': []}, {'spell': 'unknown'}, {'target': ''}, {'aim': [1, 2]}, {'extra': 0}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_magic(action | invalid)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                apply_magic(self.world, action | invalid)
        self.assertEqual(self.practice.mana, 700.)
        self.assertEqual(target.health, 100.)

    def test_rejected_casts_spend_nothing(self):
        target = self.add('target')
        for realm, mana, where, aim, reason in (
            (1, 90., target.pos, target.pos, 'realm_too_low'),
            (4, 0., target.pos, target.pos, 'insufficient_mana'),
            (4, 700., (36.01, 1., 6.), (36.01, 1., 6.), 'out_of_range'),
            (4, 700., target.pos, (10., 1., 7.2), 'miss'),
        ):
            with self.subTest(reason=reason):
                self.practice.realm, self.practice.mana = realm, mana
                target.pos = where
                result = self.cast('blue_ice_flame', target, aim=aim)
                self.assertFalse(result['applied'])
                self.assertEqual(result['reason'], reason)
                self.assertEqual(self.practice.mana, mana)
                self.assertEqual((target.health, target.temp), (100., 20.))
        result = self.cast('fire', target, 0.)
        self.assertFalse(result['applied'])
        self.assertEqual(self.practice.mana, 700.)

    def test_shielded_and_missing_targets_do_not_take_damage(self):
        target = self.add('target')
        shield = self.add('shield', 'rock', (7., 1., 6.), half=(.3, 2., 2.))
        self.assertEqual(self.cast('fire', target)['reason'], 'blocked')
        self.assertEqual((target.health, shield.health, self.practice.mana), (100., 100., 700.))
        self.world.entities.pop('shield')
        self.world.entities.pop('target')
        self.assertEqual(self.cast('fire', target)['reason'], 'invalid_target')
        self.assertEqual(self.practice.mana, 700.)

    def test_range_boundary_hit_and_duplicate_is_charged_once(self):
        target = self.add('edge', pos=(36., 1., 6.))
        first = self.cast('fire', target, .5)
        after = self.practice.mana
        second = self.cast('fire', target, .5)
        self.assertTrue(first['applied'])
        self.assertTrue(first['damage'] > 0.)
        self.assertLess(after, 700.)
        self.assertEqual(second['reason'], 'duplicate')
        self.assertEqual(self.practice.mana, after)
        self.world.tick += 1
        self.assertTrue(self.cast('fire', target, .5)['applied'])
        self.assertEqual(json.loads(json.dumps(first, allow_nan=False)), first)

    def test_terrain_ridge_blocks_even_when_aimed_correctly(self):
        target = self.add('target')
        self.chunk.height[:, 2] = 5.
        result = self.cast('fire', target)
        self.assertEqual(result['reason'], 'blocked')
        self.assertEqual((target.health, self.practice.mana), (100., 700.))

    def test_fire_ignites_dry_wood_and_equal_water_extinguishes(self):
        dry = self.add('dry', 'dry_wood')
        wet = self.add('wet', 'dry_wood', (10., 1., 9.), wetness=.85)
        self.cast('fire', dry, .4)
        self.cast('fire', wet, .4)
        self.assertTrue(dry.burning)
        self.assertFalse(wet.burning)
        result = self.cast('water', dry, dry.fire_intensity)
        self.assertGreater(result['effects']['steam'], 0.)
        self.assertEqual(result['effects']['water_remaining'], 0.)
        self.assertFalse(dry.burning)
        weak = self.add('weak', 'dry_wood', (9., 1., 4.), burning=True, fire_intensity=.65, temp=340.)
        self.assertTrue(self.cast('water', weak, .25)['applied'])
        self.assertGreater(weak.fire_intensity, 0.)

    def test_excess_water_wets_surface_below_target(self):
        target = self.add('target', 'dry_wood')
        result = self.cast('water', target, .7)
        self.assertGreater(result['effects']['water_remaining'], 0.)
        self.assertGreater(target.wetness, 0.)
        self.assertGreater(self.chunk.water_depth[1, 2], 0.)

    def test_applied_heat_updates_m1_thermal_reserve(self):
        target = self.add('target', 'dry_wood')
        self.cast('fire', target, .5)
        warm = target.heat_energy
        self.assertGreater(warm, 0.)
        self.cast('water', target, 1.)
        self.assertLess(target.heat_energy, warm)

    def test_realm_changes_damage_without_changing_cast_cost(self):
        lower = self.add('lower', pos=(10., 1., 9.))
        higher = self.add('higher', pos=(10., 1., 3.))
        self.practice.realm, self.practice.mana = 1, 100.
        basic = self.cast('fire', lower, .5)
        self.practice.realm = 4
        advanced = self.cast('fire', higher, .5)
        self.assertAlmostEqual(advanced['damage'], basic['damage'] * 1.6)
        self.assertEqual(advanced['mana_spent'], basic['mana_spent'])

    def test_alloy_melting_needs_heat_and_preserves_deformed_shape(self):
        cold = self.add('cold', 'metal', (9., 1., 4.))
        hot = self.add('hot', 'metal', (10., 1., 9.), temp=890.)
        original = hot.half
        self.cast('fire', cold, .05)
        self.assertEqual(self.world.magic_state.to_dict()['targets'].get(cold.id, {}).get('melted', 0.), 0.)
        result = self.cast('fire', hot, .5)
        self.assertGreater(result['effects']['melted'], 0.)
        self.assertLessEqual(result['effects']['melt_energy'], result['effects']['heat_input'])
        self.assertLess(hot.half[1], original[1])
        self.assertGreater(hot.half[0], original[0])
        hot.temp = 500.
        self.world.tick += 1
        changed = hot.half
        advance_magic(self.world)
        self.assertEqual(self.world.magic_state.to_dict()['targets'][hot.id]['melted'], 0.)
        self.assertEqual(hot.half, changed)

    def test_frozen_target_only_thaws_in_positive_temperature(self):
        target = self.add('target')
        self.cast('ice', target)
        for _ in range(24):
            self.world.tick += 1
            advance_magic(self.world)
        self.assertEqual(self.world.magic_state.to_dict()['targets'][target.id]['frozen'], 1.)
        target.temp = 20.
        for _ in range(24):
            self.world.tick += 1
            advance_magic(self.world)
        self.assertLess(self.world.magic_state.to_dict()['targets'][target.id]['frozen'], 1.)

    def test_ordinary_fire_counteracts_ice_but_ice_flame_still_erodes(self):
        target = self.add('target')
        blue = self.cast('blue_ice_flame', target, .6)
        self.assertLess(blue['effects']['cold_flux'], 0.)
        self.assertGreater(blue['effects']['erosion'], 0.)
        self.assertGreater(blue['damage'], 0.)
        self.assertLess(target.temp, 0.)
        frozen = self.world.magic_state.to_dict()['targets'][target.id]['frozen']
        counter = self.cast('fire', target, frozen)
        self.assertEqual(counter['effects']['fire_remaining'], 0.)
        self.assertEqual(self.world.magic_state.to_dict()['targets'][target.id]['erosion'], blue['effects']['erosion'])

    def test_bane_lightning_consumes_evil_before_ordinary_component(self):
        evil = self.add('evil', pos=(10., 1., 9.))
        plain = self.add('plain', pos=(10., 1., 4.))
        self.world.magic_state = MagicState.from_dict({'targets': {evil.id: {'demonic': .4, 'ghost': .2}}})
        bane = self.cast('bane_lightning', evil, .65)
        normal = self.cast('bane_lightning', plain, .65)
        self.assertAlmostEqual(bane['effects']['demonic_removed'], .4)
        self.assertAlmostEqual(bane['effects']['ghost_removed'], .2)
        self.assertLess(bane['effects']['ordinary_lightning'], normal['effects']['ordinary_lightning'])
        self.assertGreater(bane['damage'], normal['damage'])
        self.assertEqual(normal['effects']['ghost_removed'], 0.)
        state = self.world.magic_state.to_dict()['targets'][evil.id]
        self.assertEqual((state['demonic'], state['ghost']), (0., 0.))

    def test_golden_light_depends_on_ghost_and_ward(self):
        ghost = self.add('ghost', pos=(10., 1., 9.), solid=False)
        ordinary = self.add('ordinary', pos=(10., 1., 4.))
        warded = self.add('warded', pos=(11., 1., 6.))
        self.world.magic_state = MagicState.from_dict({'targets': {
            ghost.id: {'ghost': .8}, warded.id: {'ghost': .8, 'ward': 1.}, ordinary.id: {'demonic': .6},
        }})
        self.assertGreater(self.cast('golden_light', ghost, .6)['effects']['ghost_removed'], 0.)
        self.assertEqual(self.cast('golden_light', warded, .6)['effects']['ghost_removed'], 0.)
        self.assertEqual(self.cast('golden_light', ordinary, .6)['effects']['ghost_removed'], 0.)
        self.assertEqual(ordinary.health, 100.)

    def test_lightning_uses_connected_metal_and_stops_at_soil(self):
        rod = self.add('rod', 'metal', (10., .5, 6.))
        join = self.add('join', 'metal', (11., .5, 6.))
        exposed = self.add('exposed', pos=(12., .5, 6.))
        self.cast('lightning', rod)
        self.assertLess(exposed.health, 100.)
        exposed.health = 100.
        join.material = 'soil'
        self.world.tick += 1
        self.cast('lightning', rod)
        self.assertEqual(exposed.health, 100.)

    def test_weak_lightning_reaches_adjacent_conductor(self):
        rod = self.add('rod', 'metal', (10., .5, 6.))
        exposed = self.add('exposed', pos=(11., .5, 6.))
        result = self.cast('lightning', rod, .02)
        self.assertLess(exposed.health, 100.)
        self.assertLessEqual(sum(result['effects']['charges'].values()), .02 + 1e-9)

    def test_lightning_water_bridge_conserves_branches_and_can_be_cut(self):
        rod = self.add('rod', 'metal', (10., .5, 6.))
        left = self.add('left', pos=(13., .5, 6.))
        right = self.add('right', pos=(15., .5, 6.))
        self.chunk.water_depth[1, 2:4] = .7
        first = self.cast('lightning', rod)
        self.assertLess(left.health, 100.)
        self.assertLess(right.health, 100.)
        self.assertLessEqual(sum(first['effects']['charges'].values()), 1. + 1e-9)
        left.health = right.health = 100.
        self.world.tick += 1
        self.chunk.water_depth[1, 3] = 0.
        self.cast('lightning', rod)
        self.assertEqual((left.health, right.health), (100., 100.))
        self.world.tick += 1
        self.chunk.water_depth[1, 3] = .7
        self.add('embankment', 'soil', (3. * SURFACE_CELL_M, 1., 6.), half=(.3, 2., 2.))
        self.cast('lightning', rod)
        self.assertEqual((left.health, right.health), (100., 100.))

    def test_metal_technique_penetrates_thin_wood_and_respects_mass(self):
        target = self.add('target', mass=80.)
        light_wood = self.add('wood', 'dry_wood', (7., 1., 6.), half=(.1, .8, .8))
        self.assertTrue(self.cast('metal', target)['applied'])
        first_speed = target.vel[0]
        self.assertGreater(first_speed, 0.)
        target.vel = (0., 0., 0.)
        self.world.tick += 1
        light_wood.material = 'metal'
        self.assertEqual(self.cast('metal', target)['reason'], 'blocked')
        self.assertEqual(target.vel[0], 0.)
        self.world.entities.pop('wood')
        self.world.tick += 1
        target.mass = 160.
        self.cast('metal', target)
        next_speed = target.vel[0]
        target.mass = 80.
        target.vel = (0., 0., 0.)
        self.world.tick += 1
        self.cast('metal', target)
        self.assertAlmostEqual(target.vel[0], next_speed * 2.)

    def test_magic_state_round_trip_retains_damage_and_rejects_invalid_values(self):
        target = self.add('target')
        self.cast('blue_ice_flame', target, .7)
        encoded = json.loads(json.dumps(self.world.magic_state.to_dict(), allow_nan=False))
        self.world.magic_state = MagicState.from_dict(encoded)
        self.assertEqual(self.world.magic_state.to_dict(), encoded)
        self.assertEqual(self.cast('blue_ice_flame', target, .7)['reason'], 'duplicate')
        for data in ({'targets': {target.id: {'ghost': 2.}}}, {'targets': {target.id: {'ward': True}}},
                     {'targets': {target.id: {'wounds': float('nan')}}}, {'recent_tick': -1}):
            with self.subTest(data=data), self.assertRaises(ValueError):
                MagicState.from_dict(data)


if __name__ == '__main__':
    unittest.main()
