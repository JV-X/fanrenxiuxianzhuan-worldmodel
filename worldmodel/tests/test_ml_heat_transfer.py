import unittest
from collections import defaultdict
from unittest.mock import Mock, patch

import numpy as np

from worldmodel.schema.ledger import WorldRecords
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.units import CHUNK_SIZE_M
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.stage_c_matter import _contact


class HeatTransferTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(1), flat_ground=0.)
        self.world.tick = 1
        self.doses = defaultdict(list)
        self.ctx = StepContext()

    def add(self, name, material, position, **kwargs):
        entity = Entity(name, material, position, **kwargs)
        self.world.add(entity)
        return entity

    def test_fire_uses_network_and_obeys_line_of_sight_and_immersion(self):
        from worldmodel.ml.heat_transfer import HeatTransfer

        entities = (
            self.add("fire", "dry_wood", (60., 1., 64.), fire_intensity=.65, burning=True),
            self.add("wood", "dry_wood", (66., 1., 65.)),
            self.add("wet", "dry_wood", (64., 1., 71.)),
            self.add("hidden", "dry_wood", (57., 1., 64.)),
        )
        self.add("wall", "rock", (59., 1., 64.), static=True, half=(.2, 1., .6))
        contacts = {entity.id: _contact(self.world, self.ctx, entity, 0.) for entity in entities}
        contacts["wet"].immersion = 1.

        network = Mock(return_value=np.array([[.75]]))
        with patch("worldmodel.sim.stage_c_matter._radiant_heat", side_effect=AssertionError("teacher")):
            HeatTransfer(network, None).spread(self.world, entities, contacts, self.doses, self.ctx)
        self.assertEqual(self.doses, {"wood": [.75]})
        self.assertEqual(network.call_count, 1)

    def test_path_samples_read_original_world_fields_at_chunk_boundary(self):
        from worldmodel.ml.heat_transfer import _sample_path

        for index in (0, 1):
            chunk = self.world.chunk((index, 0))
            chunk.rain[:] = .15 + .55 * index
            chunk.water_depth[:] = .06 + .5 * index
            chunk.soil_wetness[:] = .11 + .4 * index
        for x in (CHUNK_SIZE_M - 1., CHUNK_SIZE_M + 1.):
            point = (x, 1., 63.)
            surface = self.world.surface(x, 63.)
            expected = surface.water_depth, surface.wetness, 1. - surface.height, self.world.ambient(point).rain
            np.testing.assert_allclose(_sample_path(self.world, *point), expected)

    def test_conduction_uses_model_outputs_and_requires_contact(self):
        from worldmodel.ml.heat_transfer import HeatTransfer

        entities = (
            self.add("iron", "metal", (64., 1., 64.), temp=430.),
            self.add("wood", "dry_wood", (65., 1., 64.), temp=20.),
            self.add("hand", "flesh", (64., 1., 65.), temp=30.),
            self.add("remote", "dry_wood", (71., 1., 64.), temp=10.),
        )
        network = Mock(return_value=np.array([[8., 2., 0.], [0., 0., 4.]]))
        with patch("worldmodel.sim.stage_c_matter._conduct_heat", side_effect=AssertionError("teacher")):
            HeatTransfer(None, network).conduct(self.world, entities, self.doses, self.ctx)
        self.assertEqual(self.doses, {"wood": [8.]})
        self.assertEqual(entities[0].temp, 428.)
        self.assertEqual(entities[2].health, 96.)
        self.assertEqual(self.ctx.drafts[0].kind, "scald")

    def test_zero_prediction_sends_no_heat_across_the_chunk_boundary(self):
        from worldmodel.ml.heat_transfer import HeatTransfer

        entities = (
            self.add("fire", "dry_wood", (CHUNK_SIZE_M - 1., 1., 64.), fire_intensity=.65, burning=True),
            self.add("wood", "dry_wood", (CHUNK_SIZE_M + 1., 1., 64.)),
        )
        self.ctx.records = WorldRecords()
        contacts = {entity.id: _contact(self.world, self.ctx, entity, 0.) for entity in entities}
        model = HeatTransfer(lambda features: np.zeros((len(features), 1)), None)
        model.spread(self.world, entities, contacts, self.doses, self.ctx)
        self.assertFalse(self.doses)
        self.assertFalse(self.ctx.records.crossings)


class HeatDataTests(unittest.TestCase):
    def test_train_and_development_layouts_and_seeds_are_disjoint(self):
        from worldmodel.ml.heat_transfer_data import make_dataset

        dataset, audit = make_dataset(64, 32)
        self.assertEqual(audit["seed_overlaps"], 0)
        self.assertEqual(audit["layout_family_overlaps"], 0)
        for mode in ("fire", "conduct"):
            sample = dataset[mode]["development"]
            self.assertEqual(len(sample.features), 32)
            self.assertGreater(np.max(sample.targets), 0.)
            self.assertTrue(np.any(sample.targets == 0.))

    def test_spatial_fire_features_retain_clearance_at_the_wettest_position(self):
        from worldmodel.ml.heat_transfer import fire_features
        from worldmodel.schema.world_state import Ambient

        path = (
            (.05, .10, .50, .0),
            (.60, .22, 1.20, .0),
            (.15, .95, 2.80, .0),
        )
        source = Entity("fire", "dry_wood", (62., 1., 62.), fire_intensity=.5, burning=True)
        target = Entity("wood", "live_wood", (66., 1., 62.))
        with patch("worldmodel.ml.heat_transfer._sample_path", side_effect=path):
            features = fire_features(None, source, target, Ambient(), 0., spatial=True)
        self.assertEqual(features[7:10], (.60, .95, .50))
        self.assertEqual(features[10:14], (1.20, 2.80, .05, .10))


    def test_spatial_training_changes_observations_but_keeps_development_labels(self):
        from worldmodel.ml.heat_transfer_data import make_dataset

        legacy, _ = make_dataset(64, 48, include_conduct=False)
        spatial, _ = make_dataset(64, 48, spatial_fire=True, include_conduct=False)
        first = legacy["fire"]["development"]
        second = spatial["fire"]["development"]
        np.testing.assert_array_equal(second.features[:, :first.features.shape[1]], first.features)
        np.testing.assert_array_equal(second.targets, first.targets)
        self.assertEqual(second.conditions, first.conditions)
