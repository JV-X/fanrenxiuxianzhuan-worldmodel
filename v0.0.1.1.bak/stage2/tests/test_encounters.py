import unittest
from copy import deepcopy

from stage2.encounters import (
    EncounterPlayback,
    apply_summon,
    commit_mo_jiao_death,
    update_encounters,
)


def entity(kind, position, **fields):
    return {
        "kind": kind,
        "position": list(position),
        "region": "pine_valley",
        "alive": True,
        "injury": 0.0,
        "phase": "idle",
        "velocity": [0.0, 0.0, 0.0],
        **fields,
    }


class EncounterCase(unittest.TestCase):
    def setUp(self):
        self.world = {
            "world_id": "encounter-test",
            "tick": 0,
            "terrain": {
                "origin_xz": [-20, -20],
                "spacing": 40,
                "heights": [[1, 1], [1, 1]],
                "region_ids": [["pine_valley", "pine_valley"], ["pine_valley", "pine_valley"]],
            },
            "regions": {"pine_valley": {"center": [0, 1, 0]}},
            "entities": {"han-li": entity("player", [0, 1, 0])},
        }
        self.events = []

    def emit(self, kind, entity_ids, **details):
        self.events.append(
            {
                "world_id": self.world["world_id"],
                "tick": self.world["tick"],
                "event_id": len(self.events),
                "kind": kind,
                "entity_ids": entity_ids,
                "details": details,
            }
        )

    def summon(self, target):
        apply_summon(self.world, {"kind": "summon", "target": target}, self.emit)

    def step(self):
        self.world["tick"] += 1
        update_encounters(self.world, self.emit)

    def encounter_events(self):
        return [event for event in self.events if event["kind"] == "mo_jiao_encounter"]

    def place_three_roles(self):
        self.world["entities"].update(
            {
                "nangong-wan": entity("nangong_wan", [2, 1, 0]),
                "mo-jiao": entity("mo_jiao", [-1, 1, 0]),
            }
        )

    def test_ground_summon_reuses_existing_entity_and_keeps_injury(self):
        original = entity("mo_jiao", [14, 8, 0], role="mo-jiao", injury=0.3)
        self.world["entities"]["beast-71"] = original
        self.summon("mo-jiao")
        self.summon("beast-71")
        self.assertIs(self.world["entities"]["beast-71"], original)
        self.assertEqual(set(self.world["entities"]), {"han-li", "beast-71"})
        self.assertEqual(original["position"][1], 1)
        self.assertLess(abs(original["position"][0]), 4.0)
        self.assertEqual(original["injury"], 0.3)
        self.assertEqual(original["region"], "pine_valley")
        self.assertEqual(self.events[-1]["details"]["target_id"], "beast-71")

    def test_air_summon_arrives_at_player_height(self):
        self.world["entities"]["han-li"]["position"] = [0, 9, 0]
        self.summon("nangong-wan")
        arrived = self.world["entities"]["nangong-wan"]
        self.assertEqual(arrived["role"], "nangong-wan")
        self.assertEqual(arrived["position"][1], 9)
        self.assertLess(abs(arrived["position"][0]), 4.0)
        self.assertEqual(self.events[-1]["kind"], "summon_arrival")

    def test_both_summon_orders_commit_death_on_second_arrival(self):
        for order in (("nangong-wan", "mo-jiao"), ("mo-jiao", "nangong-wan")):
            with self.subTest(order=order):
                self.setUp()
                self.world["entities"]["han-li"]["position"][1] = 9
                self.world["tick"] = 1
                self.summon(order[0])
                update_encounters(self.world, self.emit)
                self.assertFalse(self.encounter_events())
                self.world["tick"] = 2
                self.summon(order[1])
                update_encounters(self.world, self.emit)
                death = self.world["entities"]["mo-jiao"]
                self.assertFalse(death["alive"])
                self.assertEqual((death["death_cause"], death["death_tick"]), ("encounter", 2))
                self.assertEqual(len(self.encounter_events()), 1)
                self.assertEqual(self.encounter_events()[0]["tick"], 2)
                self.assertEqual(self.events[-3]["kind"], "summon_arrival")
                ordinary_feedback = self.events[-2]
                self.assertEqual(ordinary_feedback["kind"], "entity_death")
                self.assertEqual(ordinary_feedback["details"]["death_cause"], "encounter")

    def test_starting_together_commits_on_first_step_under_custom_entity_ids(self):
        self.world["entities"].update(
            {
                "guest-12": entity("nangong_wan", [2, 3, 0], role="nangong-wan"),
                "beast-71": entity("mo_jiao", [-2, 3, 0], role="mo-jiao"),
            }
        )
        self.step()
        beast = self.world["entities"]["beast-71"]
        self.assertFalse(beast["alive"])
        self.assertEqual(beast["death_tick"], 1)
        self.assertEqual(self.encounter_events()[0]["entity_ids"], ["han-li", "guest-12", "beast-71"])

    def test_far_shore_excess_height_and_pairwise_gap_keep_mo_jiao_alive(self):
        for position in ([8, 1, 0], [2, 3.01, 0], [3.01, 1, 0]):
            with self.subTest(position=position):
                self.setUp()
                self.place_three_roles()
                self.world["entities"]["nangong-wan"]["position"] = position
                self.step()
                self.assertTrue(self.world["entities"]["mo-jiao"]["alive"])
                self.assertEqual(self.encounter_events(), [])

    def test_han_li_arrives_last_and_death_survives_departure_and_resummon(self):
        self.place_three_roles()
        han_li = self.world["entities"]["han-li"]
        han_li["position"] = [0, 6, 0]
        self.step()
        self.assertTrue(self.world["entities"]["mo-jiao"]["alive"])
        han_li["position"] = [0, 3, 0]
        self.step()
        mo_jiao = self.world["entities"]["mo-jiao"]
        recorded_death = deepcopy(mo_jiao)
        self.assertEqual(recorded_death["death_tick"], 2)
        self.step()
        han_li["position"] = [10, 1, 0]
        self.step()
        han_li["position"] = [0, 1, 0]
        self.step()
        self.summon("mo-jiao")
        self.assertIs(mo_jiao, self.world["entities"]["mo-jiao"])
        self.assertEqual(mo_jiao, recorded_death)
        self.assertEqual(len(self.encounter_events()), 1)
        self.assertEqual(self.events[-1]["kind"], "summon_rejected")
        self.assertEqual(self.events[-1]["details"]["message"], "墨蛟已死")

    def test_zi_ling_removes_veil_independently_then_remembers_after_return(self):
        self.world["entities"].update(
            {
                "zi-ling": entity("zi_ling", [0, 1, 1], veiled=True),
                "mo-jiao": entity("mo_jiao", [1, 1, 0]),
            }
        )
        self.step()
        zi_ling = self.world["entities"]["zi-ling"]
        self.assertFalse(zi_ling["veiled"])
        self.assertTrue(self.world["entities"]["mo-jiao"]["alive"])
        zi_ling["position"] = [18, 1, 0]
        self.step()
        zi_ling["position"] = [0, 1, 1]
        self.step()
        self.assertFalse(zi_ling["veiled"])
        self.assertEqual([event["kind"] for event in self.events], ["veil_removed"])

    def test_summoning_zi_ling_is_rejected_without_moving_her(self):
        zi_ling = entity("zi_ling", [12, 1, 0], veiled=True)
        self.world["entities"]["zi-ling"] = zi_ling
        self.summon("zi-ling")
        self.assertEqual(self.events[-1]["kind"], "summon_rejected")
        self.assertEqual(zi_ling["position"], [12, 1, 0])
        self.assertTrue(zi_ling["veiled"])

    def test_all_four_present_commit_both_transitions_on_same_step(self):
        self.place_three_roles()
        self.world["entities"]["zi-ling"] = entity("zi_ling", [0, 1, 1], veiled=True)
        self.step()
        self.assertFalse(self.world["entities"]["mo-jiao"]["alive"])
        self.assertFalse(self.world["entities"]["zi-ling"]["veiled"])
        self.assertEqual(
            [(event["kind"], event["tick"]) for event in self.events],
            [("entity_death", 1), ("mo_jiao_encounter", 1), ("veil_removed", 1)],
        )

    def test_ordinary_death_stays_ordinary_after_nangong_wan_arrives(self):
        self.world["entities"]["mo-jiao"] = entity("mo_jiao", [-1, 1, 0], injury=1.0)
        self.step()
        self.assertEqual(self.events[0]["kind"], "entity_death")
        self.summon("nangong-wan")
        self.step()
        self.summon("mo-jiao")
        mo_jiao = self.world["entities"]["mo-jiao"]
        self.assertEqual((mo_jiao["alive"], mo_jiao["death_cause"], mo_jiao["death_tick"]), (False, "ordinary", 1))
        self.assertEqual(self.encounter_events(), [])
        self.assertEqual(self.events[-1]["details"]["message"], "墨蛟已死")

    def test_repeated_death_prediction_keeps_original_record(self):
        self.place_three_roles()
        self.step()
        self.world["tick"] = 2
        self.assertFalse(commit_mo_jiao_death(self.world, "mo-jiao", "encounter", self.emit))
        self.assertEqual(self.world["entities"]["mo-jiao"]["death_tick"], 1)
        self.assertEqual(len(self.encounter_events()), 1)
        self.assertEqual(self.events[-1]["kind"], "repeated_death_prediction")
        self.assertEqual(self.events[-1]["details"]["death_tick"], 1)

    def test_playback_waits_for_matching_death_snapshot_in_either_delivery_order(self):
        self.place_three_roles()
        alive = deepcopy(self.world)
        self.step()
        snapshot = deepcopy(self.world)
        event = self.encounter_events()[0]
        for snapshot_first in (False, True):
            with self.subTest(snapshot_first=snapshot_first):
                playback = EncounterPlayback()
                playback.receive_snapshot(alive)
                if snapshot_first:
                    playback.receive_snapshot(snapshot)
                    self.assertEqual(playback.starts, [])
                    playback.receive_event(event)
                else:
                    playback.receive_event(event)
                    self.assertEqual(playback.starts, [])
                    playback.receive_snapshot(snapshot)
                self.assertEqual(playback.starts, [("encounter-test", "mo-jiao", 1)])
                playback.receive_snapshot(snapshot)
                playback.receive_event(event)
                playback.receive_event({**event, "tick": 2, "event_id": 91})
                self.assertEqual(playback.starts, [("encounter-test", "mo-jiao", 1)])

    def test_playback_rejects_ordinary_death_and_other_world_or_tick(self):
        self.place_three_roles()
        self.step()
        event = self.encounter_events()[0]
        playback = EncounterPlayback()
        playback.receive_event(event)
        playback.receive_snapshot({**self.world, "world_id": "other-world"})
        playback.receive_snapshot({**self.world, "tick": 2})
        ordinary = deepcopy(self.world)
        ordinary["entities"]["mo-jiao"]["death_cause"] = "ordinary"
        playback.receive_snapshot(ordinary)
        self.assertEqual(playback.starts, [])


if __name__ == "__main__":
    unittest.main()
