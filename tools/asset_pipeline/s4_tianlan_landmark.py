"""以独立玩家包已验的天澜候选，准备黄龙山内庭的可选交互。"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

TIANLAN_TEST = Path(__file__).resolve().parent / "tests/s4_tianlan"
sys.path.insert(0, str(TIANLAN_TEST))
from stage_player import inspect_candidate, require, sha256

SITE = "huanglong-defense"
SCOPE = "小说补做（第892–896章）。黄龙山内庭摆位、示意靶和命中规则为自由视角补全。"
POSITION = {
    "approach": [-1.75, .65, -12.6],
    "origin": [-4.6, .65, -15.2],
    "target": [-4.6, .65, -6.8],
    "shotEye": [2.8, 5.1, -11.8],
    "shotTarget": [-4.7, 2.45, -13.4],
}


def prepare_tianlan_avatar(root, imports):
    source = root / "assets/production/s4_batch3_mulan/beasts/tianlan-avatar"
    contract = inspect_candidate(source / "candidate")
    standalone = source / "tracked-player"
    inputs = (standalone / "player/inputs.json").read_bytes()
    receipt = json.loads((standalone / "audit/standalone-report.json").read_text(encoding="utf-8"))
    log = json.loads((standalone / "audit/log-check.json").read_text(encoding="utf-8"))
    require(receipt["passed"] and receipt["standalone"] and receipt["device"] == "Metal"
            and receipt["inputsSha256"] == hashlib.sha256(inputs).hexdigest()
            and log["passed"] and log["errors"] == []
            and receipt["levelsSha256"] == [row["sha256"] for row in contract["levels"]],
            "天澜地图需要独立玩家清单、三档验签及无运行异常的实机回执")
    require(len(receipt["casts"]) == 5 and len(receipt["drops"]) == 9
            and all(row["passed"] for row in receipt["casts"] + receipt["drops"]),
            "独立验收缺少天澜五施术或九落地")
    for lod, level in enumerate(contract["levels"]):
        model = f"tianlan-avatar-lod{lod}"
        path = imports / f"{model}.glb"
        shutil.copyfile(source / "candidate" / level["file"], path)
        require(sha256(path) == level["sha256"], f"{model} 地图导入与通过指纹不符")
        level["model"] = model
    contract.update({"site": SITE, "scope": SCOPE, "originalEpisodeEvidence": False,
                     "standaloneSha256": receipt["inputsSha256"],
                     **{key: dict(zip("xyz", values)) for key, values in POSITION.items()}})
    return contract


def verify_tianlan_avatar(contract, report, output):
    fields = ("farRejected", "elevatedRejected", "repeatedRejected", "wardIsolated",
              "reset", "ended", "missDidNotDamage", "physicalGround")
    require(report.get("pass") and all(report.get(field) for field in fields)
            and report.get("site") == contract["site"] == SITE
            and report.get("scope") == contract["scope"] == SCOPE
            and report.get("originalEpisodeEvidence") is False
            and report.get("standaloneSha256") == contract["standaloneSha256"]
            and report.get("approachMeters", 0) > .35, "黄龙山天澜地图触发、原阵隔离或复位未通过")
    rows = report.get("levels", [])
    require(len(rows) == 3 and [row["lod"] for row in rows] == [0, 1, 2], "天澜地图缺少三档实测")
    for level, expected in zip(rows, contract["levels"], strict=True):
        require(level["sha256"] == expected["sha256"] and level["triangles"] == expected["triangles"]
                and level["bones"] == 25 and level["hitCount"] == 1 and level["targetHealth"] == 74
                and level["hitBeforeWindow"] == 0 and 0 < level["hitMeters"] < 6
                and level["firePixels"] > 30 and level["beastPixels"] > 300
                and level["mistPixels"] > 30 and level["fireParticles"] > 0 and level["mistParticles"] > 0
                and level["erroneousPixels"] < 15 and level["mirage"] and level["lightningSuppressed"]
                and level["lightningRestored"] and level["pass"], f"天澜地图 LOD{level['lod']} 未通过")
        for phase in ("idle", "fire", "mist"):
            name = f"tianlan-map-lod{level['lod']}-{phase}.png"
            require((output / name).is_file(), f"缺少天澜地图同机位截图 {name}")
    log = (output / "unity-player.log").read_text(encoding="utf-8", errors="replace")
    require(not re.search(r"(?m)^\s*(?:[\w.]*Exception:|Error:|Assertion failed)", log),
            "黄龙山天澜地图播放器存在运行异常")
