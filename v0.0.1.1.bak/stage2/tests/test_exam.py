from copy import deepcopy
import hashlib
import unittest


class FormalExamTest(unittest.TestCase):
    def test_freeze_has_170_independent_starts_and_no_overlapping_seeds(self):
        from stage2.exam import EXAM_PATH, EXAM_SHA256, load_exam

        exam = load_exam()
        cases = exam["cases"]
        self.assertEqual(hashlib.sha256(EXAM_PATH.read_bytes()).hexdigest(), EXAM_SHA256)
        self.assertEqual(len(cases), 170)
        self.assertEqual(len({case["layout_family"] for case in cases}), 170)
        self.assertEqual(len({seed for case in cases for seed in [case["seed"], *case["backup_seeds"]]}), 510)
        self.assertEqual(sorted(group["total"] for group in exam["groups"].values()), [10] * 3 + [20] * 7)
        self.assertEqual(sorted(group["minimum"] for group in exam["groups"].values()), [9] * 3 + [18] * 7)
        for seconds in (30, 120, 300):
            long_cases = [case for case in cases if case.get("offscreen_ticks") == 24 * seconds]
            self.assertEqual(sum(case["weather_change"] == "rain" for case in long_cases), 5)
            self.assertEqual(sum(case["weather_change"] == "clear" for case in long_cases), 5)

    def test_missing_exam_scores_keep_the_frozen_denominators(self):
        from stage2.exam import score_exam

        score = score_exam({})
        self.assertFalse(score["passed"])
        self.assertEqual(len(score["cases"]), 170)
        self.assertEqual(sum(group["total"] for group in score["groups"].values()), 170)
        self.assertEqual(sum(group["passed"] for group in score["groups"].values()), 0)

    def test_official_score_requires_a_raw_genesis_candidate(self):
        import json
        from stage2.exam import load_exam, score_exam
        from stage2.scenarios import formal_initial, reference_case

        case = load_exam()["cases"][0]
        initial = formal_initial(case)
        candidate = {**initial, "world_id": "g-candidate"}
        by_entry = {"simulator": reference_case(case, initial), "g": reference_case(case, candidate)}
        submission = {"entries": {
            entry: {"branches": {branch: {"actual": run} for branch, run in reference.items()}}
            for entry, reference in by_entry.items()
        }}
        submission = json.loads(json.dumps(submission))
        official = score_exam({case["id"]: {**submission, "g_candidate": candidate}})["cases"][0]
        self.assertTrue(official["passed"], official["first_failure"])

        submission["g"] = {"legal": True, "initial_state_id": by_entry["g"]["weather_local"]["initial_state_id"]}
        for entry in submission["entries"].values():
            for branch in entry["branches"].values():
                branch["reference"] = branch["actual"]
        official = score_exam({case["id"]: submission})["cases"][0]
        self.assertFalse(official["passed"])
        self.assertEqual(official["first_failure"]["field"], "g.legal")

    def test_official_score_rebuilds_frozen_actions_instead_of_accepting_claimed_references(self):
        from stage2.exam import grade_genesis, load_exam, score_exam
        from stage2.scenarios import formal_initial
        from stage2.simulator import run

        case = load_exam()["cases"][0]
        initial = formal_initial(case)
        idle = run(initial, [], case["duration_ticks"])
        branches = {branch["id"]: {"actual": idle, "reference": idle} for branch in case["branches"]}
        submission = {"g_candidate": initial, "g": grade_genesis(case, initial),
                      "entries": {entry: {"branches": branches} for entry in ("simulator", "g")}}
        official = score_exam({case["id"]: submission})["cases"][0]
        self.assertFalse(official["passed"])
        failure = official["first_failure"]
        self.assertEqual((failure["entry"], failure["branch"], failure["field"]),
                         ("simulator", "weather_local", "actions"))
        self.assertEqual(failure["actual"], [])
        self.assertEqual(failure["reference"], [{"tick": 1, "kind": "set_weather", "scope": "region",
                                                 "region_id": "pine_valley", "goal": "rain"}])

    def test_continuous_tolerances_are_inclusive_and_report_original_values(self):
        from stage2.exam import score_case

        case = single_case({"scalar": [["entities", "fox-1", "injury"]], "position": ["fox-1"]})
        submission = paired_runs([snapshot(0), snapshot(24)])
        actual = submission["entries"]["g"]["branches"]["test"]["actual"]["snapshots"][1]["entities"]["fox-1"]
        actual["injury"] = 0.60
        actual["position"] = [3.0, 4.0, 0.0]
        self.assertTrue(score_case(case, submission)["passed"])
        actual["injury"] = 0.600001
        failure = score_case(case, submission)["first_failure"]
        self.assertEqual((failure["entry"], failure["tick"], failure["field"]), ("g", 24, "entities.fox-1.injury"))
        self.assertEqual((failure["actual"], failure["reference"]), (0.600001, 0.5))

    def test_missing_checkpoint_and_wrong_initial_state_fail(self):
        from stage2.exam import score_case

        case = single_case({})
        submission = paired_runs([snapshot(0), snapshot(24)])
        actual = submission["entries"]["g"]["branches"]["test"]["actual"]
        actual["snapshots"].pop()
        self.assertEqual(score_case(case, submission)["first_failure"]["field"], "snapshots")
        actual["initial_state_id"] = "另一初态"
        self.assertEqual(score_case(case, submission)["first_failure"]["field"], "initial_state_id")

    def test_matching_prediction_and_reference_in_each_branch_still_require_a_shared_start(self):
        from stage2.exam import score_case

        case = single_case({})
        case["branches"] = [{"id": "wait"}, {"id": "cast"}]
        result = paired_runs([snapshot(0), snapshot(24)])
        for entry in result["entries"].values():
            pair = entry["branches"].pop("test")
            entry["branches"] = {"wait": deepcopy(pair), "cast": pair}
            for run in pair.values():
                run["initial_state_id"] = "另一初态"
        failure = score_case(case, result)["first_failure"]
        self.assertEqual((failure["field"], failure["branch"]), ("branches.initial_state_id", "cast"))

    def test_comparison_rejects_flattening_a_light_heavy_effect_within_point_tolerance(self):
        from stage2.exam import score_case

        case = single_case({"scalar": [["entities", "fox-1", "injury"]]})
        case["branches"] = [{"id": "light"}, {"id": "heavy"}]
        case["comparisons"] = [{"branches": ["light", "heavy"], "metric": "delta", "path": ["entities", "fox-1", "injury"], "tick": 24}]
        submission = paired_runs([snapshot(0), snapshot(24)])
        for entry in submission["entries"].values():
            pair = entry["branches"].pop("test")
            entry["branches"] = {"light": deepcopy(pair), "heavy": pair}
            pair["reference"]["snapshots"][1]["entities"]["fox-1"]["injury"] = 0.55
        failure = score_case(case, submission)["first_failure"]
        self.assertEqual((failure["field"], failure["actual"], failure["reference"]), ("comparisons.delta", 0, -1))

    def test_synchronous_encounter_must_be_on_the_first_actual_near_step(self):
        from stage2.exam import score_case

        case = single_case({"events": ["entity_death", "mo_jiao_encounter"], "synchronous": ["mo_jiao_encounter"]})
        before, arrived, after = map(snapshot, (0, 1, 24))
        before["entities"]["nangong-wan"]["position"] = [6, 4, 0]
        for frame in (arrived, after):
            frame["entities"]["mo-jiao"].update(alive=False, death_cause="encounter", death_tick=1)
        events = [
            {"tick": 1, "kind": "entity_death", "entity_ids": ["mo-jiao"], "details": {"cause": "encounter"}},
            {"tick": 1, "kind": "mo_jiao_encounter", "entity_ids": ["han-li", "nangong-wan", "mo-jiao"], "details": {}},
        ]
        case["duration_ticks"] = 1
        case["check_ticks"] = [1]
        submission = paired_runs([before, arrived], events=events)
        self.assertTrue(score_case(case, submission)["passed"])
        actual = submission["entries"]["simulator"]["branches"]["test"]["actual"]
        actual["events"][1]["tick"] = 2
        failure = score_case(case, submission)["first_critical_failure"]
        self.assertEqual(failure["tick"], 1)

    def test_long_visibility_requires_every_world_step_and_retains_discrete_checks(self):
        from stage2.exam import score_case

        case = single_case({"exact": [["entities", "pine-1", "scorched"]]})
        case.update(check_ticks=[1, 2, 3, 4], duration_ticks=4, offscreen_start_tick=1,
                    offscreen_ticks=2, return_tick=4, marked_entities=["pine-1", "fox-1"])
        frames = [snapshot(tick) for tick in range(5)]
        frames[0]["visible_ids"] = frames[-1]["visible_ids"] = ["pine-1", "fox-1"]
        submission = paired_runs(frames)
        self.assertTrue(score_case(case, submission)["passed"])
        actual = submission["entries"]["g"]["branches"]["test"]["actual"]
        actual["snapshots"][2]["visible_ids"] = ["fox-1"]
        actual["snapshots"][3]["entities"]["pine-1"]["scorched"] = False
        result = score_case(case, submission)
        self.assertEqual(result["first_failure"]["field"], "visible_ids")
        self.assertEqual(result["first_critical_failure"]["field"], "entities.pine-1.scorched")

    def test_no_encounter_in_either_trace_fails_a_frozen_positive_branch(self):
        from stage2.exam import score_case

        case = single_case({"events": ["mo_jiao_encounter"], "critical_events": ["mo_jiao_encounter"]})
        case["branches"][0]["event_counts"] = {"mo_jiao_encounter": 1}
        failure = score_case(case, paired_runs([snapshot(0), snapshot(24)]))["first_critical_failure"]
        self.assertEqual((failure["field"], failure["actual"], failure["reference"]), ("events.mo_jiao_encounter.count", 0, 1))

    def test_random_patrol_cannot_teleport_through_checkpoints(self):
        from stage2.exam import score_case

        case = single_case({"patrol": {"fox-1": {"area": "pine_valley", "horizontal_speed": [0.0, 1.75], "home_radius_m": 4.0}}})
        start, end = snapshot(0), snapshot(24)
        for frame in (start, end):
            frame["entities"]["fox-1"].update(region="pine_valley", velocity=[1.0, 0.0, 0.0])
        end["entities"]["fox-1"]["position"] = [1.0, 4.0, 0.0]
        submission = paired_runs([start, end])
        self.assertTrue(score_case(case, submission)["passed"])
        actual = submission["entries"]["g"]["branches"]["test"]["actual"]
        actual["snapshots"][1]["entities"]["fox-1"]["position"] = [3.0, 4.0, 0.0]
        self.assertEqual(score_case(case, submission)["first_failure"]["field"], "entities.fox-1.patrol_route")

    def test_each_prediction_uses_the_frozen_reference_version_and_same_actions(self):
        from stage2.exam import score_case

        case = single_case({})
        case["reference_rules_version"] = "当前版本"
        submission = paired_runs([snapshot(0), snapshot(24)])
        for entry in submission["entries"].values():
            pair = entry["branches"]["test"]
            pair["actual"]["actions"] = [{"tick": 1, "kind": "wait"}]
            pair["reference"].update(actions=[{"tick": 1, "kind": "wait"}], rules_version="当前版本")
        self.assertTrue(score_case(case, submission)["passed"])
        pair = submission["entries"]["g"]["branches"]["test"]
        pair["actual"]["actions"] = []
        self.assertEqual(score_case(case, submission)["first_failure"]["field"], "actions")
        pair["reference"]["rules_version"] = "旧版"
        self.assertEqual(score_case(case, submission)["first_failure"]["field"], "reference.rules_version")

    def test_first_genesis_check_rejects_wrong_conditions_even_if_reserved_retry_succeeds(self):
        from stage2.exam import grade_genesis, load_exam
        from stage2.layouts import generate_layout

        case = load_exam()["cases"][0]
        first = generate_layout(case["layout_family"], case["seed"], case["genesis"])
        first["weather"]["pine_valley"]["rain"] = 0.75
        candidate = generate_layout(case["layout_family"], case["backup_seeds"][0], case["genesis"])
        grade = grade_genesis(case, first, [candidate])
        self.assertFalse(grade["legal"])
        self.assertTrue(any("rain" in message for message in grade["errors"]))
        self.assertEqual(grade["retries"], [True])

    def test_formal_full_traces_pass_and_detect_missing_snapshot_and_visibility_gap(self):
        from stage2.exam import load_exam, score_case
        from stage2.scenarios import reference_case

        cases = load_exam()["cases"]
        for target in ("rainy_wetland_trio-01", "offscreen_30s-01"):
            with self.subTest(case=target):
                case = next(case for case in cases if case["id"] == target)
                references = reference_case(case)
                submission = {"g": {"legal": True}, "entries": {
                    entry: {"branches": {branch: {"actual": run, "reference": run} for branch, run in references.items()}}
                    for entry in ("simulator", "g")
                }}
                original = score_case(case, submission)
                self.assertTrue(original["passed"], original["first_failure"])
                branch = case["branches"][0]["id"]
                pair = submission["entries"]["g"]["branches"][branch]
                pair["actual"] = deepcopy(pair["reference"])
                if target.startswith("offscreen"):
                    del pair["actual"]["visibility"][case["offscreen_start_tick"] + 1]
                    failure = score_case(case, submission)["first_failure"]
                    self.assertEqual(failure["field"], "visible_ids")
                else:
                    pair["actual"]["snapshots"] = [frame for frame in pair["actual"]["snapshots"]
                                                   if frame["tick"] != case["check_ticks"][-1]]
                    failure = score_case(case, submission)["first_failure"]
                    self.assertEqual(failure["field"], "snapshots")

    def test_reference_audit_rejects_identical_local_and_global_weather(self):
        from stage2.audit import audit_branch_outcomes

        case = {"profile": "weather", "check_ticks": [1]}
        before = {"pine_valley": 0.0, "wetland": 0.0, "ridge": 0.0}
        local = {"pine_valley": 0.6, "wetland": 0.0, "ridge": 0.0}
        global_rain = {"pine_valley": 0.6, "wetland": 0.6, "ridge": 0.6}

        def weather_run(after):
            return {"snapshots": [
                {"tick": tick, "weather": {region: {"rain": strength} for region, strength in values.items()}}
                for tick, values in ((0, before), (1, after))
            ]}

        branches = {"weather_local": weather_run(local), "weather_global": weather_run(global_rain)}
        self.assertIsNone(audit_branch_outcomes(case, {}, branches))
        branches["weather_global"] = weather_run(local)
        self.assertEqual(audit_branch_outcomes(case, {}, branches)["field"], "weather.changed_regions")

    def test_reference_audit_checks_light_heavy_and_wait_separately(self):
        from stage2.audit import audit_branch_outcomes

        case = {"profile": "spell", "check_ticks": [24]}

        def spell_run(injury, target=None):
            frame = snapshot(24)
            frame["entities"]["fox-1"]["injury"] = injury
            return {"snapshots": [frame], "events": [] if target is None else [
                {"kind": "spell_hit", "details": {"target": target}}
            ]}

        branches = {"wait": spell_run(0.0), "light": spell_run(0.1, "fox-1"), "heavy": spell_run(0.2, "fox-1")}
        self.assertIsNone(audit_branch_outcomes(case, {}, branches))
        branches["light"] = spell_run(0.1, "fox-2")
        self.assertEqual(audit_branch_outcomes(case, {}, branches)["field"], "spell_hit.target")


def single_case(targets):
    return {"id": "test", "group": "test", "branches": [{"id": "test"}],
            "check_ticks": [24], "duration_ticks": 24, "targets": targets}


def snapshot(tick):
    return {
        "tick": tick, "world_id": "world", "terrain_version": "v1", "terrain_id": "terrain", "visible_ids": [],
        "entities": {
            "han-li": {"position": [0.0, 4.0, 0.0], "alive": True},
            "nangong-wan": {"position": [2.0, 4.0, 0.0], "alive": True},
            "mo-jiao": {"position": [1.0, 4.0, 0.0], "alive": True, "death_cause": None, "death_tick": None},
            "fox-1": {"position": [0.0, 4.0, 0.0], "injury": 0.5},
            "pine-1": {"scorched": True},
        },
    }


def paired_runs(snapshots, events=None):
    run = {"initial_state_id": "start", "snapshots": snapshots, "events": events or []}
    return {"g": {"legal": True}, "entries": {
        entry: {"branches": {"test": {"actual": deepcopy(run), "reference": deepcopy(run)}}}
        for entry in ("simulator", "g")
    }}
