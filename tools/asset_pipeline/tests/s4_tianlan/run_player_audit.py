"""运行已构建的天澜独立程序并验证输入指纹、运行自查、截图及退出日志。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

from stage_player import EVENTS, LEVELS, require

FAILURE = re.compile(r"^\s*(?:[\w.]*Exception:.*|Error:.*|Assertion failed.*)$", re.MULTILINE)
SETTLED_ACTIONS = ("pursuit-bank", "coil", "azure-fire")


def check_png(path):
    require(path.is_file() and path.stat().st_size > 24, f"缺少当次截图：{path.name}")
    with path.open("rb") as stream:
        signature = stream.read(16)
        width, height = struct.unpack(">II", stream.read(8))
    require(signature == b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR" and (width, height) == (1280, 720),
            f"{path.name} 不是 1280×720 的 PNG")


def check_report(report, inputs, output):
    manifest = json.loads(inputs)
    require(report["passed"] and report["standalone"] and report["device"] == "Metal"
            and report["source"] == manifest["sourceLabel"] == "小说补做",
            "独立 Metal 运行未通过")
    require(report["inputsSha256"] == hashlib.sha256(inputs).hexdigest()
            and report["levelsSha256"] == [row["sha256"] for row in manifest["levels"]],
            "运行程序与构建输入指纹不符")
    expected_cues = {(action, effect): frames for action, effects in EVENTS.items() for effect, frames in effects.items()}
    casts = report["casts"]
    require(len(casts) == len(expected_cues)
            and {(row["action"], row["effect"]): [row["begins"], row["ends"]] for row in casts} == expected_cues,
            "运行报告的施术动作或时点不符")
    for row in casts:
        effect = row["effect"]
        minimum_pixels = 8 if effect == "suppress-lightning-dodge-on-target" else 30
        require(all(row[key] for key in ("passed", "inactiveBefore", "activeAtStart", "activeAtEnd", "inactiveAfter",
                                         "effectVisible"))
                and row["magenta"] < 15 and row["changedPixels"] > minimum_pixels,
                f"{effect} 时窗或效果画面未通过")
        filename = f"cast-{effect}.png"
        require(row["screenshot"] == filename, f"{effect} 截图名不符")
        check_png(output / filename)
    drops = report["drops"]
    expected_drops = {(level, action) for level in LEVELS for action in SETTLED_ACTIONS}
    require(len(drops) == len(expected_drops) and {(row["level"], row["action"]) for row in drops} == expected_drops,
            "运行报告未覆盖九种物理组合")
    for row in drops:
        require(row["passed"] and [row["bodies"], row["joints"], row["shapes"], row["stableSteps"]] == [25, 24, 46, 36]
                and row["poseJumpM"] < .001 and row["poseJumpDegrees"] < .05 and row["rootDropM"] > .65
                and -.10 <= row["minimumSkinM"] <= .085,
                f"{row['level']} {row['action']} 物理验证未通过")
    for action in SETTLED_ACTIONS:
        check_png(output / f"settled-{action}.png")
    require(report["switchesDisplayWhileFalling"] and report["resetAfterDrop"], "落地中换档或重置交互未通过")


def run(package, output):
    output.mkdir(exist_ok=True)
    inputs = (package / "inputs.json").read_bytes()
    report_path = output / "standalone-report.json"
    log_path = output / "player.log"
    log_receipt = output / "log-check.json"
    old_images = [
        *(f"cast-{effect}.png" for cues in EVENTS.values() for effect in cues),
        *(f"settled-{action}.png" for action in SETTLED_ACTIONS),
    ]
    for path in (report_path, log_path, log_receipt, *(output / name for name in old_images)):
        path.unlink(missing_ok=True)
    binary = package / "TianlanAvatar.app/Contents/MacOS/TianlanAvatar"
    task = subprocess.run([str(binary), "-screen-fullscreen", "0", "-screen-width", "1280",
                           "-screen-height", "720", "-logFile", str(log_path),
                           "-s4TianlanPlayerAudit", str(output)], timeout=100)
    require(log_path.is_file(), f"未生成程序日志：{log_path}")
    failures = FAILURE.findall(log_path.read_text(encoding="utf-8", errors="replace"))
    log_receipt.write_text(json.dumps({"passed": not failures, "errors": failures},
                                     ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    require(task.returncode == 0 and not failures, f"玩家包退出异常或日志含错误：{log_path}")
    require(report_path.is_file(), f"未生成运行回执：{report_path}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    check_report(report, inputs, output)
    print(f"天澜独立玩家包通过：{report_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        run(args.package, args.output)
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired) as error:
        raise SystemExit(str(error)) from error
