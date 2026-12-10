"""核对韩立实拍、动作来源和身体支撑数据。"""
import hashlib
import json
import os
from pathlib import Path
import sys

from PIL import Image, ImageDraw, ImageFont


HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / ".git").exists())
FORMAL = ROOT / "assets/production/s4_batch1_tiannan/han-li/formal"
WANG_CHAN = ROOT / "assets/production/s4_batch1_tiannan/character-boards/wang-chan/rig-painted-v3"
BENCHMARK = ROOT / "assets/production/s0_benchmarks/unity-input"
SWORD = ROOT / "assets/production/s4_common_kit/props/bamboo-cloud-swords-ep087/LOD0.glb"
ROUTE = ROOT / "assets/production/s4_common_kit/unity-landmarks-combined-gold-swarm-1080p/unity-report.json"
PHASES = ("idle", "walk", "run", "jump", "wall", "sword-swing", "hit-reaction", "ragdoll")
KEYS = [(45, "走"), (84, "跑"), (100, "轻跳"), (109, "落地前"), (111, "落地后"), (148, "挡板"),
        (207, "挥剑"), (230, "收势"), (285, "受击"), (310, "倒地中"), (345, "倒地后"), (359, "静止")]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_keyframes(folder, extension, hit, attack_label):
    board = Image.new("RGB", (1200, 958), "#EFF2F3")
    draw = ImageDraw.Draw(board)
    font = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 18)
    keys = [(hit, attack_label) if hit is not None and phase == "挥剑" else (frame, phase) for frame, phase in KEYS]
    for index, (frame, phase) in enumerate(keys):
        x = 12 + index % 3 * 398
        y = 12 + index // 3 * 235
        source = Image.open(folder / "frames" / f"{frame:04d}.{extension}").convert("RGB")
        board.paste(source.resize((382, 215), Image.Resampling.LANCZOS), (x, y))
        draw.text((x, y + 217), f"{phase} · {frame:03d}", fill="#233440", font=font)
    board.save(folder / "关键帧对照.jpg", quality=94, subsampling=0)


def summary(folder, require_attack=False):
    player = json.loads((folder / "gameplay.json").read_text())
    character = os.environ.get("S4_CHARACTER", "han-li")
    assert player.get("character", "han-li") == character, "回执角色与本次复跑不符。"
    route = json.loads(ROUTE.read_text())
    assert player["graphics"] == "Metal" and player["captured"] and not player["error"]
    frames = player["samples"]
    assert len(frames) == player["frames"] == 360
    assert player["clipHashes"] == [sha(BENCHMARK / "Motions" / f"{name}.fbx") for name in player["clipNames"]]
    sword = None
    palm = None
    hit = 207
    if character == "han-li":
        assert player["sourceSha256"] == sha(FORMAL / "lods/LOD0.glb") == route["hanLiDisplay"]["sha256"]
        assert route["hanLiMotion"]["pass"] and route["manualFlight"]["pass"] and route["flight"]["pass"]
        sword = player.get("sword")
        assert sword and sword["sourceSha256"] == sha(SWORD), "缺少与已验收青竹蜂云剑一致的武器指纹。"
        assert sword["hits"] == 1 and sword["targetHp"] == 76 and sword["missHp"] == 100, sword
        assert sword["contactFrames"] > 1 and sword["missContacts"] == 0, sword
        assert sword["maximumGripErrorM"] <= .005 and sword["tipTravelM"] >= .4, sword
        if require_attack or sword.get("gripVertices"):
            assert sword.get("gripVertices", 0) >= 500, "缺少韩立握拳形态的网格回执。"
        hit = sword["hitFrame"]
        assert frames[hit]["action"] == "sword-swing" and not frames[hit]["cameraOccluded"], sword
    elif character == "wang-chan":
        approved = json.loads((WANG_CHAN / "A-report.json").read_bytes())
        assert approved["asset_status"] == "PASS"
        assert player["sourceSha256"] == sha(WANG_CHAN / approved["asset"]) == approved["asset_sha256"]
        palm = player.get("palm")
        if require_attack or (palm and palm.get("sourceSha256")):
            assert palm, "缺少王蝉掌击回执。"
            assert palm["sourceSha256"] == player["clipHashes"][player["clipNames"].index("sword-swing")], palm
            assert palm["hits"] == 1 and palm["targetHp"] == 76 and palm["missHp"] == 100, palm
            assert palm["contactFrames"] > 1 and palm["missContacts"] == 0, palm
            assert palm["tipTravelM"] >= .4, palm
            hit = palm["hitFrame"]
            assert 0 <= hit < len(frames) and frames[hit]["action"] == "sword-swing", palm
            assert not frames[hit]["cameraOccluded"], palm
            assert .82 <= frames[hit]["clipSeconds"] <= 1.15, palm
    else:
        raise ValueError(f"未知复跑角色：{character}")

    extension = "jpg" if (folder / "frames/0000.jpg").exists() else "png"
    for index, row in enumerate(frames):
        assert row["frame"] == index and abs(row["seconds"] - index / 30) < .00001
        with Image.open(folder / "frames" / f"{index:04d}.{extension}") as shot:
            assert shot.size == (1280, 720)
            assert len(shot.getcolors(32)) > 6 if shot.getcolors(32) else True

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
        "sword": sword,
        "palm": palm,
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
        },
    }
    if character == "han-li":
        output["flight_reference"] = {"route_m": route["flight"]["cityMeters"],
                                      "waypoints": route["flight"]["completedCityWaypoints"],
                                      "actor_overlaps": route["flight"]["actorOverlaps"],
                                      "camera_overlaps": route["flight"]["cameraOverlaps"],
                                      "sword": route["manualFlight"]["sword"]}
    output["ground_check_passed"] = (phases["wall"]["blocked"] > 0 and output["jump"]["air_frames"] > 0
        and output["ragdoll"]["bones"] == output["ragdoll"]["fitted_shapes"] == 12
        and phases["ragdoll"]["visible_mesh_below_2_5_cm"] == 0
        and all(phases[name]["minimum_sole_m"] >= -.025 for name in ("walk", "run"))
        and all(abs(phases[name]["mean_speed_m_s"] - speed) < .02 for name, speed in (("walk", 2.8), ("run", 5.5))))
    (folder / "summary.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    write_keyframes(folder, extension, hit if sword or palm else None, "掌击命中" if palm else "挥剑命中")
    assert output["ground_check_passed"], "地面动作未通过，共同检查数据见 summary.json。"
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    summary(Path(sys.argv[1]).resolve(), require_attack="--require-attack" in sys.argv[2:])
