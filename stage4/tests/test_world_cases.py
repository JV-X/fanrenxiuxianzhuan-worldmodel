import unittest

from stage2.layouts import validate_layout
from stage2.simulator import run
from stage4 import world_cases as scenarios


def _case(group):
    return next(case for case in scenarios.world_cases("dev", 1, seed=37) if case["group"] == group)


def _replay(case):
    return {branch: run(case["initial"], actions, case["duration_ticks"])
            for branch, actions in case["branches"].items()}


class WorldCasesTest(unittest.TestCase):
    def test_fox_fire_stop_through_and_avoid_share_initial_state_and_diverge(self):
        case = _case("fire")
        self.assertEqual(validate_layout(case["initial"]), [])
        traces = _replay(case)
        self.assertEqual(set(traces), {"stop", "through", "avoid"})
        self.assertEqual(len({trace["initial_state_id"] for trace in traces.values()}), 1)
        fire_events = {}
        exposure_ticks = {}
        injury = {}
        for branch, trace in traces.items():
            snapshots = trace["snapshots"]
            exposure_ticks[branch] = sum(frame["entities"]["han-li"].get("fire_exposure", 0) > 0
                                         for frame in snapshots)
            injury[branch] = snapshots[120]["entities"]["han-li"]["injury"]
            fire_events[branch] = [(event["kind"], event["tick"]) for event in trace["events"]
                                   if event["details"].get("source") == "fox-1"
                                   and event["kind"] in {"fire_started", "fire_ended"}]
        self.assertGreater(exposure_ticks["stop"], exposure_ticks["through"])
        self.assertGreater(exposure_ticks["through"], 0)
        self.assertEqual(exposure_ticks["avoid"], 0)
        self.assertGreater(injury["stop"], injury["through"])
        self.assertGreater(injury["through"], injury["avoid"])
        self.assertEqual([kind for kind, _ in fire_events["stop"]], ["fire_started", "fire_ended"])
        self.assertEqual(fire_events["through"], fire_events["stop"])
        self.assertEqual(fire_events["avoid"], fire_events["stop"])

    def test_rain_scope_and_stop_preserve_the_intended_weather_history(self):
        case = _case("weather")
        traces = _replay(case)
        last = {branch: trace["snapshots"][-1]["weather"] for branch, trace in traces.items()}
        target = case["initial"]["entities"]["han-li"]["region"]
        self.assertEqual({key for key, region in last["local"].items() if region["rain"] > 0}, {target})
        self.assertTrue(all(region["rain"] > 0 for region in last["global"].values()))
        self.assertEqual(last["stop_rain"][target]["rain"], 0)
        self.assertGreater(last["stop_rain"][target]["rain_history"], 0)
        self.assertEqual(last["stop_rain"][target]["cloud"], last["local"][target]["cloud"])
        self.assertEqual(last["stop_rain"][target]["light"], last["local"][target]["light"])

    def test_fox_fire_branches_exercise_sustained_flight_and_braking(self):
        first, second = list(case for case in scenarios.world_cases("dev", 2, seed=37) if case["group"] == "fire")
        self.assertEqual(first["control"], "navigate")
        self.assertEqual(second["control"], "steer")
        traces = _replay(second)
        stopped = traces["stop"]["snapshots"][55]["entities"]["han-li"]
        crossed = traces["through"]["snapshots"][65]["entities"]["han-li"]
        lifted = traces["avoid"]["snapshots"][65]["entities"]["han-li"]
        for actor in (stopped, crossed, lifted):
            self.assertTrue(actor.get("flight_controls", {}).get("brake"))
            self.assertEqual(actor["velocity"], [0.0, 0.0, 0.0])
        self.assertGreater(stopped["fire_exposure"], 0)
        self.assertEqual(crossed["fire_exposure"], 0)
        self.assertGreater(lifted["position"][1] - crossed["position"][1], 3)

    def test_one_fire_heats_dry_and_wet_trees_differently(self):
        case = _case("trees")
        traces = _replay(case)
        heated, away = traces["heated"], traces["away"]
        peak = {
            name: max(frame["entities"][name].get("fire_exposure", 0) for frame in heated["snapshots"])
            for name in ("pine-1", "pine-2")
        }
        self.assertGreater(min(peak.values()), 0)
        ignitions = [event["details"]["target"] for event in heated["events"] if event["kind"] == "pine_ignited"]
        self.assertEqual(ignitions, ["pine-1"])
        self.assertFalse(any(event["kind"] == "pine_ignited" for event in away["events"]))

    def test_summon_switches_targets_and_rejects_the_original_dead_dragon(self):
        case = _case("summon")
        traces = _replay(case)
        for branch, expected in (("forward", ["nangong-wan", "mo-jiao"]), ("reverse", ["mo-jiao", "nangong-wan"])):
            arrivals = [event["details"]["target_id"] for event in traces[branch]["events"]
                        if event["kind"] == "summon_arrival"]
            self.assertEqual(arrivals, expected)
            last = traces[branch]["snapshots"][-1]["entities"]
            for actor in expected:
                self.assertTrue(last[actor]["alive"])
                self.assertEqual(last[actor]["injury"], case["initial"]["entities"][actor]["injury"])
        rejected, = [event for event in traces["reject"]["events"] if event["kind"] == "summon_rejected"]
        self.assertEqual((rejected["details"]["target_id"], rejected["details"]["reason"]), ("mo-jiao", "dead"))
        dragon = traces["reject"]["snapshots"][-1]["entities"]["mo-jiao"]
        self.assertEqual((dragon["alive"], dragon["death_cause"]), (False, "ordinary"))
        self.assertLess(dragon["death_tick"], rejected["tick"])
        self.assertEqual(traces["reject"]["playback_starts"], [])

    def test_encounter_death_and_veil_are_specific_to_the_near_branch(self):
        encounter = _replay(_case("encounter"))
        near, far = encounter["near"], encounter["far"]
        self.assertEqual(len(near["playback_starts"]), 1)
        self.assertEqual(far["playback_starts"], [])
        death, = [event for event in near["events"] if event["kind"] == "mo_jiao_encounter"]
        dragon = near["snapshots"][-1]["entities"]["mo-jiao"]
        self.assertEqual((dragon["alive"], dragon["death_cause"], dragon["death_tick"]),
                         (False, "encounter", death["tick"]))
        self.assertTrue(far["snapshots"][-1]["entities"]["mo-jiao"]["alive"])
        veil = _replay(_case("veil"))
        self.assertEqual(sum(event["kind"] == "veil_removed" for event in veil["near"]["events"]), 1)
        self.assertFalse(veil["near"]["snapshots"][-1]["entities"]["zi-ling"]["veiled"])
        self.assertTrue(veil["far"]["snapshots"][-1]["entities"]["zi-ling"]["veiled"])

    def test_long_cases_revisit_the_same_marks_after_all_three_offscreen_durations(self):
        cases = [case for case in scenarios.world_cases("dev", 1, seed=37, include_long=True)
                 if case["group"] == "long"]
        self.assertEqual([case["offscreen_seconds"] for case in cases], [30, 120, 300])
        for case in cases:
            with self.subTest(seconds=case["offscreen_seconds"]):
                start, returned = case["offscreen_start_tick"], case["return_tick"]
                self.assertEqual(returned - start, 24 * case["offscreen_seconds"])
                self.assertIn(returned, case["check_ticks"])
                self.assertEqual(set(case["branches"]), {"rain", "dry"})
                traces = {branch: run(case["initial"], actions, case["duration_ticks"], keep_ticks=set(case["check_ticks"]))
                          for branch, actions in case["branches"].items()}
                marks = set(case["marks"])
                for trace in traces.values():
                    frames = trace["visibility"]
                    self.assertTrue(marks.issubset(frames[start - 1]["visible_ids"]))
                    self.assertTrue(all(marks.isdisjoint(frame["visible_ids"]) for frame in frames[start:returned]))
                    self.assertTrue(marks.issubset(frames[returned]["visible_ids"]))
                rain = traces["rain"]["snapshots"][-1]["entities"]
                dry = traces["dry"]["snapshots"][-1]["entities"]
                self.assertTrue(rain["pine-1"]["scorched"] and dry["pine-1"]["scorched"])
                self.assertGreater(rain["pine-1"]["moisture"], dry["pine-1"]["moisture"])
                self.assertLess(rain["fox-1"]["injury"], case["initial"]["entities"]["fox-1"]["injury"])

    def test_layout_families_and_seeds_are_reproducible_and_split_by_use(self):
        cases = list(scenarios.world_cases("dev", 1, seed=37))
        repeat = list(scenarios.world_cases("dev", 1, seed=37))
        train = list(scenarios.world_cases("train", 1, seed=37))
        self.assertEqual(cases, repeat)
        self.assertTrue({case["initial"]["layout_family"] for case in cases}.isdisjoint(
            case["initial"]["layout_family"] for case in train))
        self.assertTrue({case["initial"]["seed"] for case in cases}.isdisjoint(
            case["initial"]["seed"] for case in train))
        self.assertEqual(list(scenarios.world_cases("demo", 0, seed=37, include_long=True)), [])
