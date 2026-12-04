import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
import unittest

from stage2.language import (
    BindingContext,
    LanguageQueue,
    LanguageRequestError,
    bind_request,
    bind_shortcut,
    load_language_cases,
)
from stage2.language_batch import build_batch, merge_reviews, rewrite_row
from stage2.layouts import generate_layout, validate_layout


REGIONS = ("pine_valley", "wetland", "ridge")
LIVE_TARGETS = frozenset({"fox-1", "crow-1", "mo-jiao", "nangong-wan"})
CLEAR_HERE = {"kind": "set_weather", "scope": "current", "rain": 0}


def context(region="pine_valley", target=None, ray=None, world="first"):
    return BindingContext(world, region, target, ray, LIVE_TARGETS, REGIONS)


def bind(actions, request_id=1, tick=8, submitted=None, opened=None):
    return bind_request(
        actions,
        request_id=request_id,
        submitted_tick=tick,
        submitted=submitted or context(target="fox-1", ray=(0, 0, 1)),
        opened=opened,
    )


def hit(kind="spell_hit", *, target="fox-1", spell="sword_qi", action_id="1:0", tick=8):
    return {
        "kind": kind,
        "tick": tick,
        "entity_ids": ["han-li", target],
        "details": {"action_id": action_id, "spell": spell, "target": target},
    }


def cast_then_wait(target="aim"):
    return [
        {"kind": "cast", "spell": "sword_qi", "target": target, "effort": "heavy"},
        {"kind": "wait_for_hit", "spell": "sword_qi", "target": target, "cast_index": 0},
        CLEAR_HERE,
    ]


