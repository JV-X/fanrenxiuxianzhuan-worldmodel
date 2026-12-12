from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from worldmodel.exams.m2_grader import audit_isolation, m2_seed_for
from worldmodel.ml.m2_candidate_trace import CandidateTrace
from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.units import chunk_at
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.m2_ecology import Ecology
from worldmodel.sim.m2_society import Society


class M2EcologyCandidateTests(unittest.TestCase):
    @staticmethod
    def fight():
        world = WorldState(WorldKey(33), flat_ground=0.)
        world.chunk((0, 0)).light.fill(1.)
        ecology = Ecology.from_dict({"creatures": [
            {"id": "m2:mage", "position": [24., 1., 20.], "faction": "red", "realm": 1, "mana": 60.},
            {"id": "m2:foe", "position": [29., 1., 20.], "faction": "blue", "speed": 0.},
        ]})
        return world, ecology

    def weights(self, directory, scores):
        from worldmodel.ml.m2_ecology_candidate import D_FEATURES, D_TARGETS, EcologyCandidate

        config = ExpertConfig("D", len(D_FEATURES), len(D_TARGETS), context=3,
                              families=3, experts_per_family=3, width=4)
        tensors = {key: np.zeros(shape, dtype=np.float32) for key, shape in config.parameter_shapes.items()}
        for name, score in scores.items():
            tensors["specialist_output.bias"][:, D_TARGETS.index(name)] = score
        path = Path(directory) / "ecology.safetensors"
        M2Predictor(config, tensors).save(path)
        trace = CandidateTrace({"D": path})
        return EcologyCandidate(trace), trace

    def test_loaded_weights_choose_a_different_legal_intent_in_ecology_step(self):
        with TemporaryDirectory() as directory:
            # 给非法的近击最高分，第二候选追击须实际替代参考施法。
            candidate, trace = self.weights(directory, {"strike": 9., "pursue": 7., "vision_strength": .8})
            world, ecology = self.fight()
            world.tick = 1
            ecology.step(world)
            self.assertEqual(ecology.creatures["m2:mage"].intent.kind, "cast")

            world, ecology = self.fight()
            candidate.bind(ecology)
            world.tick = 1
            ecology.step(world)
            selected = ecology.creatures["m2:mage"].intent
            self.assertEqual((selected.kind, selected.target), ("pursue", "m2:foe"))
            self.assertEqual(trace.summary()["executed_clusters"], ["D"])
            self.assertGreater(trace.summary()["routes"]["D"]["rows"], 2)
            world.tick = 2
            ecology.step(world)
            self.assertEqual(ecology.creatures["m2:mage"].mana, 60.)
            self.assertEqual(ecology.creatures["m2:foe"].health, 100.)
            self.assertGreater(ecology.creatures["m2:mage"].position[0], 24.)

    def test_loaded_weights_supply_sensory_strength_below_physical_caps(self):
        world, ecology = self.fight()
        target = ecology.creatures["m2:foe"]
        target.sound = target.scent = 1.
        reference = ecology.perceive(world, "m2:mage")
        with TemporaryDirectory() as directory:
            candidate, trace = self.weights(directory, {"vision_strength": .25, "spirit_strength": .125,
                                                        "smell_strength": .5, "hearing_strength": .375})
            candidate.bind(ecology)
            learned = ecology.perceive(world, "m2:mage")
            self.assertEqual(learned["vision"], {target.id: .25})
            self.assertNotEqual(learned["vision"], reference["vision"])
            self.assertEqual(learned["spirit"][0]["strength"], .125)
            self.assertEqual(learned["smell"][0]["strength"], .5)
            self.assertEqual(learned["hearing"][0]["strength"], .375)
            self.assertEqual(trace.summary()["routes"]["D"]["rows"], 4)

            world.add(Entity("screen", "rock", (26.5, 1., 20.), half=(.3, 2., 2.), static=True))
            obstructed = ecology.perceive(world, "m2:mage")
            self.assertEqual(obstructed["vision"], {})
            self.assertEqual(obstructed["hearing"], [])
            target.sealed = True
            self.assertEqual(ecology.perceive(world, "m2:mage")["smell"], [])

    def test_reporter_candidate_supplies_pursuit_confidence_across_the_seam(self):
        world = WorldState(WorldKey(33), flat_ground=0.)
        for coord in ((0, 0), (1, 0)):
            world.chunk(coord).light.fill(1.)
        world.add(Entity("m2:scout", "flesh", (124., 1., 20.), kind="character"))
        world.add(Entity("m2:rival", "flesh", (134., 1., 20.), kind="character"))
        world.add(Entity("m2:guard", "flesh", (144., 1., 20.), kind="character"))
        society = Society.from_dict({"actors": {"m2:scout": {"faction": "tiannan"},
                                                "m2:guard": {"faction": "tiannan"},
                                                "m2:rival": {"faction": "mulan"}}})
        action = {"kind": "report_hostility", "witness": "m2:scout", "target": "m2:rival"}
        with TemporaryDirectory() as directory:
            candidate, trace = self.weights(directory, {"witness_strength": .625})
            candidate.bind_society(society)
            world.tick = 12
            verdict = society.apply(world, CultivationLedger(), action)
            self.assertEqual((verdict["accepted"], verdict["confidence"]), (True, .625))
            guard = society.state["pursuits"]["m2:guard"]["m2:rival"]
            self.assertEqual((guard["reporter"], guard["confidence"], guard["tick"]), ("m2:scout", .625, 12))
            self.assertEqual(trace.summary()["step_activation"]["samples"][0]["tick"], 12)
            world.add(Entity("screen", "rock", (127., 1., 20.), half=(.3, 2., 2.), static=True))
            world.tick = 13
            self.assertEqual(society.apply(world, CultivationLedger(), action)["reason"], "unreliable_evidence")
            self.assertEqual(guard["tick"], 12)
            self.assertEqual(trace.summary()["routes"]["D"]["rows"], 1)

    def test_supervised_labels_are_from_reference_step_and_probes_are_isolated(self):
        from worldmodel.ml.m2_ecology_candidate import (
            D_FEATURES, D_INTENTS, D_TARGETS, ecology_configuration, ecology_frames, ecology_output_mask,
        )

        data, probes, actions, senses = [], {}, set(), set()
        for split in ("training", "development"):
            probes[split] = set()
            for index in range(25):
                seed = m2_seed_for(split, 724_005 + index)
                layout, config = ecology_configuration(split, seed)
                data.append({"seed": seed, "split": split, "layout_family": layout})
                probes[split].update(chunk_at(x, z) for x, _, z in config["positions"])
                frames = ecology_frames(WorldKey(seed), config)
                self.assertEqual(frames, ecology_frames(WorldKey(seed), config))
                mask = ecology_output_mask([frame["features"] for frame in frames])
                self.assertEqual(mask.shape, (len(frames), len(D_TARGETS)))
                self.assertFalse(np.asarray([frame["targets"] for frame in frames])[~mask].any())
                for frame in frames:
                    self.assertEqual(len(frame["features"]), len(D_FEATURES))
                    self.assertEqual(len(frame["targets"]), len(D_TARGETS))
                    if frame["features"][D_FEATURES.index("task_intent")]:
                        self.assertEqual(sum(frame["targets"]), 1.)
                        selected = D_TARGETS[frame["targets"].index(1.)]
                        self.assertEqual(frame["features"][D_FEATURES.index(f"can_{selected}")], 1.)
                        actions.add(selected)
                    else:
                        senses.update(kind for kind, value in zip(D_TARGETS, frame["targets"], strict=True) if value)
        self.assertTrue(probes["training"].isdisjoint(probes["development"]))
        self.assertEqual(actions, set(D_INTENTS))
        self.assertEqual(senses, set(D_TARGETS) - set(D_INTENTS))
        self.assertEqual(audit_isolation(data)["seed_overlaps"], 0)

    def test_held_out_seam_uses_weather_motion_and_formation_changes(self):
        from worldmodel.ml.m2_ecology_candidate import D_FEATURES, D_TARGETS, ecology_configuration, ecology_frames

        seed = m2_seed_for("development", 724_005)
        _, config = ecology_configuration("development", seed)
        formation, = (episode for episode in config["episodes"] if episode["formations"])
        start, end = (row["position"] for row in formation["creatures"])
        self.assertNotEqual(chunk_at(start[0], start[2]), chunk_at(end[0], end[2]))
        frames = ecology_frames(WorldKey(seed), {"episodes": [formation]})

        def value(tick, channel, name):
            task = D_FEATURES.index(f"task_{channel}")
            row = next(entry for entry in frames if entry["tick"] == tick and entry["features"][task])
            if name in D_FEATURES and name.startswith("signal_"):
                return row["features"][D_FEATURES.index(name)]
            return row["targets"][D_TARGETS.index(name)]

        self.assertLess(value(4, "vision", "signal_distance"), value(1, "vision", "signal_distance"))
        self.assertLess(value(5, "vision", "signal_obscuration"), value(4, "vision", "signal_obscuration"))
        self.assertGreater(value(5, "vision", "signal_transmission"), value(4, "vision", "signal_transmission"))
        self.assertGreater(value(5, "vision", "vision_strength"), value(4, "vision", "vision_strength"))
        self.assertLess(value(4, "smell", "signal_direction_bias"), 0.)
        self.assertGreater(value(5, "smell", "signal_direction_bias"), 0.)


if __name__ == "__main__":
    unittest.main()
