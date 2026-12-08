import hashlib
import json
from pathlib import Path


def prepare_gold_swarm(source, imports):
    proof = source / "unity-runtime-dust"
    contract = json.loads((source / "swarm.unity.json").read_text())
    inputs = (proof / "inputs.json").read_bytes()
    levels = json.loads(inputs)["levels"]
    receipt = json.loads((proof / "player-result.json").read_text())
    names = {"gather", "dash"}
    if (contract["source_record"] != "gold-insect-swarm-shape-ep105"
            or len(contract["clips"]) != 2 or {clip["name"] for clip in contract["clips"]} != names
            or any(clip["durationSeconds"] != 4 or clip["loop"] is not True for clip in contract["clips"])
            or receipt["passed"] is not True or receipt["standalone"] is not True or receipt["graphics"] != "Metal"
            or receipt["inputsSha256"] != hashlib.sha256(inputs).hexdigest()
            or len(levels) != 3 or len(contract["levels"]) != 3 or len(receipt["levels"]) != 3):
        raise ValueError("第 105 集噬金虫缺少同输入的独立 Metal 三档验收。")

    files = []
    rows = zip(levels, contract["levels"], receipt["levels"], (54, 36, 18), strict=True)
    for lod, (level, expected, checked, count) in enumerate(rows):
        name = f"Swarm_LOD{lod}.glb"
        model = (source / name).read_bytes()
        sha = hashlib.sha256(model).hexdigest()
        if (expected["swarmFile"], expected["agentCount"], expected["swarmSha256"]) != (name, count, sha):
            raise ValueError(f"噬金虫 LOD{lod} GLB 与原交付指纹不符。")
        for row in (level, checked):
            if ((row["lod"], row["count"], row["sha256"]) != (lod, count, sha)
                    or len(row["motions"]) != 2 or {motion["name"] for motion in row["motions"]} != names):
                raise ValueError(f"噬金虫 LOD{lod} 的两段已验原动作或指纹不符。")
        if any(len(motion["agents"]) != count for motion in level["motions"]):
            raise ValueError(f"噬金虫 LOD{lod} 缺少完整原动作采样。")
        level["motions"].sort(key=lambda motion: motion["name"] != "gather")
        destination = imports / f"gold-swarm-lod{lod}.glb"
        level["path"] = (Path("Assets/S4LandmarksGenerated/Imports") / destination.name).as_posix()
        files.append((destination, model))

    for destination, model in files:
        destination.write_bytes(model)
    return {"sourceRecord": contract["source_record"], "levels": levels, "site": "ice-fire-trial",
            "scope": "自由视角补全。第 103 集冰火道石庭作试玩地点，第 105 集原片支持虫群动作与火岩背景。"}
