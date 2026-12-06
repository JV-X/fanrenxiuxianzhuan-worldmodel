import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_s4_breakage import check_lod_counts, rock_cut_anchor, split_mesh

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=2)
cube = bpy.context.object.data
fragments = split_mesh(cube, Vector((0.25, 0, 0)), Vector((1, 0.25, 0.1)))
assert len(fragments) == 2
volumes = []
for fragment in fragments:
    mesh = bmesh.new()
    try:
        mesh.from_mesh(fragment)
        assert all(edge.is_manifold and edge.is_contiguous for edge in mesh.edges)
        volumes.append(mesh.calc_volume(signed=True))
    finally:
        mesh.free()
assert min(volumes) > 0
assert abs(sum(volumes) - 8.0) < 1e-5

for vertex in cube.vertices:
    vertex.co += Vector((2, 100, 30))
anchor = rock_cut_anchor(cube)
assert (anchor - Vector((1.92, 100, 30))).length < 1e-5
assert len(split_mesh(cube, anchor, Vector((1, 0.21, -0.35)))) == 2

try:
    split_mesh(cube, Vector((5, 0, 0)), Vector((1, 0, 0)))
except ValueError:
    pass
else:
    raise AssertionError("切面未经过母型时须报错")

open_mesh = bpy.data.meshes.new("OpenMesh")
open_mesh.from_pydata([(0, 0, 0), (0, 1, 0), (1, 0, 0)], [], [(0, 1, 2)])
try:
    split_mesh(open_mesh, Vector((0.5, 0, 0)), Vector((1, 0, 0)))
except ValueError:
    pass
else:
    raise AssertionError("开口母型须报错")

print("两块闭合、体积守恒，拒绝切空与开口母型。")

check_lod_counts("fractured", [100, 50, 20])
try:
    check_lod_counts("fractured", [100, 50, 50])
except ValueError:
    pass
else:
    raise AssertionError("相邻的 LOD 必须继续减面")
