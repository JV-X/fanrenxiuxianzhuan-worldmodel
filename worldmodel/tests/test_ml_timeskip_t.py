import unittest

from worldmodel.schema.ledger import Crossing
from worldmodel.schema.protocol import Action
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator
from worldmodel.sim.timeskip_ref import restore


class TimeSkipTimelineTests(unittest.TestCase):
    def test_only_empty_intervals_skip_and_boundary_events_keep_their_ticks(self):
        world = WorldState(WorldKey(85), flat_ground=0.)
        world.add(Entity("wood", "dry_wood", (10., .5, 10.), static=True))
        ticks, gaps = [], []

        def advance(replay, records, end):
            gaps.append((replay.tick, end))
            replay.tick = end
            return True

        def backend(world, records, coord, run_tick):
            return restore(world, records, coord, run_tick, advance_gap=advance)

        def inspect(replay, context):
            ticks.append((replay.tick, tuple(action.kind for action in context.actions),
                          dict(context.heat), tuple(replay.entities)))

        sim = Simulator(world, stages=(inspect, lambda *_: None, lambda *_: None, lambda *_: None),
                        time_skip=backend)
        sim.unload((0, 0))
        sim.records.actions_by_tick[3] = (Action("water", target="wood", amount=1.),)
        sim.records.record_crossing(Crossing(6, "heat", (0, 1), (0, 0), (10., .5, 10.), 4., "fire", "wood"))
        transferred = Entity("crate", "dry_wood", (12., .5, 10.), static=True)
        sim.records.record_crossing(Crossing(8, "entity", (0, 1), (0, 0), transferred.pos,
                                             1., transferred.id, transferred.id, transferred))
        world.tick = 12

        sim.restore((0, 0))
        self.assertEqual(gaps, [(0, 2), (3, 5), (6, 7), (8, 12)])
        self.assertEqual(ticks, [(3, ("water",), {}, ("wood",)),
                                 (6, (), {"wood": 4.}, ("wood",)),
                                 (8, (), {}, ("wood",))])
        self.assertEqual(set(world.entities), {"wood", "crate"})
        self.assertEqual(len(sim.records.crossings), 2)

    def test_unsafe_interval_uses_exact_step_until_gap_can_advance(self):
        world = WorldState(WorldKey(85), flat_ground=0.)
        world.add(Entity("wood", "dry_wood", (10., .5, 10.), static=True))
        seen = []

        def advance(replay, _records, end):
            if replay.tick < 2:
                return False
            replay.tick = end
            return True

        def inspect(replay, _context):
            seen.append(replay.tick)

        sim = Simulator(world, stages=(inspect, lambda *_: None, lambda *_: None, lambda *_: None))
        sim.unload((0, 0))
        world.tick = 12
        restore(world, sim.records, (0, 0), sim.run_tick, advance_gap=advance)
        self.assertEqual(seen, [1, 2])
        self.assertEqual(set(world.entities), {"wood"})

    def test_zero_prediction_only_advances_clock_and_keeps_entity_identity(self):
        from types import SimpleNamespace

        import numpy as np

        from worldmodel.ml.model_timeskip_t import TimeSkipModel

        world = WorldState(WorldKey(85), flat_ground=0.)
        world.add(Entity("wood", "dry_wood", (10., .5, 10.), static=True, temp=134., wetness=.6))
        world.chunk((0, 0)).soil_wetness[3, 3] = .7
        world.tick = 1
        network = SimpleNamespace(predict=lambda raw: np.zeros_like(raw.state), parameters=0)
        skip = TimeSkipModel(network, network)
        sim = Simulator(world, time_skip=skip)
        sim.unload((0, 0))
        world.tick += 100
        sim.restore((0, 0))
        self.assertEqual(set(world.entities), {"wood"})
        self.assertEqual(world.entities["wood"].temp, 134.)
        self.assertEqual(world.entities["wood"].wetness, .6)
        self.assertEqual(world.chunks[0, 0].soil_wetness[3, 3], .7)
        self.assertGreater(skip.statistics["learned_ticks"], 0)

    def test_model_controls_continuous_state_inside_a_gap(self):
        from types import SimpleNamespace

        import numpy as np

        from worldmodel.ml.model_timeskip_t import TimeSkipModel

        world = WorldState(WorldKey(85), flat_ground=0.)
        world.add(Entity("wood", "dry_wood", (10., .5, 10.), static=True, temp=134., wetness=.6))
        world.tick = 1

        def cooling(raw):
            output = np.zeros_like(raw.state)
            output[:, 0] = -3.
            return output

        simulate_entity = SimpleNamespace(predict=cooling, parameters=0)
        simulate_surface = SimpleNamespace(predict=lambda raw: np.zeros_like(raw.state), parameters=0)
        skip = TimeSkipModel(simulate_entity, simulate_surface)
        sim = Simulator(world, time_skip=skip)
        sim.unload((0, 0))
        world.tick += 70
        sim.restore((0, 0))
        self.assertEqual(world.entities["wood"].temp, 131.)
        self.assertEqual(skip.statistics["learned_ticks"], 70)
        self.assertEqual(skip.statistics["scheduler_ticks"], 0)

    def test_independent_material_and_surface_samples_use_both_halves_of_the_same_teacher_route(self):
        import numpy as np

        from worldmodel.ml.model_timeskip_t_data import build_datasets

        train, dev, report = build_datasets(8, 6, long_cases=False)
        self.assertEqual(report["seed_overlaps"], 0)
        self.assertEqual(report["layout_family_overlaps"], 0)
        for split in (train, dev):
            for dataset in split.values():
                self.assertTrue(np.all(dataset.ticks > dataset.split_ticks))
                self.assertTrue(np.all(dataset.split_ticks > 0))
                self.assertEqual(dataset.initial.shape, dataset.middle.shape)
                self.assertEqual(dataset.middle.shape, dataset.terminal.shape)
                self.assertTrue(np.any(dataset.initial != dataset.terminal))

    def test_safe_checkpoint_roundtrip_uses_no_reference_for_clear_static_gap(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock

        import numpy as np
        from safetensors.numpy import save_file

        from worldmodel.ml.model_timeskip_t import (
            ENTITY_CONDITION, ENTITY_FIELDS, FORMAT, SURFACE_CONDITION, SURFACE_FIELDS, TimeSkipModel,
        )

        weights = {"climate": np.zeros(85, np.float16)}
        for name, condition, fields in (
            ("entity", ENTITY_CONDITION, ENTITY_FIELDS), ("surface", SURFACE_CONDITION, SURFACE_FIELDS),
        ):
            size = len(fields)
            original = size + condition + 1
            weights[f"{name}.mean"] = np.zeros(original, np.float32)
            weights[f"{name}.scale"] = np.ones(original, np.float32)
            for index, (outgoing, incoming) in enumerate(((8, original), (8, 8), (size, 8))):
                weights[f"{name}.{index}.weight"] = np.zeros((outgoing, incoming), np.float16)
                weights[f"{name}.{index}.bias"] = np.zeros(outgoing, np.float16)
        weights["entity.2.bias"][0] = -.125
        world = WorldState(WorldKey(42), flat_ground=0.)
        world.tick = 22
        world.add(Entity("warm", "rock", (18., .5, 16.), static=True, temp=90.))
        exact = Mock()
        with TemporaryDirectory() as directory:
            weight = Path(directory) / "test.safetensors"
            save_file(weights, weight, metadata={"format": FORMAT})
            model = TimeSkipModel.load(weight)
        sim = Simulator(world)
        sim.unload((0, 0))
        world.tick += 80
        model(world, sim.records, (0, 0), exact)
        self.assertEqual(world.entities["warm"].temp, 81.875)
        self.assertEqual(model.statistics["learned_ticks"], 80)
        exact.assert_not_called()

    def test_deferred_water_is_delivered_once_and_pending_volume_is_accounted_for(self):
        from worldmodel.ml.model_timeskip_t_eval import _water_budget

        world = WorldState(WorldKey(85), flat_ground=0.)
        world.chunk((0, 0))
        world.chunk((1, 0))
        crossing = Crossing(1, "water", (1, 0), (0, 0), (126., 0., 6.), .125, "1,32", "1,31")

        def water(replay, context):
            if replay.tick == 1 and (1, 0) in replay.chunks:
                context.records.record_crossing(crossing)
            for (x, _, z), depth in context.incoming_water:
                chunk, row, col = replay.surface_cell(x, z)
                chunk.water_depth[row, col] += depth
            context.incoming_water.clear()

        def backend(world, records, coord, run_tick):
            def gap(replay, _records, end):
                if replay.tick < 1:
                    return False
                replay.tick = end
                return True
            return restore(world, records, coord, run_tick, advance_gap=gap)

        sim = Simulator(world, stages=(lambda *_: None, lambda *_: None, water, lambda *_: None),
                        time_skip=backend)
        sim.unload((1, 0))
        for _ in range(5):
            sim.step()
        sim.restore((1, 0))
        queued = _water_budget(world, sim.records)
        self.assertEqual((queued["active_water_above_baseline_m3"], queued["pending_water_m3"]), (0., 2.))
        sim.restore((1, 0))
        for _ in range(3):
            sim.step()
        delivered = _water_budget(world, sim.records)
        self.assertEqual((delivered["active_water_above_baseline_m3"], delivered["pending_water_m3"]), (2., 0.))
        self.assertEqual(delivered["all_crossings_gross_m3"], 2.)
        self.assertEqual(sim.records.delivered_arrivals, {crossing.key: 6})

    def test_predicted_burnout_yields_to_the_exact_event_step(self):
        from types import SimpleNamespace

        import numpy as np

        from worldmodel.ml.model_timeskip_t import TimeSkipModel
        from worldmodel.schema.protocol import Event

        def predict(data):
            result = np.zeros_like(data.state)
            result[data.ticks >= 5, 4] = -1.
            return result

        zero = SimpleNamespace(predict=lambda raw: np.zeros_like(raw.state), parameters=0)
        learned = SimpleNamespace(predict=predict, parameters=0)
        model = TimeSkipModel(learned, zero)
        world = WorldState(WorldKey(85), flat_ground=0.)
        world.tick = 20
        world.add(Entity("wood", "dry_wood", (10., .5, 10.), static=True, temp=400.,
                         burning=True, fire_intensity=.8, fuel=.1))
        sim = Simulator(world, time_skip=model)
        sim.unload((0, 0))
        world.tick += 5

        def exact(replay, context):
            replay.tick += 1
            if replay.tick == 25:
                entity = replay.entities["wood"]
                entity.temp = 219.
                entity.fuel = entity.integrity = entity.fire_intensity = 0.
                entity.burning = entity.solid = False
                context.records.emit(Event(25, "burnout", entity.id, entity.id, entity.pos))

        model(world, sim.records, (0, 0), exact)
        self.assertEqual(sim.records.events[25, "burnout", "wood", "wood"].tick, 25)
        self.assertEqual(world.entities["wood"].temp, 219.)
        self.assertEqual(model.statistics["scheduler_ticks"], 1)

    def test_heat_boundary_replays_the_settling_window_with_selected_stages(self):
        world = WorldState(WorldKey(85), flat_ground=0.)
        world.tick = 10
        world.add(Entity("wood", "dry_wood", (10., .5, 10.), static=True))
        exact, learned, weather_ticks = [], [], []

        def observe(replay, context):
            exact.append((replay.tick, context.heat.get("wood")))
            if any(action.kind == "weather" for action in context.actions):
                weather_ticks.append(replay.tick)

        def advance(replay, _records, end):
            learned.append((replay.tick, end))
            replay.tick = end
            return True

        sim = Simulator(world, stages=(observe, lambda *_: None, lambda *_: None, lambda *_: None))
        sim.unload((0, 0))
        sim.records.actions_by_tick[28] = (Action("weather", vector=(.3, 0., 0.)),)
        for tick in (30, 31):
            sim.records.record_crossing(Crossing(tick, "heat", (0, 1), (0, 0), (10., .5, 10.),
                                                 4., "remote-fire", "wood"))
        world.tick = 38
        restore(world, sim.records, (0, 0), sim.run_tick, advance_gap=advance, settle_before_heat=4)
        self.assertEqual(learned, [(10, 25), (31, 38)])
        self.assertEqual(exact, [(26, None), (27, None), (28, None), (29, None), (30, 4.), (31, 4.)])
        self.assertEqual(weather_ticks, [28])
