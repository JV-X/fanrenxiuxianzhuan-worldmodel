"""校验 S4 四类非人形模型，并把已验收的 S0 墨蛟归入 Unity 输入目录。"""

import argparse
import itertools
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, glb_document
from blender_s4_beasts import ARCHETYPES


S0 = Path("assets/production/s0_benchmarks")
LEVELS = ("LOD0", "LOD1", "LOD2")
DRAGON_MOTIONS = {"coil": "盘身", "head-up-tail-sweep": "抬头摆尾"}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def checked_file(path, expected_sha256):
    if file_sha256(path) != expected_sha256:
        raise ValueError(f"文件与备案指纹不符：{path}")


def check_skin(path, bones, clips, *, chain=False):
    doc = glb_document(path)
    skins = doc.get("skins", [])
    if len(skins) != 1:
        raise ValueError(f"GLB 须含一个蒙皮：{path}")
    nodes = doc["nodes"]
    joints = {nodes[i]["name"]: i for i in skins[0]["joints"]}
    if set(joints) != set(bones) or len(joints) != len(skins[0]["joints"]):
        raise ValueError(f"GLB 蒙皮与骨骼清单不符：{path}")
    if chain and any(joints[child] not in nodes[joints[parent]].get("children", [])
                     for parent, child in itertools.pairwise(bones)):
        raise ValueError(f"墨蛟骨链中断或顺序不符：{path}")
    if sorted(clip["name"] for clip in doc.get("animations", [])) != sorted(clips):
        raise ValueError(f"GLB 动画与清单不符：{path}")


def level_inputs(directory, kind, rows, bones, clips, *, chain=False):
    items = []
    for name in LEVELS:
        row = rows[name]
        if row["file"] != f"{name}.glb":
            raise ValueError(f"{kind} 的模型档位与文件名不符：{name}")
        model = directory / row["file"]
        checked_file(model, row["sha256"])
        check_skin(model, bones, clips, chain=chain)
        items.append({"name": name, "file": f"{kind}/{row['file']}",
                      "sha256": row["sha256"], "triangles": row["triangles"]})
    if not items[0]["triangles"] > items[1]["triangles"] > items[2]["triangles"] > 0:
        raise ValueError(f"{kind} 三档面数应逐档递减")
    return items


def clip_entries(names):
    return [{"id": name, "label": label} for name, label in names.items()]


def prototype_input(root, kind):
    path = root / kind / "rig_prototype_report.json"
    report = read_json(path)
    if report["kind"] != kind or report["source_record"] != ARCHETYPES[kind]["record"]:
        raise ValueError(f"模型原型报告不符：{path}")
    bones = list(report["bones_blender_xyz_m"])
    clips = report["animations"]
    if list(clips.values()) != list(ARCHETYPES[kind]["moves"]):
        raise ValueError(f"模型原型动作报告不符：{path}")
    levels = level_inputs(path.parent, kind, report["levels"], bones, clips)
    return {"id": kind, "display_name": report["display_name"], "source_record": report["source_record"],
            "quality_scope": report["quality_scope"], "bones": bones,
            "model": {key: levels[0][key] for key in ("file", "sha256", "triangles")}, "levels": levels,
            "motions": {"source": "embedded_glb", "clips": clip_entries(clips)}}


