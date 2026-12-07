import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_s4_props import make_prop

for asset_id, wanted in (
    ("ep003-green-vial", {"VialGrip", "VialMouth"}),
    ("ep016-boxed-ward-disc", {"DiscVfx", "BoxHinge"}),
    ("bronze-bowl-lamps-ep058", {"LampFlame"}),
):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = make_prop(asset_id, 24)
    assert {item.name for item in objects if item.type == "EMPTY"} == wanted
    for obj in (item for item in objects if item.type == "MESH"):
        mesh = bmesh.new()
        try:
            mesh.from_mesh(obj.data)
            assert mesh.calc_volume(signed=True) > 0, obj.name
            assert all(edge.is_manifold and edge.is_contiguous for edge in mesh.edges), obj.name
            assert obj.data.uv_layers and obj.data.materials, obj.name
        finally:
            mesh.free()

print("三件道具与挂点闭合检查通过")
