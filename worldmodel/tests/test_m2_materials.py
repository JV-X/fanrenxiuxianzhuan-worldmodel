from importlib.util import find_spec
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from worldmodel.runtime.service import SimulationService
from worldmodel.schema.protocol import entity_from_dict
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim.engine import Simulator
from worldmodel.sim.stage_b_physics import step as physics_step


_TARGET = "m2:sample"
_RAM = "m2:ram"
_POSITION = [9, 3, 12]


def _samples(*, speed=10, temperature=20):
    return [
        {"id": _TARGET, "material": "metal", "pos": _POSITION, "static": True, "mass": 200, "temp": temperature},
        {"id": _RAM, "material": "metal", "pos": [7.75, 3, 12], "vel": [speed, 0, 0], "mass": 200},
    ]


class M2MaterialsTests(unittest.TestCase):
    def setUp(self):
        self.impulses = {}

        def record_collision(world, context):
            physics_step(world, context)
            self.impulses = dict(context.collision_impulses)

        self.service = SimulationService(backends={"B": {"record_collision": record_collision}},
                                         default_backends={"B": "record_collision"})
        self.addCleanup(self.service.close)

    def start(self, atmosphere, *, materials=None, entities=None):
        scene = {"atmosphere": atmosphere}
        if materials is not None:
            scene["materials"] = materials
        self.service.start({
            "ruleset": "m2", "seed": 31, "flat_ground": 0, "active_radius": 0, "position": [20, 1, 20],
            "m2_world": scene, "m2_entities": _samples() if entities is None else entities,
        })

    def advance(self, ticks=1):
        return self.service.snapshot(self.service.step({"ticks": ticks}))

    def materials(self):
        return self.service.query({"op": "m2_state", "domain": "materials"})["scene"]

    def test_r05_10_equal_collisions_break_cold_metal_and_leave_warm_metal_intact(self):
        cold_zone = {"center": _POSITION, "half": [1, 1, 1], "delta_c": -110}
        self.start({"temperature_zones": [cold_zone]}, materials={})
        cold = self.advance()
        cold_impulse = self.impulses[_TARGET]
        self.assertGreater(cold_impulse, 1000)
        cold_sample = next(entity for entity in cold["entities"] if entity["id"] == _TARGET)
        self.assertEqual(cold_sample["integrity"], 0)
        self.assertFalse(cold_sample["solid"])
        self.assertEqual([event["target"] for event in cold["events"] if event["kind"] == "fracture"], [_TARGET])
        cold_state = self.materials()["targets"][_TARGET]
        self.assertGreater(cold_state["brittleness"], .8)
        self.assertLessEqual(cold_state["brittleness"], 1)

        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "cold.json")
            self.service.handle({"op": "save", "path": path})
            self.service.load({"path": path, "active_radius": 0})
            self.assertEqual(self.materials()["targets"][_TARGET], cold_state)

        self.start({}, materials={})
        warm = self.advance()
        self.assertEqual(self.impulses[_TARGET], cold_impulse)
        self.assertEqual(next(entity for entity in warm["entities"] if entity["id"] == _TARGET)["integrity"], 1)
        self.assertFalse(any(event["kind"] == "fracture" for event in warm["events"]))
        self.assertEqual(self.materials()["targets"].get(_TARGET, {}).get("brittleness", 0), 0)

    def test_even_maximum_brittleness_cannot_break_metal_without_a_collision(self):
        self.start({"temperature_zones": [{"center": _POSITION, "half": [1, 1, 1], "delta_c": -110}]},
                   materials={}, entities=_samples(speed=0))
        frame = self.advance()
        self.assertNotIn(_TARGET, self.impulses)
        self.assertEqual(next(entity for entity in frame["entities"] if entity["id"] == _TARGET)["integrity"], 1)
        self.assertGreater(self.materials()["targets"][_TARGET]["brittleness"], .8)

    def test_m2_atmosphere_without_material_rules_preserves_the_natural_impact_limit(self):
        self.start({"temperature_zones": [{"center": _POSITION, "half": [1, 1, 1], "delta_c": -110}]})
        frame = self.advance()
        self.assertGreater(self.impulses[_TARGET], 1000)
        self.assertEqual(next(entity for entity in frame["entities"] if entity["id"] == _TARGET)["integrity"], 1)
        with self.assertRaises(ValueError):
            self.materials()

    def test_r05_11_miasma_accumulates_toxin_and_corrosion_only_after_effective_contact(self):
        def specimen(name, pos, *, material="metal", **fields):
            return {"id": f"m2:{name}", "material": material, "pos": pos, "static": True, **fields}

        entities = [
            specimen("exposed", [9, 3, 9]),
            specimen("resistant", [9, 3, 11]),
            specimen("immune", [9, 3, 13]),
            specimen("box", [12, 3, 9], sealed=True, solid=False),
            specimen("sealed", [12, 3, 9], container_id="m2:box", solid=False),
            specimen("external", [12, 3, 9], attached_to="m2:box", solid=False),
            specimen("actor", [12, 3, 12], material="flesh", kind="character"),
            specimen("clear", [28, 3, 12]),
        ]
        self.start(
            {"pulses": [{"kind": "miasma", "position": [12, 3, 12], "tick": 1, "amount": 1}],
             "settling": {"miasma": [0, 0]}},
            materials={"resistances": {"m2:resistant": .5, "m2:immune": 1}},
            entities=entities,
        )
        self.advance()
        first = self.materials()["targets"]
        self.assertGreater(first.get("m2:exposed", {}).get("corrosion", 0), 0)
        self.assertGreater(first["m2:resistant"]["corrosion"], 0)
        self.assertLess(first["m2:resistant"]["corrosion"], first["m2:exposed"]["corrosion"])
        self.assertGreater(first["m2:actor"]["toxin"], 0)
        self.assertEqual(first.get("m2:external", {}).get("corrosion", 0), first["m2:exposed"]["corrosion"])
        self.assertEqual(first["m2:actor"]["corrosion"], 0)
        self.assertEqual(first["m2:exposed"]["toxin"], 0)
        for name in ("immune", "sealed", "clear"):
            self.assertEqual(first.get(f"m2:{name}", {}).get("corrosion", 0), 0, name)

        self.advance()
        later = self.materials()["targets"]
        self.assertGreater(later["m2:exposed"]["corrosion"], first["m2:exposed"]["corrosion"])
        self.assertGreater(later["m2:actor"]["toxin"], first["m2:actor"]["toxin"])
        self.assertLessEqual(later["m2:exposed"]["corrosion"], 1)
        self.assertLessEqual(later["m2:actor"]["toxin"], 1)


    def test_r05_15_overload_cracks_formation_column_before_failure_and_repair(self):
        overload, normal = "m2:overload", "m2:normal"
        repair_stone = "m2:repair-stone"
        formations = {}
        columns = {}
        entities = []
        for identity, x, rated_cost in ((overload, 22, 2), (normal, 18, 4)):
            position = [x, 1, 20]
            column = f"{identity}:column"
            formations[identity] = {"position": position, "half": [.5, 1, .5], "channels": {"spirit": 1},
                                    "energy": 40, "active": True, "cost": 4}
            columns[identity] = {"entity": column, "rated_cost": rated_cost}
            entities.append({"id": column, "material": "rock", "pos": position, "static": True, "mass": 200})
        self.service.start({
            "ruleset": "m2", "flat_ground": 0, "active_radius": 0, "position": [20, 1, 20],
            "m2_world": {"materials": {"columns": columns}, "relics": {
                "formations": formations, "items": {repair_stone: {"kind": "spirit_stone"}},
            }},
            "m2_entities": entities,
        })
        self.service.handle({"op": "step", "m2_events": [
            {"kind": "spawn_creature", "identity": "m2:player", "event_id": "spawn-player", "region": [0, 0]},
            {"kind": "spawn_item", "identity": repair_stone, "event_id": "spawn-stone", "region": [0, 0]},
            {"kind": "transfer_item", "identity": repair_stone, "event_id": "transfer-stone", "holder": "m2:player"},
        ]})
        first = self.materials()["columns"]
        self.assertGreater(first[overload]["cracks"], 0)
        self.assertLess(first[overload]["cracks"], 1)
        self.assertEqual(first[normal]["cracks"], 0)

        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "cracked.json")
            self.service.handle({"op": "save", "path": path})
            self.service.load({"path": path, "active_radius": 0})
            self.assertEqual(self.materials()["columns"], first)

        column_id = columns[overload]["entity"]
        broken = self.advance(ticks=3)
        column = next(entity for entity in broken["entities"] if entity["id"] == column_id)
        self.assertFalse(column["solid"])
        self.assertEqual(column["integrity"], 0)
        self.assertEqual(self.materials()["columns"][overload]["cracks"], 1)
        self.assertEqual([event["target"] for event in broken["events"]
                          if event["kind"] == "formation_overload"], [overload])
        self.assertEqual([event["target"] for event in broken["events"] if event["kind"] == "fracture"], [column_id])
        state = self.service.query({"op": "m2_state", "domain": "relics"})["scene"]["formations"]
        self.assertTrue(state[overload]["broken"])
        self.assertFalse(state[overload]["active"])
        self.assertEqual(state[overload]["energy"], 0)
        self.assertTrue(state[normal]["active"])
        self.assertGreater(state[normal]["energy"], 0)
        self.assertFalse(any(event["kind"] == "formation_overload" for event in self.advance()["events"]))

        restored = self.service.handle({"op": "step", "m2_actions": [
            {"kind": "repair_formation", "actor": "m2:player", "formation": overload, "stone": repair_stone},
        ]})
        self.assertTrue(restored["m2_results"][0]["applied"])
        self.assertEqual(restored["m2_results"][1]["kind"], "formation_column_repaired")
        self.assertEqual(restored["m2_results"][1]["formation"], overload)
        self.assertEqual(self.materials()["columns"][overload]["cracks"], 0)
        column = next(entity for entity in restored["entities"] if entity["id"] == column_id)
        self.assertTrue(column["solid"])
        self.assertEqual(column["integrity"], 1)
        identity = self.service.query({"op": "m2_identity", "identity": repair_stone})["state"]
        self.assertTrue(identity["consumed"])
        state = self.service.query({"op": "m2_state", "domain": "relics"})["scene"]["formations"][overload]
        self.assertFalse(state["broken"])
        self.assertFalse(state["active"])
        self.assertEqual(state["energy"], 0)


