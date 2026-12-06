import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_s4_breakage import check_lod_counts
from blender_s4_fracture import collision_mesh, make_fragments, soot_vertex_color

bpy.ops.wm.read_factory_settings(use_empty=True)
check_lod_counts("fractured", [100, 50, 20])
try:
    check_lod_counts("fractured", [100, 50, 50])
except ValueError:
    pass
else:
    raise AssertionError("相邻的 LOD 必须继续减面")

# 高低面和光照各有独立验证。凹凸刀面的两侧用完全相同的刀体相交。
bpy.ops.mesh.primitive_cube_add(size=2)
target = bpy.context.object
for vertex in target.data.vertices:
    vertex.co += Vector((2, 100, 30))
target.data.materials.append(bpy.data.materials.new("Stone"))
cut = bpy.data.materials.new("Cut")
parts = make_fragments(target, "rock", cut)
assert len(parts) == 5
total = 0.0
for part in parts:
    mesh = bmesh.new()
    try:
        mesh.from_mesh(part)
        assert all(edge.is_manifold and edge.is_contiguous for edge in mesh.edges)
        total += mesh.calc_volume(signed=True)
        assert any(face.material_index == 1 for face in mesh.faces)
        normals = {tuple(round(value, 1) for value in face.normal) for face in mesh.faces if face.material_index == 1}
        assert len(normals) >= 3, "断面只有单一法线"
    finally:
        mesh.free()
assert abs(total - 8.0) < 1e-3
hot = soot_vertex_color(Vector((0.50, 0.85, 0.30)), "rock")
cool = soot_vertex_color(Vector((0.1, 0.12, 0.9)), "rock")
assert max(hot[:3]) < 0.40
assert min(cool[:3]) > 0.95
print("五块闭合、断面至少三个法线方向，烟熏覆盖含保留原色区域。")

open_mesh = bpy.data.meshes.new("OpenMesh")
open_mesh.from_pydata([(0, 0, 0), (0, 1, 0), (1, 0, 0)], [], [(0, 1, 2)])
open_object = bpy.data.objects.new("OpenMesh", open_mesh)
try:
    make_fragments(open_object, "rock", cut)
except ValueError:
    pass
else:
    raise AssertionError("开口母型须报错")

hull = collision_mesh(target.data)
assert len(hull.vertices) == 8
assert len(hull.polygons) == 12
assert {tuple(vertex.co) for vertex in hull.vertices} == {tuple(vertex.co) for vertex in target.data.vertices}
print("凸碰撞网格闭合，保留八个支撑角。")

# Blender 每个进程自带种子。外部种子变化后，分块的空间边界仍须一致。
from mathutils import noise

noise.seed_set(601)
again = make_fragments(target, "rock", cut)
assert [
    sorted(tuple(vertex.co) for vertex in mesh.vertices) for mesh in parts
] == [
    sorted(tuple(vertex.co) for vertex in mesh.vertices) for mesh in again
]
bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.5, depth=5)
pine = bpy.context.object
pine.data.materials.append(bpy.data.materials.new("Bark"))
wood = bpy.data.materials.new("Wood")
pine_parts = make_fragments(pine, "pine", wood)
assert len(pine_parts) == 4
assert all(any(face.material_index == 1 for face in piece.polygons) for piece in pine_parts)
pine_hot = soot_vertex_color(Vector((0.5, 0.28, 0.30)), "pine")
pine_cool = soot_vertex_color(Vector((0.84, 0.67, 0.90)), "pine")
assert max(pine_hot[:3]) < 0.40
assert min(pine_cool[:3]) > 0.95
print("固定种子复现相同岩面，松树保留四块木材断面与未烧区域。")
