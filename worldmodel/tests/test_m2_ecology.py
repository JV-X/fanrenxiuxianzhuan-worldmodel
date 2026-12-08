import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService, serve
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.protocol import Event
from worldmodel.schema.units import TICK_RATE
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim import m2_ecology
from worldmodel.sim.engine import Simulator
from worldmodel.sim.m2_runtime import CultivationRuntime


def creature(name, x, z=20, **data):
    return {"id": f"m2:{name}", "position": [x, 1, z], **data}


def resource(name, kind, x, z=20, **data):
    return {"id": name, "kind": kind, "position": [x, 1, z], **data}


def world_with_light(light=1.):
    world = WorldState(WorldKey(1), flat_ground=0.)
    world.chunk((0, 0)).light.fill(light)
    return world


def tick(world, ecology, ledger=None, **kwargs):
    world.tick += 1
    events = ecology.step(world, **kwargs)
    if ledger is not None:
        ledger.commit(world.tick, ledger.prepare(world.tick, events))
    return events


class EcologyTests(unittest.TestCase):
    def test_demonic_air_applies_guard_before_accumulating_and_damages_only_above_threshold(self):
        world = world_with_light()
        world.cultivation_runtime = CultivationRuntime.from_dict(world, {'atmosphere': {'cells': [
            {'kind': 'demonic', 'cell': [2, 1, 2], 'amount': 1.},
        ]}})
        ecology = m2_ecology.Ecology.from_dict({'creatures': [
            creature('exposed', 20, speed=0.), creature('guarded', 20, speed=0., demonic_guard=.5),
            creature('sealed', 20, speed=0., demonic_guard=1.),
        ]})
        for _ in range(8):
            tick(world, ecology)
        exposed, guarded, sealed = (ecology.creatures[f'm2:{name}'] for name in ('exposed', 'guarded', 'sealed'))
        self.assertAlmostEqual(exposed.demonic_erosion, 1 / 3)
        self.assertEqual(exposed.health, 100.)
        tick(world, ecology)
        self.assertAlmostEqual(exposed.demonic_erosion, .375)
        self.assertAlmostEqual(exposed.health, 100. - .25 / 24.)
        self.assertAlmostEqual(guarded.demonic_erosion, .1875)
        self.assertEqual(guarded.health, 100.)
        self.assertEqual((sealed.demonic_erosion, sealed.health), (0., 100.))

    def test_demonic_threshold_equality_and_recovery_persist_offscreen(self):
        world = world_with_light()
        world.cultivation_runtime = CultivationRuntime.from_dict(world, {'atmosphere': {'cells': [
            {'kind': 'demonic', 'cell': [20, 1, 2], 'amount': .36},
        ]}})
        ecology = m2_ecology.Ecology.from_dict({'creatures': [
            creature('offscreen', 164, speed=0., demonic_erosion=.335),
        ]})
        tick(world, ecology)
        actor = ecology.creatures['m2:offscreen']
        self.assertAlmostEqual(actor.demonic_erosion, .35)
        self.assertEqual(actor.health, 100.)
        self.assertEqual(set(world.chunks), {(0, 0)})
        ecology = m2_ecology.Ecology.from_dict(json.loads(json.dumps(ecology.to_dict())))
        actor = ecology.creatures['m2:offscreen']
        actor.position = (172., 1., 20.)
        tick(world, ecology)
        self.assertAlmostEqual(actor.demonic_erosion, .35 - .1 / 24.)
        self.assertEqual(actor.health, 100.)
        self.assertEqual(set(world.chunks), {(0, 0)})

    def test_malice_offsets_directions_and_sight_then_alert_decays_in_clean_air(self):
        world = world_with_light(.1)
        world.cultivation_runtime = CultivationRuntime.from_dict(world, {'atmosphere': {'cells': [
            {'kind': 'malice', 'cell': [2, 1, 2], 'amount': 1.},
        ]}})
        ecology = m2_ecology.Ecology.from_dict({'creatures': [
            creature('observer', 20, realm=2, vision_angle=70., speed=0.),
            creature('target', 24, speed=0.), creature('clean', 36, realm=2, speed=0.),
        ], 'resources': [resource('nest', 'nest', 20, capacity=3)], 'signals': [
            {'id': 'noise', 'kind': 'sound', 'position': [24, 1, 20], 'strength': 1.},
            {'id': 'odor', 'kind': 'scent', 'position': [24, 1, 20], 'strength': 1.},
        ]})
        out = ecology.perceive(world, 'm2:observer')
        clean = ecology.perceive(world, 'm2:clean')
        self.assertNotIn('m2:target', out['vision'])
        self.assertEqual(clean['hearing'][0]['direction'], (-1., 0., 0.))
        for channel in ('hearing', 'smell', 'spirit'):
            self.assertAlmostEqual(out[channel][0]['direction'][0], 2**-.5)
            self.assertAlmostEqual(out[channel][0]['direction'][2], 2**-.5)
        ecology.signals.clear()
        for _ in range(12):
            tick(world, ecology)
        actor = ecology.creatures['m2:observer']
        self.assertAlmostEqual(actor.malice_alert, .5)
        self.assertNotEqual(actor.intent.kind, 'rest')
        actor.position = (36., 1., 20.)
        for _ in range(24):
            tick(world, ecology)
        self.assertAlmostEqual(actor.malice_alert, .25)
        self.assertEqual(actor.intent.kind, 'rest')

    def test_malice_uses_the_same_bearing_and_accumulation_offscreen_and_after_reload(self):
        conditions = {'atmosphere': {'cells': [{'kind': 'malice', 'cell': [20, 1, 2], 'amount': .5}]}}
        config = {'creatures': [creature('observer', 164, speed=0.)], 'signals': [
            {'id': 'noise', 'kind': 'sound', 'position': [168, 1, 20], 'strength': 1.},
        ]}
        results = []
        for loaded in (True, False):
            world = world_with_light()
            if loaded:
                world.chunk((1, 0)).light.fill(1.)
            world.cultivation_runtime = CultivationRuntime.from_dict(world, conditions)
            ecology = m2_ecology.Ecology.from_dict(config)
            for _ in range(TICK_RATE):
                tick(world, ecology)
            restored = m2_ecology.Ecology.from_dict(json.loads(json.dumps(ecology.to_dict())))
            tick(world, restored)
            view = restored.perceive(world, 'm2:observer')
            self.assertEqual((1, 0) in world.chunks, loaded)
            results.append((view, restored.creatures['m2:observer'].malice_alert))
        self.assertEqual(results[0], results[1])
        self.assertAlmostEqual(results[0][1], 25 / 48.)
        self.assertAlmostEqual(results[0][0]['hearing'][0]['direction'][2], .382683432365)

    def test_active_formation_only_attenuates_its_own_sensory_channel(self):
        for channel in ('physical', 'visible', 'spirit'):
            with self.subTest(channel=channel):
                world = world_with_light()
                world.cultivation_runtime = CultivationRuntime.from_dict(world, {'relics': {'formations': {
                    'm2:ward': {'position': [22, 1, 20], 'half': [.5, 2, 2], 'channels': {channel: 1.},
                                'energy': 20, 'active': True, 'illusion': True},
                }}})
                ecology = m2_ecology.Ecology.from_dict({'creatures': [
                    creature('observer', 20, realm=2), creature('target', 24),
                ], 'signals': [{'id': 'noise', 'kind': 'sound', 'position': [24, 1, 20], 'strength': 1.}]})
                before = ecology.perceive(world, 'm2:observer')
                self.assertEqual('m2:target' in before['vision'], channel != 'visible')
                self.assertEqual(any(row.get('identity') == 'm2:target' for row in before['spirit']), channel != 'spirit')
                self.assertEqual(before['hearing'], [{'direction': (1., 0., 0.), 'strength': .8}])
                world.cultivation_runtime.components['relics'].formations['m2:ward']['active'] = False
                after = ecology.perceive(world, 'm2:observer')
                self.assertIn('m2:target', after['vision'])
                self.assertEqual(after['spirit'][0]['identity'], 'm2:target')

    def test_physical_channel_reduces_stride_without_using_illusion_as_solid(self):
        for attenuation, expected in ((0., 21.), (.5, 20.5), (1., 20.)):
            with self.subTest(attenuation=attenuation):
                world = world_with_light()
                world.cultivation_runtime = CultivationRuntime.from_dict(world, {'relics': {'formations': {
                    'm2:ward': {'position': [20.4, 1, 20], 'half': [.1, 2., 2.],
                                'channels': {'physical': attenuation, 'visible': 1.},
                                'energy': 20, 'active': True, 'illusion': True},
                }}})
                ecology = m2_ecology.Ecology.from_dict({'creatures': [creature('walker', 20, speed=24.)]})
                tick(world, ecology)
                tick(world, ecology)
                self.assertEqual(ecology.creatures['m2:walker'].position[0], expected)

    def test_vision_uses_light_cone_range_and_world_wall(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("observer", 20), creature("front", 32), creature("behind", 14),
            creature("too_far", 53),
        ]})
        view = lambda: ecology.perceive(world, "m2:observer")["vision"]
        self.assertEqual(set(view()), {"m2:front"})
        world.chunks[0, 0].light.fill(.05)
        self.assertEqual(view(), {})
        world.chunks[0, 0].light.fill(1.)
        world.add(Entity("wall", "rock", (26, 1, 20), half=(.5, 2, 3), static=True))
        self.assertEqual(view(), {})

    def test_geometry_respects_terrain_edited_after_a_flat_start(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({'creatures': [
            creature('observer', 20), creature('target', 32),
        ]})
        self.assertIn('m2:target', ecology.perceive(world, 'm2:observer')['vision'])
        world.chunks[0, 0].height[4:7, 6:8] = 4.
        self.assertNotIn('m2:target', ecology.perceive(world, 'm2:observer')['vision'])

    def test_m1_sound_is_directional_and_wall_drops_it_below_default_threshold(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("observer", 20), creature("source", 12),
        ]})
        sound = Event(1, "sound", "m2:source", "m2:source", (12, 1, 20), .8, 12)
        tick(world, ecology, sounds=[sound])
        evidence = ecology.perceive(world, "m2:observer", sounds=[sound])["hearing"]
        self.assertEqual(evidence, [{"direction": (-1., 0., 0.), "strength": .4}])
        self.assertEqual(ecology.creatures["m2:observer"].heading, (1., 0., 0.))
        tick(world, ecology, sounds=[sound])
        self.assertEqual(ecology.creatures["m2:observer"].heading, (-1., 0., 0.))
        world.add(Entity("wall", "rock", (16, 1, 20), half=(.5, 2, 3), static=True))
        self.assertEqual(ecology.perceive(world, "m2:observer", sounds=[sound])["hearing"], [])

    def test_offscreen_wall_blocks_sound_without_reloading_chunk(self):
        world = world_with_light()
        simulator = Simulator(world)
        world.add(Entity("wall", "rock", (16, 1, 20), half=(.5, 2, 3), static=True))
        ecology = m2_ecology.Ecology.from_dict({"creatures": [creature("observer", 20)], "signals": [
            {"id": "sound", "kind": "sound", "position": [12, 1, 20], "strength": 1.},
        ]})
        self.assertEqual(ecology.perceive(world, "m2:observer")["hearing"], [])
        simulator.unload((0, 0))
        evidence = ecology.perceive(world, "m2:observer", offscreen=simulator.records.offscreen)
        self.assertEqual(evidence["hearing"], [])
        self.assertNotIn((0, 0), world.chunks)

    def test_scent_responds_to_wind_and_persists_as_direction_when_source_sealed(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("observer", 30), creature("other_side", 10),
        ], "signals": [{"id": "fragrance", "kind": "scent", "position": [20, 1, 20], "strength": .9}]})
        chunk = world.chunks[0, 0]
        chunk.wind[..., 0] = 4.
        tick(world, ecology)
        view = ecology.perceive(world, "m2:observer")["smell"]
        other_side = ecology.perceive(world, "m2:other_side")["smell"]
        self.assertGreater(view[0]["strength"], other_side[0]["strength"] if other_side else 0.)
        first = ecology.creatures["m2:observer"].last_scent
        chunk.wind[..., 2] = 3.
        changed = ecology.perceive(world, "m2:observer")["smell"][0]["direction"]
        self.assertNotEqual(changed, first)
        snapshot = ecology.to_dict()
        snapshot["signals"][0]["sealed"] = True
        ecology = m2_ecology.Ecology.from_dict(snapshot)
        tick(world, ecology)
        self.assertEqual(ecology.perceive(world, "m2:observer")["smell"], [])
        self.assertEqual(ecology.creatures["m2:observer"].last_scent, first)

    def test_spirit_concealment_requires_mana_and_barrier_leaves_ordinary_vision(self):
        world = world_with_light()
        settings = {"creatures": [
            creature("observer", 20, realm=2), creature("target", 28, realm=1,
                mana=1., aura=1., concealment=.95), creature("mortal", 21), creature("out_of_range", 37),
        ]}
        ecology = m2_ecology.Ecology.from_dict(settings)
        blocked = ecology.perceive(world, "m2:observer")
        self.assertNotIn("m2:target", {row.get("identity") for row in blocked["spirit"]})
        ecology.creatures["m2:target"].mana = 0.
        self.assertIn("m2:target", {row.get("identity") for row in ecology.perceive(world, "m2:observer")["spirit"]})
        self.assertEqual(ecology.perceive(world, "m2:mortal")["spirit"], [])
        settings["barriers"] = [{"center": [24, 1, 20], "half": [1, 2, 3], "attenuation": 1.}]
        ecology = m2_ecology.Ecology.from_dict(settings)
        ecology.creatures["m2:target"].mana = 0.
        sense = ecology.perceive(world, "m2:observer")
        self.assertIn("m2:target", sense["vision"])
        self.assertNotIn("m2:target", {row.get("identity") for row in sense["spirit"]})
        self.assertNotIn("m2:out_of_range", {row.get("identity") for row in sense["spirit"]})

    def test_resources_consumed_after_contact_and_unreachable_food_is_untouched(self):
        world = world_with_light()
        world.add(Entity("wall", "rock", (21, 1, 20), half=(.2, 2, 3), static=True))
        ecology = m2_ecology.Ecology.from_dict({
            "creatures": [creature("browser", 20, hunger=.7, thirst=.8, speed=6.)],
            "resources": [resource("food", "food", 22), resource("water", "water", 19)],
        })
        actor = ecology.creatures["m2:browser"]
        tick(world, ecology)
        self.assertEqual(actor.intent.kind, "drink")
        self.assertEqual(actor.position, (20., 1., 20.))
        self.assertEqual(ecology.resources["water"].stock, 1.)
        for _ in range(8):
            tick(world, ecology)
        self.assertLess(actor.thirst, .6)
        self.assertLess(ecology.resources["water"].stock, 1.)
        self.assertEqual(ecology.resources["food"].stock, 1.)

    def test_nest_reservations_and_living_group_leader_are_deterministic(self):
        world = world_with_light(.05)
        ecology = m2_ecology.Ecology.from_dict({
            "creatures": [creature("z_group", 20, group="herd"), creature("c_solo", 30),
                creature("a_dead", 22, group="herd", health=0.), creature("b_group", 40, group="herd")],
            "resources": [resource("den", "nest", 20, capacity=1), resource("other_den", "nest", 30, capacity=1)],
        })
        tick(world, ecology)
        intents = {name: creature.intent for name, creature in ecology.creatures.items()}
        self.assertEqual(intents["m2:b_group"].target, "other_den")
        self.assertEqual(intents["m2:c_solo"].target, "den")
        self.assertEqual((intents["m2:z_group"].kind, intents["m2:z_group"].target), ("follow", "m2:b_group"))
        self.assertEqual(intents["m2:a_dead"].kind, "dead")

    def test_incumbent_does_not_lose_a_full_nest_to_new_lower_id_candidate(self):
        world = world_with_light(.05)
        ecology = m2_ecology.Ecology.from_dict({
            "creatures": [creature("a_seeker", 20, thirst=.61), creature("z_incumbent", 22)],
            "resources": [resource("den", "nest", 22), resource("pond", "water", 20)],
        })
        tick(world, ecology)
        tick(world, ecology)
        self.assertEqual(ecology.creatures["m2:z_incumbent"].intent.target, "den")
        self.assertEqual(ecology.creatures["m2:a_seeker"].intent.kind, "patrol")

    def test_patrol_advances_to_another_waypoint_when_first_is_blocked(self):
        world = world_with_light()
        world.add(Entity("wall", "rock", (20.2, 1, 20), half=(.1, 2, .2), static=True))
        ecology = m2_ecology.Ecology.from_dict({"creatures": [creature(
            "walker", 20, speed=6., territory_radius=3., waypoints=[[22, 1, 20], [20, 1, 22]],
        )]})
        for _ in range(6):
            tick(world, ecology)
        actor = ecology.creatures["m2:walker"]
        self.assertEqual(actor.position[0], 20.)
        self.assertGreater(actor.position[2], 20.)

    def test_predator_waits_a_tick_and_cannot_hit_target_that_flees_out_of_range(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("predator", 20, predator=True, size=2., hunger=.85),
            creature("prey", 21, speed=30., heading=[-1, 0, 0]),
        ]})
        predator = ecology.creatures["m2:predator"]
        prey = ecology.creatures["m2:prey"]
        tick(world, ecology)
        self.assertEqual(predator.intent.kind, "strike")
        self.assertEqual(prey.intent.kind, "flee")
        self.assertEqual(prey.health, 100.)
        tick(world, ecology)
        self.assertGreater(prey.position[0], 22.)
        self.assertEqual(prey.health, 100.)

    def test_pending_predation_misses_when_prey_vanishes_in_smoke(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("predator", 20, predator=True, size=2., hunger=.82),
            creature("prey", 21, speed=0.),
        ]})
        tick(world, ecology)
        self.assertEqual(ecology.creatures["m2:predator"].intent.kind, "strike")
        world.chunks[0, 0].smoke.fill(1.)
        tick(world, ecology)
        self.assertEqual(ecology.creatures["m2:prey"].health, 100.)

    def test_caught_prey_provides_finite_food_without_reappearing_after_death(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("predator", 20, predator=True, size=2., hunger=.82),
            creature("prey", 21, speed=0., health=10.),
        ]})
        ledger = CultivationLedger()
        tick(world, ecology, ledger)
        tick(world, ecology, ledger)
        self.assertLess(ecology.creatures["m2:predator"].hunger, .2)
        self.assertEqual(ecology.resources["m2:prey:remains"].stock, .25)
        for _ in range(15):
            tick(world, ecology, ledger)
        self.assertEqual([row[1]["kind"] for row in ledger.to_data()].count("kill_creature"), 1)
        self.assertEqual(ecology.resources["m2:prey:remains"].stock, .25)

    def test_nascent_soul_escapes_once_and_full_seal_prevents_escape(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("allowed", 20, realm=4, escape=True, health=0.),
            creature("sealed", 40, realm=4, escape=True, health=0.),
            creature("lower", 55, realm=3, escape=True, health=0.),
        ], "barriers": [{"center": [40, 1, 20], "half": [2, 2, 2]}]})
        ledger = CultivationLedger()
        tick(world, ecology, ledger)
        tick(world, ecology, ledger)
        self.assertIn("m2:allowed:nascent_soul", ecology.creatures)
        self.assertNotIn("m2:sealed:nascent_soul", ecology.creatures)
        self.assertNotIn("m2:lower:nascent_soul", ecology.creatures)
        self.assertFalse(ledger.inspect("m2:allowed", 2)["alive"])
        self.assertTrue(ledger.inspect("m2:allowed:nascent_soul", 2)["alive"])
        self.assertEqual(sum(row[1]["identity"] == "m2:allowed:nascent_soul" for row in ledger.to_data()), 1)

    def test_spell_uses_mana_cooldown_and_swaps_to_flight_at_low_health(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("caster", 20, realm=1, mana=20., faction="one"),
            creature("enemy", 26, speed=0., faction="two", resistance=.5, heading=[-1, 0, 0]),
        ]})
        caster, enemy = ecology.creatures["m2:caster"], ecology.creatures["m2:enemy"]
        tick(world, ecology)
        self.assertEqual(caster.intent.kind, "cast")
        self.assertEqual(enemy.health, 100.)
        tick(world, ecology)
        self.assertLess(enemy.health, 100.)
        self.assertGreater(enemy.health, 80.)
        self.assertLess(caster.mana, 20.)
        self.assertNotEqual(caster.intent.kind, "cast")
        caster.health = 20.
        tick(world, ecology)
        self.assertEqual(caster.intent.kind, "flee")

    def test_injury_slows_frozen_stops_and_thaw_allows_movement(self):
        world = world_with_light()
        ecology = m2_ecology.Ecology.from_dict({"creatures": [
            creature("healthy", 20, 10), creature("injured", 20, 20, injury=.7),
            creature("frozen", 20, 30, frozen=.81),
        ]})
        for _ in range(TICK_RATE):
            tick(world, ecology)
        healthy = ecology.creatures["m2:healthy"]
        injured = ecology.creatures["m2:injured"]
        frozen = ecology.creatures["m2:frozen"]
        self.assertGreater(healthy.position[0], injured.position[0])
        self.assertGreater(injured.position[0], 20.)
        self.assertAlmostEqual(frozen.position[0], 20.)
        for _ in range(2 * TICK_RATE):
            tick(world, ecology)
        self.assertGreater(frozen.position[0], 20.)

    def test_death_and_cross_region_migration_match_active_offscreen_and_split_save(self):
        total = 600 * TICK_RATE

        def run(streams, split):
            world = world_with_light(.05)
            world.chunk((1, 0)).light.fill(.05)
            simulator = Simulator(world, stages=(lambda *args: None,) * 4)
            ecology = m2_ecology.Ecology.from_dict({"creatures": [
                creature("migrant", 127.8, thirst=.9, health=5., poison=1., speed=6.),
                creature("survivor", 100., injury=.8, health=75., poison=.01, speed=0.),
            ], "resources": [resource("water", "water", 131)]})
            ledger = CultivationLedger()
            for index in range(total):
                if index in streams:
                    for coord in ((0, 0), (1, 0)):
                        if coord in simulator.records.offscreen:
                            simulator.restore(coord)
                        simulator.unload(coord)
                tick(world, ecology, ledger, offscreen=simulator.records.offscreen)
                if split and index == total // 2:
                    ecology = m2_ecology.Ecology.from_dict(json.loads(json.dumps(ecology.to_dict())))
                    ledger = CultivationLedger.from_data(json.loads(json.dumps(ledger.to_data())), world.tick)
            if streams:
                self.assertNotIn((0, 0), world.chunks)
                simulator.restore((0, 0))
                simulator.restore((1, 0))
            return ledger, ecology

        active, animal = run((), False)
        self.assertEqual([event[1]["kind"] for event in active.to_data() if event[1]["identity"] == "m2:migrant"],
            ["spawn_creature", "move_creature", "kill_creature"])
        self.assertEqual(active.inspect("m2:migrant", 1), {"kind": "creature", "region": (0, 0), "alive": True})
        self.assertEqual(active.inspect("m2:migrant", total), {"kind": "creature", "region": (1, 0), "alive": False})
        self.assertEqual(animal.creatures["m2:migrant"].health, 0.)
        self.assertLess(animal.creatures["m2:survivor"].health, 75.)
        self.assertEqual(animal.creatures["m2:survivor"].injury, 0.)
        for variant in (run((1,), False), run((1, total // 2), True)):
            self.assertEqual(variant[0].to_data(), active.to_data())
            self.assertEqual(variant[1].to_dict(), animal.to_dict())

    def test_runtime_queries_death_after_save_preserve_past_region(self):
        service = SimulationService()
        self.addCleanup(service.close)

        def request(**data):
            stream = StringIO()
            serve(service, StringIO(json.dumps(data)), stream)
            response = json.loads(stream.getvalue())
            self.assertTrue(response['ok'], response.get('error'))
            return response

        request(op='start', ruleset='m2', flat_ground=0, active_radius=0, position=[8, 1, 8], m2_world={
            'ecology': {'creatures': [creature('migrant', 127.8, thirst=.9, health=5, poison=1., speed=6.)],
                        'resources': [resource('pond', 'water', 131)]},
        })
        request(op='step', ticks=40)
        before = request(op='m2_state', domain='ecology')['scene']
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / 'ecology.json')
            request(op='save', path=path)
            request(op='load', path=path, active_radius=0)
        self.assertEqual(request(op='m2_state', domain='ecology')['scene'], before)
        request(op='step')
        for tick, expected in ((1, ([0, 0], True)), (2, ([1, 0], True)), (41, ([1, 0], False))):
            with self.subTest(tick=tick):
                state = request(op='m2_identity', identity='m2:migrant', at_tick=tick)['state']
                self.assertEqual((state['region'], state['alive']), expected)

    def test_runtime_rejects_unknown_ecology_observer_and_accepts_followup_query(self):
        service = SimulationService()
        self.addCleanup(service.close)
        requests = (
            dict(op='start', ruleset='m2', flat_ground=0, active_radius=0,
                 m2_world={'ecology': {'creatures': [creature('observer', 20)]}}),
            dict(op='m2_state', domain='ecology', creature_id='m2:missing'),
            dict(op='m2_state', domain='ecology', creature_id='m2:observer'),
        )
        stream = StringIO()
        serve(service, StringIO('\n'.join(map(json.dumps, requests))), stream)
        start, rejected, accepted = map(json.loads, stream.getvalue().splitlines())
        self.assertTrue(start['ok'])
        self.assertFalse(rejected['ok'])
        self.assertTrue(accepted['ok'])
        self.assertEqual(accepted['perception'], {'vision': {}, 'hearing': [], 'smell': [], 'spirit': []})


if __name__ == "__main__":
    unittest.main()
