"""暂存三份天澜 GLB，核对已验候选的骨骼、动作和施术时点。"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct

LEVELS = ("LOD0", "LOD1", "LOD2")
BONES = [f"Spine_{index:02}" for index in range(1, 25)] + ["Jaw"]
EVENTS = {
    "coil": {},
    "pursuit-bank": {"azure-aura": [1, 37]},
    "azure-fire": {"azure-fire": [14, 24]},
    "mist-roar": {
        "white-mist": [10, 24],
        "mist-decoy": [16, 36],
        "suppress-lightning-dodge-on-target": [39, 44],
    },
}
SCRIPTS = (
    "S0MoJiaoMotion.cs", "S0Ragdoll.cs", "S4BeastActor.cs", "S4BeastAura.cs",
    "S4BeastPhysics.cs", "S4BeastTrial.cs", "TianlanFittedColliders.cs", "TianlanPlayer.cs",
    "TianlanPlayerAudit.cs", "TianlanPlayerEffects.cs", "TianlanPlayerStage.shader",
)
CODE_INPUTS = (
    *(f"Assets/Scripts/{name}" for name in SCRIPTS),
    "Assets/Editor/TianlanPlayerBuild.cs",
    "Packages/manifest.json",
    "Packages/packages-lock.json",
    "ProjectSettings/ProjectVersion.txt",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def glb_timing(path):
    with path.open("rb") as stream:
        magic, version, length, size, chunk = struct.unpack("<4sIIII", stream.read(20))
        require((magic, version, length, chunk) == (b"glTF", 2, path.stat().st_size, 0x4E4F534A),
                f"{path.name} 的 GLB 头无效")
        document = json.loads(stream.read(size))
    accessors = document["accessors"]
    times = {}
    for action in document["animations"]:
        name = action["name"]
        require(name not in times, f"{path.name} 动作 {name} 重复")
        timing = [accessors[sampler["input"]] for sampler in action["samplers"]]
        require(timing, f"{path.name} 动作 {name} 缺少采样")
        times[name] = (min(row["min"][0] for row in timing), max(row["max"][0] for row in timing))
    require(times.keys() == EVENTS.keys(), f"{path.name} 的动作与天澜清单不符")
    return times


def inspect_candidate(candidate):
    report = json.loads((candidate / "candidate-report.json").read_text(encoding="utf-8"))
    require(report["source_label"] == "小说补做" and report["episode_holdout"] == [],
            "天澜须标记为小说补做且原片留验为空")
    require(report["reference_fps"] == 24
            and report["chain_bones"] + report["additional_bones"] == BONES
            and report["socket"]["parent"] == "Spine_24", "骨骼、口部挂点或时间基准不符")
    require(report["levels"].keys() == set(LEVELS) and report["clips"].keys() == EVENTS.keys(),
            "候选报告缺少档位或动作")
    levels = []
    reference_time = None
    for name in LEVELS:
        row = report["levels"][name]
        model = candidate / f"{name}.glb"
        require(row["file"] == model.name and sha256(model) == row["sha256"],
                f"{model.name} 与候选报告指纹不符")
        timing = glb_timing(model)
        if reference_time is not None:
            require(timing == reference_time, f"{model.name} 动作时间与其他档位不符")
        reference_time = timing
        levels.append({"name": name, "file": model.name, "sha256": row["sha256"], "triangles": row["triangles"]})
    high, middle, low = (row["triangles"] for row in levels)
    require(high > middle > low > 0, "三档面数须递减")

    moves = []
    for name, events in EVENTS.items():
        clip = report["clips"][name]
        start, end = reference_time[name]
        first_frame, last_frame = clip["curves"][0][0], clip["curves"][-1][0]
        require(math.isclose(start * 24, first_frame, abs_tol=1e-4)
                and math.isclose(end * 24, last_frame, abs_tol=1e-4), f"{name} 实际 GLB 首尾时点不符")
        documented = {cue["effect"]: cue["frames"] for cue in clip["events"]}
        require(len(clip["events"]) == len(events) and documented == events
                and all(first_frame <= a <= b <= last_frame for a, b in events.values()),
                f"{name} 施术窗口与已验清单不符")
        moves.append({"id": name, "label": clip["name"], "startSeconds": start, "endSeconds": end,
                      "events": clip["events"]})

    x, y, z = report["socket"]["rest_world_blender_xyz_m"]
    require(all(math.isfinite(value) for value in (x, y, z)), "口部坐标无效")
    return {"sourceLabel": report["source_label"], "levels": levels, "bones": BONES,
            "fps": 24, "moves": moves, "mouthInModel": dict(zip("xyz", (-x, z, -y)))}


def prepare(candidate, project):
    payload = inspect_candidate(candidate)
    payload["codeInputs"] = [{"path": item, "sha256": sha256(project / item)} for item in CODE_INPUTS]
    destination = project / "Assets/Tianlan"
    for row in payload["levels"]:
        source = candidate / row["file"]
        target = destination / row["file"]
        shutil.copyfile(source, target)
        require(sha256(target) == row["sha256"], f"{target.name} 在复制后指纹有变")
    (destination / "manifest.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    prepare(args.candidate, args.project)
