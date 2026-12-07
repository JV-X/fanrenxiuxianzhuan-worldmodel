"""验证小体啼魂兽三档形体、骨链、肢体和尾部关键动作。"""

import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_rig import mesh_snapshot
from blender_s4_crying_soul import MOVES, build_soul_beast, pose_beast, validate_pose


def test_levels():
    counts = []
    for lod in range(3):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, body = build_soul_beast(lod)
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


if __name__ == "__main__":
    test_levels()
    print("小体啼魂兽三档闭合、贴地、抬手及摆尾测试通过")
