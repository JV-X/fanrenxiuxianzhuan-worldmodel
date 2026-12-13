import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.schema.ledger import Crossing, WorldRecords
from worldmodel.schema.protocol import Action, Event
from worldmodel.schema.world_state import Entity, InitialObject, WorldKey, WorldState
from worldmodel.sim import stage_d_records
from worldmodel.sim.engine import DEFAULT_STAGES, Simulator
from worldmodel.sim.timeskip_ref import refresh_chunk_weather


def no_step(world, ctx):
    pass


def scene(*entities):
    world = WorldState(WorldKey(21), flat_ground=0.0)
    for entity in entities:
        world.add(entity)
    return world


class RecordsTests(unittest.TestCase):
    def test_streamed_water_window_keeps_hidden_events_and_defers_hidden_render(self):
        player = Entity('player', 'flesh', (64., 2., 64.), kind='player')
        carried = Entity('carried', 'dry_wood', (190., 2., 64.), attached_to='player')
        hidden = Entity('hidden', 'dry_wood', (192., 2., 64.))

        def ignite(world, context):
            hidden.burning = True
            hidden.fire_intensity = .8

        world = scene(player, carried, hidden)
        sim = Simulator(world, stages=(no_step, no_step, ignite, stage_d_records.step))
        sim.streamed_water.visible = {(0, 0)}
        events = sim.step()

        self.assertEqual({event.target for event in events if event.kind == 'ignition'}, {hidden.id})
        self.assertEqual(set(sim.records.render), {player.id, carried.id})
        self.assertIn(hidden.id, world.entities)

        sim.streamed_water.visible.add((1, 0))
        sim.step()
        self.assertEqual(sim.records.render[hidden.id], stage_d_records.render_entity(world, hidden))

    def test_global_rain_and_non_striking_storm_keep_generated_chunks_discardable(self):
        for rain, storm in ((.6, 0.), (.08, .15)):
            with self.subTest(rain=rain, storm=storm):
                world = WorldState(WorldKey(424))
                region = (0, 0)
                chunk = world.chunk(region)
                rock = next(iter(world.entities.values()))
                sim = Simulator(world)
                sim.step((Action('weather', vector=(rain, storm, 0.)),))
                for _ in range(63):
                    sim.step()
                self.assertGreater(chunk.soil_wetness.max(), 0.)
                self.assertGreater(rock.wetness, 0.)
                self.assertAlmostEqual(chunk.rain.max(), rain)
                self.assertAlmostEqual(chunk.storm.max(), storm)
                sim.unload(region, discard_clean=True)
                self.assertEqual(len(sim.records.offscreen), 0)
                self.assertFalse(sim.records.replay_neighbors)
                self.assertNotIn(region, world.chunks)

    def test_pristine_return_projects_current_rain_onto_the_ground(self):
        world = scene()
        region = (0, 0)
        world.chunk(region)
        sim = Simulator(world)
        sim.unload(region, discard_clean=True)
        sim.time_skip = lambda *args: self.fail('rainy return replayed an unchanged chunk')
        sim.step((Action('weather', vector=(.6, 0., 0.)),))
        for _ in range(63):
            sim.step()
        chunk = sim.restore(region)
        self.assertEqual(chunk.soil_wetness.max(), 0.)
        refresh_chunk_weather(world, [region])
        self.assertAlmostEqual(chunk.rain.max(), .6)
        self.assertGreater(chunk.soil_wetness[16, 16], 0.)
        self.assertEqual(world.tick, 64)

    def test_artificial_splash_on_generated_rock_retains_return_state(self):
        world = WorldState(WorldKey(424))
        region = (0, 0)
        world.chunk(region)
        rock = next(iter(world.entities.values()))
        sim = Simulator(world)
        # 这滴水不足以形成可存档的积水，但会把岩石打湿。
        sim.step((Action('water', position=rock.pos, target=rock.id, amount=.0001),))
        self.assertGreater(rock.wetness, 0.)
        self.assertFalse(world.chunks[region].water_depth.any())
        sim.unload(region, discard_clean=True)
        self.assertIn(region, sim.records.offscreen)
        sim.restore(region)
        self.assertEqual(world.entities[rock.id].wetness, rock.wetness)

    def test_natural_ground_strike_remains_transient(self):
        world = scene()
        region = (0, 0)
        world.chunk(region)

        def natural_strike(world, ctx):
            DEFAULT_STAGES[0](world, ctx)
            ctx.lightning.append((32., 0., 32.))

        sim = Simulator(world, stages=(natural_strike, *DEFAULT_STAGES[1:]))
        sim.step()
        self.assertTrue(any(event.kind == 'lightning' for event in sim.records.transients.values()))
        sim.unload(region, discard_clean=True)
        self.assertEqual(len(sim.records.offscreen), 0)

    def test_directed_lightning_preserves_generated_rock_heat(self):
        world = WorldState(WorldKey(424))
        region = (0, 0)
        world.chunk(region)
        rock = next(iter(world.entities.values()))
        sim = Simulator(world)
        sim.step((Action('lightning', position=rock.pos, target=rock.id),))
        self.assertGreater(rock.temp, 60.)
        sim.unload(region, discard_clean=True)
        self.assertIn(region, sim.records.offscreen.keys())
        sim.restore(region)
        self.assertEqual(world.entities[rock.id].temp, rock.temp)

    def test_streaming_unload_discards_a_naturally_evolved_river_chunk(self):
        world = WorldState(WorldKey(424))
        river = (0, 1)
        world.chunk(river)
        world.chunk((1, 1))
        world.add(Entity('player', 'flesh', (192., 110., 192.), kind='player'))
        sim = Simulator(world)
        for _ in range(4):
            sim.step()
        self.assertGreater(world.chunks[river].soil_wetness.max(), 0.)
        sim.unload(river, discard_clean=True)
        self.assertNotIn(river, sim.records.offscreen)
        self.assertFalse(sim.records.replay_neighbors)
        self.assertFalse(sim.records.actions_by_tick)
        self.assertNotIn(river, world.chunks)
        sim.time_skip = lambda *args: self.fail('streaming restore replayed a pristine chunk')
        sim.restore(river)
        weather = replace(world.weather)
        refresh_chunk_weather(world, [river])
        self.assertIn(river, world.chunks)
        self.assertTrue(world.chunks[river].wind.any())
        self.assertEqual(world.tick, 4)
        self.assertEqual(world.weather, weather)

    def test_streaming_unload_accepts_manually_poured_water_in_a_discarded_chunk(self):
        world = scene()
        river = (1, 0)
        world.chunk(river)
        sim = Simulator(world)
        sim.step()
        sim.unload(river, discard_clean=True)
        self.assertNotIn(river, sim.records.offscreen)
        sim.step((Action('water', position=(192., 1., 64.), amount=16.),))
        self.assertGreater(world.chunks[river].water_depth.max(), 0.)
        sim.unload(river, discard_clean=True)
        self.assertIn(river, sim.records.offscreen)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'water.json'
            sim.save(path)
            loaded = Simulator.load(path)
        self.assertGreater(loaded.restore(river).water_depth.max(), 0.)

    def test_streaming_unload_retains_later_targeted_rain_in_a_discarded_chunk(self):
        world = scene()
        region = (1, 0)
        world.chunk(region)
        sim = Simulator(world)
        sim.step()
        sim.unload(region, discard_clean=True)
        self.assertNotIn(region, sim.records.offscreen)
        self.assertNotIn(region, world.chunks)
        sim.step((Action('weather', vector=(1., 0., 0.), duration=24, region=region),))
        self.assertGreater(world.chunks[region].soil_wetness.max(), 0.)
        sim.unload(region, discard_clean=True)
        self.assertIn(region, sim.records.offscreen)
        for _ in range(12):
            sim.step()
        self.assertGreater(sim.restore(region).soil_wetness.max(), 0.)

    def test_streaming_unload_keeps_later_water_flow_across_a_discarded_boundary(self):
        world = scene()
        origin, destination = (0, 0), (1, 0)
        world.chunk(origin).height[:] = 3.
        world.chunk(destination)
        sim = Simulator(world)
        sim.unload(destination, discard_clean=True)
        self.assertNotIn(destination, sim.records.offscreen)
        sim.step((Action('water', position=(126., 3., 62.), amount=16.),))
        self.assertGreater(world.chunks[destination].water_depth.max(), 0.)
        self.assertTrue(any(
            event.to_region == destination and event.kind == 'water'
            for event in sim.records.crossings
        ))
        sim.unload(destination, discard_clean=True)
        self.assertIn(destination, sim.records.offscreen)

    def test_streaming_unload_keeps_manually_raised_water_and_does_not_log_distant_flight(self):
        world = scene(Entity('player', 'flesh', (900., 110., 64.), kind='player'))
        wet = (0, 0)
        world.chunk(wet)
        sim = Simulator(world)
        sim.step((Action('water', position=(62., 1., 62.), amount=16.),))
        sim.unload(wet, discard_clean=True)
        self.assertGreater(sim.records.offscreen[wet].chunk.water_depth.max(), 0.)
        sim.step((Action('waypoint', target='player', vector=(1., 0., 0.), amount=55.),))
        self.assertFalse(sim.records.actions_by_tick)
        sim.restore(wet)
        self.assertGreater(world.chunks[wet].water_depth.max(), 0.)

    def test_r11_01_persists_only_permanent_entity_and_terrain_changes(self):
        tree = Entity('tree', 'dry_wood', (3., 1., 3.), static=True)
        box = Entity('box', 'dry_wood', (4., 1., 4.))
        world = scene(tree, box)
        untouched = (7, 8)
        world.chunk(untouched)

        def develop(world, ctx):
            world.entities['tree'].char_level = 0.7
            world.entities['tree'].wetness = 0.3
            world.entities['box'].pos = (5., 1., 4.)
            world.chunk((0, 0)).height[7, 10] = -1.25
            ctx.terrain_changes.add((0, 0))
            ctx.drafts.append(Event(world.tick, 'dust', 'tree', position=tree.pos))

        sim = Simulator(world, stages=(no_step, no_step, develop, stage_d_records.step))
        sim.step()
        sim.unload((0, 0))
        sim.unload(untouched)
        data = json.loads(json.dumps(sim.records.to_dict()))
        records = WorldRecords.from_dict(data, world)
        self.assertEqual(records.entity_deltas['tree'], {'char_level': 0.7})
        self.assertEqual(records.entity_deltas['box'], {'pos': (5., 1., 4.)})
        self.assertEqual(records.terrain_deltas[(0, 0)], {(7, 10): -1.25})
        self.assertIsNone(records.offscreen[untouched].chunk)
        self.assertEqual(records.offscreen[(0, 0)].entities['tree'].wetness, 0.3)

    def test_r11_01_rebuilds_pristine_seeded_objects_without_reviving_moved_objects(self):
        def generator(key, coord):
            terrain = generate_chunk(key, coord)
            objects = () if coord != (0, 0) else (
                InitialObject('unchanged', 'stone', (20., 20., 20.)),
                InitialObject('moved', 'stone', (25., 20., 25.)),
            )
            return replace(terrain, objects=objects)

        world = WorldState(WorldKey(21), generator=generator)
        world.chunk((0, 0))
        world.entities['moved'].pos = (130., 20., 25.)
        sim = Simulator(world, stages=(no_step, no_step, no_step, stage_d_records.step))
        sim.unload((0, 0))
        payload = json.loads(json.dumps(sim.records.to_dict()))
        saved = payload['offscreen'][0][1]
        self.assertEqual(saved['entities'], [])
        self.assertEqual(saved['removed_generated'], ['moved'])
        sim.records = WorldRecords.from_dict(payload, world)
        world.offscreen_coords = sim.records.offscreen.keys()
        sim.restore((0, 0))
        self.assertEqual(set(world.entities), {'unchanged', 'moved'})
        self.assertEqual(world.entities['moved'].pos, (130., 20., 25.))

    def test_r11_02_landing_object_into_unloaded_chunk_is_transferred_once(self):
        rock = Entity('rock', 'rock', (127., 1., 3.))
        world = scene(rock)
        world.chunk((1, 0))

        def throw(world, ctx):
            if 'rock' in world.entities and world.tick == 1:
                world.entities['rock'].pos = (129., 1., 3.)

        sim = Simulator(world, stages=(no_step, throw, no_step, stage_d_records.step))
        sim.unload((1, 0))
        sim.step()
        self.assertNotIn('rock', world.entities)
        self.assertEqual([(1, 'entity', (0, 0), (1, 0))], [
            (event.tick, event.kind, event.from_region, event.to_region)
            for event in sim.records.crossings
        ])
        sim.restore((1, 0))
        sim.restore((1, 0))
        self.assertEqual(list(world.entities), ['rock'])
        self.assertEqual(world.entities['rock'].pos, (129., 1., 3.))

    def test_r11_02_keeps_player_and_carried_items_active_at_boundary(self):
        player = Entity('player', 'flesh', (127., 1., 3.), kind='player')
        pack = Entity('pack', 'cloth', (127., 1., 3.), attached_to=player.id)
        rock = Entity('rock', 'rock', (127., 1., 3.), container_id=pack.id)
        world = scene(player, pack, rock)

        def cross(world, ctx):
            for entity in world.entities.values():
                entity.pos = (129., 1., 3.)

        sim = Simulator(world, stages=(no_step, cross, no_step, stage_d_records.step))
        sim.unload((1, 0))
        sim.step()
        self.assertEqual(set(world.entities), {'player', 'pack', 'rock'})
        self.assertEqual(sim.records.crossings, ())
        self.assertNotIn('player', sim.records.entity_deltas)
        sim.restore((1, 0))
        self.assertEqual({entity.pos for entity in world.entities.values()}, {(129., 1., 3.)})

    def test_r11_02_replayed_egress_to_active_chunk_arrives_once_on_next_step(self):
        rock = Entity('rock', 'rock', (127., 1., 3.))
        world = scene(rock)
        world.chunk((1, 0))

        def cross(world, ctx):
            if 'rock' in world.entities and world.tick == 1:
                world.entities['rock'].pos = (129., 1., 3.)

        sim = Simulator(world, stages=(no_step, cross, no_step, stage_d_records.step))
        sim.unload((0, 0))
        for _ in range(4):
            sim.step()
        sim.restore((0, 0))
        self.assertNotIn('rock', world.entities)
        self.assertEqual(sim.records.crossings[0].tick, 1)
        sim.records = WorldRecords.from_dict(json.loads(json.dumps(sim.records.to_dict())), world)
        world.offscreen_coords = sim.records.offscreen.keys()
        sim.step()
        self.assertEqual(world.entities['rock'].pos, (129., 1., 3.))
        sim.step()
        self.assertEqual(list(world.entities), ['rock'])
        self.assertEqual(len(sim.records.crossings), 1)

    def test_r11_02_earlier_unloaded_destination_receives_at_original_step(self):
        rock = Entity('rock', 'rock', (127., 1., 3.))
        world = scene(rock)
        world.chunk((1, 0))
        def cross(world, ctx):
            rock = world.entities.get('rock')
            if rock is None:
                return
            if world.tick == 1:
                rock.pos = (129., 1., 3.)
            else:
                rock.temp += 1.

        sim = Simulator(world, stages=(no_step, cross, no_step, stage_d_records.step))
        sim.unload((0, 0))
        sim.unload((1, 0))
        for _ in range(4):
            sim.step()
        sim.restore((0, 0))
        sim.restore((1, 0))
        self.assertEqual(list(world.entities), ['rock'])
        self.assertEqual(world.entities['rock'].temp, 23.)

    def test_r11_02_replayed_fire_from_offscreen_source_reaches_existing_target(self):
        world = scene(
            Entity('fire', 'dry_wood', (127., .5, 20.), static=True, temp=400.,
                   burning=True, fire_intensity=1.),
            Entity('tree', 'dry_wood', (129., .5, 20.), static=True),
        )
        sim = Simulator(world)
        sim.unload((0, 0))
        for _ in range(70):
            sim.step()
        before = world.entities['tree'].temp
        sim.restore((0, 0))
        self.assertEqual(world.entities['tree'].temp, before)
        self.assertGreater(len(sim.records.pending_arrivals), 0)
        sim.step()
        self.assertGreater(world.entities['tree'].temp, before)
        self.assertFalse(sim.records.pending_arrivals)
        self.assertEqual(set(sim.records.delivered_arrivals.values()), {71})

    def test_r11_03_replays_incoming_heat_at_the_original_tick(self):
        tree = Entity('tree', 'dry_wood', (129., 1., 3.), static=True)
        world = scene(tree)
        observed = []

        def evolve(world, ctx):
            for entity in world.entities.values():
                entity.temp += ctx.heat.get(entity.id, 0.0)
                if world.chunk((1, 0)).water_depth[0, 0] > 0.0:
                    entity.temp -= 2.0
                observed.append((world.tick, entity.temp))

        sim = Simulator(world, stages=(no_step, no_step, evolve, stage_d_records.step))
        sim.unload((1, 0))
        sim.records.record_crossing(Crossing(3, 'heat', (0, 0), (1, 0), tree.pos, 30., 'fire', tree.id))
        water = Crossing(4, 'water', (0, 0), (1, 0), tree.pos, 0.2, '0:0:0:31', '1:0:0:0')
        sim.records.record_crossing(water)
        sim.records.record_crossing(water)
        for _ in range(5):
            sim.step()
        self.assertEqual(observed, [])
        sim.restore((1, 0))
        self.assertEqual(observed, [(1, 20.), (2, 20.), (3, 50.), (4, 50.), (5, 48.)])
        self.assertAlmostEqual(0.2, world.chunk((1, 0)).water_depth[0, 0])
        self.assertEqual(world.tick, 5)

    def test_r11_03_neighbors_reproduce_local_rain_during_replay_after_reload(self):
        def scenario(offscreen):
            world = scene(Entity('tree', 'dry_wood', (127., 1., 32.), static=True))
            world.chunk((1, 0))
            sim = Simulator(world)
            if offscreen:
                sim.unload((0, 0))
            for tick in range(1, 81):
                actions = (Action('weather', vector=(1., 0., 0.), region=(1, 0), duration=200),) if tick == 1 else ()
                sim.step(actions)
            if offscreen:
                with TemporaryDirectory() as directory:
                    path = Path(directory) / 'world.json'
                    sim.save(path)
                    sim = Simulator.load(path)
                    neighbor_wetness = sim.world.chunk((1, 0)).soil_wetness.copy()
                    sim.restore((0, 0))
                    self.assertTrue((sim.world.chunk((1, 0)).soil_wetness == neighbor_wetness).all())
                    self.assertFalse(sim.records.replay_neighbors)
            return sim.world.entities['tree']

        continuous = scenario(False)
        after_replay = scenario(True)
        self.assertGreater(continuous.wetness, .29)
        self.assertEqual(after_replay.wetness, continuous.wetness)
        self.assertEqual(after_replay.temp, continuous.temp)

    def test_r11_03_zero_elapsed_revisit_preserves_the_air_snapshot(self):
        world = scene()
        world.chunk((0, 0))
        sim = Simulator(world)
        sim.step()
        position = (64., 2., 64.)
        before = world.ambient(position)
        sim.unload((0, 0))
        sim.restore((0, 0))
        self.assertEqual(world.ambient(position), before)

    def test_r11_04_split_unloads_and_json_roundtrip_keep_weather_and_entities(self):
        def timeline(split):
            tree = Entity('tree', 'dry_wood', (3., 1., 3.), static=True, burning=True, fire_intensity=0.5)
            world = scene(tree)

            def weather(world, ctx):
                for action in ctx.actions:
                    if action.kind == 'weather':
                        world.weather.rain = action.vector[0]

            def evolve(world, ctx):
                for entity in world.entities.values():
                    entity.wetness = min(1.0, entity.wetness + 0.1 * world.weather.rain)
                    if entity.wetness > 0.3:
                        entity.burning = False
                    if entity.burning:
                        entity.char_level += 0.05

            sim = Simulator(world, stages=(weather, no_step, evolve, stage_d_records.step))
            for tick in range(1, 11):
                if tick in split:
                    sim.unload((0, 0))
                    sim.records = WorldRecords.from_dict(json.loads(json.dumps(sim.records.to_dict())), world)
                    world.offscreen_coords = sim.records.offscreen.keys()
                actions = (Action('weather', vector=(1.0, 0., 0.)),) if tick == 4 else ()
                sim.step(actions)
                if tick + 1 in split or tick == 10 and split:
                    sim.restore((0, 0))
            return set(world.entities), world.entities['tree'], list(sim.records.events)

        expected = timeline(())
        self.assertEqual(timeline((1,)), expected)
        self.assertEqual(timeline((1, 6)), expected)
        self.assertFalse(expected[1].burning)

    def test_r12_01_render_signals_follow_material_transitions(self):
        tree = Entity('tree', 'dry_wood', (3., 1., 3.), static=True)
        world = scene(tree)

        def effects(world, ctx):
            tree.wetness = 0.8 if world.tick == 2 else 0.0
            tree.temp = 240.0 if world.tick == 3 else 20.0
            tree.burning = world.tick == 4
            tree.fire_intensity = 0.9 if tree.burning else 0.0
            tree.char_level = 0.4 if world.tick >= 4 else 0.0
            if world.tick == 5:
                world.chunk((0, 0)).ice[0, 0] = 0.3

        sim = Simulator(world, stages=(no_step, no_step, effects, stage_d_records.step))
        frames = []
        for _ in range(5):
            sim.step()
            frames.append(sim.records.render['tree'])
        self.assertEqual(0.0, frames[0].darkening)
        self.assertGreater(frames[1].darkening, 0.0)
        self.assertGreater(frames[1].wet_highlight, 0.0)
        self.assertGreater(frames[1].drips, 0.0)
        self.assertGreater(frames[2].white_smoke, 0.0)
        self.assertGreater(frames[2].heat_distortion, 0.0)
        self.assertGreater(frames[3].flame, 0.0)
        self.assertGreater(frames[3].black_smoke, 0.0)
        self.assertGreater(frames[3].firelight, 0.0)
        self.assertEqual(0.0, frames[4].flame)
        self.assertEqual(0.4, frames[4].char_level)
        self.assertGreater(frames[4].frost, 0.0)

    def test_r12_02_render_exposes_vectors_and_low_flying_wake(self):
        actor = Entity('hermit', 'flesh', (3., 2., 3.), kind='actor', stance='flying', vel=(15., 0., 0.))
        world = scene(actor)
        chunk = world.chunk((0, 0))
        chunk.wind.fill(0)
        chunk.wind[..., 0] = 9.0
        chunk.wind[..., 2] = -3.0
        chunk.water_depth.fill(1.5)
        chunk.water_flow[...] = (2., -1.)
        actor.acc = (1., -2., 3.)
        sim = Simulator(world, stages=(no_step, no_step, no_step, stage_d_records.step))
        sim.step()
        signals = sim.records.render['hermit']
        self.assertEqual((9., 0., -3.), signals.wind)
        self.assertEqual((2., -1.), signals.water_flow)
        self.assertEqual((1., -2., 3.), signals.acceleration)
        self.assertGreater(signals.wake, 0.)

    def test_r12_03_replayed_extinction_retains_charring_and_live_steam_only(self):
        tree = Entity('tree', 'dry_wood', (3., 1., 3.), static=True, burning=True, fire_intensity=0.5)
        world = scene(tree)

        def rain(world, ctx):
            if ctx.actions:
                tree = world.entities.get('tree')
                if tree is not None:
                    tree.burning = False
                    tree.fire_intensity = 0.0
                    tree.wetness = 0.9
                    tree.char_level = 0.35
                    world.chunk((0, 0)).soil_wetness.fill(0.9)

        sim = Simulator(world, stages=(no_step, no_step, rain, stage_d_records.step))
        sim.unload((0, 0))
        sim.step((Action('weather', vector=(1., 0., 0.)),))
        sim.step()
        sim.restore((0, 0))
        self.assertEqual(0.35, world.entities['tree'].char_level)
        self.assertEqual(0.9, world.surface(3., 3.).wetness)
        self.assertTrue(any(event.kind == 'steam' for event in sim.records.transients.values()))

    def test_r12_04_emits_exact_ignition_and_extinction_edges(self):
        tree = Entity('tree', 'dry_wood', (3., 1., 3.), static=True)
        world = scene(tree)

        def burning(world, ctx):
            tree.burning = 2 <= world.tick < 9
            tree.fire_intensity = 0.8 if tree.burning else 0.0
            if world.tick == 2:
                same = Event(2, 'ignition', 'tree', 'tree', tree.pos, 0.8)
                ctx.drafts.extend((same, replace(same, strength=0.2)))

        sim = Simulator(world, stages=(no_step, no_step, burning, stage_d_records.step))
        events = []
        for _ in range(20):
            events.extend(sim.step())
        self.assertEqual([(2, 'ignition'), (9, 'extinguish')], [
            (event.tick, event.kind) for event in events if event.kind in {'ignition', 'extinguish'}
        ])

    def test_r12_05_short_effects_expire_at_their_own_deadlines(self):
        world = scene()

        def effects(world, ctx):
            if world.tick != 1:
                return
            for kind in ('lightning', 'splash', 'dust', 'steam'):
                ctx.drafts.append(Event(1, kind, 'source'))
            ctx.drafts.append(Event(1, 'steam', 'ghost', strength=0.0))

        sim = Simulator(world, stages=(no_step, no_step, effects, stage_d_records.step))
        for tick in range(1, 242):
            sim.step()
            if tick == 1:
                self.assertEqual(4, len(sim.records.transients))
            if tick in (7, 20, 49, 73, 241):
                remaining = {event.kind for event in sim.records.transients.values()}
                expected = {kind for kind, expires in (
                    ('lightning', 7), ('splash', 20), ('dust', 49), ('steam', 73),
                ) if tick < expires}
                self.assertEqual(remaining, expected)


if __name__ == '__main__':
    unittest.main()
