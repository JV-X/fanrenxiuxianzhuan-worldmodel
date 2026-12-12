from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest

import numpy as np
from safetensors.numpy import save_file

from worldmodel.chunks.generator_ref import generate_chunk
from worldmodel.ml.backends import register_checkpoints
from worldmodel.ml.m2_ice_experiment import IcePath, temperature_basis
from worldmodel.ml.model_timeskip_t import ENTITY_CONDITION, ENTITY_FIELDS, FORMAT, SURFACE_CONDITION, SURFACE_FIELDS, TimeSkipModel
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.ledger import Crossing
from worldmodel.schema.protocol import Action
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator


def _generator(key, coord):
    chunk = generate_chunk(key, coord)
    water = np.zeros_like(chunk.water_depth)
    flow = np.zeros_like(chunk.water_flow)
    if coord == (0, 0):
        water[10:14, 10:14] = .5
    elif coord == (1, 0):
        # 邻区有底床河道，但玩家的干地路线不接触这段河水。
        water[4:8, 8:10] = 1.
        flow[4:8, 8:10, 0] = .8
    return replace(chunk, height=np.zeros_like(chunk.height), water_depth=water,
                   water_flow=flow, objects=(),
                   starter_temperature=-8. if coord == (0, 0) else 20.)


class ColdPondRuntimeTests(unittest.TestCase):
    def isolated_scene(self):
        world = WorldState(WorldKey(8070450532247929400), generator=_generator)
        home = world.chunk((0, 0))
        home.ice[10:14, 10:14] = .05
        world.add(Entity('player', 'flesh', (192., .875, 64.), kind='player'))
        network = SimpleNamespace(parameters=0, predict=lambda raw: np.zeros_like(raw.state))
        model = TimeSkipModel(network, network, climate=np.zeros(85))
        inputs = np.array([-12., -6., -3., -1., 0., 1., 3., 6., 12.])
        learned = np.array([.018, .009, .0045, .0015, 0., -.003, -.009, -.018, -.036])
        model.ice_path = IcePath.fit(temperature_basis(inputs), learned)
        simulator = Simulator(world, time_skip=model)
        simulator.records.cultivation = CultivationLedger()
        for _ in range(72):
            simulator.step()
        return simulator, model

    def test_cold_pond_learns_while_the_live_player_remains_on_distant_dry_land(self):
        sim, model = self.isolated_scene()
        start_ice = sim.world.chunks[0, 0].ice[12, 12]
        sim.unload((0, 0))
        for _ in range(48):
            sim.step()
        sim.restore((0, 0))
        self.assertGreater(model.statistics['learned_ice_ticks'], 0)
        self.assertGreater(sim.world.chunks[0, 0].ice[12, 12], start_ice)

    def test_cold_pond_accounts_for_the_full_saved_neighbor_ring(self):
        sim, model = self.isolated_scene()
        for coord in ((0, 1), (1, 1), (1, -1)):
            sim.world.chunk(coord)
        sim.unload((0, 0))
        for _ in range(48):
            sim.step()
        sim.restore((0, 0))
        self.assertGreater(model.statistics['learned_ice_ticks'], 0)

    def test_close_approach_and_later_retreat_require_reference_replay(self):
        sim, model = self.isolated_scene()
        sim.unload((0, 0))
        for _ in range(24):
            sim.step()
        sim.world.entities['player'].pos = (133., .875, 64.)
        sim.step()
        sim.world.entities['player'].pos = (192., .875, 64.)
        for _ in range(24):
            sim.step()
        sim.restore((0, 0))
        self.assertEqual(model.statistics['learned_ticks'], 0)
        self.assertEqual(model.statistics['scheduler_ticks'], 49)

    def test_carrying_item_and_crossing_action_require_reference_replay(self):
        for crossing in (False, True):
            with self.subTest(crossing=crossing):
                sim, model = self.isolated_scene()
                sim.unload((0, 0))
                if not crossing:
                    sim.world.add(Entity('m2:parcel', 'rock', sim.world.entities['player'].pos,
                                         attached_to='player', static=True))
                sim.step((Action('water', position=(191., .875, 64.), amount=.2),) if crossing else ())
                for _ in range(48):
                    sim.step()
                sim.restore((0, 0))
                self.assertEqual(model.statistics['learned_ticks'], 0)

    def test_late_crossing_invalidates_completed_player_isolation(self):
        sim, model = self.isolated_scene()
        sim.unload((0, 0))
        for _ in range(48):
            sim.step()
        crossing = Crossing(sim.world.tick - 8, 'water', (1, 0), (0, 0), (126., .1, 64.), 0.001, 'source', 'target')
        sim.records.record_crossing(crossing)
        sim.restore((0, 0))
        self.assertEqual(model.statistics['learned_ice_ticks'], 0)

    def test_stepping_over_neighbor_water_and_ice_require_exact_replay(self):
        for field in ('water_depth', 'ice'):
            with self.subTest(field=field):
                sim, model = self.isolated_scene()
                sim.unload((0, 0))
                peer, row, col = sim.world.surface_cell(192., 64.)
                getattr(peer, field)[row, col] = .06
                if field == 'ice':
                    peer.water_depth[row, col] = .1
                sim.step()
                for _ in range(47):
                    sim.step()
                sim.restore((0, 0))
                self.assertEqual(model.statistics['learned_ice_ticks'], 0)

    def test_heavy_static_object_on_the_ice_preserves_its_break_event(self):
        sim, model = self.isolated_scene()
        sim.world.add(Entity('m2:boulder', 'rock', (50., 1., 50.), static=True, mass=3000.))
        sim.unload((0, 0))
        for _ in range(5):
            sim.step()
        sim.restore((0, 0))
        self.assertEqual(model.statistics['learned_ice_ticks'], 0)
        self.assertTrue(any(event.kind == 'ice_break' and event.source == 'm2:boulder'
                            for event in sim.records.transients.values()))

    def test_moving_entity_in_shadow_neighborhood_invalidates_isolation(self):
        sim, model = self.isolated_scene()
        sim.unload((0, 0))
        sim.world.add(Entity('m2:roller', 'rock', (143., 2., 106.), vel=(4., 0., 0.)))
        for _ in range(12):
            sim.step()
        sim.restore((0, 0))
        self.assertEqual(model.statistics['learned_ice_ticks'], 0)

    def test_save_keeps_completed_isolation_and_legacy_missing_proof_is_exact(self):
        sim, model = self.isolated_scene()
        sim.unload((0, 0))
        for _ in range(48):
            sim.step()

        with TemporaryDirectory() as tempdir:
            path = Path(tempdir) / 'pond.json'
            sim.save(path)
            data = json.loads(path.read_text())
            reloaded = Simulator.load(path, time_skip=model, generator=_generator)
            reloaded.restore((0, 0))
            self.assertGreater(model.statistics['learned_ticks'], 0)
            del data['records']['offscreen'][0][1]['isolated_player_through']
            neighbor = data['records']['replay_neighbors'][0][2]
            neighbor['entities'][0]['vel'] = [0., 0., 0.]
            path.write_text(json.dumps(data))
            learned_before = model.statistics['learned_ticks']
            reloaded = Simulator.load(path, time_skip=model, generator=_generator)
            reloaded.restore((0, 0))
            self.assertEqual(model.statistics['learned_ticks'], learned_before)

    def test_candidate_loader_reads_packaged_ice_calibration(self):
        from worldmodel.ml import m2_ice_experiment

        with TemporaryDirectory() as tempdir:
            checkpoint, calibration, release = (Path(tempdir) / f'{name}.safetensors'
                                               for name in ('base', 'calibration', 'release'))
            tensors = {'climate': np.zeros(85, dtype=np.float16)}
            for name, size, fields in (('entity', ENTITY_CONDITION, ENTITY_FIELDS),
                                       ('surface', SURFACE_CONDITION, SURFACE_FIELDS)):
                features = size + len(fields) + 1
                tensors[f'{name}.mean'] = np.zeros(features)
                tensors[f'{name}.scale'] = np.ones(features)
                for index, (out_features, in_features) in enumerate(((1, features), (1, 1), (len(fields), 1))):
                    tensors[f'{name}.{index}.weight'] = np.zeros((out_features, in_features), dtype=np.float16)
                    tensors[f'{name}.{index}.bias'] = np.zeros(out_features, dtype=np.float16)
            save_file(tensors, checkpoint, metadata={'format': FORMAT})
            rates = np.arange(len(m2_ice_experiment.TEMPERATURES_C), dtype=float) * .001
            save_file({'rates': rates}, calibration, metadata={'format': m2_ice_experiment.WEIGHT_FORMAT})

            m2_ice_experiment.package_checkpoint(checkpoint, calibration, release)
            registry = register_checkpoints([f'T:release={release}', f'T:old={checkpoint}'])['T']
            np.testing.assert_equal(registry['release'].ice_path.rates, rates)
            self.assertIsNone(registry['old'].ice_path)
