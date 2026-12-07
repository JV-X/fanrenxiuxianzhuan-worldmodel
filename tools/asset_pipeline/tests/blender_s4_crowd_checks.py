"""使用 Blender 实际组装两套变体，检查脚尖、权重与几何。"""

import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_s4_crowd import assemble, audit_mesh
from s4_crowd_catalog import RECIPES

bpy.ops.wm.read_factory_settings(use_empty=True)
recipe = next(recipe for recipe in RECIPES if recipe.key == "man-lean-huangfeng-oval-1")
rig, meshes = assemble(recipe, 0)
report = audit_mesh(rig, meshes)
assert report["unweighted"] == 0
assert report["topology_ok"]
assert report["toe_weights"]["Left_Toes"] > 0
assert report["toe_weights"]["Right_Toes"] > 0
assert rig.data.bones["Left_Toes"].parent.name == "Left_Foot"
assert rig.data.bones["Right_Toes"].parent.name == "Right_Foot"
assert rig.data.bones["Left_UpperArm"].vector.z == 0.0
assert report["height_m"] > 1.65
bpy.ops.wm.read_factory_settings(use_empty=True)
rig, meshes = assemble(recipe, 1)
assert audit_mesh(rig, meshes)["triangles"] < report["triangles"]
bpy.ops.wm.read_factory_settings(use_empty=True)
rig, meshes = assemble(recipe, 2)
assert audit_mesh(rig, meshes)["triangles"] < report["triangles"]
print("群演闭合、鞋尖带权重、T 姿与三级几何检查通过。")
