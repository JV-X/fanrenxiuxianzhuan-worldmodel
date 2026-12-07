"""在窟耀原工作白模上试做两片独立弧面前肩甲。"""
import argparse
import hashlib
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_rig import import_asset
from blender_s4_ji_yin_whitebox import neutral_preview

OUTLINE = (
    (.112, 1.524), (.139, 1.561), (.169, 1.551), (.209, 1.529),
    (.254, 1.516), (.29, 1.497), (.284, 1.469), (.271, 1.438),
    (.254, 1.409), (.229, 1.378), (.196, 1.371), (.168, 1.387),
    (.148, 1.421), (.131, 1.461),
)
CENTER = Vector((.202, 1.464))


def pauldron(side):
    verts = []
    faces = []
    edge = [Vector(coordinate) for coordinate in OUTLINE]
    border = []
    for part, point in enumerate(edge):
        next_point = edge[(part + 1) % len(edge)]
        border.extend(point.lerp(next_point, index / 4) for index in range(4))
    count = len(border)
    rings = ((.15, .002), (.40, .001), (.66, 0), (.83, .001), (.90, -.003), (.95, -.004), (1., .006))
    for radius, trim in rings:
        for at in border:
            x, z = CENTER.lerp(at, radius)
            y = -.159 + .73 * (x - .13) + .76 * (z - 1.52)
            y += .73 * (x - .205) ** 2 + .53 * (z - 1.465) ** 2 + trim
            if side == -1:
                # 原白模右肩比左肩朝前。用实测肩面深度拟合同一造型的弧面。
                y = -.260 + .20 * (z - 1.47) + 8.8 * (z - 1.47) ** 2 + .12 * (x - .20) + trim
            verts.append((side * x, y, z))
    for ring in range(len(rings) - 1):
        for j in range(count):
            a = ring * count + j
            b = ring * count + (j + 1) % count
            faces.append((a, b, b + count, a + count))
    faces.append(tuple(reversed(range(count))))
    back = len(verts)
    for x, y, z in verts[-count:]:
        verts.append((x, y + .18, z))
    for j in range(count):
        i = (j + 1) % count
        faces.append((back + i, back + j, back - count + j, back - count + i))
    faces.append(tuple(range(back, back + count)))
    mesh = bpy.data.meshes.new("弧面肩甲")
    mesh.from_pydata(verts, [], faces)
    topo = bmesh.new()
    topo.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(topo, faces=topo.faces)
    topo.to_mesh(mesh)
    topo.free()
    for face in mesh.polygons:
        face.use_smooth = True
    result = bpy.data.objects.new("Pauldron", mesh)
    bpy.context.collection.objects.link(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--preview", action="store_true")
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    args = parser.parse_args(argv)
    source = args.source.resolve(strict=True)
    directory = args.output.resolve()
    if directory == source.parent or not directory.is_relative_to(source.parent):
        parser.error("候选输出须位于归一化白模目录下的独立子目录")
    expected = "f97b53affb7a6e7ca2ea16a1f9e5dfd4d6ddc19533e5b2882a4159da33a883ff"
    if hashlib.sha256(source.read_bytes()).hexdigest() != expected:
        parser.error("窟耀归一化白模指纹变化，需重新核对雕刻坐标")
    directory.mkdir(parents=True, exist_ok=True)
    mesh, _ = import_asset(source)
    model, = mesh
    topo = bmesh.new()
    topo.from_mesh(model.data)
    bmesh.ops.remove_doubles(topo, verts=topo.verts, dist=.00001)
    bmesh.ops.recalc_face_normals(topo, faces=topo.faces)
    topo.to_mesh(model.data)
    topo.free()
    bpy.context.view_layer.objects.active = model
    for side in (-1, 1):
        plate = pauldron(side)
        modifier = model.modifiers.new("前肩弧面", "BOOLEAN")
        modifier.object = plate
        modifier.operation = "UNION"
        modifier.solver = "EXACT"
        bpy.ops.object.modifier_apply(modifier=modifier.name)
        bpy.data.objects.remove(plate, do_unlink=True)
    topo = bmesh.new()
    topo.from_mesh(model.data)
    remaining = set(topo.faces)
    while remaining:
        first = remaining.pop()
        linked = {first}
        pending = [first]
        while pending:
            for edge in pending.pop().edges:
                for face in edge.link_faces:
                    if face in remaining:
                        linked.add(face)
                        pending.append(face)
                        remaining.remove(face)
        world_area = sum(face.calc_area() for face in linked) * model.matrix_world.to_scale().x ** 2
        if len(linked) <= 24 and world_area < .0001:
            bmesh.ops.delete(topo, geom=list(linked), context="FACES")
    bmesh.ops.triangulate(topo, faces=list(topo.faces))
    bmesh.ops.dissolve_degenerate(topo, edges=list(topo.edges), dist=.000005)
    topo.to_mesh(model.data)
    topo.free()
    bpy.ops.export_scene.gltf(filepath=str(directory / "KuYao-pauldron-v6.glb"), export_format="GLB", export_animations=False)
    if args.preview:
        neutral_preview(model, directory, "v6")


if __name__ == "__main__":
    main()
