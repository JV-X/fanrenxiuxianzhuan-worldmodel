from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from worldmodel.runtime.service import SimulationService
from worldmodel.schema.protocol import Action
from worldmodel.sim.cultivation_environment import sample_field
from worldmodel.sim.m2_signals import entity_signals, field_signals, filter_natural, sample_scent


class M2SignalTests(TestCase):
    def setUp(self):
        self.service = SimulationService()
        self.addCleanup(self.service.close)

    def start(self, scene, *, entities=(), field=None):
        self.service.start({"ruleset": "m2", "flat_ground": 0, "active_radius": 0,
                            "position": [20, 1, 20], "m2_world": scene, "m2_entities": list(entities),
                            "m2_field": field if field is not None else {}})
        return self.service._simulator

    def test_field_display_uses_each_channels_visibility_threshold_and_color(self):
        sim = self.start({}, field={"base_spirit": .5, "sources": [
            {"kind": "ghost", "position": [20, 1, 20], "radius": 4, "strength": .06},
            {"kind": "miasma", "position": [20, 1, 20], "radius": 4, "strength": .04},
        ]})
        position = (20., 1., 20.)
        sample = sample_field(sim.world.cultivation_field, sim.world, position)
        visible = field_signals(sample, thresholds={"ghost": .06, "spirit": .4})
        self.assertEqual({name: signal["strength"] for name, signal in visible.items()},
                         {"spirit": .5, "scent": 0., "miasma": 0., "ghost": .06})
        self.assertEqual(len({signal["color"] for signal in visible.values()}), 4)
        self.assertEqual(field_signals({"spirit": 2.5})["spirit"]["strength"], 1.)
        self.assertEqual(field_signals({"miasma": -1.})["miasma"]["strength"], 0.)

    def test_local_scent_uses_real_unsealed_and_unexpired_ecology_sources(self):
        position = (20., 1., 20.)
        sim = self.start({"ecology": {"signals": [
            {"id": "scent", "kind": "scent", "position": position, "strength": .7, "end_tick": 1},
            {"id": "bottle", "kind": "scent", "position": position, "strength": 1., "sealed": True},
            {"id": "noise", "kind": "sound", "position": position, "strength": 1.},
        ]}})
        self.assertEqual(field_signals({"scent": sample_scent(sim.world, position)})["scent"]["strength"], .7)
        self.assertEqual(sample_scent(sim.world, (32., 1., 20.)), .35)
        sim.step()
        self.assertEqual(sample_scent(sim.world, position), 0.)

    def test_death_takes_priority_over_near_death_and_retains_status_intensities(self):
        sim = self.start({"ecology": {"creatures": [
            {"id": "m2:beast", "position": [24, 1, 20], "health": .01,
             "injury": .8, "frozen": .9, "poison": 1.},
        ]}})
        body_id = "m2:beast"
        before = entity_signals(sim.world, sim.records)["entities"][body_id]
        self.assertEqual(before["action"], "dying")
        sim.step()
        projected = entity_signals(sim.world, sim.records)
        after = projected["entities"][body_id]
        self.assertEqual(after["action"], "death")
        self.assertEqual(after["death"], 1.)
        self.assertTrue(all(0. < after[name] <= 1. for name in ("injury", "frozen", "poison")))
        self.assertEqual(projected["remains"]["corpses"][body_id]["position"], (24., 1., 20.))
        self.assertFalse(sim.records.cultivation.inspect(body_id, sim.world.tick)["alive"])

    def test_ecology_poison_signal_clears_when_physiology_recovers(self):
        body_id = "m2:recovering"
        sim = self.start({"ecology": {"creatures": [
            {"id": body_id, "position": [24, 1, 20], "speed": 0., "poison": .0005},
        ]}})
        def read():
            return entity_signals(sim.world, sim.records)["entities"][body_id]

        self.assertEqual(read()["action"], "poisoned")
        sim.step()
        self.assertGreater(read()["poison"], 0.)
        sim.step()
        self.assertEqual(read()["poison"], 0.)
        self.assertNotEqual(read()["action"], "poisoned")

    def test_corpse_keeps_death_action_after_poison_residue_expires(self):
        body_id = "m2:poisoned-corpse"
        sim = self.start({"ecology": {"creatures": [
            {"id": body_id, "position": [24, 1, 20], "health": .00005, "poison": .001},
        ]}})
        sim.step()
        first = entity_signals(sim.world, sim.records)["entities"][body_id]
        self.assertEqual(first["action"], "death")
        self.assertGreater(first["poison"], 0.)
        sim.step()
        sim.step()
        later = entity_signals(sim.world, sim.records)["entities"][body_id]
        self.assertEqual(later["action"], "death")
        self.assertEqual(later["poison"], 0.)

    def test_natural_actor_signals_combine_magic_material_and_health(self):
        sim = self.start({"magic": {"targets": {"m2:opponent": {"wounds": .5, "frozen": .9}}},
                          "materials": {"targets": {"m2:opponent": {"toxin": .6}}}}, entities=[
            {"id": "m2:opponent", "kind": "character", "material": "flesh", "pos": [24, 1, 20], "health": 75.},
        ])
        signals = entity_signals(sim.world, sim.records)["entities"]
        self.assertEqual(signals["player"]["action"], "normal")
        self.assertEqual(signals["m2:opponent"], {"action": "frozen", "position": (24., 1., 20.),
                                                  "injury": .5, "frozen": .9, "poison": .6, "death": 0.})

    def test_dead_actor_commands_are_filtered_without_swallowing_external_effects(self):
        sim = self.start({}, entities=[
            {"id": "m2:sword", "kind": "flying_sword", "material": "metal", "pos": [20, .4, 20]},
            {"id": "m2:stone", "kind": "trial_rock", "material": "rock", "pos": [25, .5, 20]},
            {"id": "m2:alive", "kind": "character", "material": "flesh", "pos": [22, 1, 20]},
        ])
        sim.world.entities["player"].attached_to = "m2:sword"
        sim.step(m2_events=[
            {"event_id": "player:start", "kind": "spawn_creature", "identity": "m2:player", "region": [0, 0]},
            {"event_id": "player:death", "kind": "kill_creature", "identity": "m2:player"},
        ])
        allowed = (
            Action("move", "m2:alive", vector=(1., 0., 0.)),
            Action("fire", position=(24., 1., 20.), vector=(3., 0., 0.), amount=10.),
            Action("fire", source="m2:alive", position=(24., 1., 20.), vector=(3., 0., 0.), amount=10.),
            Action("wind", source="player", vector=(5., 0., 0.)),
            Action("push", "player", vector=(0., 1., 0.)),
            Action("lightning", "player", position=(20., 1., 20.)),
            Action("water", "player", amount=1.),
        )
        blocked = (
            Action("move", "player", vector=(1., 0., 0.)),
            Action("waypoint", "m2:sword", position=(28., 3., 20.)),
            Action("impact", "m2:stone", source="player", amount=20.),
            Action("fire", source="m2:player", position=(24., 1., 20.), vector=(3., 0., 0.), amount=10.),
            Action("push", "m2:stone", source="player", vector=(0., 1., 0.)),
            Action("throw", "player", vector=(1., 0., 0.)),
        )
        self.assertEqual(filter_natural(sim.world, sim.records, (*blocked, *allowed)), allowed)

    def test_ice_prevents_player_control_until_magic_thaws(self):
        sim = self.start({"magic": {"targets": {"player": {"frozen": .8}}}})
        run = Action("run", "player", vector=(1., 0., 0.))
        self.assertEqual(filter_natural(sim.world, sim.records, (run,)), ())
        sim.step()
        self.assertEqual(filter_natural(sim.world, sim.records, (run,)), (run,))

    def test_persistent_remains_survive_save_and_revisit_and_consumed_items_disappear(self):
        sim = self.start({"relics": {"formations": {
            "m2:array": {"position": [21, 1, 20], "half": [.5, 1, .5], "channels": {"physical": 1}},
        }}, "ecology": {"creatures": [
            {"id": "m2:beast", "position": [24, 1, 20], "health": .01, "poison": 1.},
        ]}}, entities=[
            {"id": "m2:wood", "material": "dry_wood", "static": True, "pos": [15, .5, 20], "char_level": .6},
            {"id": "m2:stone", "material": "rock", "static": True, "pos": [18, .5, 23]},
            {"id": "m2:spent", "material": "rock", "static": True, "pos": [18, .5, 25]},
        ])
        self.service.step({"m2_events": [
            {"event_id": "player", "kind": "spawn_creature", "identity": "m2:player", "region": [0, 0]},
            {"event_id": "stone", "kind": "spawn_item", "identity": "m2:stone", "region": [0, 0]},
            {"event_id": "spent", "kind": "spawn_item", "identity": "m2:spent", "region": [0, 0]},
            {"event_id": "consumed", "kind": "consume_item", "identity": "m2:spent"},
            {"event_id": "carried", "kind": "spawn_creature", "identity": "m2:carrier", "region": [0, 0]},
            {"event_id": "only-ledger", "kind": "spawn_item", "identity": "m2:dropped", "region": [0, 0]},
            {"event_id": "picked", "kind": "transfer_item", "identity": "m2:dropped", "holder": "m2:carrier"},
            {"event_id": "killed", "kind": "kill_creature", "identity": "m2:carrier"},
        ], "m2_actions": [{"kind": "break_formation", "actor": "m2:player", "formation": "m2:array"}]})
        self.assertTrue(sim.last_m2_results[0]["applied"])
        expected = entity_signals(sim.world, sim.records)["remains"]
        self.assertEqual(expected["relics"], {
            "m2:dropped": {"position": None, "region": (0, 0)},
            "m2:stone": {"position": (18., .5, 23.), "region": (0, 0)},
        })
        self.assertEqual(expected["corpses"]["m2:carrier"], {"position": None, "region": (0, 0)})
        self.assertEqual(expected["corpses"]["m2:beast"]["position"], (24., 1., 20.))
        self.assertEqual(expected["scorch"]["m2:wood"]["strength"], .6)
        self.assertEqual(expected["broken_formations"]["m2:array"]["position"], (21., 1., 20.))

        with TemporaryDirectory() as directory:
            path = str(Path(directory, "world.json"))
            self.service.teleport({"position": [150, 1, 20]})
            self.assertTrue(all(not items for items in entity_signals(sim.world, sim.records)["remains"].values()))
            self.service.handle({"op": "save", "path": path})
            self.service.load({"path": path, "active_radius": 0})
            self.service.teleport({"position": [20, 1, 20]})
            returned = self.service._simulator
            self.assertEqual(entity_signals(returned.world, returned.records)["remains"], expected)