class LanguageTests(unittest.TestCase):
    def test_here_uses_submission_region_and_previous_aim_uses_open_snapshot(self):
        request = bind([
            CLEAR_HERE,
            {"kind": "cast", "spell": "sword_qi", "target": "recent_aim", "effort": "heavy"},
        ], submitted=context("wetland", "crow-1", (0, 1, 0)),
            opened=context("pine_valley", "fox-1", (0, 0, 1)))
        actions = LanguageQueue().submit(request, world_id="first", tick=12)
        self.assertEqual(actions, (
            {"kind": "set_weather", "scope": "region", "region_id": "wetland", "rain": 0},
            {"kind": "cast", "spell": "sword_qi", "target": "fox-1",
             "aim_ray": [0, 0, 1], "effort": "heavy", "action_id": "1:1"},
        ))

    def test_reusable_template_takes_live_region_target_and_ray_each_time(self):
        template = [CLEAR_HERE, {"kind": "cast", "spell": "sword_qi", "target": "recent_aim"}]
        queue = LanguageQueue()
        first_request = bind_shortcut(
            template, request_id=1, tick=8, context=context(target="fox-1", ray=(0, 0, 1)))
        second_request = bind_shortcut(
            template, request_id=2, tick=15, context=context("ridge", "crow-1", (1, 0, 0)))
        first = queue.submit(first_request, world_id="first", tick=8)
        second = queue.submit(second_request, world_id="first", tick=15)
        self.assertEqual(("pine_valley", "fox-1", [0, 0, 1]),
                         (first[0]["region_id"], first[1]["target"], first[1]["aim_ray"]))
        self.assertEqual(("ridge", "crow-1", [1, 0, 0]),
                         (second[0]["region_id"], second[1]["target"], second[1]["aim_ray"]))
        self.assertEqual(template[0], CLEAR_HERE)
        self.assertEqual(template[1]["target"], "recent_aim")

    def test_aim_selector_uses_live_geometry_even_if_template_has_stale_geometry(self):
        template = [{"kind": "cast", "spell": "sword_qi", "target": "aim",
                     "direction": [0, 1, 0], "aim": [1, 2, 3], "aim_ray": [0, -1, 0]}]
        request = bind_shortcut(template, request_id=1, tick=8, context=context(target="fox-1"))
        action, = LanguageQueue().submit(request, world_id="first", tick=8)
        self.assertFalse({"direction", "aim", "aim_ray"} & action.keys())
        self.assertEqual(action["target"], "fox-1")

    def test_explicit_scope_id_cannot_override_submission_region(self):
        template = [dict(CLEAR_HERE, scope_ids=["ridge"])]
        with self.assertRaises(LanguageRequestError) as error:
            bind(template, submitted=context("wetland"))
        self.assertEqual(error.exception.reason, "invalid_scope")

    def test_same_tick_actual_hit_releases_once_and_duplicate_request_stays_consumed(self):
        queue = LanguageQueue()
        request = bind(cast_then_wait())
        immediate = queue.submit(request, world_id="first", tick=8)
        self.assertEqual([action["kind"] for action in immediate], ["cast"])
        self.assertEqual(queue.observe(hit(), world_id="first"), (
            {"kind": "set_weather", "scope": "region", "region_id": "pine_valley", "rain": 0},
        ))
        self.assertEqual(queue.observe(hit(), world_id="first"), ())
        self.assertEqual(queue.submit(request, world_id="first", tick=9), ())
        self.assertEqual(queue.observe(hit(tick=10), world_id="first"), ())

    def test_release_on_cast_is_an_immediate_ordered_action_sequence(self):
        queue = LanguageQueue()
        request = bind([{"kind": "cast", "spell": "sword_qi", "target": "aim"}, CLEAR_HERE])
        actions = queue.submit(request, world_id="first", tick=8)
        self.assertEqual([action["kind"] for action in actions], ["cast", "set_weather"])
        self.assertEqual(queue.observe(hit(), world_id="first"), ())

    def test_wrong_outcome_for_own_cast_cancels_even_if_later_event_hits_target(self):
        wrong_outcomes = [
            hit(target="crow-1"),
            hit("spell_miss", target=None),
        ]
        for outcome in wrong_outcomes:
            with self.subTest(outcome=outcome):
                queue = LanguageQueue()
                queue.submit(bind(cast_then_wait()), world_id="first", tick=8)
                self.assertEqual(queue.observe(outcome, world_id="first"), ())
                self.assertEqual(queue.observe(hit(tick=9), world_id="first"), ())

    def test_other_cast_hitting_the_right_target_does_not_unlock_bound_cast(self):
        queue = LanguageQueue()
        queue.submit(bind(cast_then_wait()), world_id="first", tick=8)
        self.assertEqual(queue.observe(hit(action_id="2:0"), world_id="first"), ())
        self.assertEqual(len(queue.observe(hit(tick=9), world_id="first")), 1)

    def test_canceling_wait_leaves_other_requests_active(self):
        queue = LanguageQueue()
        queue.submit(bind(cast_then_wait()), world_id="first", tick=8)
        queue.submit(bind(cast_then_wait(), request_id=2), world_id="first", tick=8)
        self.assertTrue(queue.cancel(1, world_id="first", tick=8))
        self.assertFalse(queue.cancel(1, world_id="first", tick=8))
        self.assertEqual(queue.observe(hit(), world_id="first"), ())
        self.assertEqual(len(queue.observe(hit(action_id="2:0"), world_id="first")), 1)

    def test_external_wait_ignores_prior_wrong_world_wrong_spell_wrong_target_and_release(self):
        queue = LanguageQueue()
        actions = [
            {"kind": "wait_for_hit", "spell": "lightning", "target": "mo-jiao"},
            CLEAR_HERE,
            {"kind": "cast", "spell": "sword_qi", "target": "crow-1"},
        ]
        self.assertEqual(queue.submit(bind(actions), world_id="first", tick=10), ())
        event = hit(target="mo-jiao", spell="lightning", action_id="13:0", tick=11)
        unrelated_events = [
            dict(event, tick=9),
            dict(event, world_id="second"),
            dict(event, kind="spell_cast"),
            hit(target="mo-jiao", spell="sword_qi", action_id="12:0", tick=10),
            hit(target="crow-1", spell="lightning", action_id="11:0", tick=10),
        ]
        for unrelated in unrelated_events:
            with self.subTest(unrelated=unrelated):
                self.assertEqual(queue.observe(unrelated, world_id="first"), ())
        self.assertEqual(queue.observe(event, world_id="first"), (
            {"kind": "set_weather", "scope": "region", "region_id": "pine_valley", "rain": 0},
            {"kind": "cast", "spell": "sword_qi", "action_id": "1:2", "target": "crow-1"},
        ))

    def test_replayed_hit_cannot_unlock_same_tick_wait_registered_after_event(self):
        queue = LanguageQueue()
        queue.advance(world_id="first", tick=8)
        self.assertEqual(queue.observe(hit(), world_id="first"), ())
        request = bind([{"kind": "wait_for_hit", "spell": "sword_qi", "target": "fox-1"},
                        CLEAR_HERE])
        self.assertEqual(queue.submit(request, world_id="first", tick=8), ())
        self.assertEqual(queue.observe(hit(), world_id="first"), ())
        self.assertEqual(len(queue.observe(hit(action_id="3:0", tick=9), world_id="first")), 1)

    def test_empty_aim_can_cast_along_ray_but_cannot_bind_a_hit_condition(self):
        empty = context(ray=(0, 0, 1))
        request = bind([{"kind": "cast", "spell": "sword_qi", "target": "aim"}], submitted=empty)
        cast, = LanguageQueue().submit(request, world_id="first", tick=8)
        self.assertIsNone(cast["target"])
        self.assertEqual(cast["aim_ray"], [0, 0, 1])
        with self.assertRaises(LanguageRequestError) as error:
            bind(cast_then_wait(), submitted=empty)
        self.assertEqual(error.exception.reason, "empty_aim")

    def test_invalidated_captured_target_is_not_replaced_by_another_visible_target(self):
        request = bind(cast_then_wait("recent_aim"),
                       submitted=context(target="crow-1"),
                       opened=context(target="fox-1"))
        queue = LanguageQueue()
        self.assertEqual(queue.submit(request, world_id="first", tick=8,
                                      valid_targets={"crow-1"}), ())
        self.assertEqual(queue.observe(hit(), world_id="first"), ())
        self.assertIn("invalid_target", {entry["reason"] for entry in queue.feedback})

    def test_destroyed_target_and_changed_world_cancel_waits(self):
        queue = LanguageQueue()
        queue.submit(bind(cast_then_wait()), world_id="first", tick=8)
        queue.advance(world_id="first", tick=9, valid_targets={"crow-1"})
        self.assertEqual(queue.observe(hit(tick=9), world_id="first"), ())
        request = bind(cast_then_wait(), request_id=2, tick=10)
        queue.submit(request, world_id="first", tick=10)
        queue.advance(world_id="second", tick=0)
        self.assertEqual(queue.observe(hit(action_id="2:0", tick=11), world_id="first"), ())
        self.assertEqual(queue.submit(request, world_id="second", tick=1), ())
        self.assertIn("wrong_world", {entry["reason"] for entry in queue.feedback})

    def test_late_global_rain_skips_only_superseded_region(self):
        queue = LanguageQueue()
        older = bind([{"kind": "set_weather", "scope": "global", "rain": 1},
                      {"kind": "summon", "target": "nangong-wan"}])
        newer = bind([CLEAR_HERE], request_id=2, tick=9, submitted=context("ridge"))
        queue.submit(newer, world_id="first", tick=9)
        self.assertEqual(queue.submit(older, world_id="first", tick=11), (
            {"kind": "set_weather", "scope": "region", "region_id": "pine_valley", "rain": 1},
            {"kind": "set_weather", "scope": "region", "region_id": "wetland", "rain": 1},
            {"kind": "summon", "target": "nangong-wan"},
        ))
        self.assertIn("superseded_weather", {entry["reason"] for entry in queue.feedback})

    def test_sentence_ground_truth_marks_omission_zero_conflict_and_ambiguity(self):
        cases = load_language_cases()
        genesis = {case["id"]: case for case in cases["genesis"]}
        self.assertNotIn("rain", genesis["genesis-omitted-weather"]["conditions"])
        self.assertEqual(genesis["genesis-no-rain"]["conditions"]["rain"], 0)
        self.assertEqual(genesis["genesis-ridge-conflict"]["status"], "conflict")
        self.assertEqual(genesis["genesis-pronoun-ambiguous"]["status"], "ambiguous")
        self.assertGreaterEqual(len(cases["play"]), 20)

    def test_genesis_claims_are_backed_by_exact_phrase_and_supported_layout(self):
        for case in load_language_cases()["genesis"]:
            with self.subTest(case=case["id"]):
                for claim in case["claims"]:
                    self.assertIn(claim["phrase"], case["text"])
                    if claim["field"] == case.get("conflicting_field"):
                        continue
                    value = case["conditions"]
                    for part in claim["field"].split("."):
                        value = value[part]
                    self.assertEqual(value, claim["value"])
                if case["status"] == "ready":
                    for seed in (810, 811, 812):
                        layout = generate_layout("language-audit", seed, case["conditions"])
                        self.assertEqual(validate_layout(layout, case["conditions"]), [])

    def test_audited_play_cases_have_expected_immediate_and_conditional_effects(self):
        cases = load_language_cases()
        snapshots = cases["reference_context"]
        submitted, opened = (BindingContext(**snapshots[key]) for key in ("submitted", "opened"))
        tick = snapshots["submitted_tick"]
        for case in cases["play"]:
            with self.subTest(case=case["id"]):
                if case["status"] in {"conflict", "ambiguous"}:
                    self.assertEqual(case["actions"], [])
                    continue
                queue = LanguageQueue()
                request = bind_request(case["actions"], request_id=snapshots["request_id"],
                                       submitted_tick=tick, submitted=submitted, opened=opened)
                actions = queue.submit(request, world_id=submitted.world_id, tick=tick)
                self.assertEqual([action["kind"] for action in actions], case["ready_kinds"])
                for action, fields in zip(actions, case.get("bound_fields", ())):
                    self.assertEqual({key: action.get(key) for key in fields}, fields)
                if "on_matching_hit" not in case:
                    continue
                released = queue.observe(case["matching_hit"], world_id=submitted.world_id)
                self.assertEqual([action["kind"] for action in released], case["on_matching_hit"])


