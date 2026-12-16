import json
import unittest
from collections import OrderedDict
from io import StringIO
from math import nextafter
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.runtime.service import SimulationService, serve
from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.cultivation_ledger import CultivationLedger
from worldmodel.schema.cultivation_practice import CultivationPractice
from worldmodel.schema.units import DT, TICK_RATE
from worldmodel.schema.world_state import Entity, WorldKey, WorldState
from worldmodel.sim import m2_player_sense
from worldmodel.sim.m2_ecology import Creature, Ecology, _Space
from worldmodel.sim.m2_relics import Relics
from worldmodel.sim.m2_runtime import CultivationRuntime


class PlayerSenseTests(unittest.TestCase):
    def setUp(self):
        self.world = WorldState(WorldKey(1), flat_ground=0)
        self.world.cultivation_practice = CultivationPractice(realm=2, mana=30.)
        self.world.add(Entity("player", "flesh", (20, 1, 20), kind="player"))
        self.world.tick = 1
        self.ledger = CultivationLedger()

    def configure(self, creatures=(), *, ward=0.):
        ecology = Ecology.from_dict({"creatures": list(creatures)})
        relics = Relics.from_dict({"formations": {"m2:ward": {
            "position": [23, 1, 20], "half": [1, 1, .5], "channels": {"spirit": ward},
            "active": True, "energy": 90
        }}})
        self.sense = m2_player_sense.PlayerSense.from_dict({})
        self.world.cultivation_runtime = CultivationRuntime({
            "ecology": ecology, "relics": relics, "player_sense": self.sense,
        })
        return ecology, relics

    def action(self, kind, **payload):
        return self.sense.apply(self.world, self.ledger, {"kind": kind, **payload})

    def test_probe_charges_mana_for_empty_range_and_rejects_mortal(self):
        self.configure()
        self.assertEqual(self.action("probe_spirit")["clues"], [])
        self.assertLess(self.world.cultivation_practice.mana, 30.)
        self.world.cultivation_practice = CultivationPractice()
        self.assertFalse(self.action("probe_spirit")["applied"])
        self.assertEqual(self.world.cultivation_practice.mana, 0.)

    def test_probe_uses_only_current_living_targets_in_realm_range(self):
        ecology, _ = self.configure([
            {"id": "m2:near", "position": [24, 1, 20]},
            {"id": "m2:edge", "position": [36, 1, 20]},
            {"id": "m2:dead", "position": [22, 1, 20], "health": 0.},
        ])
        self.world.add(Entity("current", "flesh", (21, 1, 22), kind="character"))
        self.world.add(Entity("rock", "rock", (25, 1, 22)))
        clues = self.action("probe_spirit")["clues"]
        self.assertEqual({clue["identity"]: clue["position"] for clue in clues}, {
            "m2:near": (24., 1., 20.), "current": (21., 1., 22.),
        })
        ecology.creatures["m2:near"].position = (36., 1., 20.)
        self.assertEqual([clue["identity"] for clue in self.action("probe_spirit")["clues"]], ["current"])

    def test_faint_aura_gives_direction_without_identifying_target(self):
        self.configure([{"id": "m2:far", "position": [35, 1, 20]}])
        clue, = self.action("probe_spirit")["clues"]
        self.assertEqual(clue["direction"], (1., 0., 0.))
        self.assertNotIn("identity", clue)
        self.assertNotIn("position", clue)

    def test_formation_occlusion_caps_precision_and_can_hide_target(self):
        _, relics = self.configure([{"id": "m2:target", "position": [26, 1, 20]}], ward=.25)
        clue, = self.action("probe_spirit")["clues"]
        self.assertIn("direction", clue)
        self.assertNotIn("position", clue)
        self.assertNotIn("identity", clue)
        self.assertEqual(relics.formation_occlusion((20, 1, 20), (26, 1, 20))["visible"], 0.)
        relics.formations["m2:ward"]["channels"]["spirit"] = 1.
        self.assertEqual(self.action("probe_spirit")["clues"], [])

    def test_thin_physical_obstacle_weakens_aura_and_field_can_block(self):
        self.configure([{"id": "m2:target", "position": [26, 1, 20]}])
        open_clue, = self.action("probe_spirit")["clues"]
        self.world.add(Entity("wall", "rock", (23, 1, 20), half=(.1, 1., 1.), static=True))
        thin_clue, = self.action("probe_spirit")["clues"]
        self.assertLess(thin_clue["strength"], open_clue["strength"])
        self.world.cultivation_field = CultivationField.from_dict({"barriers": [
            {"center": [24, 1, 20], "half": [1, 1, 1], "attenuation": 1.},
        ]})
        self.assertEqual(self.action("probe_spirit")["clues"], [])

    def test_concealment_reduces_range_and_stops_without_mana(self):
        self.configure()
        practice = self.world.cultivation_practice
        observer = Creature("m2:observer", (34, 1, 20), realm=2)
        space = _Space(self.world, {}, OrderedDict())
        self.assertIsNotNone(self.sense.clue_to_player(self.world, observer, space))
        self.assertTrue(self.action("set_concealment", enabled=True)["applied"])
        self.assertNotEqual(practice.mana, 30.)
        self.assertIsNone(self.sense.clue_to_player(self.world, observer, space))
        before = practice.mana
        self.world.tick += 1
        self.sense.advance(self.world, self.ledger)
        self.assertAlmostEqual(practice.mana, before - DT)
        self.sense.advance(self.world, self.ledger)
        self.assertAlmostEqual(practice.mana, before - DT)
        practice.mana = 0.
        self.world.tick += 1
        self.sense.advance(self.world, self.ledger)
        self.assertIsNotNone(self.sense.clue_to_player(self.world, observer, space))

    def test_concealment_cannot_spend_a_fractional_step_of_mana(self):
        self.configure()
        practice = self.world.cultivation_practice
        self.action("set_concealment", enabled=True)
        practice.mana = nextafter(3 * DT, 0.)
        self.world.tick += 3
        self.sense.advance(self.world, self.ledger)
        self.assertAlmostEqual(practice.mana, DT)
        self.assertFalse(self.sense.concealing)

    def test_attack_exposure_persists_in_save_and_concealment_resumes(self):
        self.configure()
        observer = Creature("m2:observer", (34, 1, 20), realm=2)
        space = _Space(self.world, {}, OrderedDict())
        self.action("set_concealment", enabled=True)
        self.sense.note_attack(self.world)
        saved = json.loads(json.dumps(self.sense.to_dict()))
        self.sense = m2_player_sense.PlayerSense.from_dict(saved)
        self.assertIsNotNone(self.sense.clue_to_player(self.world, observer, space))
        before = self.world.cultivation_practice.mana
        self.world.tick += TICK_RATE - 1
        self.sense.advance(self.world, self.ledger)
        self.assertEqual(self.world.cultivation_practice.mana, before)
        self.assertIsNotNone(self.sense.clue_to_player(self.world, observer, space))
        self.world.tick += 1
        self.sense.advance(self.world, self.ledger)
        self.assertIsNone(self.sense.clue_to_player(self.world, observer, space))

    def test_pressure_reduces_only_low_realm_movement_in_range(self):
        _, relics = self.configure()
        self.assertTrue(self.action("exert_spirit_pressure")["applied"])
        multiplier = lambda position, realm: self.sense.movement_multiplier(self.world, "m2:rival", position, realm)
        self.assertLess(multiplier((24, 1, 20), 0), multiplier((24, 1, 20), 1))
        self.assertLess(multiplier((24, 1, 20), 1), multiplier((48, 1, 20), 1))
        self.assertLess(multiplier((48, 1, 20), 1), 1.)
        self.assertEqual(multiplier((24, 1, 20), 2), 1.)
        self.assertEqual(multiplier((52, 1, 20), 1), 1.)
        unblocked = multiplier((24, 1, 20), 1)
        relics.formations["m2:ward"]["channels"]["spirit"] = .5
        self.assertLess(unblocked, multiplier((24, 1, 20), 1))
        relics.formations["m2:ward"]["channels"]["spirit"] = 1.
        self.assertEqual(multiplier((24, 1, 20), 1), 1.)
        self.world.tick += TICK_RATE
        self.assertEqual(multiplier((20, 1, 23), 1), 1.)

    def test_rejects_malformed_actions_and_insufficient_mana(self):
        self.configure()
        self.world.cultivation_practice.mana = 0.
        for kind, payload in (("probe_spirit", {}), ("exert_spirit_pressure", {}),
                              ("set_concealment", {"enabled": True})):
            with self.subTest(kind=kind):
                self.assertFalse(self.action(kind, **payload)["applied"])
        with self.assertRaises(ValueError):
            self.action("set_concealment", enabled=1)
        with self.assertRaises(ValueError):
            self.action("probe_spirit", target="m2:unknown")