def archived_dragon_input(repo):
    s0 = repo / S0
    approved = s0 / "unity-input"
    final = s0 / "unity-s0-final"
    review = s0 / "tripo_professional/mo-jiao-material/exact-b-review"
    model, motion = approved / "MoJiao.glb", approved / "MoJiao.motion.json"
    sources = {row["slot"]: row["sha256"] for row in read_json(final / "inputs.json")["sources"]}
    fingerprint = sources["MoJiao"]
    checked_file(model, fingerprint)
    checked_file(motion, sources["MoJiao/motion"])
    contract = read_json(motion)
    chain = contract["chain_bones"]
    if (contract["model_sha256"] != fingerprint or chain != [f"Spine_{i:02}" for i in range(1, 25)]
            or contract["anchor_bone"] != chain[len(chain) // 2]
            or [pose["name"] for pose in contract["poses"]] != list(DRAGON_MOTIONS)):
        raise ValueError("S0 墨蛟动作清单与原实机模型不符")
    check_skin(model, chain, (), chain=True)

    gate_a_path, gate_b_path = review / "candidate-qc-report.json", review / "local-skin-b/rig_report.json"
    lod_path, unity_path = review / "qc_lod_report.json", final / "unity-report.json"
    gate_a, gate_b = read_json(gate_a_path), read_json(gate_b_path)
    lod, unity = read_json(lod_path), read_json(unity_path)
    if any(row["asset_sha256"] != fingerprint or row["asset_status"] != "PASS" for row in (gate_a, lod)):
        raise ValueError("S0 墨蛟关卡 A 报告与原实机模型不符")
    if (gate_b["motion_manifest"]["model_sha256"] != fingerprint or gate_b["bone_count"] != len(chain)
            or gate_b["status"] not in ("PASS", "NEEDS_VISUAL_REVIEW")
            or set(gate_b["poses"]) != set(DRAGON_MOTIONS)):
        raise ValueError("S0 墨蛟关卡 B 报告与原实机模型不符")
    if unity["moJiaoMotion"]["modelSha256"] != fingerprint or unity["automatedStatus"] != "PASS":
        raise ValueError("S0 墨蛟 Unity 报告与原实机模型不符")
    if any(lod["lods"][name]["status"] != "PASS" for name in LEVELS):
        raise ValueError("S0 墨蛟有未通过机检的模型档位")
    levels = level_inputs(review / "lods", "mo-jiao", lod["lods"], chain, (), chain=True)

    catalog_path = repo / "assets/catalog/s0_pilot/whitelist_ep001_017.json"
    record = next(item for item in read_json(catalog_path)["assets"] if item["asset_id"] == "ep014-mo-jiao")
    frames = record["evidence_layers"]["原片实证"]["frames"]
    holdout = record["holdout"]["frames"]
    for frame in (*frames, *holdout):
        checked_file(repo / frame["file"], frame["sha256"])

    asset = {
        "id": "mo-jiao", "display_name": "墨蛟", "source_record": record["asset_id"],
        "quality_scope": "复用 S0 结项原型及独立留验；下列 Blender 与 Unity 报告均为 S0 归档。",
        "bones": chain, "anchor_bone": contract["anchor_bone"],
        "model": {"file": f"mo-jiao/{model.name}", "sha256": fingerprint, "triangles": levels[0]["triangles"]},
        "levels": levels,
        "motions": {"source": "s0_pose_contract", "file": f"mo-jiao/{motion.name}",
                    "sha256": sources["MoJiao/motion"], "clips": clip_entries(DRAGON_MOTIONS)},
        "s0_evidence": {
            "episode": record["episode"], "reference_frames": frames, "holdout_frames": holdout,
            "gate_a_status": gate_a["asset_status"], "gate_a_report": str(gate_a_path.relative_to(repo)),
            "gate_b_status": gate_b["status"], "gate_b_report": str(gate_b_path.relative_to(repo)),
            "lod_report": str(lod_path.relative_to(repo)), "unity_status": unity["automatedStatus"],
            "unity_report": str(unity_path.relative_to(repo)),
            "unity_input_report": str((final / "inputs.json").relative_to(repo)),
            "manual_acceptance": "docs/plans/S0-结项与验收汇总.md",
        },
    }
    copies = [(model, asset["model"]), (motion, asset["motions"])]
    copies.extend((review / "lods" / f"{entry['name']}.glb", entry) for entry in levels)
    return asset, copies


def prepare_unity_inputs(repo, root):
    dragon, copies = archived_dragon_input(repo)
    assets = [dragon, *(prototype_input(root, kind) for kind in ARCHETYPES)]
    manifest = root / "unity_inputs.json"
    with tempfile.TemporaryDirectory(prefix=".beast-inputs-", dir=root) as temporary:
        staging = Path(temporary)
        for source, entry in copies:
            staged = staging / source.name
            shutil.copyfile(source, staged)
            checked_file(staged, entry["sha256"])
        staged_manifest = staging / manifest.name
        staged_manifest.write_text(json.dumps({"schema": 1, "assets": assets}, ensure_ascii=False, indent=2) + "\n",
                                   encoding="utf-8")
        (root / "mo-jiao").mkdir(exist_ok=True)
        for source, entry in copies:
            (staging / source.name).replace(root / entry["file"])
        staged_manifest.replace(manifest)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("beast_dir", type=Path, help="已有三类 S4 原型的目录，墨蛟和输入清单写到这里")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    print(prepare_unity_inputs(Path(__file__).resolve().parents[2], args.beast_dir.resolve()))


if __name__ == "__main__":
    main()
