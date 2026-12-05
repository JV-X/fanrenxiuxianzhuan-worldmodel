"""制作 S0 石台，并从松树、山石母型生成确定性变体。"""

import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector


PINE_FORMS = (
    (0.78, 0.88, 1.16, -0.34, 0.13),
    (1.23, 0.83, 0.79, 0.34, -0.18),
    (0.85, 1.16, 1.10, 0.13, 0.46),
    (1.14, 1.04, 0.88, -0.35, -0.27),
    (1.08, 0.89, 1.00, 0.44, 0.23),
)
ROCK_FORMS = (
    (0.76, 0.85, 1.24, -0.24, 0.08),
    (1.23, 0.94, 0.68, 0.28, -0.13),
    (0.92, 1.26, 0.82, -0.16, 0.31),
    (1.16, 0.81, 1.04, 0.35, -0.28),
    (0.91, 1.11, 1.13, -0.32, -0.23),
)
VARIANT_COUNTS = {"pine": len(PINE_FORMS), "rock": len(ROCK_FORMS)}


def deform_point(point, kind, index):
    """输入以底面中心为原点、总高度归一为 1 的坐标。"""
    forms = PINE_FORMS if kind == "pine" else ROCK_FORMS
    sx, sy, sz, lean, offset = forms[index - 1]
    x, y, z = point
    if kind == "pine":
        twist = offset * z
        return Vector((
            (x * math.cos(twist) - y * math.sin(twist)) * sx + lean * z * z,
            (x * math.sin(twist) + y * math.cos(twist)) * sy,
            z * sz,
        ))
    layer = math.sin(7.5 * z + index)
    return Vector((
        x * sx + lean * z + 0.07 * layer * z,
        y * sy + offset * z,
        max(0, z * sz + z * (0.10 * math.sin(4 * x + index) + 0.06 * math.cos(6 * y))),
    ))


def build_stone_steps():
    width = 4.2
    # 先做封闭侧面轮廓，挤出单个连续阶梯。正前为 Blender -Y。
    section = [(0, 0), (3.98, 0), (3.98, 0.72), (1.26, 0.72),
               (1.26, 0.54), (0.84, 0.54), (0.84, 0.36),
               (0.42, 0.36), (0.42, 0.18), (0, 0.18)]
    vertices = [(x, -depth, height) for x in (-width / 2, width / 2) for depth, height in section]
    n = len(section)
    faces = [tuple(range(n)), tuple(reversed(range(n, 2 * n)))]
    faces.extend((i, (i + 1) % n, (i + 1) % n + n, i + n) for i in range(n))
    mesh = bpy.data.meshes.new("StoneSteps")
    mesh.from_pydata(vertices, [], faces)
    topology = bmesh.new()
    try:
        topology.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
        topology.to_mesh(mesh)
    finally:
        topology.free()
    mesh.update()
    obj = bpy.data.objects.new("StoneSteps", mesh)
    bpy.context.collection.objects.link(obj)
    stone = bpy.data.materials.new("Cool weathered slate")
    stone.diffuse_color = (0.17, 0.22, 0.25, 1)
    stone.use_nodes = True
    surface = stone.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = stone.diffuse_color
    surface.inputs["Roughness"].default_value = 0.88
    surface.inputs["Metallic"].default_value = 0.0
    obj.data.materials.append(stone)
    return obj


def export_meshes(objects, path):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True)


def create_variants(source, kind, height, output):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source))
    bpy.context.view_layer.update()
    originals = [obj for obj in bpy.context.scene.objects if obj.type == "MESH" and len(obj.data.polygons)]
    if not originals:
        raise ValueError(f"母型没有可用网格：{source.name}")
    world = [obj.matrix_world @ Vector(vertex) for obj in originals for vertex in obj.bound_box]
    bounds = [(min(v[axis] for v in world), max(v[axis] for v in world)) for axis in range(3)]
    center = Vector(((bounds[0][0] + bounds[0][1]) / 2, (bounds[1][0] + bounds[1][1]) / 2, bounds[2][0]))
    source_height = bounds[2][1] - bounds[2][0]
    if source_height <= 1e-6:
        raise ValueError(f"母型高度无效：{source.name}")

    label = "Pine" if kind == "pine" else "RidgeRock"
    reports = []
    for index in range(VARIANT_COUNTS[kind] + 1):
        variants = []
        for obj in originals:
            duplicate = bpy.data.objects.new(obj.name, obj.data.copy())
            bpy.context.collection.objects.link(duplicate)
            for vertex in duplicate.data.vertices:
                point = (obj.matrix_world @ vertex.co - center) / source_height
                vertex.co = (deform_point(point, kind, index) if index else point) * height
            duplicate.data.update()
            variants.append(duplicate)
        coordinates = [vertex.co for obj in variants for vertex in obj.data.vertices]
        z_min = min(point.z for point in coordinates)
        for point in coordinates:
            point.z -= z_min
        name = label if index == 0 else f"{label}-{index:02}"
        export_meshes(variants, output / f"{name}.glb")
        extent = [round(max(v[axis] for v in coordinates) - min(v[axis] for v in coordinates), 4) for axis in range(3)]
        reports.append({"file": f"{name}.glb", "blender_xyz_size_m": extent})
        for obj in variants:
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pine", type=Path)
    parser.add_argument("--rock", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    export_meshes([build_stone_steps()], output / "StoneSteps.glb")
    report = {"stairs": {"width_m": 4.2, "riser_m": 0.18, "tread_m": 0.42, "steps": 4, "front": "glTF +Z"}}
    for kind, source, height in (("pine", args.pine, 5.5), ("rock", args.rock, 1.35)):
        if source:
            report[kind] = {"source": source.name, "variants": create_variants(source.resolve(), kind, height, output)}
    (output / "micro_scene_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