class PlayerSenseServiceTests(unittest.TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def send(self, **request):
        output = StringIO()
        serve(self.service, StringIO(json.dumps(request)), output)
        reply = json.loads(output.getvalue())
        self.assertTrue(reply["ok"], reply.get("error"))
        return reply

    def start(self, *, entities=(), **scene):
        return self.send(op="start", ruleset="m2", flat_ground=0, active_radius=0, position=[20, .875, 20],
                         m2_practice={"realm": 2, "mana": 30.}, m2_entities=list(entities),
                         m2_world={"player_sense": {}, **scene})["snapshot"]

    def step(self, kind, **data):
        return self.send(op="step", m2_actions=[{"kind": kind, **data}])["snapshot"]

    def test_player_probe_spends_even_when_a_powered_ward_hides_the_target(self):
        entity = {"id": "m2:target", "pos": [26, 1, 20], "material": "flesh", "static": True}
        initial = self.start(entities=[entity], relics={"formations": {"m2:ward": {
            "position": [23, 1, 20], "half": [1, 1, 1], "channels": {"spirit": 1.},
            "active": True, "energy": 1,
        }}})
        shielded = self.step("probe_spirit")
        clear = self.step("probe_spirit")
        for snapshot in (shielded, clear):
            result = snapshot["m2_results"][0]
            self.assertEqual(result["origin"], snapshot["player"]["pos"])
            self.assertEqual(result["radius"], 16.)
        self.assertEqual(shielded["m2_results"][0]["clues"], [])
        self.assertEqual(clear["m2_results"][0]["clues"][0]["identity"], "m2:target")
        self.assertEqual(clear["m2_results"][0]["clues"][0]["position"], [26., 1., 20.])
        self.assertLess(shielded["cultivation"]["mana"], initial["cultivation"]["mana"])
        self.assertEqual(initial["cultivation"]["mana"] - shielded["cultivation"]["mana"],
                         shielded["cultivation"]["mana"] - clear["cultivation"]["mana"])

    def test_lesser_creature_walks_less_while_under_actual_pressure(self):
        self.start(ecology={"creatures": [
            {"id": "m2:lesser", "position": [24, 1, 20], "realm": 1, "speed": 4.,
             "waypoints": [[28, 1, 20]]},
            {"id": "m2:peer", "position": [24, 1, 22], "realm": 2, "speed": 4.,
             "waypoints": [[28, 1, 22]]},
        ]})
        self.assertTrue(self.step("exert_spirit_pressure")["m2_results"][0]["applied"])
        self.send(op="step")
        rows = self.send(op="m2_state", domain="ecology")["scene"]["creatures"]
        travelled = {row["id"]: row["position"][0] - 24. for row in rows}
        self.assertGreater(travelled["m2:lesser"], 0.)
        self.assertLess(travelled["m2:lesser"], travelled["m2:peer"])
        self.assertAlmostEqual(travelled["m2:peer"], 4 * DT)

    def test_resumed_spell_exposes_concealed_player_only_after_release(self):
        observer = {"id": "m2:watcher", "position": [34, 1, 20], "realm": 2, "speed": 0.}
        target = {"id": "m2:target", "pos": [20, 1, 25], "material": "rock", "static": True}
        initial = self.start(entities=[target], magic={}, ecology={"creatures": [observer]})

        def sightings():
            return self.send(op="m2_state", domain="ecology", creature_id=observer["id"])["perception"]["spirit"]

        self.assertEqual(sightings()[0]["identity"], "player")
        hidden = self.step("set_concealment", enabled=True)
        self.assertLess(hidden["cultivation"]["mana"], initial["cultivation"]["mana"])
        self.assertEqual(sightings(), [])
        rejected = self.step("cast", spell="fire", target="m2:missing", strength=1.)
        self.assertFalse(rejected["m2_results"][0]["applied"])
        self.assertLess(rejected["cultivation"]["mana"], hidden["cultivation"]["mana"])
        self.assertEqual(sightings(), [])
        windup = self.step("begin_cast", spell="fire", target=target["id"], strength=1.)
        self.assertEqual(windup["m2_results"][0]["phase"], "windup")
        self.assertEqual(sightings(), [])
        with TemporaryDirectory() as directory:
            path = str(Path(directory, "world.json"))
            self.send(op="save", path=path)
            self.send(op="load", path=path, active_radius=0)
            self.assertEqual(sightings(), [])
            release = self.send(op="step", ticks=2)["snapshot"]
        self.assertEqual(release["m2_results"][0]["phase"], "released")
        self.assertTrue(release["m2_results"][0]["applied"])
        self.assertEqual(sightings()[0]["identity"], "player")
        self.send(op="step", ticks=TICK_RATE)
        self.assertEqual(sightings(), [])
