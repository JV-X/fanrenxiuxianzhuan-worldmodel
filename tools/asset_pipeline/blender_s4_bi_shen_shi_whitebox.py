"""用第 196 集制作帧修整毕神师白模的窄眼睑、颧部和颈后束发。"""

import argparse
import json
from math import cos, exp, pi
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_rig import import_asset, mesh_snapshot
from blender_s4_ji_yin_whitebox import restrict_displacement, smoothstep


BASELINE_SHA256 = "5dcd08ccec6ca663a11011df4a81d52eb64c29a81b46ff29ec2e4068a7e8680f"
DESIGN_FRAMES = ("00:09:44.000", "00:10:26.000", "00:11:44.700", "00:11:47.300")
VIEWS = {
    "front": ((0, -.045, 1.665), (0, -1, 0), .30),
    "oblique": ((0, -.045, 1.665), (.61, -1, .025), .30),
    "side": ((0, -.045, 1.635), (1, -.04, .025), .36),
    "back": ((0, -.045, 1.657), (0, 1, 0), .36),
    "rear-oblique": ((0, -.045, 1.657), (1, .69, .045), .36),
    "full-front": ((0, 0, .90), (0, -1, .02), 2.02),
    "full-back": ((0, 0, .90), (0, 1, .02), 2.02),
}

# 随高度记录后束的中心、半宽和向后隆起。制作帧 11:47.300 显示
# 上方贴头、颈后收束、下方成束垂落。末端轮廓按可见长度补全。
HAIR_PROFILE = (
    (1.455, .016, .006, 0.),
    (1.475, .013, .009, .014),
    (1.507, .010, .012, .027),
    (1.539, .006, .016, .041),
    (1.577, .003, .019, .048),
    (1.603, .001, .018, .045),
    (1.621, -.001, .015, .032),
    (1.640, -.001, .025, .040),
    (1.665, -.002, .028, .036),
    (1.693, -.003, .023, .029),
    (1.729, -.006, .024, .025),
    (1.754, -.008, .028, .014),
    (1.777, -.008, .022, 0.),
)


def gaussian(value, width):
    return exp(-(value / width) ** 2)


def facial_relief(x, z):
    # 额侧眉弓压住眼眶。开口从靠鼻端变宽，再向外眼角收窄。
    ax = abs(x - .002)
    eye_u = (ax - .032) / .022
    taper = 1 - smoothstep(.68, 1.08, abs(eye_u))
    eye_line = 1.682 + .0030 * eye_u - .0015 * eye_u**2
    dz = z - eye_line
    opening = .0018 + .0026 * taper
    inner_eye = ((ax - .032) / .019) ** 2 + (dz / .0038) ** 2
    eye = taper * (
        -.0084 * gaussian(dz, .0064)
        + .0046 * gaussian(dz - opening, .0022)
        + .0029 * gaussian(dz + opening, .0023)
    ) + .0080 * (1 - smoothstep(.12, 1., inner_eye))
    brow = gaussian(ax - .032, .031) * (
        .0049 * gaussian(dz - .012, .0064) - .0019 * gaussian(dz - .019, .0031)
    )
    lower_fold = -.0023 * gaussian(
        z - (1.667 - .27 * (ax - .039)), .0032
    ) * gaussian(ax - .043, .019)
    cheek = (
        .0094 * gaussian(ax - .050, .019) * gaussian(z - 1.651, .012)
        - .0046 * gaussian(ax - .052, .018) * gaussian(z - 1.623, .013)
    )
    return eye + brow + lower_fold + cheek


def back_hair_relief(x, z):
    for low, high in zip(HAIR_PROFILE, HAIR_PROFILE[1:]):
        if low[0] <= z <= high[0]:
            blend = smoothstep(low[0], high[0], z)
            center, width, depth = (
                lo + (hi - lo) * blend for lo, hi in zip(low[1:], high[1:])
            )
            longitudinal = (x - center) / width
            outline = 1 - smoothstep(.30, 1., abs(longitudinal))
            strands = .94 + .06 * cos(4 * pi * longitudinal + 21 * z)
            tie = 1 + .14 * gaussian(z - 1.619, .0027) + .11 * gaussian(z - 1.626, .0026)
            return outline * depth * strands * tie
    return 0.


def sculpt(object_mesh):
    matrix = object_mesh.matrix_world.copy()
    inverse = matrix.inverted()
    topology = bmesh.new()
    topology.from_mesh(object_mesh.data)
    bmesh.ops.remove_doubles(topology, verts=list(topology.verts), dist=1e-7)
    edges = []
    for edge in topology.edges:
        x, y, z = matrix @ ((edge.verts[0].co + edge.verts[1].co) * .5)
        if abs(x) < .077 and y < -.065 and 1.60 < z < 1.718:
            edges.append(edge)
        elif abs(x) < .049 and y > .0 and 1.445 < z < 1.787:
            edges.append(edge)
    bmesh.ops.subdivide_edges(topology, edges=edges, cuts=4, use_grid_fill=True)
    bmesh.ops.triangulate(topology, faces=list(topology.faces))
    topology.verts.index_update()
    rest = [matrix @ vertex.co for vertex in topology.verts]
    proposal = []
    for x, y, z in rest:
        face = (1 - smoothstep(.059, .073, abs(x))) * (1 - smoothstep(-.112, -.074, y))
        face *= smoothstep(1.609, 1.625, z) * (1 - smoothstep(1.704, 1.717, z))
        rear = smoothstep(.003, .031, y) * back_hair_relief(x, z)
        proposal.append(Vector((x, y + rear - face * facial_relief(x, z), z)))
    triangles = [tuple(vertex.index for vertex in face.verts) for face in topology.faces]
    revised, original_crossings, limited = restrict_displacement(rest, proposal, triangles)
    edits = {"face": [], "back_hair": []}
    for vertex, original, new in zip(topology.verts, rest, revised, strict=True):
        delta = (new - original).length
        if delta > 1e-6:
            edits["face" if original.y < 0 else "back_hair"].append(delta)
        vertex.co = inverse @ new
    bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
    topology.to_mesh(object_mesh.data)
    topology.free()
    if object_mesh.data.has_custom_normals:
        bpy.context.view_layer.objects.active = object_mesh
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
    object_mesh.data.update()
    for face in object_mesh.data.polygons:
        face.use_smooth = True
    return {
        "moved_vertices": {name: len(changes) for name, changes in edits.items()},
        "maximum_move_m": {name: max(changes, default=0.) for name, changes in edits.items()},
        "subdivided_input_crossing_pairs": original_crossings,
        "limited_vertices": limited,
        "new_crossing_pairs": 0,
    }


