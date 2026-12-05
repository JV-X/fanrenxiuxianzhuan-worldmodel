import unittest

from worldmodel.schema.ledger import WorldRecords
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator
from worldmodel.sim.stage_c_matter import step


class MatterTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(138), flat_ground=0.0)
        self.chunk = self.world.chunk((0, 0))

    def add(self, name, material="dry_wood", pos=(10.0, 0.5, 10.0), **kwargs):
        entity = Entity(name, material, pos, static=kwargs.pop("static", True), **kwargs)
        self.world.add(entity)
        return entity

    def test_burnout_emits_ash_event_once_without_fracture(self):
        wood = self.add("wood", burning=True, fire_intensity=1., temp=390., fuel=.0001)
        sim = Simulator(self.world)
        kinds = {event.kind for event in sim.step() if event.target == wood.id}
        self.assertIn("burnout", kinds)
        self.assertIn("extinguish", kinds)
        self.assertNotIn("fracture", kinds)
        self.assertNotIn("dust", kinds)
        self.assertFalse(wood.solid)
        self.assertFalse(any(event.kind == "burnout" for event in sim.step()))

    def advance(self, *, heat=None, impacts=None, immersed=None, actions=(), sources=None,
                records=None, incoming_water=None):
        ctx = StepContext(actions=actions, records=records)
        ctx.heat.update(heat or {})
        ctx.impacts.update(impacts or {})
        ctx.immersed.update(immersed or {})
        ctx.heat_sources.update(sources or {})
        ctx.incoming_water.extend(incoming_water or ())
        self.world.tick += 1
        step(self.world, ctx)
        return ctx

    def test_r05_01_nonflammable_rock_and_metal_stay_unlit(self):
        rock = self.add("rock", "rock", temp=500.0)
        metal = self.add("metal", "metal", (18.0, 0.5, 10.0), temp=500.0)
        self.advance(heat={"rock": 900.0, "metal": 900.0})
        self.assertFalse(rock.burning)
        self.assertFalse(metal.burning)
        self.assertEqual((rock.fire_intensity, metal.fire_intensity), (0.0, 0.0))

    def test_r05_02_cloth_and_wood_absorb_more_and_dry_more_slowly_than_metal(self):
        cloth = self.add("cloth", "cloth")
        wood = self.add("wood", pos=(18.0, 0.5, 10.0))
        metal = self.add("metal", "metal", (26.0, 0.5, 10.0))
        self.chunk.rain.fill(0.6)
        for _ in range(120):
            self.advance()
        self.assertGreater(cloth.wetness, wood.wetness)
        self.assertGreater(wood.wetness, metal.wetness + 0.1)
        self.chunk.rain.fill(0.0)
        for _ in range(240):
            self.advance()
        self.assertEqual(metal.wetness, 0.0)
        self.assertGreater(cloth.wetness, wood.wetness)
        self.assertGreater(wood.wetness, 0.0)

    def test_r05_02_roof_blocks_rain_on_sheltered_object(self):
        sheltered = self.add("sheltered")
        exposed = self.add("exposed", pos=(26.0, 0.5, 10.0))
        _, layer, row, col = self.world.ambient_cell(sheltered.pos)
        self.chunk.rain.fill(0.8)
        self.chunk.roof[layer, row, col] = 1.0
        for _ in range(24):
            self.advance()
        self.assertEqual(sheltered.wetness, 0.0)
        self.assertGreater(exposed.wetness, 0.0)

    def test_r05_03_wet_wood_evaporates_before_temperature_rises(self):
        dry = self.add("dry", wetness=0.10)
        wet = self.add("wet", pos=(26.0, 0.5, 10.0), wetness=0.85)
        ctx = self.advance(heat={dry.id: 160.0, wet.id: 160.0})
        self.assertGreater(dry.temp, wet.temp + 45.0)
        self.assertLess(wet.wetness, 0.85)
        self.assertTrue(any(event.kind == "steam" and event.target == wet.id for event in ctx.drafts))
        self.assertGreater(dry.heat_energy, wet.heat_energy)
        hot = dry.temp
        self.advance()
        self.assertLess(dry.temp, hot)

    def test_r05_04_ignition_distinguishes_both_sides_and_uses_hysteresis(self):
        below = self.add("below", temp=258.0)
        above = self.add("above", pos=(30.0, 0.5, 10.0), temp=262.0)
        self.advance()
        self.assertFalse(below.burning)
        self.assertTrue(above.burning)
        self.assertGreater(above.fire_intensity, 0.0)
        above.temp = 248.0
        above.fire_intensity = 0.0
        self.advance()
        self.assertTrue(above.burning)
        above.temp = 230.0
        above.fire_intensity = 0.0
        self.advance()
        self.assertFalse(above.burning)
        self.assertFalse(below.burning)

    def test_r05_05_heavy_rain_and_deep_water_extinguish_and_preserve_char(self):
        dry = self.add("rain", temp=380.0, burning=True, fire_intensity=0.7, char_level=0.25)
        submerged = self.add("water", pos=(26.0, 0.5, 10.0), temp=380.0, burning=True,
                             fire_intensity=0.7, char_level=0.25)
        self.chunk.rain.fill(0.95)
        self.chunk.water_depth[2, 6] = 4.0
        for _ in range(72):
            self.advance(immersed={submerged.id: 1.0})
        self.assertFalse(dry.burning)
        self.assertFalse(submerged.burning)
        self.assertGreaterEqual(dry.char_level, 0.25)
        self.assertGreaterEqual(submerged.char_level, 0.25)

    def test_r05_05_burning_consumes_fuel_to_charred_remains(self):
        wood = self.add("wood", temp=380.0, burning=True, fire_intensity=0.9, fuel=0.003)
        for _ in range(48):
            self.advance()
        self.assertEqual(wood.fuel, 0.0)
        self.assertFalse(wood.burning)
        self.assertGreater(wood.char_level, 0.0)
        self.assertFalse(wood.solid)

    def test_r05_05_ordinary_rain_cools_a_fire_without_lightning(self):
        wood = self.add("wetwood", temp=380.0, burning=True, fire_intensity=0.8, char_level=.1)
        self.chunk.rain.fill(.6)
        for _ in range(72):
            ctx = self.advance()
            self.assertFalse(any(event.kind == "lightning" for event in ctx.drafts))
        self.assertFalse(wood.burning)
        self.assertGreaterEqual(wood.char_level, .1)

    def test_r05_06_freeze_load_break_and_thaw(self):
        self.chunk.temp.fill(-8.0)
        self.chunk.height.fill(5.0)
        self.chunk.height[2:4, 2:4] = 0.0
        self.chunk.water_depth[2, 2] = 0.7
        light = self.add("light", "rock", (10.0, 1.2, 10.0), mass=25.0, wetness=1.0)
        for _ in range(72):
            self.advance()
        self.assertGreater(self.chunk.ice[2, 2], 0.01)
        self.assertGreater(light.surface_ice, 0.0)
        heavy = self.add("heavy", "rock", (10.0, 1.2, 10.0), mass=800.0)
        ctx = self.advance()
        self.assertEqual(self.chunk.ice[2, 2], 0.0)
        self.assertTrue(any(event.kind == "ice_break" and event.target == heavy.id for event in ctx.drafts))
        self.assertLess(light.vel[1], 0.0)
        self.chunk.ice[2, 2] = 0.03
        self.chunk.temp.fill(10.0)
        del self.world.entities[heavy.id]
        for _ in range(80):
            self.advance()
        self.assertEqual(self.chunk.ice[2, 2], 0.0)
        self.assertEqual(light.surface_ice, 0.0)

    def test_r05_06_high_speed_impact_uses_the_same_water_surface_as_physics(self):
        for temperature, thickness in ((-8.0, .03), (30.0, .0121)):
            with self.subTest(temperature=temperature):
                self.setUp()
                self.chunk.base_temp = temperature
                self.chunk.water_depth[2, 2] = 4.0
                self.chunk.ice[2, 2] = thickness
                heavy = self.add("heavy", "rock", (10.0, 5.5, 10.0), mass=800.0,
                                 vel=(0.0, -70.0, 0.0), static=False)
                events = Simulator(self.world).step()
                self.assertEqual(self.chunk.ice[2, 2], 0.0)
                self.assertTrue(any(event.kind == "ice_break" and event.target == heavy.id for event in events))

    def test_r05_07_hot_metal_ignites_touching_wood_and_scalds_flesh(self):
        metal = self.add("metal", "metal", temp=350.0)
        wood = self.add("wood", pos=(11.0, 0.5, 10.0), temp=210.0)
        flesh = self.add("person", "flesh", (9.0, 0.5, 10.0), kind="character")
        ctx = self.advance()
        self.assertTrue(wood.burning)
        self.assertLess(flesh.health, 100.0)
        self.assertTrue(any(event.kind == "scald" and event.source == metal.id for event in ctx.drafts))

    def test_r05_07_quenching_hot_metal_rapidly_cools_and_generates_steam(self):
        metal = self.add("metal", "metal", temp=350.0)
        ctx = self.advance(immersed={metal.id: 1.0})
        self.assertLess(metal.temp, 60.0)
        self.assertTrue(any(event.kind == "steam" and event.target == metal.id for event in ctx.drafts))

    def test_r05_08_shatter_releases_support_and_clears_box_blocking(self):
        parent = self.add("box")
        child = self.add("load", "rock", (10.0, 1.5, 10.0), support_parent=parent.id)
        limit = MATERIALS[parent.material].impact_limit
        self.advance(impacts={parent.id: limit})
        self.assertEqual(parent.integrity, 1.0)
        self.advance(impacts={parent.id: 2.0 * limit})
        self.assertAlmostEqual(parent.integrity, 0.5)
        ctx = self.advance(impacts={parent.id: 2.0 * limit})
        self.assertFalse(parent.solid)
        self.assertEqual(parent.integrity, 0.0)
        self.assertIsNone(child.support_parent)
        self.assertFalse(child.static)
        self.assertTrue(any(entity.kind == "debris" for entity in self.world.entities.values()))
        self.assertTrue(any(event.kind == "fracture" and event.target == parent.id for event in ctx.drafts))

    def test_r05_08_character_impacts_are_not_resolved_as_rigid_shattering(self):
        actor = self.add("actor", "flesh", kind="character", health=74.0)
        self.advance(impacts={actor.id: 2000.0})
        self.assertTrue(actor.solid)
        self.assertEqual(actor.health, 74.0)

    def test_r06_01_downwind_ignition_stops_at_a_rock_wall(self):
        def warm_with(wall=False):
            self.setUp()
            self.chunk.wind[..., 0] = 20.0
            self.add("source", pos=(10.0, 1.0, 10.0), temp=400.0, burning=True, fire_intensity=1.0)
            upwind = self.add("upwind", pos=(3.0, 1.0, 10.0), temp=230.0)
            downwind = self.add("downwind", pos=(17.0, 1.0, 10.0), temp=230.0)
            if wall:
                self.add("wall", "rock", (13.0, 2.0, 10.0), half=(0.8, 2.0, 3.0))
            for _ in range(60):
                self.advance()
            return upwind, downwind

        upwind, downwind = warm_with()
        self.assertTrue(downwind.burning)
        self.assertFalse(upwind.burning)
        _, shielded = warm_with(wall=True)
        self.assertFalse(shielded.burning)
        self.assertLess(shielded.temp, downwind.temp)

    def test_r06_02_water_acts_before_heat_and_raises_a_steam_plume(self):
        dry = self.add("dry", temp=250.0)
        splashed = self.add("splashed", pos=(26.0, 0.5, 10.0), temp=250.0)
        ctx = self.advance(heat={dry.id: 80.0, splashed.id: 80.0}, actions=(
            Action("water", target=splashed.id, position=splashed.pos, amount=3.0),
        ))
        self.assertTrue(dry.burning)
        self.assertFalse(splashed.burning)
        self.assertTrue(any(event.kind == "steam" and event.target == splashed.id for event in ctx.drafts))
        self.assertGreater(self.chunk.smoke.sum(), 0.0)

    def test_r06_02_rain_along_the_path_attenuates_fire_before_it_hits(self):
        from worldmodel.sim.stage_b_physics import step as physics

        dry = self.add("dry", pos=(34.0, 1.0, 10.0), temp=230.0)
        wet = self.add("wet", pos=(34.0, 1.0, 34.0), temp=230.0)
        self.chunk.rain[:, 4, 1:3] = .95
        actions = tuple(Action("fire", position=(10.0, 1.0, z), vector=(26.0, 0., 0.), amount=48.)
                        for z in (10.0, 34.0))
        ctx = StepContext(actions)
        physics(self.world, ctx)
        step(self.world, ctx)
        self.assertGreater(ctx.heat[dry.id], 2.0 * ctx.heat[wet.id])
        self.assertTrue(dry.burning)
        self.assertFalse(wet.burning)

    def test_r06_05_water_runs_downhill_collects_in_a_basin_and_wets_objects(self):
        self.chunk.height.fill(10.0)
        self.chunk.height[2:4, 1:5] = (4.0, 2.0, 0.0, 0.0)
        wood = self.add("wood", pos=(14.0, 0.5, 10.0))
        self.advance(actions=(Action("water", position=(6.0, 3.0, 10.0), amount=8.0),))
        for _ in range(120):
            self.advance()
        self.assertGreater(self.chunk.water_depth[2, 3], 0.1)
        self.assertEqual(self.chunk.water_depth[2, 0], 0.0)
        self.assertGreater(self.chunk.soil_wetness[2, 2], 0.0)
        self.assertGreater(wood.wetness, 0.0)

    def test_r11_02_water_crossing_replays_the_same_arrival_and_soil_wetting(self):
        peer = self.world.chunk((1, 0))
        self.chunk.height.fill(5.0)
        peer.height.fill(0.0)
        self.chunk.water_depth[2, 31] = .40
        records = WorldRecords()
        self.advance(records=records)
        crossing, = records.crossings
        self.assertEqual((crossing.kind, crossing.from_region, crossing.to_region),
                         ("water", (0, 0), (1, 0)))
        self.assertGreater(peer.soil_wetness[2, 0], 0.0)
        arrived = peer.water_depth[2, 0]
        wetness = peer.soil_wetness[2, 0]
        self.setUp()
        peer = self.world.chunk((1, 0))
        self.advance(incoming_water=((crossing.position, crossing.strength),))
        self.assertEqual(peer.water_depth[2, 0], arrived)
        self.assertEqual(peer.soil_wetness[2, 0], wetness)

    def test_r11_02_unloaded_wall_blocks_cross_chunk_fire(self):
        self.chunk.wind[..., 0] = 12.0
        self.add("fire", pos=(126.0, 1.0, 10.0), temp=380.0, burning=True, fire_intensity=1.0)
        tree = self.add("tree", pos=(131.0, 1.0, 10.0))
        wall = self.add("wall", "rock", (129.0, 1.5, 10.0), half=(.5, 1.5, 2.0))
        simulator = Simulator(self.world)
        simulator.unload((1, 0))
        self.advance(records=simulator.records)
        self.assertFalse(any(event.target == tree.id for event in simulator.records.crossings))
        del simulator.records.offscreen[1, 0].entities[wall.id]
        self.advance(records=simulator.records)
        crossing, = tuple(event for event in simulator.records.crossings if event.target == tree.id)
        self.assertEqual((crossing.kind, crossing.target), ("heat", tree.id))
        self.assertNotIn((1, 0), self.world.chunks)

    def test_r11_04_offscreen_water_action_is_applied_once_when_replayed(self):
        action = Action("water", position=(66.0, 1.0, 66.0), amount=16.0)
        self.chunk.base_temp = 19.0
        Simulator(self.world).step((action,))
        expected = self.chunk.water_depth.copy()

        self.setUp()
        self.chunk.base_temp = 19.0
        simulator = Simulator(self.world)
        simulator.unload((0, 0))
        simulator.step((action,))
        self.assertEqual(simulator.records.offscreen[0, 0].chunk.water_depth.sum(), 0.0)
        self.assertTrue((simulator.restore((0, 0)).water_depth == expected).all())

    def test_r11_04_offscreen_lightning_is_resolved_on_replay(self):
        wood = self.add("wood", pos=(66.0, .5, 66.0), temp=230.0)
        action = Action("lightning", target=wood.id, position=wood.pos)
        simulator = Simulator(self.world)
        simulator.unload((0, 0))
        self.assertFalse(any(event.kind == "lightning" for event in simulator.step((action,))))
        simulator.restore((0, 0))
        self.assertTrue(self.world.entities[wood.id].burning)
        strikes = [event for event in simulator.records.transients.values() if event.kind == "lightning"]
        self.assertEqual([(event.tick, event.target) for event in strikes], [(1, wood.id)])

    def test_r06_06_water_conducts_only_within_its_connected_cells(self):
        self.chunk.water_depth[2, 1:4] = 0.4
        self.chunk.water_depth[2, 7] = 0.4
        wet = self.add("wet", "flesh", (14.0, 0.6, 10.0), kind="character")
        dry = self.add("dry", "flesh", (10.0, 0.6, 14.0), kind="character")
        disconnected = self.add("other", "flesh", (30.0, 0.6, 10.0), kind="character")
        ctx = self.advance(actions=(Action("lightning", position=(6.0, 0.4, 10.0)),))
        self.assertEqual(self.chunk.water_depth[2, 5], 0.0)
        self.assertLess(wet.health, 100.0)
        self.assertEqual(dry.health, 100.0)
        self.assertEqual(disconnected.health, 100.0)
        self.assertTrue(any(event.kind == "lightning" for event in ctx.drafts))

    def test_r06_06_natural_lightning_seeks_a_high_metal_object(self):
        pole = self.add("pole", "metal", (10.0, 5.0, 10.0), half=(0.1, 5.0, 0.1))
        self.add("tree", "live_wood", (14.0, 4.0, 10.0), half=(0.5, 4.0, 0.5))
        ctx = StepContext()
        ctx.lightning.append((9.0, 0.0, 10.0))
        step(self.world, ctx)
        self.assertTrue(any(event.kind == "lightning" and event.target == pole.id for event in ctx.drafts))
        self.assertGreater(pole.temp, 20.0)

    def test_r06_06_lightning_traverses_a_touching_metal_chain(self):
        primary = self.add("primary", "metal")
        chain = self.add("chain", "metal", (11.0, .5, 10.0))
        actor = self.add("actor", "flesh", (12.0, .5, 10.0), kind="character")
        nearby = self.add("nearby", "flesh", (10.0, .5, 11.25), kind="character")
        self.advance(actions=(Action("lightning", target=primary.id, position=primary.pos),))
        self.assertGreater(primary.temp, chain.temp)
        self.assertLess(actor.health, 100.0)
        self.assertEqual(nearby.health, 100.0)

    def test_r06_07_fire_and_impact_emit_light_and_sound(self):
        self.chunk.light.fill(0.05)
        fire = self.add("fire", temp=350.0, burning=True, fire_intensity=1.0)
        self.add("heavy", "rock", (26.0, 0.5, 10.0))
        ctx = self.advance(impacts={"heavy": 900.0})
        self.assertGreater(self.world.ambient(fire.pos).light, 0.15)
        sounds = {event.source for event in ctx.drafts if event.kind == "sound"}
        self.assertEqual(sounds, {"fire", "heavy"})

    def test_r10_02_three_heat_sources_combine_with_diminishing_returns(self):
        one = self.add("one", "rock")
        two = self.add("two", "rock", (20.0, 0.5, 10.0))
        three = self.add("three", "rock", (30.0, 0.5, 10.0))
        self.advance(heat={"one": 180.0, "two": 360.0, "three": 540.0}, sources={
            "one": [180.0], "two": [180.0, 180.0], "three": [180.0, 180.0, 180.0],
        })
        self.assertLess(one.temp, two.temp)
        self.assertLess(two.temp, three.temp)
        self.assertLess(three.temp - two.temp, two.temp - one.temp)
        for _ in range(8):
            self.advance(heat={"one": 1e30}, actions=(Action("water", target="two", amount=100.0),) * 3)
        self.assertLessEqual(one.temp, 1200.0)
        self.assertLessEqual(two.wetness, 1.0)

    def test_r10_01_fire_contact_reaches_ignition_and_events_in_one_tick(self):
        wood = self.add("wood", temp=230.0)
        simulator = Simulator(self.world)
        events = simulator.step((Action("fire", position=(6.0, .5, 10.0),
                                        vector=(6.0, 0., 0.), amount=48.),))
        self.assertTrue(wood.burning)
        self.assertGreater(wood.temp, 230.0)
        self.assertEqual([event.tick for event in events if event.kind == "ignition" and event.target == wood.id], [1])
        for _ in range(24):
            self.assertFalse(any(event.kind == "ignition" for event in simulator.step()))

    def test_r10_03_fully_immersed_wood_heats_water_but_never_ignites(self):
        wood = self.add("wood", temp=250.0)
        self.chunk.water_depth[2, 2] = 2.0
        first = self.chunk.water_temp[2, 2]
        self.chunk.rain.fill(0.6)
        ctx = self.advance(heat={wood.id: 900.0}, immersed={wood.id: 1.0})
        self.assertFalse(wood.burning)
        self.assertLess(wood.temp, 100.0)
        self.assertGreater(self.chunk.water_temp[2, 2], first)
        self.assertTrue(any(event.kind == "steam" for event in ctx.drafts))


if __name__ == "__main__":
    unittest.main()
