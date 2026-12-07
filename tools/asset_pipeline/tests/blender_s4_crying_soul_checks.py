"""验证小体啼魂兽三档形体、骨链、肢体和尾部关键动作。"""

from pathlib import Path
import hashlib
import json
import struct
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_rig import mesh_snapshot
from blender_s4_crying_soul import MOVES, build_soul_beast, pose_beast, validate_pose


def test_levels(*, refined=False):
    counts = []
    for lod in range(3):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, body = build_soul_beast(lod, refined=refined)
        result = validate_pose(rig, body)
        vertex_groups = {group.name: group.index for group in body.vertex_groups}
        bones = rig.data.bones
        assert {"Head", "Chest", "Hand.L", "Hand.R", "Toe.L", "Toe.R", "Tail.05", "TailTuft"} <= set(bones.keys())
        assert bones["TailTuft"].parent.name == "Tail.05"
        assert result["topology"]["status"] == "PASS" and abs(result["minimum_height_m"]) < 1e-5
        counts.append(result["topology"]["source_triangles"])
        assert set(result["poses"]) == set(MOVES)
        rest = mesh_snapshot(body).points
        for action, group in (("look-and-guard", "Hand.R"), ("tail-sweep", "TailTuft")):
            pose_beast(rig, action)
            posed = mesh_snapshot(body).points
            vertices = [v.index for v in body.data.vertices if any(w.group == vertex_groups[group] for w in v.groups)]
            assert len(vertices) >= 8
            assert np.linalg.norm(posed[vertices] - rest[vertices], axis=1).max() > .035
            pose_beast(rig)
        assert all(pose["split_seam_vertices"] == 0 for pose in result["poses"].values())
    assert counts[0] > counts[1] > counts[2] > 500


def test_refined_eye_profile():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _, body = build_soul_beast(0, textured=True, refined=True)
    iris = body.data.materials.find("iris")
    indices = {index for polygon in body.data.polygons if polygon.material_index == iris for index in polygon.vertices}
    for side in (-1, 1):
        eye = np.array([vertex.co[:] for index in indices if (vertex := body.data.vertices[index]).co.x * side > 0])
        width, _, height = np.ptp(eye, axis=0)
        assert height / width < .79, "独立金瞳的正面轮廓仍接近旧版圆形"


def glb_motion(path):
    data = path.read_bytes()
    json_length, chunk = struct.unpack_from("<I4s", data, 12)
    assert chunk == b"JSON"
    document = json.loads(data[20:20 + json_length])
    binary_start = 28 + json_length
    skin = document["skins"][0]
    nodes = document["nodes"]

    def samples(index, components):
        accessor = document["accessors"][index]
        view = document["bufferViews"][accessor["bufferView"]]
        assert accessor["componentType"] == 5126 and not accessor.get("sparse")
        width = components * 4
        start = binary_start + view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        stride = view.get("byteStride", width)
        return b"".join(data[start + i * stride:start + i * stride + width] for i in range(accessor["count"]))

    labels = {index: node["name"] for index, node in enumerate(nodes)}
    joints = [
        (labels[index], [labels[i] for i in nodes[index].get("children", [])],
         {key: nodes[index][key] for key in ("translation", "rotation", "scale", "matrix") if key in nodes[index]})
        for index in skin["joints"]
    ]
    clips = {}
    for clip in document["animations"]:
        channels = {}
        for channel in clip["channels"]:
            target = channel["target"]
            sampler = clip["samplers"][channel["sampler"]]
            route = target["path"]
            channels[labels[target["node"]], route] = (
                sampler.get("interpolation", "LINEAR"), samples(sampler["input"], 1),
                samples(sampler["output"], 4 if route == "rotation" else 3),
            )
        clips[clip["name"]] = channels
    return hashlib.sha256(data).hexdigest(), joints, samples(skin["inverseBindMatrices"], 16), clips


def test_exported_motion(baseline, candidate):
    report = {}
    for lod in range(3):
        level = f"LOD{lod}"
        before, after = (glb_motion(directory / f"{level}.glb") for directory in (baseline, candidate))
        assert len(after[1]) == 23 and before[1:] == after[1:], f"{level} 的骨位、逆绑定矩阵或动画已变"
        assert before[0] != after[0], f"{level} 候选与旧模型的文件指纹相同"
        report[level] = {"旧模型": before[0], "候选模型": after[0], "相同骨骼数": len(after[1]),
                         "逆绑定矩阵逐字节相同": True,
                         "逐通道相同的动作": {clip: len(channels) for clip, channels in after[3].items()}}
    (candidate / "rig-comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("三档 GLB 的骨位、逆绑定矩阵和双动作关键帧逐项相同")


if __name__ == "__main__":
    test_levels()
    test_refined_eye_profile()
    test_levels(refined=True)
    print("小体啼魂兽三档闭合、贴地、抬手及摆尾测试通过")
    if "--" in sys.argv:
        baseline, candidate = map(Path, sys.argv[sys.argv.index("--") + 1:])
        test_exported_motion(baseline, candidate)