def measure(mesh):
    geometry = mesh_snapshot(mesh)
    surface = BVHTree.FromPolygons(geometry.points, geometry.triangles.tolist(), all_triangles=True)
    probes = {}
    for name, (x, z, sign) in {
        "upper_rear_bundle": (0, 1.690, 1),
        "lower_rear_bundle": (0, 1.642, 1),
        "nape_tail": (0, 1.585, 1),
        "left_cheek": (.049, 1.650, -1),
        "right_cheek": (-.049, 1.650, -1),
        "left_upper_lid": (.032, 1.6865, -1),
        "left_lower_lid": (.032, 1.6775, -1),
        "right_upper_lid": (-.028, 1.6865, -1),
        "right_lower_lid": (-.028, 1.6775, -1),
    }.items():
        hit, _, _, _ = surface.ray_cast((x, 2 * sign, z), (0, -sign, 0))
        if hit is None:
            raise ValueError(f"重导入后无法在 {name} 测得表面")
        probes[name] = float(hit.y)
    return {"triangles": len(geometry.triangles), "probe_depth_blender_m": probes}


def preview(mesh, output):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 20
    scene.cycles.use_denoising = True
    scene.render.resolution_x = scene.render.resolution_y = 640
    scene.render.resolution_percentage = 100
    scene.world = bpy.data.worlds.new("中性灰")
    background = scene.world.node_tree.nodes["Background"]
    background.inputs[0].default_value = (.17, .18, .20, 1)
    background.inputs[1].default_value = .43
    material = bpy.data.materials.new("灰模")
    shader = material.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (.32, .32, .32, 1)
    shader.inputs["Roughness"].default_value = .59
    mesh.data.materials.clear()
    mesh.data.materials.append(material)
    camera = bpy.data.objects.new("相机", bpy.data.cameras.new("相机"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = "ORTHO"
    lamps = []
    for name, energy, size in (("主光", 94, .56), ("补光", 30, .88), ("轮廓光", 52, .68)):
        lamp = bpy.data.lights.new(name, "AREA")
        lamp.energy, lamp.shape, lamp.size = energy, "DISK", size
        obj = bpy.data.objects.new(name, lamp)
        scene.collection.objects.link(obj)
        lamps.append(obj)
    output.mkdir(parents=True, exist_ok=True)
    up = Vector((0, 0, 1))
    for name, (center, direction, size) in VIEWS.items():
        focus = Vector(center)
        radial = Vector(direction).normalized()
        lateral = radial.cross(up).normalized()
        camera.location = focus + 4 * radial
        camera.rotation_euler = (-radial).to_track_quat("-Z", "Y").to_euler()
        camera.data.ortho_scale = size
        for lamp, offset in zip(lamps, (1.15 * radial + .9 * lateral + .7 * up,
                                        1.26 * radial - .88 * lateral + .12 * up,
                                        -.65 * radial + .55 * up), strict=True):
            lamp.location = focus + offset
            lamp.rotation_euler = (-offset).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(output / f"{name}.png")
        bpy.ops.render.render(write_still=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    baseline, output = args.baseline.resolve(strict=True), args.output.resolve()
    if output == baseline or output.suffix.lower() != ".glb":
        parser.error("需要与归一化白模不同的候选 GLB 路径")
    if file_sha256(baseline) != BASELINE_SHA256:
        parser.error("几何定位只适用已核指纹的毕神师白模")
    output.parent.mkdir(parents=True, exist_ok=True)
    mesh, = import_asset(baseline)[0]
    before = measure(mesh)
    changes = sculpt(mesh)
    bpy.ops.export_scene.gltf(filepath=str(output), export_format="GLB", export_animations=False)
    mesh, = import_asset(output)[0]
    after = measure(mesh)
    delta = {
        name: value - before["probe_depth_blender_m"][name]
        for name, value in after["probe_depth_blender_m"].items()
    }
    if min(delta[name] for name in ("lower_rear_bundle", "nape_tail")) < .022:
        raise ValueError("导出件未保留颈后束发与发尾的预定体积")
    if max(delta["left_cheek"], delta["right_cheek"]) > -.005:
        raise ValueError("导出件未保留双颊体积修整")
    report = {
        "status": "NEEDS_INDEPENDENT_VISUAL_REVIEW",
        "baseline_sha256": BASELINE_SHA256,
        "candidate_sha256": file_sha256(output),
        "design_ep196_frames": DESIGN_FRAMES,
        "changes": changes, "baseline": before, "candidate": after, "probe_delta_m": delta,
    }
    output.with_suffix(".sculpt.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    if args.preview:
        preview(mesh, output.parent / "candidate")
        mesh, = import_asset(baseline)[0]
        preview(mesh, output.parent / "baseline")


if __name__ == "__main__":
    main()
