import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_s4_breakage_modules import make_module, split_shed
from blender_s4_fracture import fracture_material, make_fragments, normalized_volume

for kind, intact_members, debris_count in (("shed", 7, 9), ("pillar", 1, 4)):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    source = make_module(kind)
    cut = fracture_material("pine" if kind == "shed" else kind)
    assert len(source) == intact_members
    pieces = split_shed(source, cut) if kind == "shed" else make_fragments(source[0], kind, cut)
    assert len(pieces) == debris_count
    volumes = [normalized_volume(mesh, 1e-6) for mesh in pieces]
    assert min(volumes) > 0
    if kind == "shed":
        columns = [member for member in source if member.name.startswith("Post")]
        assert len(columns) == 4
        assert all(min(abs(vertex.co.x) for vertex in obj.data.vertices) > 1 for obj in columns)
        cover = next(obj for obj in source if obj.name == "Canopy")
        # 梁顶应留在棚布背面，正面布褶不能被梁穿出。
        surface = {}
        for vertex in cover.data.vertices:
            x, y, z = vertex.co
            if .94 <= abs(y) <= 1.14:
                surface[x, y] = max(z, surface.get((x, y), z))
        rail_tops = [vertex.co.z for obj in source if obj.name.startswith("Rail") for vertex in obj.data.vertices]
        assert min(surface.values()) - max(rail_tops) > .02
    fractured = 0
    for mesh in pieces:
        geom = bmesh.new()
        geom.from_mesh(mesh)
        normals = {tuple(round(value, 1) for value in face.normal) for face in geom.faces
                   if mesh.materials[face.material_index] == cut}
        if normals:
            assert len(normals) >= 3
            fractured += 1
        geom.free()
    assert fractured >= 4
    print(f"{kind} 的 {len(pieces)} 个闭合件通过断面检查。")
