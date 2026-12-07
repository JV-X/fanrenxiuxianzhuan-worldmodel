"""检验血玉蜘蛛的三档蒙皮、足尖与可重读材质。"""

import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_rig import mesh_snapshot
from blender_s4_beasts import build_beast, validate_rig


def check_levels():
    previous = None
    for lod in range(3):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, mesh = build_beast("blood-jade-spider", lod, textured=True)
        evidence = validate_rig("blood-jade-spider", rig, mesh)
        points = mesh_snapshot(mesh).points
        feet = [bone.tail_local for bone in rig.data.bones if bone.name.startswith("Leg")
                and bone.name.endswith(".02")]

        assert len(rig.data.bones) == 29 and len(feet) == 8
        assert max(abs(point.z) for point in feet) < .015
        assert np.isclose(points[:, 2].min(), 0, atol=1e-6)
        assert np.ptp(points[:, 0]) > 4.4
        assert np.ptp(points[:, 1]) > 2.8
        assert evidence["unweighted_vertices"] == 0
        assert evidence["topology"]["status"] == "PASS"
        assert set(material.name for material in mesh.data.materials) == {
            "jade-shell", "jade-joint", "jade-claw", "jade-eye"
        }
        for material in mesh.data.materials:
            surface = material.node_tree.nodes.get("Principled BSDF")
            assert all(surface.inputs[channel].is_linked for channel in ("Base Color", "Normal", "Roughness"))
            assert not surface.inputs["Emission Color"].is_linked
        mesh.data.calc_loop_triangles()
        triangles = len(mesh.data.loop_triangles)
        assert previous is None or triangles < previous
        previous = triangles


if __name__ == "__main__":
    check_levels()
    print("血玉蜘蛛三档闭合、蒙皮、足尖和材质检查通过")
