import unittest

from worldmodel.schema.ledger import Crossing
from worldmodel.schema.protocol import Action
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator
from worldmodel.sim.timeskip_ref import restore


class TimeSkipHistoryTests(unittest.TestCase):
    def test_remote_waypoints_do_not_cut_gaps_but_water_and_heat_keep_their_ticks(self):
        world = WorldState(WorldKey(85), flat_ground=0.)
        world.tick = 10
        world.add(Entity("wood", "dry_wood", (10., .5, 10.), static=True))
        gaps, exact = [], []

        def advance(replay, _records, end):
            gaps.append((replay.tick, end))
            replay.tick = end
            return True

        def observe(replay, context):
            exact.append((replay.tick, [action.kind for action in context.actions], context.heat.get("wood")))

        sim = Simulator(world, stages=(observe, lambda *_: None, lambda *_: None, lambda *_: None))
        sim.unload((0, 0))
        for tick in range(11, 21):
            sim.records.record_actions(tick, (Action("waypoint", target="player", position=(10., 90., 10.)),))
        sim.records.actions_by_tick[14] += (Action("water", target="wood", amount=.25),)
        sim.records.record_crossing(Crossing(17, "heat", (0, 1), (0, 0), (10., .5, 10.),
                                             4., "remote-fire", "wood"))
        world.tick = 20

        restore(world, sim.records, (0, 0), sim.run_tick, advance_gap=advance)

        self.assertEqual(gaps, [(10, 13), (14, 16), (17, 20)])
        self.assertEqual(exact, [(14, ["water"], None), (17, [], 4.)])

    def test_player_entering_replay_keeps_later_waypoint(self):
        world = WorldState(WorldKey(85), flat_ground=0.)
        world.tick = 10
        world.chunk((0, 0))
        sim = Simulator(world)
        sim.unload((0, 0))
        player = Entity("player", "flesh", (6., 12., 10.), kind="player", stance="flying")
        sim.records.record_crossing(Crossing(14, "entity", (0, 1), (0, 0), player.pos, 1.,
                                             player.id, player.id, player))
        sim.records.record_actions(16, (Action("waypoint", target="player", position=(16., 12., 10.), amount=12.),))
        world.tick = 18

        def advance(replay, _records, end):
            replay.tick = end
            return True

        restore(world, sim.records, (0, 0), sim.run_tick, advance_gap=advance)

        self.assertGreater(world.entities["player"].pos[0], 6.)


if __name__ == "__main__":
    unittest.main()
