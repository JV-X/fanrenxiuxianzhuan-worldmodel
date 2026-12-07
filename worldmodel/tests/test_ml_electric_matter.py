from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from worldmodel.schema.protocol import Action, StepContext
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.stage_c_matter import prepare_contacts


def _scene():
    world = WorldState(WorldKey(734), flat_ground=0.)
    chunk = world.chunk((0, 0))
    chunk.water_depth[2, 1:4] = chunk.base_water_depth[2, 1:4] = .5
    chunk.water_depth[2, 6] = chunk.base_water_depth[2, 6] = .5
    for key, x, z in (("wet", 14., 10.), ("shore", 14., 14.), ("island", 26., 10.)):
        world.add(Entity(key, "flesh", (x, .5, z), static=True, kind="character"))
    context = StepContext((Action("lightning", position=(6., .35, 10.), amount=.9),))
    entities, contacts = prepare_contacts(world, context)
    return world, entities, contacts, context


class ElectricMatterTests(TestCase):
    def test_trained_experts_only_conduct_along_connected_paths(self):
        from worldmodel.ml.electric_matter import ElectricMatterModel
        from worldmodel.ml.electric_matter_train import fit

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "electric.safetensors"
            trained, audit = fit(path, training_count=320, seed=17)
            self.assertEqual(audit["seed_overlaps"], 0)
            self.assertEqual(audit["layout_family_overlaps"], 0)
            self.assertEqual(audit["training_samples"], 320)
            self.assertEqual(audit["development_scenarios"], 126)
            model = ElectricMatterModel.load(path)
            self.assertEqual(model.parameter_count, trained.parameter_count)

        world, entities, contacts, context = _scene()
        heat = defaultdict(list)
        with patch("worldmodel.sim.stage_c_electric._attenuate_reference", side_effect=AssertionError), patch(
            "worldmodel.sim.stage_c_electric._effects_reference", side_effect=AssertionError,
        ):
            model.apply_lightning(world, entities, contacts, heat, context)
        self.assertGreater(heat["wet"][0], 0.)
        self.assertLess(world.entities["wet"].health, 100.)
        self.assertEqual(world.entities["shore"].health, 100.)
        self.assertEqual(world.entities["island"].health, 100.)
        self.assertEqual([e.target for e in context.drafts if e.kind == "electric_shock"], ["wet"])

    def test_zero_network_does_not_advance_continuous_outputs(self):
        from worldmodel.ml.electric_matter import ElectricMatterModel

        world, entities, contacts, context = _scene()
        model = ElectricMatterModel(np.zeros((4, 2)), np.zeros((2, 2)), .01)
        heat = defaultdict(list)
        model.apply_lightning(world, entities, contacts, heat, context)
        self.assertFalse(heat)
        self.assertEqual({entity.health for entity in entities}, {100.})
        self.assertEqual([event.kind for event in context.drafts], ["lightning", "sound"])

    def test_quiet_context_has_no_events_or_prediction(self):
        from worldmodel.ml.electric_matter import ElectricMatterModel

        world, entities, contacts, _ = _scene()
        model = ElectricMatterModel(np.ones((4, 2)), np.ones((2, 2)), 0.)
        with patch.object(model, "_conduct", side_effect=AssertionError):
            context = StepContext((Action("weather", vector=(.7, 0., 0.)),))
            model.apply_lightning(world, entities, contacts, defaultdict(list), context)
        self.assertFalse(context.drafts)

    def test_strike_at_newly_destroyed_metal_does_not_route_through_missing_contact(self):
        from worldmodel.ml.electric_matter import ElectricMatterModel

        world, _, _, _ = _scene()
        target = Entity("destroyed", "metal", (18., .5, 14.), integrity=0., solid=False)
        world.add(target)
        context = StepContext((Action("lightning", position=target.pos, target=target.id),))
        entities, contacts = prepare_contacts(world, context)
        heat = defaultdict(list)
        model = ElectricMatterModel(np.ones((4, 2)), np.ones((2, 2)), 0.)
        model.apply_lightning(world, entities, contacts, heat, context)
        self.assertFalse(heat)
        self.assertEqual([event.kind for event in context.drafts], ["lightning", "sound"])
