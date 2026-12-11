"""核对合体性能独立进程的路线、焦点和逐帧原始记录。"""
from collections import Counter
import csv
import math


def verify_foreground(report):
    """核对包括开场、取证截帧和收尾的整轮焦点。"""
    if (report.get("focusStarted") is not True or report.get("focusFinished") is not True
            or report.get("focusLosses") != 0 or report.get("unfocusedRunFrames") != 0):
        raise ValueError("合体整轮失焦或缺少前台回执。")


def verify_performance(manifest, report, output, *, wall_timing_only=False):
    if not report.get("performanceOnly") or not report.get("standalonePlayer") or report["graphicsDevice"] != "Metal":
        raise ValueError("需要独立 Metal 性能进程的回执。")
    if any(output.glob("*.png")):
        raise ValueError("性能进程目录中出现截图。")
    walks = report["walks"]
    route_count = (8 + (4 if manifest.get("breakage") else 0)
                   + bool(manifest.get("forbiddenTransition")) + bool(manifest.get("starSeaTransition"))
                   + 2 * bool(manifest.get("cityGateTransition")))
    flight = report["flight"]
    if (len(walks) != route_count or report["activeBiomeCount"] != 8 or report["activeLandmarkCount"] != 15):
        raise ValueError("合体性能地图或步行路线不完整。")
    expected = {("walk", index): walk["timing"]["frames"] for index, walk in enumerate(walks, 1)}
    expected[("city-flight", 0)] = flight["cityTiming"]["frames"]
    expected[("cloud-flight", 0)] = flight["cloudTiming"]["frames"]
    counts = Counter()
    unfocused = 0
    longest = 0.0
    with (output / "route-frame-timing.csv").open(newline="") as stream:
        for sample in csv.DictReader(stream):
            if wall_timing_only and sample.get("timing_cpu_hz") != "0":
                raise ValueError("墙钟对照的引擎计数状态不符，请用新版 Player 复跑。")
            counts[(sample["section"], int(sample["route"]))] += 1
            elapsed = float(sample["wall_ms"])
            if not math.isfinite(elapsed) or elapsed < 0:
                raise ValueError("存在无效帧耗时。")
            longest = max(longest, elapsed)
            unfocused += sample["focused"] != "1"
    if counts != expected or any(frames <= 0 for frames in expected.values()):
        raise ValueError("步行或飞行逐帧记录不完整。")
    if unfocused:
        raise ValueError(f"性能复验有 {unfocused} 个失焦采样。")
    if longest > 900:
        raise ValueError(f"性能复验出现超过 900 毫秒的长帧，最长 {longest:.2f} 毫秒。")
    if report["status"] != "PASS" or not flight["pass"] or not all(walk["pass"] for walk in walks):
        raise ValueError("步行或飞行未通过合体性能门槛。")
