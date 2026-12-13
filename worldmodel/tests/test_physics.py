import math
import unittest

import numpy as np

from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState


def make_world():
    return WorldState(WorldKey(71), flat_ground=0.0)


def advance(world, *actions, steps=1):
    from worldmodel.sim.stage_b_physics import step

    for _ in range(steps):
        world.tick += 1
        ctx = StepContext(actions=actions)
        step(world, ctx)
    return ctx


def slope(world, degrees, *, wetness=0.0):
    chunk = world.chunk((0, 0))
    heights = (np.arange(33) * 4 - 32) * math.tan(math.radians(degrees))
    chunk.height[:] = heights
    chunk.soil_wetness.fill(wetness)
    return chunk


class PhysicsTests(unittest.TestCase):
    def test_r01_03_flight_has_progressive_soft_ceiling(self):
        world = make_world()
        player = Entity("player", "flesh", (32, 599, 32), mass=75, kind="player", stance="flying")
        world.add(player)
        climb = Action("fly", player.id, vector=(0, 1, 0))
        advance(world, climb, steps=48)
        low_speed = player.vel[1]
        advance(world, climb, steps=300)
        self.assertGreater(player.pos[1], 650)
        self.assertLessEqual(player.pos[1] + player.half[1], 800.0001)
        self.assertLess(player.vel[1], low_speed)
        descend = Action("fly", player.id, vector=(0, -1, 0))
        previous = player.pos[1]
        advance(world, descend, steps=48)
        self.assertLess(player.pos[1], previous - 20)

    def test_r01_04_sliding_distinguishes_slope_and_wetness(self):
        distances = []
        for angle, wetness in [(25, 0), (45, 0), (45, 1), (65, 0)]:
            world = make_world()
            slope(world, angle, wetness=wetness)
            player = Entity("player", "flesh", (32, 0.5, 40), mass=75, kind="player")
            world.add(player)
            advance(world, steps=24)
            distances.append(32 - player.pos[0])
        self.assertAlmostEqual(distances[0], 0, places=4)
        self.assertGreater(distances[1], 0.15)
        self.assertGreater(distances[2], distances[1])
        self.assertGreater(distances[3], distances[2])
        uphill = []
        for direction in ((1, 0, 0), (-1, 0, 0)):
            world = make_world()
            slope(world, 45)
            player = Entity("player", "flesh", (32, 0.5, 40), mass=75, kind="player")
            world.add(player)
            advance(world, Action("move", player.id, vector=direction), steps=24)
            uphill.append(abs(player.vel[0]))
        self.assertLess(uphill[0], uphill[1] * 0.7)

    def test_r01_05_depth_sets_wading_speed_and_swims_above_bottom(self):
        speeds = []
        for depth in (0, 0.25, 0.5, 1.4, 2.5):
            world = make_world()
            world.chunk((0, 0)).water_depth.fill(depth)
            player = Entity("player", "flesh", (32, 0.5, 32), mass=75, kind="player")
            world.add(player)
            ctx = advance(world, Action("move", player.id, vector=(1, 0, 0)), steps=96)
            speeds.append(player.vel[0])
            if depth == 2.5:
                self.assertEqual(player.stance, "swimming")
                self.assertGreater(player.pos[1] - player.half[1], 0.5)
                self.assertGreater(ctx.immersed[player.id], 0)
        self.assertAlmostEqual(speeds[0], 4, delta=0.1)
        self.assertAlmostEqual(speeds[1], speeds[0] * 0.85, delta=0.15)
        self.assertAlmostEqual(speeds[2], speeds[0] * 0.55, delta=0.15)
        self.assertAlmostEqual(speeds[3], speeds[2], delta=0.1)

    def test_r01_07_strong_impacts_lower_ground_until_bedrock(self):
        world = make_world()
        rock = Entity("rock", "rock", (32, 2.5, 32), mass=10000, vel=(0, -100, 0))
        world.add(rock)
        depths = []
        for _ in range(14):
            floor = world.surface(32, 32).height
            rock.pos = (32, floor + 2.5, 32)
            rock.vel = (0, -100, 0)
            ctx = advance(world)
            depths.append(world.surface(32, 32).height)
            self.assertGreaterEqual(rock.pos[1] - rock.half[1], depths[-1] - 1e-6)
            if depths[-1] < floor:
                self.assertIn((0, 0), ctx.terrain_changes)
        self.assertLess(depths[0], 0)
        self.assertEqual(depths[-2:], [-8.0, -8.0])

    def test_r03_01_equal_force_yields_mass_dependent_euler_steps(self):
        world = make_world()
        light = Entity("light", "dry_wood", (32, 120, 32), mass=20)
        heavy = Entity("heavy", "rock", (32, 120, 45), mass=400)
        world.add(light)
        world.add(heavy)
        force = (20, 0, 0)
        advance(world, Action("push", light.id, vector=force), Action("push", heavy.id, vector=force))
        self.assertAlmostEqual(light.vel[0], 1 / 24)
        self.assertAlmostEqual(heavy.vel[0], 0.05 / 24)
        self.assertAlmostEqual(light.pos[0], 32 + 1 / 576)
        self.assertAlmostEqual(heavy.pos[0], 32 + 0.05 / 576)

    def test_r03_02_gravity_and_material_terminal_velocity(self):
        world = make_world()
        iron = Entity("iron", "metal", (32, 500, 30), mass=20, half=(0.2, 0.2, 0.2))
        cloth = Entity("cloth", "cloth", (32, 500, 45), mass=1, half=(0.5, 0.1, 0.5))
        world.add(iron)
        world.add(cloth)
        advance(world)
        self.assertAlmostEqual(iron.acc[1], -9.8)
        advance(world, steps=119)
        self.assertLess(iron.vel[1], -35)
        self.assertGreaterEqual(cloth.vel[1], -10)
        self.assertLessEqual(cloth.vel[1], -5)
        first_speed = cloth.vel[1]
        advance(world, steps=120)
        self.assertAlmostEqual(cloth.vel[1], first_speed, delta=0.1)
        advance(world, steps=1500)
        self.assertGreaterEqual(iron.pos[1], iron.half[1] - 1e-6)
        self.assertGreaterEqual(cloth.pos[1], cloth.half[1] - 1e-6)

    def test_r03_03_deep_water_cushions_landing_better_than_rock(self):
        results = []
        for depth in (0, 4):
            world = make_world()
            chunk = world.chunk((0, 0))
            chunk.surface_material = "rock"
            chunk.water_depth.fill(depth)
            player = Entity("player", "flesh", (32, 20, 32), mass=75, kind="player")
            world.add(player)
            advance(world, steps=100)
            results.append(player.health)
        self.assertLess(results[0], 80)
        self.assertGreater(results[1], results[0] + 15)

    def test_r03_04_slide_distance_orders_rock_mud_and_ice(self):
        distances = []
        for material, wetness, ice in (("rock", 0.0, 0.0), ("soil", 1.0, 0.0), ("soil", 0.0, 0.3)):
            world = make_world()
            chunk = world.chunk((0, 0))
            chunk.surface_material = material
            chunk.soil_wetness.fill(wetness)
            chunk.ice.fill(ice)
            box = Entity("box", "dry_wood", (32, 0.5, 32), mass=25, vel=(7, 0, 0))
            world.add(box)
            advance(world, steps=72)
            distances.append(box.pos[0] - 32)
        self.assertGreater(distances[1], distances[0] * 1.5)
        self.assertGreater(distances[2], distances[1] * 1.5)

    def test_r03_04_wetness_can_release_static_friction_on_a_gentle_slope(self):
        travel = []
        for wetness in (0, 1):
            world = make_world()
            slope(world, 25, wetness=wetness)
            box = Entity("box", "dry_wood", (32, 0.5, 40), mass=25)
            world.add(box)
            advance(world, steps=24)
            travel.append(32 - box.pos[0])
        self.assertAlmostEqual(travel[0], 0)
        self.assertGreater(travel[1], 0.25)

    def test_r03_05_wind_moves_light_objects_and_changes_jump_landing(self):
        landings = []
        for wind in (-20, 0, 20):
            world = make_world()
            world.chunk((0, 0)).wind[..., 0] = wind
            player = Entity("player", "flesh", (32, 0.5, 32), mass=75, kind="player", vel=(2, 0, 0))
            box = Entity("box", "dry_wood", (32, 0.5, 48), mass=12)
            rock = Entity("rock", "rock", (32, 0.5, 64), mass=800)
            for entity in (player, box, rock):
                world.add(entity)
            advance(world, Action("jump", player.id))
            advance(world, steps=31)
            landings.append(player.pos[0])
            self.assertAlmostEqual(rock.pos[0], 32, places=4)
            if wind:
                self.assertGreater((box.pos[0] - 32) * math.copysign(1, wind), 0.1)
        self.assertGreater(landings[1], landings[0] + 0.5)
        self.assertGreater(landings[2], landings[1] + 0.5)

    def test_r03_06_wood_floats_and_iron_sinks(self):
        world = make_world()
        world.chunk((0, 0)).water_depth.fill(4)
        box = Entity("box", "dry_wood", (32, 5, 32), mass=25)
        iron = Entity("iron", "metal", (32, 5, 48), mass=250)
        world.add(box)
        world.add(iron)
        ctx = advance(world, steps=288)
        self.assertTrue(box.pos[1] - box.half[1] < 4 < box.pos[1] + box.half[1])
        self.assertGreater(ctx.immersed[box.id], 0)
        self.assertLess(ctx.immersed[box.id], 0.9)
        self.assertAlmostEqual(iron.pos[1], iron.half[1], delta=0.02)

    def test_r03_07_current_carries_wood_across_chunk_boundary(self):
        world = make_world()
        for coord in ((0, 0), (1, 0)):
            chunk = world.chunk(coord)
            chunk.water_depth.fill(4)
            chunk.water_flow[..., 0] = 4
        box = Entity("box", "dry_wood", (122, 4, 32), mass=25, vel=(0, 0, 15))
        iron = Entity("iron", "metal", (122, 0.5, 48), mass=250)
        world.add(box)
        world.add(iron)
        advance(world, steps=120)
        self.assertGreater(box.pos[0], 128)
        self.assertLess(abs(box.vel[2]), 0.1)
        self.assertAlmostEqual(iron.pos[0], 122, delta=0.1)

    def test_r03_07_full_sim_keeps_heavy_iron_on_wet_bed_under_fast_current(self):
        from worldmodel.sim.engine import Simulator

        world = make_world()
        for coord in ((0, 0), (1, 0)):
            chunk = world.chunk(coord)
            chunk.base_water_depth.fill(4)
            chunk.water_depth.fill(4)
            chunk.water_flow[..., 0] = 4
        wood = Entity("wood", "dry_wood", (122, 4, 42), mass=25)
        iron = Entity("iron", "metal", (122, 0.5, 74), mass=1_500)
        world.add(wood)
        world.add(iron)
        simulator = Simulator(world)
        for _ in range(144):
            simulator.step()
        self.assertGreater(world.surface(iron.pos[0], iron.pos[2]).wetness, 0.9)
        self.assertGreater(wood.pos[0], 128)
        self.assertAlmostEqual(iron.pos[0], 122, delta=0.1)

    def test_r03_08_collision_transfers_momentum_to_lighter_body(self):
        world = make_world()
        rock = Entity("rock", "rock", (32, 5, 32), mass=200, vel=(24, 0, 0))
        box = Entity("box", "dry_wood", (33.5, 5, 32), mass=20)
        world.add(rock)
        world.add(box)
        advance(world)
        self.assertGreater(box.vel[0], rock.vel[0])
        self.assertGreater(rock.vel[0], 20)
        self.assertAlmostEqual(rock.vel[0] * 200 + box.vel[0] * 20, 4800, delta=20)

    def test_r03_09_braking_and_reversing_are_gradual(self):
        for kind, start_y, stance, frames in (("run", 0.5, "ground", 24), ("fly", 30, "flying", 60)):
            with self.subTest(kind=kind):
                world = make_world()
                player = Entity("player", "flesh", (50, start_y, 32), mass=75, kind="player", stance=stance)
                world.add(player)
                advance(world, Action(kind, player.id, vector=(1, 0, 0)), steps=frames)
                speed = player.vel[0]
                self.assertGreater(speed, 5)
                advance(world, Action(kind, player.id, vector=(-1, 0, 0)))
                self.assertGreater(player.vel[0], 0)
                self.assertLess(player.vel[0], speed)
                advance(world, Action(kind, player.id, vector=(-1, 0, 0)), steps=frames + 60)
                self.assertLess(player.vel[0], -3)
                speed = player.vel[0]
                advance(world)
                self.assertLess(player.vel[0], 0)
                self.assertGreater(player.vel[0], speed)

    def test_r03_10_waypoint_lands_exact_55_meters_in_24_steps(self):
        world = make_world()
        player = Entity("player", "flesh", (95, 20, 32), mass=75, kind="player")
        world.add(player)
        advance(world, Action("waypoint", player.id, vector=(1, 0, 0), amount=55), steps=24)
        self.assertAlmostEqual(player.pos[0], 150, delta=0.01)
        self.assertEqual(player.pos[1:], (20, 32))

    def test_r04_01_continuous_sweep_blocks_thin_wall_and_allows_slide(self):
        world = make_world()
        player = Entity("player", "flesh", (32, 10, 32), mass=75, kind="player")
        wall = Entity("wall", "rock", (33, 10, 32), half=(0.03, 10, 20), static=True)
        world.add(player)
        world.add(wall)
        waypoint = Action("waypoint", player.id, vector=(1, 0, 1), amount=55)
        advance(world, waypoint, steps=12)
        self.assertLessEqual(player.pos[0] + player.half[0], 32.971)
        self.assertGreater(player.pos[2], 49)
        player.pos = (wall.pos[0] - 0.45, 10, 32)
        advance(world, waypoint)
        self.assertLessEqual(player.pos[0] + player.half[0], 32.971)

    def test_r04_01_repeated_waypoint_does_not_break_a_thick_stone_wall(self):
        from worldmodel.sim.stage_c_matter import step as matter_step

        world = make_world()
        player = Entity("player", "flesh", (31, 10, 32), mass=75, kind="player")
        wall = Entity("wall", "rock", (34, 10, 32), half=(1.5, 10, 20), static=True)
        world.add(player)
        world.add(wall)
        waypoint = Action("waypoint", player.id, vector=(1, 0, 0), amount=55)
        for _ in range(12):
            ctx = advance(world, waypoint)
            matter_step(world, ctx)
            self.assertLessEqual(player.pos[0] + player.half[0], 32.5001)
            self.assertTrue(player.solid)
            self.assertEqual(wall.integrity, 1)

    def test_r04_02_metal_bounces_more_than_wet_wood_then_both_sleep(self):
        upward = []
        for material, wetness in (("metal", 0), ("dry_wood", 1)):
            world = make_world()
            world.chunk((0, 0)).surface_material = "rock"
            item = Entity("item", material, (32, 3.5, 32), mass=20, wetness=wetness)
            world.add(item)
            velocities = []
            for _ in range(120):
                advance(world)
                velocities.append(item.vel[1])
            upward.append(max(velocities))
            self.assertEqual(item.vel[1], 0)
            self.assertAlmostEqual(item.pos[1], item.half[1], delta=0.001)
        self.assertGreater(upward[0], upward[1] + 0.5)

    def test_r04_03_projectile_pierces_thin_wood_but_stops_at_thick_rock(self):
        for material, thickness in (("dry_wood", 0.03), ("rock", 0.75)):
            with self.subTest(material=material):
                world = make_world()
                dart = Entity("dart", "metal", (32, 5, 32), mass=10, half=(0.1, 0.1, 0.1), vel=(100, 0, 0))
                wall = Entity("wall", material, (33, 5, 32), mass=100, half=(thickness, 2, 2), static=True)
                world.add(dart)
                world.add(wall)
                ctx = advance(world)
                if material == "dry_wood":
                    self.assertGreater(dart.pos[0], wall.pos[0] + 0.13)
                    self.assertLess(dart.vel[0], 100)
                    self.assertGreater(ctx.impacts[wall.id], 3 * MATERIALS[material].impact_limit - 1)
                else:
                    self.assertLessEqual(dart.pos[0], wall.pos[0] - 0.85 + 1e-6)
                    self.assertLessEqual(dart.vel[0], 0)

    def test_r04_04_load_passes_through_middle_box_to_bottom_support(self):
        for material in ("rock", "dry_wood"):
            with self.subTest(material=material):
                world = make_world()
                base = Entity("base", material, (32, 0.5, 32), mass=25, static=True)
                middle = Entity("middle", "rock", (32, 1.5, 32), mass=20, support_parent=base.id)
                weight = Entity("weight", "rock", (32, 2.5, 32), mass=800, support_parent=middle.id)
                for entity in (base, middle, weight):
                    world.add(entity)
                ctx = advance(world)
                if material == "rock":
                    self.assertNotIn(base.id, ctx.impacts)
                    self.assertEqual(middle.vel[1], 0)
                else:
                    self.assertGreaterEqual(ctx.impacts[base.id], 3 * MATERIALS[material].impact_limit)

    def test_r04_04_fast_fall_hits_thin_ice_before_matter_breaks_it(self):
        from worldmodel.sim.stage_c_matter import step as matter_step

        world = make_world()
        chunk = world.chunk((0, 0))
        chunk.water_depth.fill(4)
        chunk.ice.fill(0.03)
        chunk.temp.fill(-6)
        weight = Entity("weight", "rock", (32, 5.5, 32), mass=800, vel=(0, -70, 0))
        world.add(weight)
        ctx = advance(world)
        self.assertGreater(ctx.impacts[weight.id], 0)
        self.assertAlmostEqual(weight.pos[1] - weight.half[1], 4, delta=0.1)
        matter_step(world, ctx)
        self.assertEqual(chunk.ice[8, 8], 0)
        self.assertTrue(any(event.kind == "ice_break" for event in ctx.drafts))
        self.assertLess(weight.vel[1], 0)

    def test_r04_05_remove_base_drops_the_whole_remaining_stack(self):
        world = make_world()
        base = Entity("base", "dry_wood", (32, 0.5, 32), mass=25, static=True)
        middle = Entity("middle", "dry_wood", (32, 1.5, 32), mass=25, support_parent=base.id)
        top = Entity("top", "dry_wood", (32, 2.5, 32), mass=25, support_parent=middle.id)
        for entity in (base, middle, top):
            world.add(entity)
        advance(world)
        self.assertEqual(top.vel[1], 0)
        del world.entities[base.id]
        advance(world)
        self.assertLess(middle.vel[1], -0.3)
        self.assertLess(top.vel[1], -0.3)
        self.assertIsNone(middle.support_parent)
        self.assertIsNone(top.support_parent)

    def test_r04_05_ballistic_fracture_releases_stack_and_occlusion_in_same_tick(self):
        world = make_world()
        base = Entity("beam", "dry_wood", (33, 0.5, 32), mass=25, half=(0.03, 0.5, 0.5), static=True)
        middle = Entity("middle", "dry_wood", (33, 1.5, 32), mass=25, support_parent=base.id)
        top = Entity("top", "dry_wood", (33, 2.5, 32), mass=25, support_parent=middle.id)
        dart = Entity("dart", "metal", (32, 0.6, 32), mass=10, half=(0.1, 0.1, 0.1), vel=(100, 0, 0))
        target = Entity("target", "rock", (37, 0.6, 32), static=True)
        for entity in (base, middle, top, dart, target):
            world.add(entity)
        ctx = advance(world, Action("fire", position=(32, 0.5, 32.25), vector=(5, 0, 0), amount=100))
        self.assertLess(middle.vel[1], 0)
        self.assertLess(top.vel[1], 0)
        self.assertIsNone(middle.support_parent)
        self.assertIsNone(top.support_parent)
        self.assertGreater(ctx.heat[target.id], 0)

    def test_r04_06_drop_inherits_parent_velocity_on_first_free_frame(self):
        world = make_world()
        sword = Entity("sword", "metal", (32, 10, 32), mass=75, kind="player", stance="flying")
        box = Entity("box", "dry_wood", (32, 11, 32), mass=25, attached_to=sword.id)
        world.add(sword)
        world.add(box)
        flight = Action("waypoint", sword.id, vector=(1, 0, 0), amount=20)
        advance(world, flight)
        self.assertAlmostEqual(box.pos[0], sword.pos[0])
        advance(world, flight, Action("drop", box.id, source=sword.id))
        self.assertIsNone(box.attached_to)
        self.assertAlmostEqual(box.vel[0], 20)
        self.assertLess(box.vel[1], 0)
        advance(world, flight, steps=12)
        self.assertLess(box.pos[1], 10.5)

    def test_r04_07_sealed_container_moves_contents_and_blocks_rain_paths(self):
        from worldmodel.sim.geometry import line_blocked

        world = make_world()
        bucket = Entity("bucket", "rock", (32, 10, 32), mass=100, half=(1, 1, 1), sealed=True)
        wood = Entity("wood", "dry_wood", (32, 10.2, 32), mass=1, half=(0.1, 0.1, 0.1), container_id=bucket.id)
        world.add(bucket)
        world.add(wood)
        advance(world, Action("waypoint", bucket.id, vector=(1, 0, 0), amount=20))
        self.assertAlmostEqual(wood.pos[0], bucket.pos[0])
        self.assertAlmostEqual(wood.pos[1], bucket.pos[1] + 0.2)
        self.assertTrue(line_blocked(world, (wood.pos[0], 30, 32), wood.pos, ignore=(wood.id,)))
        self.assertFalse(line_blocked(world, (32, 30, 34), (32, 10, 34)))

    def test_r04_08_fire_targets_nearest_geometry_and_cannot_reach_behind_wall(self):
        from worldmodel.sim.geometry import line_blocked, ray_hit

        world = make_world()
        tree = Entity("tree", "live_wood", (42, 6, 32), half=(0.5, 4, 0.5), static=True)
        wall = Entity("wall", "rock", (36, 6, 32), half=(0.1, 6, 4), static=True)
        for entity in (tree, wall):
            world.add(entity)
        shot = Action("fire", position=(32, 6, 32), vector=(15, 0, 0), amount=1000)
        self.assertIs(ray_hit(world, (32, 6, 32), (47, 6, 32)), wall)
        self.assertTrue(line_blocked(world, (32, 6, 32), tree.pos, ignore=(tree.id,)))
        self.assertNotIn(tree.id, advance(world, shot).heat)
        del world.entities[wall.id]
        self.assertNotIn(tree.id, advance(world, Action("fire", position=(32, 6, 33.84), vector=(15, 0, 0), amount=1000)).heat)
        self.assertGreater(advance(world, shot).heat[tree.id], 0)

    def test_r04_08_terrain_ridge_occludes_ray_before_hit(self):
        from worldmodel.sim.geometry import line_blocked, ray_hit, terrain_hit

        world = make_world()
        world.chunk((0, 0)).height[:, 9] = 14
        target = Entity("target", "dry_wood", (44, 5, 32), static=True)
        world.add(target)
        self.assertTrue(terrain_hit(world, (30, 5, 32), (44, 5, 32)))
        self.assertTrue(line_blocked(world, (30, 5, 32), (44, 5, 32), ignore=(target.id,)))
        self.assertIsNone(ray_hit(world, (30, 5, 32), (44, 5, 32)))

    def test_entity_ray_rejects_distant_boxes_and_keeps_endpoint_tolerance(self):
        from unittest.mock import patch

        from worldmodel.sim import geometry

        world = make_world()
        edge = Entity('edge', 'rock', (2.5 + geometry.EPSILON / 2, 5., 0.), half=(.5, .5, .5))
        world.add(edge)
        for identity, position in [('far-x', (100., 5., 0.)), ('far-y', (1., 12., 0.)), ('far-z', (1., 5., 9.))]:
            world.add(Entity(identity, 'rock', position))
        with patch.object(geometry, 'box_contact', wraps=geometry.box_contact) as exact:
            self.assertEqual(geometry.segment_hit(world, (0., 5., 0.), (2., 5., 0.)), (1., edge))
            self.assertEqual(exact.call_count, 1)

    def test_short_terrain_intervals_use_live_or_passive_chunks_until_the_seam(self):
        from worldmodel.sim.geometry import loaded_segment_intervals

        world = make_world()
        west = world.chunk((-1, 0))
        world.chunk((0, 0))
        self.assertEqual(loaded_segment_intervals(world, (-2., 2., 6.), (1., 0., 0.)), [(0., 1.)])
        world.remember_passive(world.chunks.pop(west.coord))
        self.assertEqual(loaded_segment_intervals(world, (0., 2., 6.), (-2., 0., 0.)), [(0., 1.)])
        self.assertEqual(loaded_segment_intervals(world, (-2., 2., 6.), (4., 0., 0.)), [(0., .5), (.5, 1.)])
        del world.passive_chunks[west.coord]
        self.assertEqual(loaded_segment_intervals(world, (-2., 2., 6.), (4., 0., 0.)), [(.5, 1.)])

    def test_r04_08_ray_at_negative_edge_uses_last_cell(self):
        from worldmodel.sim.geometry import terrain_hit

        world = make_world()
        chunk = world.chunk((-1, 0))
        chunk.height[:, -1] = 2
        x = math.nextafter(0, -1)
        self.assertTrue(terrain_hit(world, (x, 4, 32), (x, 1, 32)))

    def test_r04_08_ray_can_cross_far_unloaded_space_without_loading_it(self):
        from worldmodel.sim.geometry import ray_hit

        world = make_world()
        target = Entity("remote", "rock", (1_000_000_032, 5, 32), static=True)
        world.add(target)
        world.chunk((0, 0))
        known = set(world.chunks)
        self.assertIs(ray_hit(world, (32, 5, 32), target.pos), target)
        self.assertEqual(set(world.chunks), known)

    def test_r08_01_walk_run_crouch_and_jump_change_gait(self):
        speeds = {}
        for mode in ("move", "run", "crouch"):
            world = make_world()
            player = Entity("player", "flesh", (32, 0.5, 32), mass=75, kind="player")
            world.add(player)
            advance(world, Action(mode, player.id, vector=(1, 0, 0)), steps=48)
            speeds[mode] = player.vel[0]
            if mode == "crouch":
                self.assertEqual(player.stance, "crouching")
            else:
                advance(world, Action("jump", player.id))
                self.assertAlmostEqual(player.vel[1], 5.5 - 9.8 / 24, delta=0.08)
                self.assertGreater(player.pos[1], 0.5)
        self.assertAlmostEqual(speeds["move"], 4, delta=0.1)
        self.assertAlmostEqual(speeds["run"], 8, delta=0.2)
        self.assertLess(speeds["crouch"], 3)

    def test_r08_02_light_object_slow_carry_throw_and_heavy_pickup_rejected(self):
        world = make_world()
        player = Entity("player", "flesh", (32, 0.5, 32), mass=75, kind="player")
        box = Entity("box", "dry_wood", (33.4, 0.5, 32), mass=25)
        rock = Entity("rock", "rock", (32, 0.5, 33.4), mass=800)
        for entity in (player, box, rock):
            world.add(entity)
        advance(world, Action("pickup", rock.id, source=player.id))
        self.assertIsNone(rock.attached_to)
        advance(world, Action("pickup", box.id, source=player.id))
        self.assertEqual(box.attached_to, player.id)
        advance(world, Action("move", player.id, vector=(1, 0, 0)), steps=48)
        self.assertLess(player.vel[0], 3.7)
        self.assertAlmostEqual(box.pos[0], player.pos[0] + 1.4)
        advance(world, Action("throw", box.id, source=player.id, vector=(8, 4, 0)))
        self.assertIsNone(box.attached_to)
        self.assertGreater(box.vel[0], 8)
        self.assertGreater(box.vel[1], 3)
        advance(world, steps=72)
        self.assertAlmostEqual(box.pos[1], box.half[1], delta=0.02)

    def test_r08_03_takeoff_hover_and_land(self):
        world = make_world()
        player = Entity("player", "flesh", (32, 0.5, 32), mass=75, kind="player")
        sword = Entity("sword", "metal", (32, 0.05, 32), half=(0.4, 0.05, 0.1),
                       attached_to=player.id, kind="sword")
        world.add(player)
        world.add(sword)
        advance(world, Action("fly", player.id), steps=48)
        self.assertEqual(player.stance, "flying")
        self.assertGreater(player.pos[1], 1)
        self.assertAlmostEqual(sword.pos[1] + sword.half[1], player.pos[1] - player.half[1])
        old_height = player.pos[1]
        advance(world, steps=48)
        self.assertAlmostEqual(player.pos[1], old_height, delta=0.05)
        advance(world, Action("land", player.id))
        advance(world, steps=120)
        self.assertEqual(player.stance, "ground")
        self.assertAlmostEqual(player.pos[1], 0.5, delta=0.001)

    def test_r08_03_rider_controls_a_separate_sword_and_can_jump_off(self):
        world = make_world()
        sword = Entity("sword", "metal", (32, 0.1, 32), mass=10, half=(0.4, 0.1, 0.1), kind="sword")
        rider = Entity("rider", "flesh", (32, 0.7, 32), mass=75, kind="player", attached_to=sword.id)
        world.add(sword)
        world.add(rider)
        advance(world, Action("fly", rider.id, vector=(1, 0, 0), amount=20), steps=25)
        self.assertEqual(rider.stance, "flying")
        self.assertGreater(sword.pos[0], 38)
        self.assertGreater(sword.pos[1], 0.1)
        self.assertAlmostEqual(rider.pos[1] - rider.half[1], sword.pos[1] + sword.half[1])
        speed = sword.vel[0]
        advance(world, Action("jump", rider.id))
        self.assertIsNone(rider.attached_to)
        self.assertGreater(rider.vel[1], 4)
        self.assertAlmostEqual(rider.vel[0], speed)

    def test_r08_04_fire_uses_protocol_and_loses_heat_along_rainy_path(self):
        world = make_world()
        tree = Entity("tree", "live_wood", (124, 6, 32), static=True)
        world.add(tree)
        fire = Action("fire", position=(100, 6, 32), vector=(25, 0, 0), amount=500)
        clear = advance(world, fire).heat[tree.id]
        world.chunk((0, 0)).rain[:, :, 13:15] = 1
        rainy = advance(world, fire, fire)
        self.assertLess(rainy.heat_sources[tree.id][0], clear)
        self.assertGreater(rainy.heat_sources[tree.id][0], 0)
        self.assertEqual(len(rainy.heat_sources[tree.id]), 2)
        self.assertAlmostEqual(rainy.heat[tree.id], sum(rainy.heat_sources[tree.id]))