class LanguageBatchTests(unittest.TestCase):
    def test_batch_reproduces_distinct_generation_and_action_truth_for_all_regions(self):
        rows = build_batch()
        self.assertEqual(rows, build_batch())
        self.assertEqual(len({row["case_id"] for row in rows}), len(rows))
        self.assertGreater(len(rows), 48)
        by_id = {row["case_id"]: row for row in rows}
        base = by_id["template-genesis-wetland-overcast"]
        self.assertEqual(base["truth"]["conditions"],
                         {"spawn_region": "wetland", "cloud": {"wetland": 0.85}})
        intervention = by_id["template-play-ridge-stop_rain"]
        self.assertEqual(intervention["truth"]["actions"],
                         [{"kind": "set_weather", "scope": "region",
                           "region_id": "ridge", "goal": "stop_rain"}])

    def test_rewrite_retains_exact_http_body_and_requires_separate_semantic_review(self):
        raw = '{"choices":[{"message":{"content":"{\\"text\\":\\"山脊上的雨先停了吧，乌云留着。\\"}"}}]}'
        row = next(row for row in build_batch() if row["case_id"] == "template-play-ridge-stop_rain")
        result = self.rewrite_with_server(row, raw)
        self.assertEqual(result["raw_response"], raw)
        self.assertIn(row["text"], result["request"]["messages"][-1]["content"])
        self.assertEqual(result["format_status"], "valid")
        self.assertEqual(result["candidate"], "山脊上的雨先停了吧，乌云留着。")
        rows, summary = merge_reviews([result], [])
        self.assertEqual(summary["semantic"]["pending"], 1)
        self.assertEqual(rows[0]["semantic_status"], "pending")
        decision = {"case_id": row["case_id"], "candidate_sha256": result["candidate_sha256"],
                    "verdict": "fail", "issues": ["scope"]}
        rows, summary = merge_reviews([result], [decision])
        self.assertEqual(rows[0]["semantic_status"], "failed")
        self.assertEqual(summary["semantic_issues"], {"scope": 1})
        rows, summary = merge_reviews([result], [dict(decision, verdict="pass", issues=[])])
        self.assertEqual(rows[0]["semantic_status"], "passed")
        self.assertEqual(summary["semantic"]["passed"], 1)
        with self.assertRaises(ValueError):
            merge_reviews([result], [dict(decision, candidate_sha256="old-candidate")])

    def test_malformed_reply_keeps_body_and_is_ineligible_for_review(self):
        result = self.rewrite_with_server(build_batch()[0], '{"choices":[]}')
        self.assertEqual(result["format_status"], "invalid")
        self.assertEqual(result["raw_response"], '{"choices":[]}')
        rows, summary = merge_reviews([result], [])
        self.assertEqual(rows[0]["semantic_status"], "unreviewable")
        self.assertEqual(summary["format"]["invalid"], 1)

    def test_rewriter_requires_literal_loopback_and_does_not_follow_redirect(self):
        row = build_batch()[0]
        with self.assertRaises(ValueError):
            rewrite_row(row, "http://example.test", "local")
        result = self.rewrite_with_server(row, "redirect", redirect=True)
        self.assertEqual(result["format_status"], "request_error")
        self.assertEqual(result["raw_response"], "redirect")
        self.assertEqual(result["http_status"], 302)

    def rewrite_with_server(self, row, body, *, redirect=False):
        calls = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, message, *args):
                pass

            def do_POST(self):
                calls.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(302 if redirect else 200)
                if redirect:
                    self.send_header("Location", "http://127.0.0.1:1")
                self.end_headers()
                self.wfile.write(body.encode("utf-8"))

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = Thread(target=server.handle_request, daemon=True)
            worker.start()
            result = rewrite_row(row, f"http://127.0.0.1:{server.server_port}", "local")
            worker.join(timeout=2)
        self.assertEqual(calls[0], ("/v1/chat/completions", result["request"]))
        return result


if __name__ == "__main__":
    unittest.main()
