from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


class EngineTests(unittest.TestCase):
    def test_r10_01_each_stage_reads_same_tick_previous_result(self):
        from worldmodel.schema.protocol import Action, Event
        from worldmodel.schema.world_state import Entity, WorldKey, WorldState
        from worldmodel.sim.engine import Simulator

        world = WorldState(WorldKey(5), flat_ground=0.)
        world.add(Entity("pine", "dry_wood", (10, .5, 10), static=True))
        order = []

        def environment(state, context):
            self.assertEqual(state.tick, 1)
            order.append("A")
            state.weather.rain = .6

        def physics(state, context):
            self.assertEqual(context.actions[0].kind, "fire")
            self.assertEqual(state.weather.rain, .6)
            order.append("B")
            context.heat["pine"] = 7

        def matter(state, context):
            order.append("C")
            state.entities["pine"].temp += context.heat["pine"]

        def records(state, context):
            order.append("D")
            self.assertEqual(context.previous["pine"].temp, 20)
            context.events.append(Event(state.tick, "heated", target="pine", strength=state.entities["pine"].temp))

        sim = Simulator(world, stages=(environment, physics, matter, records))
        events = sim.step((Action("fire"),))
        self.assertEqual(order, list("ABCD"))
        self.assertEqual((events[0].tick, events[0].strength), (1, 27))

    def test_full_state_restores_entities_grid_and_clock(self):
        from worldmodel.schema.world_state import Entity, WorldKey, WorldState
        from worldmodel.sim.engine import Simulator

        def unchanged(world, context):
            return None

        stages = (unchanged,) * 4
        world = WorldState(WorldKey(18), flat_ground=1.)
        world.add(Entity("box", "dry_wood", (5, 1.5, 1), char_level=.2))
        world.chunk((0, 0)).water_depth[2, 2] = .8
        sim = Simulator(world, stages=stages)
        sim.step()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "world.json"
            sim.save(path)
            loaded = Simulator.load(path, stages=stages)
        self.assertEqual(loaded.world.tick, 1)
        self.assertEqual(loaded.world.entities["box"].char_level, .2)
        self.assertEqual(loaded.world.chunk((0, 0)).water_depth[2, 2], .8)
        loaded.step()
        self.assertEqual(loaded.world.tick, 2)
