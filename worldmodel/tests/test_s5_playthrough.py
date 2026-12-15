import json
import tempfile
import unittest
from pathlib import Path

from tools.s5.check_playthrough import CHECKS, MODULES, PHASES, verify


class PlaythroughTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.report = dict(environment="player", passed=True, errors=0, error=None,
                           invalid_model_collisions=0, width=1920, height=1080)
        self.frames = self.root / "frames.csv"

    def check(self, campaign=True):
        (self.root / "summary.json").write_text(json.dumps(self.report))
        return verify(self.root, "player", campaign)

    def campaign(self):
        self.report.update(world_modules=MODULES, phase="Finished", reference_only=False,
                           functional_passed=True, performance_passed=True, focus_loss_frames=0,
                           frames_at_wrong_resolution=0, elemental_spells=5, farthest_flight_m=5000,
                           milestones=["真实取得唯一虚天鼎", "保存真实世界", "真实存读档恢复世界",
                                       "读档后唯一虚天鼎仍归玩家"],
                           phases={name: dict(frames=1, fps=60) for name in PHASES})
        self.frames.write_text("phase,frame_ms,focused,width,height\n" + "".join(
            f"{name},16.6667,1,1920,1080\n" for name in PHASES))

    def test_group_requires_frozen_checks(self):
        self.report.update(modules=MODULES, mode="group8", ruleset="m1", route_complete=True,
                           checks=dict.fromkeys(CHECKS, True), out_of_order_ticks=0, transients_remaining=0)
        self.assertEqual(len(CHECKS), 75)
        self.assertIn("75/75", self.check(False))
        self.report["checks"].pop("ice_break")
        self.report["checks"]["extra"] = True
        with self.assertRaisesRegex(ValueError, "75 项"):
            self.check(False)

    def test_interruption(self):
        with self.assertRaisesRegex(ValueError, "缺少总结"):
            verify(self.root, "player", True)

    def test_campaign_threshold_and_source(self):
        self.campaign()
        self.assertIn("60.00", self.check())
        for field, bad in (("environment", "editor"), ("reference_only", True),
                           ("world_modules", {}), ("milestones", []), ("farthest_flight_m", 4999)):
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.campaign()
                self.report[field] = bad
                self.check()

    def test_raw_samples_must_agree(self):
        self.campaign()
        original = self.frames.read_text()
        for bad in (original.replace(",1,", ",0,", 1), original.replace("1920", "1280", 1),
                    original.replace("16.6667", "20", 1), original.rsplit("\n", 2)[0]):
            with self.subTest(), self.assertRaises(ValueError):
                self.frames.write_text(bad)
                self.check()

    def test_every_phase_must_pass(self):
        self.campaign()
        self.report["phases"]["Rise"]["fps"] = 59.999
        with self.assertRaisesRegex(ValueError, "Rise"):
            self.check()
