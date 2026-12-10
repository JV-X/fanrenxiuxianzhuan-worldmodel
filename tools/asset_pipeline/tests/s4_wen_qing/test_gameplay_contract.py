import hashlib
import json
import os
from pathlib import Path
import unittest


REPORT = Path(os.environ.get("WEN_QING_GAMEPLAY_REPORT", __file__))
ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / ".git").exists())
RIG = ROOT / ("assets/production/s4_batch2_xinghai/character-boards/twin-saints/source-completed/"
              "wen-qing/rig-candidate/waist-smooth")
MOTIONS = ROOT / "assets/production/s0_benchmarks/unity-input/Motions"
CLIPS = ("idle", "walk", "run", "jump", "sword-swing", "hit-reaction")


@unittest.skipUnless(os.environ.get("WEN_QING_GAMEPLAY_REPORT"), "需要指定温青实机回执。")
class WenQingGameplayContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(REPORT.read_text())
        cls.samples = cls.report["samples"]

    def test_receipt_is_complete_metal_capture(self):
        self.assertEqual(self.report["graphics"], "Metal")
        self.assertTrue(self.report["captured"])
        self.assertEqual(self.report["frames"], 313)
        self.assertEqual(len(self.samples), 313)
        self.assertEqual([row["frame"] for row in self.samples], list(range(313)))
        self.assertTrue(self.report["wallBlocked"])
        self.assertGreater(sum(row["airborne"] for row in self.samples), 0)

    def test_model_and_source_motion_hashes(self):
        approved = json.loads((RIG / "A-rigged.json").read_text())
        self.assertEqual(approved["asset_status"], "PASS")
        lod = self.report["lod"]
        self.assertEqual(lod, os.environ.get("WEN_QING_GAMEPLAY_LOD", lod))
        model = hashlib.sha256((RIG / "lods" / f"{lod}.glb").read_bytes()).hexdigest()
        self.assertEqual(self.report["sourceSha256"], approved["lods"][lod]["sha256"])
        self.assertEqual(self.report["sourceSha256"], model)
        self.assertEqual(self.report["clipNames"], list(CLIPS))
        self.assertEqual(self.report["clipHashes"], [
            hashlib.sha256((MOTIONS / f"{clip}.fbx").read_bytes()).hexdigest() for clip in CLIPS
        ])

    def test_running_support_foot_stays_anchored(self):
        for phase in ("walk", "run", "retreat"):
            locomotion = [row for row in self.samples if row["phase"] == phase]
            maximum_step = max(row["supportSlideM"] for row in locomotion)
            self.assertLessEqual(maximum_step, 0.06, f"{phase}连续支撑脚跟偏移 {maximum_step:.3f} 米")

    def test_sustained_walk_and_run_match_game_speeds(self):
        for phase, speed in (("walk", 2.8), ("run", 5.5)):
            rows = [row for row in self.samples if row.get("phase", row["action"]) == phase]
            self.assertGreaterEqual(len(rows), 30)
            self.assertAlmostEqual(sum(row["actualMoveM"] for row in rows) * 30 / len(rows), speed, places=2)
            self.assertGreaterEqual(min(row["supportM"] for row in rows), -0.025)

    def test_palm_strike_only_hits_near_target_once(self):
        palm = self.report.get("palm")
        self.assertIsNotNone(palm, "缺少跟随右掌的近远靶命中回执")
        self.assertEqual(palm["hits"], 1)
        self.assertEqual(palm["targetHp"], 76)
        self.assertEqual(palm["missHp"], 100)
        self.assertGreater(palm["contactFrames"], 1)
        self.assertEqual(palm["missContacts"], 0)
        self.assertGreaterEqual(palm["tipTravelM"], 0.40)
        self.assertEqual(self.samples[palm["hitFrame"]]["phase"], "palm-strike")

    def test_ragdoll_dress_settles_without_a_handoff_snap(self):
        ragdoll = [row for row in self.samples if row["ragdoll"]]
        self.assertTrue(ragdoll, "没有布娃娃实测帧")
        correction = max(row.get("skirtFrameDeltaM", row["skirtMaxDeltaM"]) for row in ragdoll)
        self.assertLessEqual(correction, 0.12, f"倒地时裙片单帧修正 {correction:.3f} 米")
        hem = max(row["highestHemM"] for row in ragdoll[-15:])
        self.assertLessEqual(hem, 0.38, f"稳定倒地时裙口最高 {hem:.3f} 米")
        floor = min(row["lowestSkirtM"] for row in ragdoll)
        self.assertGreaterEqual(floor, -0.025, f"倒地长裙最低离地 {floor:.3f} 米")

    def test_ragdoll_fits_the_model_and_runs_at_120_hz(self):
        self.assertEqual(self.report["physicsStepsPerFrame"], 4)
        self.assertEqual(self.report["ragdollBones"], 12)
        self.assertEqual(self.report["fittedShapes"], 12)
        self.assertLessEqual(self.report["ragdollHandoffM"], 0.0001)
        self.assertLessEqual(self.report["ragdollHandoffDegrees"], 0.1)
        ragdoll = [row for row in self.samples if row["ragdoll"]]
        depth = min(row["ragdollGroundM"] for row in ragdoll)
        self.assertGreaterEqual(depth, -0.025)
        mesh_depth = min(row["bodyMeshGroundM"] for row in ragdoll)
        self.assertGreaterEqual(mesh_depth, -0.025, f"倒地可见身体网格最低离地 {mesh_depth:.3f} 米")


if __name__ == "__main__":
    unittest.main()
