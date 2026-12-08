"""回归例覆盖玩家包总状态与实际记录不一致时的拒收。"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest

from run_player_audit import FAILURE, SETTLED_ACTIONS, check_report
from stage_player import EVENTS, LEVELS


class PlayerContractTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        fingerprints = [str(index) * 64 for index in range(3)]
        self.inputs = json.dumps({
            "sourceLabel": "小说补做",
            "levels": [{"name": level, "sha256": digest} for level, digest in zip(LEVELS, fingerprints)],
        }).encode("utf-8")
        self.casts = []
        for action, effects in EVENTS.items():
            for effect, (begin, end) in effects.items():
                filename = f"cast-{effect}.png"
                self.casts.append({
                    "action": action, "effect": effect, "begins": begin, "ends": end, "passed": True,
                    "inactiveBefore": True, "activeAtStart": True, "activeAtEnd": True, "inactiveAfter": True,
                    "effectVisible": True, "magenta": 0, "changedPixels": 70, "screenshot": filename,
                })
                self.write_picture(filename)
        self.drops = [{
            "level": level, "action": action, "passed": True, "bodies": 25, "joints": 24, "shapes": 46,
            "stableSteps": 36, "poseJumpM": 0, "poseJumpDegrees": 0, "rootDropM": 1.95, "minimumSkinM": -.02,
        } for level in LEVELS for action in SETTLED_ACTIONS]
        for action in SETTLED_ACTIONS:
            self.write_picture(f"settled-{action}.png")
        self.report = {
            "passed": True, "standalone": True, "device": "Metal", "source": "小说补做",
            "inputsSha256": hashlib.sha256(self.inputs).hexdigest(), "levelsSha256": fingerprints,
            "casts": self.casts, "drops": self.drops,
            "switchesDisplayWhileFalling": True, "resetAfterDrop": True,
        }

    def write_picture(self, name, width=1280, height=720):
        # 验收只读取 PNG 头和尺寸，实机生成的像素证据另由玩家验收计算。
        header = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
        (self.output / name).write_bytes(header + struct.pack(">II", width, height) + b"\x08\x02\x00\x00\x00")

    def test_accepts_matching_receipt(self):
        check_report(self.report, self.inputs, self.output)

    def test_rejects_false_pass_receipts(self):
        changes = [
            ("被换过的构建", lambda report: report.update(inputsSha256="x" * 64)),
            ("被换过的三档素材", lambda report: report["levelsSha256"].reverse()),
            ("施术窗口错一帧", lambda report: report["casts"][0].update(begins=2)),
            ("时间正确但未看见效果", lambda report: report["casts"][0].update(changedPixels=0)),
            ("物理组合重复", lambda report: report["drops"].__setitem__(0, report["drops"][1])),
            ("碰撞提早托离地面", lambda report: report["drops"][0].update(minimumSkinM=.098)),
            ("释放后换档失效", lambda report: report.update(switchesDisplayWhileFalling=False)),
        ]
        for label, change in changes:
            with self.subTest(label=label):
                modified = deepcopy(self.report)
                change(modified)
                self.assertTrue(modified["passed"])
                with self.assertRaises(ValueError):
                    check_report(modified, self.inputs, self.output)

    def test_rejects_incorrect_render_size(self):
        self.write_picture("cast-azure-fire.png", width=1920, height=1080)
        with self.assertRaisesRegex(ValueError, "不是 1280×720"):
            check_report(self.report, self.inputs, self.output)

    def test_shutdown_log_errors_are_failures(self):
        previous_pass_log = "天澜独立程序写出通过回执。\nNullReferenceException: 示意靶已销毁\n"
        self.assertEqual(FAILURE.findall(previous_pass_log), ["NullReferenceException: 示意靶已销毁"])
        self.assertFalse(FAILURE.findall("Initializing Metal device caps: Apple M1 Max\n"))


if __name__ == "__main__":
    unittest.main()
