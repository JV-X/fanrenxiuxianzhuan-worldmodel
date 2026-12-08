import unittest

from worldmodel.chunks.m2_geography import geography_at
from worldmodel.runtime.service import SimulationService
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.units import DT
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator
from worldmodel.sim.m2_runtime import CultivationRuntime
from worldmodel.sim.stage_b_physics import step as physics_step


def session(position, *, floor=0., mana=100., realm=1, stance="ground", equipment=None, m2=True):
    world = WorldState(WorldKey(86), flat_ground=floor)
    if m2:
        world.cultivation_practice = CultivationPractice(realm=realm, mana=mana)
        world.cultivation_runtime = CultivationRuntime.from_dict(world, {"geography": True})
    player = Entity("player", "flesh", position, kind="player", mass=70., stance=stance)
    world.add(player)
    if equipment is not None:
        world.add(Entity("sword", "metal", (position[0], position[1] - .55, position[2]),
                         kind=equipment, mass=2., half=(.4, .05, .1), attached_to=player.id))
    return Simulator(world), player


class M2MotionTests(unittest.TestCase):
    def test_r01_12_submerged_player_drifts_and_can_dive_through_the_surface(self):
        deep, diver = session((5504., -75., 1152.), floor=-160.)
        above, walker = session((5504., 8., 1152.), floor=-160., stance="airborne")
        entering, swimmer = session((5504., 0., 1152.), floor=-160., stance="airborne")
        for _ in range(12):
            deep.step()
            above.step()
            entering.step((Action("move", "player", vector=(0., -1., 0.)),))
        self.assertEqual(diver.stance, "swimming")
        self.assertGreater(diver.pos[0], 5504.15)
        self.assertAlmostEqual(walker.pos[0], 5504., delta=.01)
        self.assertGreater(walker.pos[1], 0.)
        self.assertEqual(swimmer.stance, "swimming")
        self.assertLess(swimmer.pos[1], -.25)

    def test_r01_12_surfacing_removes_deep_water_steering(self):
        sim, player = session((5504., -.04, 1152.), floor=-160., stance="swimming")
        player.vel = (0., 2., 0.)
        sim.step((Action("move", "player", vector=(0., 1., 0.)),))
        self.assertGreater(player.pos[1], 0.)
        sim.step()
        self.assertEqual(player.stance, "airborne")
        self.assertLess(player.acc[1], 0.)

    def test_r01_12_reference_water_does_not_replace_actual_collision_floor(self):
        sim, player = session((5504., 10.5, 1152.), floor=10.)
        self.assertGreater(geography_at(sim.world.key, player.pos)["sea_depth_m"], 0.)
        for _ in range(4):
            sim.step((Action("move", "player", vector=(0., -1., 0.)),))
        self.assertEqual(player.stance, "ground")
        self.assertAlmostEqual(player.pos[0], 5504., delta=.01)
        self.assertEqual(player.pos[1], 10.5)
        self.assertAlmostEqual(player.pos[2], 1152., delta=.01)

    def test_r01_13_gale_starts_at_three_hundred_metres_above_actual_ground(self):
        low, low_player = session((64., 309.999, 64.), floor=10., stance="flying")
        high, high_player = session((64., 310., 64.), floor=10., stance="flying")
        low.step()
        high.step()
        self.assertLess(abs(low_player.vel[0]), .05)
        self.assertGreater(high_player.vel[0] - low_player.vel[0], .1)

    def test_r01_13_flight_recovers_below_the_soft_ceiling_and_stops_at_the_hard_limit(self):
        lower, low = session((64., 1850., 64.), floor=10., stance="flying")
        upper, high = session((64., 2008., 64.), floor=10., stance="flying")
        ascend = Action("fly", "player", vector=(0., 1., 0.))
        low.vel = high.vel = (0., 18., 0.)
        lower.step((ascend,))
        upper.step((ascend,))
        self.assertGreater(low.vel[1], 18.)
        self.assertLess(high.vel[1], 4.)
        self.assertGreater(high.pos[1], 2000.)
        for _ in range(12):
            upper.step((ascend,))
        self.assertLessEqual(high.pos[1] + high.half[1], 2010.)
        high.pos, high.vel = (64., 1900., 64.), (0., 0., 0.)
        upper.step((ascend,))
        self.assertGreater(high.vel[1], .1)

        legacy, legacy_player = session((64., 799.4, 64.), m2=False, stance="flying")
        legacy.step((ascend,))
        self.assertLessEqual(legacy_player.pos[1] + legacy_player.half[1], 800.)

    def test_r03_11_overloaded_rider_falls_while_rated_equipment_holds_and_turns(self):
        standard, low = session((64., 20., 64.), stance="flying", equipment="sword")
        enhanced, high = session((64., 20., 64.), stance="flying", equipment="flying_sword")
        left, normal = session((64., 20., 64.), stance="flying", equipment="sword")
        for sim in (standard, enhanced):
            sim.world.add(Entity("load", "rock", (64., 20., 64.), mass=68., container_id="player"))
        northeast = Action("fly", "player", vector=(1., 1., 0.))
        for _ in range(6):
            for sim in (standard, enhanced, left):
                sim.step((northeast,))
        self.assertEqual(low.stance, "airborne")
        self.assertLess(low.pos[1], 20.)
        self.assertEqual(high.stance, "flying")
        self.assertGreater(high.pos[1], 20.)
        self.assertGreater(high.vel[0], low.vel[0])
        self.assertGreater(left.world.cultivation_practice.mana, enhanced.world.cultivation_practice.mana)
        self.assertGreater(normal.vel[0], 0.)

    def test_mounted_players_are_included_in_both_the_flight_ceiling_and_load(self):
        sim, player = session((64., 1999., 64.), stance="flying")
        mount = Entity("mount", "metal", (64., 1998.4, 64.), kind="flying_sword",
                       mass=10., half=(.4, .1, .1), stance="flying", vel=(0., 32., 0.))
        sim.world.add(mount)
        player.attached_to = mount.id
        ascends = (Action("fly", "player", vector=(0., 1., 0.)),)
        sim.step(ascends)
        self.assertEqual(player.stance, "flying")
        self.assertLessEqual(player.pos[1] + player.half[1], 2000.)

        load = Entity("load", "rock", player.pos, mass=130., container_id="player")
        sim.world.add(load)
        mount.vel = (1., 0., 0.)
        sim.step(ascends)
        self.assertEqual(player.stance, "airborne")
        self.assertLess(player.vel[1], 0.)

    def test_legacy_m2_still_uses_native_flight_and_does_not_drain_mana(self):
        service = SimulationService()
        self.addCleanup(service.close)
        service.handle({"op": "start", "ruleset": "m2", "m2_practice": {"realm": 1, "mana": 8.},
                        "position": [64., 799., 64.], "flat_ground": 0., "active_radius": 0})
        service.handle({"op": "step", "ticks": 4,
                        "actions": [{"kind": "fly", "target": "player", "vector": [0, 1, 0]}]})
        world = service._simulator.world
        player = world.entities["player"]
        self.assertEqual(world.cultivation_practice.mana, 8.)
        self.assertEqual(player.stance, "flying")
        self.assertLessEqual(player.pos[1] + player.half[1], 800.)

    def test_r03_11_exhaustion_keeps_momentum_and_grounded_retry_spends_nothing(self):
        sim, player = session((64., 1.5, 64.), mana=.01, stance="flying")
        player.vel = (3., 0., 0.)
        sim.step()
        self.assertEqual(sim.world.cultivation_practice.mana, 0.)
        self.assertEqual(player.stance, "airborne")
        self.assertGreater(player.vel[0], 2.5)
        self.assertLess(player.vel[1], 0.)
        for _ in range(18):
            sim.step()
        self.assertEqual(player.stance, "ground")
        sim.step((Action("fly", "player", vector=(0., 1., 0.)),))
        self.assertEqual(player.stance, "ground")
        self.assertEqual(sim.world.cultivation_practice.mana, 0.)

    def test_runtime_charges_takeoff_and_keeps_draining_until_landed(self):
        service = SimulationService()
        self.addCleanup(service.close)
        service.handle({"op": "start", "ruleset": "m2", "m2_world": {"geography": True},
                        "m2_practice": {"realm": 1, "mana": 8.}, "flat_ground": 0.,
                        "active_radius": 0})
        service.handle({"op": "step", "actions": [{"kind": "fly", "target": "player", "vector": [0, 1, 0]}]})
        world = service._simulator.world
        player = world.entities["player"]
        mana = world.cultivation_practice
        self.assertEqual(player.stance, "flying")
        self.assertLess(mana.mana, 7.)
        remaining = mana.mana
        service.handle({"op": "step", "ticks": 2})
        self.assertLess(mana.mana, remaining)
        service.handle({"op": "step", "ticks": 36, "actions": [{"kind": "land", "target": "player"}]})
        remaining = mana.mana
        service.handle({"op": "step", "ticks": 2})
        self.assertEqual(player.stance, "ground")
        self.assertEqual(mana.mana, remaining)


    def test_ground_contact_records_the_actual_momentum_change_not_impact_energy(self):
        sim, player = session((64., .8, 64.), stance="airborne", m2=False)
        player.vel = (0., -10., 0.)
        ctx = StepContext()
        physics_step(sim.world, ctx)
        before_contact = -10. + player.acc[1] * DT
        self.assertAlmostEqual(ctx.collision_impulses["player"], player.mass * (player.vel[1] - before_contact))
        self.assertGreater(ctx.collision_impulses["player"], 700.)
        self.assertNotAlmostEqual(ctx.collision_impulses["player"], ctx.impacts["player"])

    def test_pair_contact_records_the_equal_and_opposite_impulse_magnitude(self):
        sim, player = session((64., 10., 64.), stance="airborne", m2=False)
        player.vel = (15., 0., 0.)
        sim.world.add(Entity("wall", "rock", (65.2, 10., 64.), static=True))
        ctx = StepContext()
        physics_step(sim.world, ctx)
        before_contact = 15. + player.acc[0] * DT
        self.assertAlmostEqual(ctx.collision_impulses["player"], player.mass * (before_contact - player.vel[0]))
        self.assertEqual(ctx.collision_impulses["wall"], ctx.collision_impulses["player"])

    def test_service_natural_ocean_supports_dive_and_drift_between_real_chunks(self):
        service = SimulationService()
        self.addCleanup(service.close)
        x, z = 5503.9, 1154.
        snapshot = service.handle({"op": "start", "ruleset": "m2", "seed": 86, "active_radius": 1,
                                   "m2_world": {"geography": True}, "position": [x, -8., z]})
        reference = service.query({"op": "m2_geography", "position": [x, -8., z]})["geography"]
        self.assertLess(snapshot["base_collision_height"], -75.)
        self.assertAlmostEqual(reference["seabed_m"], snapshot["base_collision_height"])
        self.assertAlmostEqual(snapshot["surface"]["height"] + snapshot["surface"]["water_depth"], 0., delta=.1)
        self.assertTrue(snapshot["collision_ready"])
        self.assertEqual(snapshot["current_chunk"][0], 42)
        for _ in range(48):
            snapshot = service.handle({"op": "step", "actions": [
                {"kind": "move", "target": "player", "vector": [0., -1., 0.]},
            ]})
        self.assertEqual(snapshot["player"]["stance"], "swimming")
        self.assertLess(snapshot["player"]["pos"][1], -11.)
        self.assertGreater(snapshot["player"]["pos"][0], 5504.)
        self.assertEqual(snapshot["current_chunk"][0], 43)
        self.assertTrue(snapshot["collision_prefetched"])

        service.handle({"op": "teleport", "position": [x, -.02, z]})
        for _ in range(2):
            snapshot = service.handle({"op": "step", "actions": [
                {"kind": "move", "target": "player", "vector": [0., 1., 0.]},
            ]})
        self.assertGreater(snapshot["player"]["pos"][1], 0.)
        snapshot = service.handle({"op": "step"})
        self.assertEqual(snapshot["player"]["stance"], "airborne")
        self.assertGreater(snapshot["player"]["pos"][1], 0.)
        for _ in range(12):
            snapshot = service.handle({"op": "step", "actions": [
                {"kind": "move", "target": "player", "vector": [0., -1., 0.]},
            ]})
        self.assertEqual(snapshot["player"]["stance"], "swimming")
        self.assertLess(snapshot["player"]["pos"][1], -.2)
