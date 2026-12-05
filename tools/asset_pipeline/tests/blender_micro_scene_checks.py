import importlib.util
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector


path = Path(__file__).resolve().parents[1] / "blender_micro_scene.py"
assert path.is_file(), "缺少微场景制作脚本"
spec = importlib.util.spec_from_file_location("blender_micro_scene", path)
scene = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scene)

bpy.ops.wm.read_factory_settings(use_empty=True)
steps = scene.build_stone_steps()
assert {round(vertex.co.z, 2) for vertex in steps.data.vertices} == {0, 0.18, 0.36, 0.54, 0.72}
mesh = bmesh.new()
try:
    mesh.from_mesh(steps.data)
    assert all(edge.is_manifold and edge.is_contiguous for edge in mesh.edges)
finally:
    mesh.free()

for kind in ("pine", "rock"):
    anchors = (Vector((-1, 0, 0)), Vector((0.7, 0.2, 0.35)), Vector((0.2, 0.8, 1)))
    outputs = [
        tuple(tuple(scene.deform_point(point, kind, index)) for point in anchors)
        for index in range(1, 6)
    ]
    assert len(set(outputs)) == 5
    assert all(row[0][2] == 0 for row in outputs)
print("四级台阶闭合，松树和岩石各有五种不同的确定性变体。")
