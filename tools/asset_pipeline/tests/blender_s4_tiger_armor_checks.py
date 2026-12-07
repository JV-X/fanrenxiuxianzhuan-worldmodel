"""虎形傀儡新增装甲的闭合、绑骨、活动及背部轮廓测试。"""

import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_rig import mesh_snapshot
from blender_s4_beasts import build_beast, load_pose, validate_rig


def test_armor_levels():
    for lod in range(3):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, mesh = build_beast("tiger-puppet", lod, tiger_armor=True)
        assert len(rig.data.bones) == 19
        assert len([bone for bone in rig.data.bones if bone.parent is None]) == 1
        assert validate_rig("tiger-puppet", rig, mesh)["topology"]["status"] == "PASS"
        rest = mesh_snapshot(mesh).points
        load_pose(rig, "前扑")
        pounce = mesh_snapshot(mesh).points
        parts = mesh["armor_spans"]
        targets = {"Forehead": "Head", "EyeRim.L": "Head", "EyeRim.R": "Head",
                   "JawPlate.L": "Jaw", "JawPlate.R": "Jaw", "BackPlate.L": "Trunk", "BackPlate.R": "Trunk"}
        for part, attachment in targets.items():
            start, stop = parts[part]["vertices"]
            expected_group = mesh.vertex_groups[attachment].index
            assert all(len(vertex.groups) == 1 and vertex.groups[0].group == expected_group
                       for vertex in mesh.data.vertices[start:stop]), part
            if attachment == "Trunk":
                assert not np.any(np.linalg.norm(pounce[start:stop] - rest[start:stop], axis=1) > 1e-5), part
                assert np.max(rest[start:stop, 2]) > 2.8, part
            else:
                assert np.min(np.linalg.norm(pounce[start:stop] - rest[start:stop], axis=1)) > .04, part


if __name__ == "__main__":
    test_armor_levels()
    print("三档额甲、眼缘、下颌与背片闭合、挂骨及前扑检查通过")
