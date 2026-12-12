from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from worldmodel.ml import m2_matter_candidate as candidate
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
from worldmodel.runtime.service import SimulationService
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.protocol import StepContext
from worldmodel.schema.units import chunk_at
from worldmodel.schema.world_state import Ambient, Entity, WorldKey, WorldState
from worldmodel.sim.m2_magic import apply_magic
from worldmodel.sim.m2_relics import Relics
from worldmodel.sim.stage_c_matter import Contact


class M2MatterCandidateTests(unittest.TestCase):
    def operator(self, **predictions):
        config = ExpertConfig("C", len(candidate.C_FEATURES), len(candidate.C_TARGETS), 4, 2, 2, 4)
        weights = {name: np.zeros(shape, dtype=np.float32) for name, shape in config.parameter_shapes.items()}
        target_mean = np.array([predictions.get(name, 0.) for name in candidate.C_TARGETS], dtype=np.float32)
        model = M2Predictor(config, weights, target_mean=target_mean)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "matter.safetensors"
        model.save(path)
        trace = CandidateTrace({"C": path})
        return candidate.MatterCandidate(trace), trace

    def test_recipe_records_real_contact_spell_and_formation_outputs(self):
        traces = []
        for split, seed in (("training", 218), ("development", 339)):
            key = WorldKey(seed)
            layout, configuration = candidate.configure_matter(split, seed)
            frames = candidate.matter_frames(key, configuration)
            source, target = configuration["positions"][0], configuration["positions"][3]
            crosses_seam = chunk_at(source[0], source[2]) != chunk_at(target[0], target[2])
            self.assertEqual(crosses_seam, split == "development")
            self.assertEqual(frames, candidate.matter_frames(key, configuration))
            self.assertTrue(all(len(frame["features"]) == len(candidate.C_FEATURES) and
                                len(frame["targets"]) == len(candidate.C_TARGETS) for frame in frames))
            for mode, name in (("contact", "wetness_delta"), ("spell", "spell_temperature_change"),
                               ("formation", "formation_spirit")):
                selector = candidate.C_FEATURES.index(f"task_{mode}")
                column = candidate.C_TARGETS.index(name)
                self.assertTrue(any(frame["features"][selector] and frame["targets"][column] for frame in frames))
            traces.append((layout, {tuple(point) for point in configuration["positions"]}))

        self.assertNotEqual(traces[0][0], traces[1][0])
        self.assertTrue(traces[0][1].isdisjoint(traces[1][1]))

    def test_candidate_weight_changes_normal_stage_c_contact(self):
        operator, trace = self.operator(wetness_delta=-.12)
        world = WorldState(WorldKey(71), flat_ground=0.)
        world.tick = 17
        plank = Entity("plank", "dry_wood", (16., .5, 16.), wetness=.8, static=True)
        world.add(plank)

        operator(world, StepContext())

        self.assertAlmostEqual(plank.wetness, .68)
        self.assertEqual(trace.summary()["routes"]["C"]["rows"], 1)

    def test_contact_does_not_emit_steam_without_cooling_and_cannot_freeze_dry_warm_object(self):
        metal = Entity("blade", "metal", (12., 1., 12.), temp=200.)
        contact = Contact(Ambient(temp=20.), MATERIALS["metal"], .6, 0., 0., 10.)
        candidate.MatterCandidate._apply_contact(metal, contact, (.3, 0., 0., .02, .4))
        self.assertEqual(contact.steam, 0.)
        self.assertEqual(metal.surface_ice, 0.)
        self.assertEqual(metal.temp, 200.)

    def test_candidate_spell_uses_weight_and_keeps_hit_and_opposition_rules(self):
        operator, trace = self.operator(spell_temperature_change=30.)
        world = WorldState(WorldKey(72), flat_ground=0.)
        world.tick = 21
        world.cultivation_practice = CultivationPractice(realm=2, mana=100.)
        player = Entity("player", "flesh", (20., 1., 16.))
        target = Entity("target", "dry_wood", (24., 1., 16.))
        world.add(player)
        world.add(target)
        cast = dict(kind="cast", spell="fire", target=target.id, strength=.5)

        self.assertFalse(apply_magic(world, dict(cast, aim=[24., 1., 24.]), thermal=operator.thermal)["applied"])
        self.assertNotIn("C", trace.summary()["routes"])
        target.wetness = 1.
        damp = apply_magic(world, cast, thermal=operator.thermal)
        self.assertTrue(damp["applied"])
        self.assertEqual(damp["effects"]["fire_remaining"], 0.)
        self.assertEqual(target.temp, 20.)
        self.assertNotIn("C", trace.summary()["routes"])

        world.tick += 1
        target.wetness = 0.
        dry = apply_magic(world, cast, thermal=operator.thermal)
        self.assertTrue(dry["applied"])
        self.assertEqual(dry["mana_spent"], 5.)
        self.assertEqual(target.temp, 50.)
        self.assertEqual(trace.summary()["routes"]["C"]["rows"], 1)

    def test_candidate_formation_changes_partial_channels_without_making_full_barriers(self):
        operator, trace = self.operator(formation_spirit=.51, formation_visible=4., formation_physical=0.)
        start, end = (10., 1., 16.), (21., 1., 16.)
        relics = Relics.from_dict({"formations": {
            key: {"position": [x, 1., 16.], "half": [.4, 2., 4.], "active": True, "energy": 20,
                  "channels": {"physical": physical, "visible": .5, "spirit": .5}}
            for key, x, physical in (("m2:first", 13., 1.), ("m2:second", 15., .55))
        }})
        self.assertAlmostEqual(relics.formation_occlusion(start, end)["spirit"], .75)
        relics.blend_channels = operator.blend_channels
        signals = relics.formation_occlusion(start, end, tick=25)
        self.assertEqual(signals["physical"], 1.)
        self.assertLess(signals["visible"], 1.)
        self.assertAlmostEqual(signals["spirit"], .51)
        self.assertEqual(trace.summary()["routes"]["C"]["rows"], 1)
        self.assertEqual(relics.formation_occlusion((10., 1., 40.), (21., 1., 40.), tick=25)["spirit"], 0.)

    def test_candidate_thermal_is_used_by_the_natural_spell_release_service(self):
        operator, trace = self.operator(spell_temperature_change=25.)
        service = SimulationService()
        self.addCleanup(service.close)
        service.start({"ruleset": "m2", "active_radius": 0, "flat_ground": 0., "position": [12., 1., 12.],
                       "m2_practice": {"realm": 2, "mana": 100.}, "m2_world": {"magic": {}},
                       "m2_entities": [{"id": "m2:post", "material": "rock", "pos": [16., 1., 12.],
                                        "static": True}]})
        simulator = service._simulator
        simulator.world.cultivation_runtime.matter_thermal = operator.thermal
        service.handle({"op": "step", "m2_actions": [{"kind": "cast", "spell": "fire", "target": "m2:post",
                                                         "strength": .5}]})
        release = service.handle({"op": "step", "ticks": 24})
        target = next(item for item in release["entities"] if item["id"] == "m2:post")
        self.assertAlmostEqual(target["temp"], 43., delta=8.)
        self.assertEqual(trace.summary()["routes"]["C"]["rows"], 1)

    def test_release_keeps_metal_below_melting_when_the_spell_has_insufficient_heat(self):
        from worldmodel.ml.m2_backends import candidate_service
        from worldmodel.sim.m2_magic import reference_thermal

        _, trace = self.operator(spell_temperature_change=950.)
        service, used = candidate_service(trace, allow_partial=True)
        self.addCleanup(service.close)
        thermal = service._backend('C', 'm2-c').thermal
        metal = Entity('m2:alloy', 'metal', (16., 1., 12.), temp=400.)
        self.assertEqual(thermal('fire', metal, .4, 0., 1), reference_thermal('fire', metal, .4, 0., 1))
        stone = Entity('m2:stone', 'rock', (20., 1., 12.), temp=400.)
        self.assertNotEqual(thermal('fire', stone, .4, 0., 2), reference_thermal('fire', stone, .4, 0., 2))
        self.assertGreater(used.summary()['routes']['C']['calls'], 0)

    def test_release_keeps_passive_temperature_equal_behind_a_fire_barrier(self):
        from worldmodel.ml.m2_matter_release import ReleaseMatter
        from worldmodel.schema.protocol import Action
        from worldmodel.sim.engine import Simulator

        _, trace = self.operator(temperature_delta=-4.)
        operator = ReleaseMatter(trace)

        def temperature(*, fire, barrier):
            world = WorldState(WorldKey(71), flat_ground=0.)
            if barrier:
                world.add(Entity("wall", "rock", (100., 1.5, 52.), half=(.25, 4., 2.), static=True))
            plank = Entity("plank", "dry_wood", (104., 1.5, 52.), static=True)
            world.add(plank)
            sim = Simulator(world)
            air, physics, _, records = sim.stages
            sim.set_stages((air, physics, operator, records))
            actions = (Action("fire", position=(94., 1.5, 52.), vector=(14., 0., 0.), amount=50.),) if fire else ()
            sim.step(actions)
            return plank.temp

        self.assertEqual(temperature(fire=True, barrier=True), temperature(fire=False, barrier=True))
        self.assertGreater(temperature(fire=True, barrier=False), temperature(fire=False, barrier=False) + 1.)
        self.assertGreater(trace.summary()["routes"]["C"]["rows"], 0)

    def test_release_keeps_the_fire_energy_needed_for_ignition(self):
        from worldmodel.ml.m2_matter_release import ReleaseMatter

        _, trace = self.operator(spell_temperature_change=200.)
        operator = ReleaseMatter(trace)

        def cast_at(material, power, wetness=0.):
            world = WorldState(WorldKey(74), flat_ground=0.)
            world.cultivation_practice = CultivationPractice(realm=2, mana=100.)
            world.add(Entity("player", "flesh", (20., 1., 16.)))
            target = Entity("target", material, (24., 1., 16.), wetness=wetness)
            world.add(target)
            result = apply_magic(world, dict(kind="cast", spell="fire", target=target.id, strength=power),
                                 thermal=operator.thermal)
            self.assertTrue(result["applied"])
            return target

        self.assertFalse(cast_at("dry_wood", .2).burning)
        self.assertTrue(cast_at("dry_wood", .45).burning)
        self.assertFalse(cast_at("dry_wood", .45, .35).burning)
        self.assertTrue(cast_at("dry_wood", .81, .35).burning)
        self.assertEqual(cast_at("rock", .45).temp, 220.)
        self.assertEqual(trace.summary()["routes"]["C"]["rows"], 1)

    def test_release_keeps_authoritative_contact_for_fragments_and_predicts_ordinary_objects(self):
        from worldmodel.ml.m2_matter_release import ReleaseMatter
        from worldmodel.sim import stage_c_matter

        _, trace = self.operator(wetness_delta=-.37, temperature_delta=12.)

        def temperatures(operator):
            world = WorldState(WorldKey(75), flat_ground=0.)
            for name, kind, x in (("fragment", "debris", 16.), ("crate", "object", 20.)):
                world.add(Entity(name, "rock", (x, .5, 16.), kind=kind, static=True, temp=10., wetness=.5))
            operator(world, StepContext())
            return [(world.entities[name].temp, world.entities[name].wetness)
                    for name in ("fragment", "crate")]

        expected, _ = temperatures(stage_c_matter.step)
        fragment, crate = temperatures(ReleaseMatter(trace))
        self.assertEqual(fragment, expected)
        self.assertGreater(crate[0], fragment[0])
        self.assertAlmostEqual(crate[1], .13)
        self.assertEqual(trace.summary()["routes"]["C"]["rows"], 1)

    def test_release_applies_the_actual_rain_exposure_to_each_surface(self):
        from worldmodel.ml.m2_matter_release import ReleaseMatter

        _, trace = self.operator(wetness_delta=0., temperature_delta=12.)
        world = WorldState(WorldKey(76), flat_ground=0.)
        world.add(Entity("open", "rock", (20., .5, 20.), temp=0., static=True))
        world.add(Entity("eave", "rock", (68., .5, 20.), temp=0., static=True))
        world.add(Entity("dry", "rock", (108., .5, 20.), temp=0., static=True))
        air = world.chunk((0, 0))
        air.rain[:, :, 2] = .8
        air.rain[:, :, 8] = .2
        ReleaseMatter(trace)(world, StepContext())
        opened, eave, dry = (world.entities[name] for name in ("open", "eave", "dry"))
        self.assertGreater(opened.wetness, eave.wetness)
        self.assertGreater(eave.wetness, dry.wetness)
        self.assertEqual(dry.wetness, 0.)
        self.assertGreater(dry.temp, 1.)
        self.assertEqual(trace.summary()["routes"]["C"]["rows"], 3)


if __name__ == "__main__":
    unittest.main()