class M1MaterialsCompatibilityTests(unittest.TestCase):
    def assert_original_impact_limit(self, *, candidate=None):
        backends = None if candidate is None else {"C": {"candidate": candidate}}
        service = SimulationService(backends=backends)
        self.addCleanup(service.close)
        world = WorldState(WorldKey(31), flat_ground=0.)
        world.chunk((0, 0))
        world.add(Entity("player", "flesh", (20., 1., 20.), kind="player"))
        for raw in _samples(temperature=-85):
            world.add(entity_from_dict(raw))

        with TemporaryDirectory() as directory:
            path = Path(directory) / "m1.json"
            Simulator(world).save(path)
            self.assertEqual(json.loads(path.read_text())["save_version"], 1)
            service.load({"path": str(path), "active_radius": 0})
        if candidate is not None:
            service.switch_module({"stage": "C", "backend": "candidate"})

        frame = service.handle({"op": "step"})
        self.assertEqual(frame["modules"]["C"], "reference" if candidate is None else "candidate")
        self.assertEqual(next(entity for entity in frame["entities"] if entity["id"] == _TARGET)["integrity"], 1)
        self.assertFalse(any(event["kind"] == "fracture" for event in frame["events"]))
        with self.assertRaises(ValueError):
            service.query({"op": "m2_state", "domain": "materials"})

    def test_m1_v1_uses_original_cold_metal_impact_limit_with_reference_c(self):
        self.assert_original_impact_limit()

    @unittest.skipUnless(find_spec("mlx"), "需要 Apple Silicon 上的 MLX")
    def test_m1_v1_uses_original_cold_metal_impact_limit_with_candidate_c(self):
        import mlx.core as mx
        import numpy as np

        from worldmodel.ml.model_stage_c import ContactModel, ENV_DIM, StageCContact, STATE_DIM

        width = ENV_DIM + STATE_DIM + 2
        with mx.stream(mx.cpu):
            model = ContactModel(np.zeros(width), np.ones(width), width=8, device=mx.cpu)
        self.assert_original_impact_limit(candidate=StageCContact(model))
