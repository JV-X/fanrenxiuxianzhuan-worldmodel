from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from stage2.layouts import _bank_side
from stage2.simulator import fingerprint, run
from stage3.model import GenesisG


WEIGHTS = Path(__file__).parents[1] / "results/v2/genesis_g.safetensors"
SEED = (1 << 61) + 20261203


class SceneGenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = GenesisG.load(WEIGHTS)

    def test_sword_scene_keeps_generated_terrain_and_is_reachable_without_teacher(self):
        from stage3.scenes import split_scene_conditions

        conditions = {"scene": "sword_qi", "spawn_region": "ridge", "ridge_side": "west",
                      "stream_direction": "south"}
        _, static = split_scene_conditions(conditions)
        original = self.model.generate(static, SEED)
        with (patch("stage2.simulator.run", side_effect=AssertionError("创世调用了教师")),
              patch("stage2.scenarios.run", side_effect=AssertionError("创世调用了教师"))):
            result = self.model.attempt(conditions, [SEED])
        initial = result["accepted"]
        self.assertIsNotNone(initial, result["attempts"])
        self.assertEqual(initial["terrain"], original["terrain"])
        self.assertEqual(initial["weather"], original["weather"])
        self.assertEqual(initial["world_id"], "g:" + fingerprint({k: v for k, v in initial.items() if k != "world_id"}))
        action = {"tick": 1, "kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": "light"}
        trace = run(initial, [action], 1)
        self.assertEqual([event["details"]["target"] for event in trace["events"] if event["kind"] == "spell_hit"],
                         ["fox-1"])

    def test_failed_scene_candidate_retries_only_the_given_seeds(self):
        from stage3.scenes import SceneUnavailable, split_scene_conditions

        request = {"scene": "sword_qi"}
        _, static = split_scene_conditions(request)
        generated = self.model.generate(static, SEED + 1)
        with patch.object(GenesisG, "generate", side_effect=[SceneUnavailable("地形无可行点"), generated]) as generate:
            result = self.model.attempt(request, [SEED, SEED + 1])
        self.assertEqual([call.args[1] for call in generate.call_args_list], [SEED, SEED + 1])
        self.assertEqual(result["attempts"][0]["errors"], ["地形无可行点"])
        self.assertEqual(result["attempts"][1]["seed"], SEED + 1)
        self.assertEqual(result["accepted"], generated)

    def test_scene_names_and_conflicting_explicit_input_report_clear_errors(self):
        conditions = {"scene": "sword_qi", "entities": {"fox-1": {"alive": False}}}
        original = deepcopy(conditions)
        with self.assertRaisesRegex(ValueError, "场景.*fox-1.*存活"):
            self.model.attempt(conditions, [SEED])
        self.assertEqual(conditions, original)
        with self.assertRaisesRegex(ValueError, "未知.*场景"):
            self.model.generate({"scene": "unknown"}, SEED)

    def test_explicit_conditions_incompatible_with_scene_cannot_be_accepted(self):
        requests = (
            ({"scene": "mo_jiao_encounter", "entities": {"mo-jiao": {"injury": 1.0}}}, "墨蛟.*伤势"),
            ({"scene": "fox_fire_boundary", "entities": {"pine-1": {"alive": False}}}, "pine-1.*存活"),
            ({"scene": "fox_fire_boundary", "entities": {
                "pine-1": {"moisture": 0.95}, "pine-2": {"moisture": 1.0},
            }}, "干湿松木"),
            ({"scene": "crow_fire_lane", "spawn_region": "wetland"}, "松谷"),
            ({"scene": "mo_jiao_encounter", "spawn_region": "ridge"}, "溪潭"),
        )
        for conditions, explanation in requests:
            with self.subTest(conditions=conditions), self.assertRaisesRegex(ValueError, explanation):
                self.model.generate(conditions, (1 << 61) + 6283990)

    def test_isolating_the_witch_keeps_the_explicit_stream_bank(self):
        conditions = {"scene": "mo_jiao_encounter", "ridge_side": "north", "stream_direction": "north",
                      "entities": {"zi-ling": {"region": "wetland", "stream_bank": "same"}}}
        initial = self.model.generate(conditions, (1 << 61) + 6283990)
        terrain = initial["terrain"]
        player, witch = [initial["entities"][key]["position"] for key in ("han-li", "zi-ling")]
        self.assertEqual(_bank_side(terrain, player) * _bank_side(terrain, witch), 1)

    def test_trio_scene_places_the_approach_inside_the_rainy_wetland(self):
        from stage2.audit import audit_branch_outcomes
        from stage2.exam import load_exam
        from stage2.scenarios import reference_case

        exam = load_exam(WEIGHTS.parents[3] / "stage2/fixtures/effects_final_exam.json",
                         expected_sha256="1962abf195c3e77573bf7eb938183d518dbe2b7f97d0b91de26e01f60e114cc2")
        case = next(case for case in exam["cases"] if case["id"] == "rainy_wetland_trio-17")
        initial = self.model.generate({**case["genesis"], "scene": case["scene"]}, case["seed"])
        self.assertIsNone(audit_branch_outcomes(case, initial, reference_case(case, initial)))

    def test_fox_fire_places_dry_tree_in_the_available_dry_neighbour(self):
        initial = self.model.generate({"scene": "fox_fire_boundary", "rain": {"wetland": 0.3}}, 288230376160914092)
        dry = initial["entities"]["pine-1"]
        self.assertEqual(dry["region"], "ridge")
        self.assertEqual(initial["weather"][dry["region"]]["rain"], 0.0)

    def test_sword_scene_accepts_a_wounded_fox_that_survives_the_heavy_branch(self):
        initial = self.model.generate({"scene": "sword_qi", "entities": {"fox-1": {"injury": 0.72}}}, SEED)
        self.assertEqual(initial["entities"]["fox-1"]["injury"], 0.72)
        action = {"tick": 1, "kind": "cast", "spell": "sword_qi", "target": "fox-1", "effort": "heavy"}
        trace = run(initial, [action], 1)
        self.assertTrue(trace["snapshots"][-1]["entities"]["fox-1"]["alive"])
        self.assertIn("spell_hit", [event["kind"] for event in trace["events"]])

    def test_ziling_scene_rejects_a_tree_that_dries_before_arrival(self):
        conditions = {"scene": "zi_ling_encounter", "ridge_side": "east", "stream_direction": "east",
                      "entities": {"pine-1": {"moisture": 0.6}}}
        with self.assertRaisesRegex(ValueError, "到场.*湿度"):
            self.model.generate(conditions, (1 << 58) + 10972501)

    def test_scene_evaluation_rejects_changes_to_the_generated_terrain(self):
        from stage3.scene_eval import assess_scene, scene_cases
        from stage4.world_model import WorldF

        case = next(scene_cases("dev", 1, 20261203))
        model_f = WorldF.load(WEIGHTS.parents[3] / "stage4/results/world/world_f.json")
        generate = self.model.generate

        def new_terrain(conditions, seed):
            return generate(conditions, seed + ("scene" in conditions))

        with patch.object(GenesisG, "generate", side_effect=new_terrain):
            result = assess_scene(self.model, model_f, case)
        self.assertFalse(result["same_terrain"])
        self.assertEqual(result["constrained"]["first_failure"], {"stage": "genesis", "field": "terrain"})

    def test_scene_evaluation_checks_death_commits_in_the_event_step(self):
        from stage3.scene_eval import assess_scene, scene_cases
        from stage4.world_model import WorldF
        from stage4.world_runtime import roll_world

        case = next(case for case in scene_cases("dev", 1, 918731031) if case["profile"] == "trio")
        model_f = WorldF.load(WEIGHTS.parents[3] / "stage4/results/world/world_f.json")

        def late_commit(*args, **options):
            trace = roll_world(*args, **options)
            for event in trace["events"]:
                if event["kind"] == "mo_jiao_encounter":
                    trace["snapshots"][event["tick"]]["entities"]["mo-jiao"]["death_tick"] += 1
            return trace

        with patch("stage3.scene_eval.roll_world", side_effect=late_commit):
            result = assess_scene(self.model, model_f, case)
        self.assertFalse(result["constrained"]["passed"])
        self.assertIn("death_tick", result["constrained"]["first_failure"]["field"])

    def test_scene_cases_compare_actual_dynamics_on_independent_seeds(self):
        from stage3.scene_eval import scene_cases, assess_scene
        from stage4.world_model import WorldF

        path = WEIGHTS.parents[3] / "stage4/results/world/world_f.json"
        model_f = WorldF.load(path)
        cases = list(scene_cases("dev", 1, 20261203))
        self.assertEqual(len(cases), 5)
        self.assertEqual(len({case["seed"] for case in cases}), 5)
        self.assertFalse({case["seed"] for case in cases} &
                         {case["seed"] for case in scene_cases("showcase", 1, 20261203)})
        for case in cases:
            with self.subTest(scene=case["conditions"]["scene"]):
                result = assess_scene(self.model, model_f, case)
                self.assertTrue(result["same_terrain"])
                self.assertTrue(result["constrained"]["passed"], result["constrained"])
