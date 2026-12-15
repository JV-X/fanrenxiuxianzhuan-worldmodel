"""复核 Unity 双端回执与原始采样，缺失或中断的场次单列。"""

import argparse
import csv
import json
import math
from pathlib import Path

MODULES = {key: f"m2-{key.lower()}" for key in "GABCDT"}
PHASES = set("""
Road CaveApproach FrontApproach FrontBattle Rise Distance RefuelApproach SwordApproach
PortApproach XutianApproach GateApproach CoreApproach
""".split())
CHECKS = {f"route_{i:02d}" for i in range(1, 49)} | set("""
frozen_seed ice_break walk_speed run_speed jump_and_land crouch_stance ice_brake_drift
shallow_water deep_water_swimming crate_pickup_25kg carried_speed crate_throw rock_pickup_refused
hover flight_55mps flight_collision_clearance flight_landing ordinary_rain_no_lightning
storm_and_lightning fire_flow_ignites water_steam_and_extinguish actually_in_shelter
sheltered_vs_exposed_wind smoke_wind_reversed wood_dry_wet_hot_burnt_extinguished
water_ripple_condition world_transients_expired
""".split())


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def verify_frames(path, phases):
    require(phases.keys() == PHASES, "十二个路段不完整")
    counts = dict.fromkeys(PHASES, 0)
    totals = dict.fromkeys(PHASES, 0.0)
    with path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            phase = row["phase"]
            require(row["focused"] == "1", f"{phase} 出现失焦帧")
            require((row["width"], row["height"]) == ("1920", "1080"), f"{phase} 分辨率异常")
            ms = float(row["frame_ms"])
            require(math.isfinite(ms) and ms > 0, f"{phase} 帧时间异常")
            counts[phase] += 1
            totals[phase] += ms
    for phase, data in phases.items():
        require(counts[phase] == data["frames"] > 0, f"{phase} 帧数与回执不符")
        fps = data["fps"]
        require(math.isfinite(fps) and fps >= 60, f"{phase} 平均帧率不足 60")
        # Unity 的 CSV 将毫秒值四舍五入至小数点后四位，阈值用未舍入的回执值。
        require(abs(totals[phase] / counts[phase] - 1000 / fps) <= 0.000051,
                f"{phase} 平均帧时间与回执不符")
    return min(data["fps"] for data in phases.values())


def verify(folder, environment, campaign):
    path = folder / "summary.json"
    require(path.is_file(), "缺少总结，请检查是否中断或仍在运行")
    report = json.loads(path.read_bytes())
    require(report["environment"] == environment, "实机端不符")
    require(report["passed"] is True, report.get("error") or "该场未通过")
    require(report["error"] is None and report["errors"] == report["invalid_model_collisions"] == 0,
            "游戏错误或碰撞异常")
    require((report["width"], report["height"]) == (1920, 1080), "分辨率异常")
    require(report["world_modules" if campaign else "modules"] == MODULES, "未加载六簇")
    if not campaign:
        require(report["mode"] == "group8" and report["ruleset"] == "m1"
                and report["route_complete"] is True, "第八组路线未完成")
        require(report["checks"].keys() == CHECKS and all(v is True for v in report["checks"].values()),
                "第八组 75 项缺失或失败")
        require(report["out_of_order_ticks"] == report["transients_remaining"] == 0, "乱序或瞬态残留")
        return "第八组 75/75"
    require(report["reference_only"] is False and report["phase"] == "Finished"
            and report["functional_passed"] is True and report["performance_passed"] is True,
            "须使用正式权重完成剧情和性能验收")
    require(report["focus_loss_frames"] == report["frames_at_wrong_resolution"] == 0, "焦点或分辨率异常")
    require(report["elemental_spells"] == 5 and math.isfinite(report["farthest_flight_m"])
            and report["farthest_flight_m"] >= 5000, "五行或飞行距离不足")
    require(report["milestones"][-4:] == ["真实取得唯一虚天鼎", "保存真实世界",
            "真实存读档恢复世界", "读档后唯一虚天鼎仍归玩家"], "取鼎与存读档证据缺失")
    minimum = verify_frames(folder / "frames.csv", report["phases"])
    return f"十二段最低平均 {minimum:.2f} FPS"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path("assets/qa/s5"))
    args = parser.parse_args()
    failed = False
    for environment in ("player", "editor"):
        for name in ("m1-group8", "m2-campaign"):
            folder = args.root / f"official-{environment}" / name
            try:
                result = verify(folder, environment, name == "m2-campaign")
            except (OSError, ValueError, KeyError, TypeError, AttributeError, csv.Error) as exc:
                result = f"未通过，{exc}"
                failed = True
            print(folder, result)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
