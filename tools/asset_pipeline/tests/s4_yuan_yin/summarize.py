"""核对元瑶和银月两种形态的实拍、动作来源及关卡 B 数值。"""
import hashlib
import json
import os
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont


HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / ".git").exists())
CHARACTERS = json.loads((HERE / "characters.json").read_text())
BENCHMARK = ROOT / "assets/production/s0_benchmarks/unity-input"
PHASES = ("idle", "walk", "run", "jump", "wall", "sword-swing", "hit-reaction", "ragdoll")
KEYS = [(45, "走"), (84, "跑"), (100, "轻跳"), (109, "落地前"), (111, "落地后"), (148, "挡板"),
        (207, "掌击"), (230, "收势"), (285, "受击"), (310, "倒地中"), (345, "倒地后"), (359, "静止")]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_keyframes(folder, extension, hit):
    board = Image.new("RGB", (1200, 958), "#EFF2F3")
    draw = ImageDraw.Draw(board)
    font = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 18)
    keys = [(hit, "掌击命中") if hit is not None and phase == "掌击" else (frame, phase) for frame, phase in KEYS]
    for index, (frame, phase) in enumerate(keys):
        x = 12 + index % 3 * 398
        y = 12 + index // 3 * 235
        source = Image.open(folder / "frames" / f"{frame:04d}.{extension}").convert("RGB")
        board.paste(source.resize((382, 215), Image.Resampling.LANCZOS), (x, y))
        draw.text((x, y + 217), f"{phase} · {frame:03d}", fill="#233440", font=font)
    board.save(folder / "关键帧对照.jpg", quality=94, subsampling=0)


def summary(folder, baseline=False):
    player = json.loads((folder / "gameplay.json").read_text())
    character = player["character"]
    assert os.environ.get("S4_CHARACTER", character) == character, "回执角色与本次复跑不符。"
    approved = CHARACTERS[character]
    source = ROOT / "assets/production" / approved["folder"] / approved["source"]
    assert player["sourceSha256"] == sha(source) == approved["sha256"], "角色指纹不一致。"
    assert player["graphics"] == "Metal" and player["captured"] and not player["error"]
    frames = player["samples"]
    assert len(frames) == player["frames"] == 360
    assert player["clipHashes"] == [sha(BENCHMARK / "Motions" / f"{name}.fbx") for name in player["clipNames"]]
    palm = player["palm"]
    hit = palm["hitFrame"]
    attack_passed = (
        palm["sourceSha256"] == approved["sha256"]
        and palm["hits"] == 1 and palm["targetHp"] == 76 and palm["missHp"] == 100
        and palm["contactFrames"] > 1 and palm["missContacts"] == 0 and palm["tipTravelM"] >= .4
        and 0 <= hit < len(frames) and frames[hit]["action"] == "sword-swing" and not frames[hit]["cameraOccluded"]
    )

    extension = "jpg" if (folder / "frames/0000.jpg").exists() else "png"
    for index, row in enumerate(frames):
        assert row["frame"] == index and abs(row["seconds"] - index / 30) < .00001
        with Image.open(folder / "frames" / f"{index:04d}.{extension}") as shot:
            assert shot.size == (1280, 720)
            colors = shot.getcolors(32)
            assert colors is None or len(colors) > 6, f"第 {index} 帧接近纯色。"

    phases = {}
    for name in PHASES:
        rows = [row for row in frames if row["action"] == name]
        assert rows, name
        travel = sum(row["actualMoveM"] for row in rows)
        lowest = min(rows, key=lambda row: row["meshGroundM"])
        phases[name] = {
            "frames": len(rows),
            "grounded": sum(row["grounded"] for row in rows),
            "blocked": sum(row["blocked"] for row in rows),
            "distance_m": travel,
            "mean_speed_m_s": travel * 30 / len(rows),
            "minimum_sole_m": min(row["supportM"] for row in rows),
            "maximum_sole_m": max(row["supportM"] for row in rows),
            "minimum_mesh_m": min(row["meshGroundM"] for row in rows),
            "lowest_frame": lowest["frame"],
            "lowest_skin": lowest.get("lowestSkin"),
            "maximum_plant_drift_m": max(row["plantDriftM"] for row in rows),
            "maximum_gait_sole_lift_m": max(row.get("gaitSoleLiftM", 0) for row in rows),
            "visible_mesh_below_2_5_cm": sum(row["meshGroundM"] < -.025 for row in rows),
        }
    jump = [row for row in frames if row["action"] == "jump"]
    landing = next(row["frame"] for row in jump if row["grounded"])
    output = {
        "character": character,
        "camera_angle": player.get("cameraAngle", "rear-oblique"),
        "source_sha256": player["sourceSha256"],
        "clip_hashes": dict(zip(player["clipNames"], player["clipHashes"], strict=True)),
        "phases": phases,
        "palm": palm,
        "attack_passed": attack_passed,
        "maximum_attack_head_turn_degrees": max(row.get("headTurnDegrees", 0) for row in frames),
        "capture_wall_seconds": frames[-1]["elapsedWallSeconds"],
        "camera_occluded_frames": sum(row.get("cameraOccluded", False) for row in frames) if extension == "jpg" else None,
        "jump": {
            "thigh_before": max(row["thighBefore"] for row in jump),
            "thigh_after": max(row["thighAfter"] for row in jump),
            "knee_before": max(row["kneeBefore"] for row in jump),
            "knee_after": max(row["kneeAfter"] for row in jump),
            "air_frames": sum(row["airborne"] for row in jump),
            "landing_frame": landing,
            "landing_clearance_m": [frames[index]["supportM"] for index in range(landing - 1, landing + 2)],
        },
        "ragdoll": {
            "physics_steps_per_frame": player["fallSubsteps"],
            "bones": player["ragdollBones"],
            "fitted_shapes": player["fittedShapes"],
            "position_jump_m": player["handoffPositionM"],
            "rotation_jump_deg": player["handoffRotationDegrees"],
            "minimum_collider_m": min(row["ragdollGroundM"] for row in frames if row["ragdoll"]),
            "minimum_wall_clearance_m": min(row.get("wallDistanceM", 0) for row in frames if row["ragdoll"]),
        },
    }
    output["ground_check_passed"] = (phases["wall"]["blocked"] > 0 and output["jump"]["air_frames"] > 0
        and output["ragdoll"]["physics_steps_per_frame"] == 4
        and output["ragdoll"]["bones"] == output["ragdoll"]["fitted_shapes"] == 12
        and output["ragdoll"]["minimum_wall_clearance_m"] >= 1.0
        and output["maximum_attack_head_turn_degrees"] <= 48.01
        and all(phase["visible_mesh_below_2_5_cm"] == 0 for phase in phases.values())
        and all(phases[name]["minimum_sole_m"] >= -.025 for name in ("walk", "run"))
        and all(abs(phases[name]["mean_speed_m_s"] - speed) < .02 for name, speed in (("walk", 2.8), ("run", 5.5))))
    (folder / "summary.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    write_keyframes(folder, extension, hit if hit >= 0 else None)
    if not baseline:
        assert output["ground_check_passed"] and attack_passed, "动作数值未通过，详见 summary.json。"
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    summary(Path(sys.argv[1]).resolve(), baseline="--baseline" in sys.argv[2:])
