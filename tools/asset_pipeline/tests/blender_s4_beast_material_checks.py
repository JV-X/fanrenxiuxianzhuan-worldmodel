"""验证纹理版不改变闭合分件、骨架和活动能力。"""

import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_qc import glb_document, pbr_check
from blender_s4_beasts import ARCHETYPES, add_animations, build_beast, validate_rig
from blender_rig import select_active


def rig_signature(rig, mesh):
    bones = [(bone.name, bone.parent.name if bone.parent else None, tuple(bone.head_local), tuple(bone.tail_local))
             for bone in rig.data.bones]
    geometry = tuple(tuple(vertex.co) for vertex in mesh.data.vertices)
    faces = tuple(tuple(face.vertices) for face in mesh.data.polygons)
    weights = tuple(tuple((mesh.vertex_groups[group.group].name, group.weight) for group in vertex.groups)
                    for vertex in mesh.data.vertices)
    return bones, geometry, faces, weights


def test_material_export(kind):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    baseline = rig_signature(*build_beast(kind, 2))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig, mesh = build_beast(kind, 2, textured=True)
    assert rig_signature(rig, mesh) == baseline
    uv = mesh.data.uv_layers.active
    for face in mesh.data.polygons:
        coords = np.array([tuple(uv.uv[index].vector) for index in face.loop_indices])
        u, v = coords[:, 0], coords[:, 1]
        area = abs(u @ np.roll(v, 1) - v @ np.roll(u, 1)) * .5
        assert np.all((coords >= 0) & (coords <= 1)) and area > 0, face.index
    quality = validate_rig(kind, rig, mesh)
    assert all(pose["split_seam_vertices"] == 0 for pose in quality["poses"].values())
    add_animations(kind, rig)
    select_active(rig)
    mesh.select_set(True)
    with tempfile.TemporaryDirectory() as temporary:
        model = Path(temporary) / f"{kind}.glb"
        bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", use_selection=True,
                                  export_animation_mode="NLA_TRACKS")
        glb = glb_document(model)
        pbr = pbr_check(model, glb, "production")
        assert pbr["status"] == "PASS", pbr
        assert len(glb["animations"]) == len(ARCHETYPES[kind]["moves"])


if __name__ == "__main__":
    for kind in ("tiger-puppet", "cave-spider"):
        test_material_export(kind)
    print("虎形傀儡与赤蛛 PBR 通道、UV、拓扑、蒙皮和动作检查通过")
