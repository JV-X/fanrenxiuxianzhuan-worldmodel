"""从玄骨 v7 重建一套连续的下袍外表，并把原衣料投回新外表。"""

import argparse
import json
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, object_mesh_report
from blender_rig import add_deformer
import blender_s4_qu_hun_material as atlas


SOURCE_SHA = "a83a2519a43bf47298e3e1d6df8a2e9fc4bfb33a90d81c11d3a158c0481fd178"
OUTER = ("00", "01", "03", "04", "05", "06", "10", "12")
BODY_CUT = 1.099
UPPER_EDGE = 1.132
CENTER_Y = .011
SECTORS = 64
ROWS = 26
UV_INNER = .92
WELD = 1e-6


def sleeve_weight(group_names, weights):
    return sum(weight for group, weight in weights.items()
               if any(part in group_names[group] for part in ("Arm", "Hand", "Sleeve")))


def original_outer(parts):
    points, triangles, coordinates = [], [], []
    for obj in parts:
        mesh = obj.data
        mesh.calc_loop_triangles()
        first = len(points)
        group_names = [group.name for group in obj.vertex_groups]
        sleeve = [sleeve_weight(group_names, {item.group: item.weight for item in vertex.groups})
                  for vertex in mesh.vertices]
        points.extend(obj.matrix_world @ vertex.co for vertex in mesh.vertices)
        uv = mesh.uv_layers.active.data
        for face in mesh.loop_triangles:
            vertices = tuple(face.vertices)
            corners = [points[first + vertex] for vertex in vertices]
            if min(vertex.z for vertex in corners) > UPPER_EDGE + .025:
                continue
            if obj.name == "XuanGu_00" and max(sleeve[vertex] for vertex in vertices) > .16:
                continue
            triangles.append(tuple(first + vertex for vertex in vertices))
            coordinates.append([Vector((*uv[loop].uv, 0.)) for loop in face.loops])
    return BVHTree.FromPolygons(points, triangles, all_triangles=True), points, triangles, coordinates


def trim_upper(body):
    geometry = body.data
    geometry.calc_loop_triangles()
    source_positions = [vertex.co.copy() for vertex in geometry.vertices]
    source_triangles = [(tuple(triangle.vertices), tuple(triangle.loops))
                        for triangle in geometry.loop_triangles]
    source_normals = [item.vector.copy() for item in geometry.corner_normals]
    tree = BVHTree.FromPolygons(source_positions, [face for face, _ in source_triangles], all_triangles=True)
    mesh = bmesh.new()
    try:
        mesh.from_mesh(body.data)
        bmesh.ops.remove_doubles(mesh, verts=list(mesh.verts), dist=WELD)
        cut = bmesh.ops.bisect_plane(
            mesh, geom=list(mesh.verts) + list(mesh.edges) + list(mesh.faces),
            dist=1e-6, plane_co=(0, 0, BODY_CUT), plane_no=(0, 0, 1),
        )
        deform = mesh.verts.layers.deform.active
        group_names = [group.name for group in body.vertex_groups]
        lower = [vertex for vertex in mesh.verts if vertex.co.z < BODY_CUT - 1e-6
                 and sleeve_weight(group_names, vertex[deform]) < .25]
        if not lower:
            raise ValueError("玄骨上衣未分出旧下摆")
        geom_cut = [element for element in cut["geom_cut"] if isinstance(element, bmesh.types.BMEdge)]
        bmesh.ops.delete(mesh, geom=lower, context="VERTS")
        border = [edge for edge in mesh.edges if edge.is_boundary]
        if not border or any(edge not in geom_cut for edge in border):
            raise ValueError("旧下摆分离之后的开边没有全部落在腰线")
        covers = bmesh.ops.holes_fill(mesh, edges=border, sides=0)["faces"]
        if len(covers) != 1 or any(edge.is_boundary for edge in mesh.edges):
            raise ValueError("上衣腰线未形成独立的封闭轮廓")
        for face in covers:
            face.material_index = 0
            uv = mesh.loops.layers.uv.active
            # 腰部封口藏在新袍片内，沿邻接衣面保留原图集坐标。
            for loop in face.loops:
                neighbour = next(other for other in loop.vert.link_loops if other.face != face)
                loop[uv].uv = neighbour[uv].uv
        bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
        mesh.to_mesh(body.data)
    finally:
        mesh.free()
    body.data.update()
    normals = [Vector((0, 0, 0)) for _ in geometry.loops]
    for face in geometry.polygons:
        center = face.center
        for index in face.loop_indices:
            corner = geometry.vertices[geometry.loops[index].vertex_index]
            position = corner.co.lerp(center, .01)
            hit, _, triangle, _ = tree.find_nearest(position, .01)
            if hit is None:
                normals[index] = face.normal
                continue
            vertices, loops = source_triangles[triangle]
            origin = [source_positions[vertex] for vertex in vertices]
            directions = [source_normals[loop] for loop in loops]
            normals[index] = barycentric_transform(hit, *origin, *directions).normalized()
    geometry.normals_split_custom_set(normals)


def ring_rows(tree):
    angles = 2 * np.pi * np.arange(SECTORS) / SECTORS
    ux, uy = np.sin(angles), -np.cos(angles)
    # 前襟低，侧面与背部留出比正面更高的开口。
    hem = np.interp(np.abs(np.arctan2(ux, -uy)),
                    (0, .37, .83, 1.40, 1.95, 2.54, 2.92, np.pi),
                    (.255, .209, .237, .276, .270, .246, .302, .322))
    radii = np.empty((ROWS, SECTORS))
    heights = np.empty_like(radii)
    fallback = 0
    for row, v in enumerate(np.linspace(0, 1, ROWS)):
        for sector, (x, y) in enumerate(zip(ux, uy)):
            z = (1 - v) * hem[sector] + v * UPPER_EDGE
            heights[row, sector] = z
            direction = Vector((x, y, 0.))
            center = Vector((0, CENTER_Y, z))
            hit, _, _, _ = tree.ray_cast(center + .55 * direction, -direction, .54)
            width = np.interp(z, (.20, .38, .68, .90, UPPER_EDGE), (.263, .265, .226, .177, .149))
            depth = np.interp(z, (.20, .38, .68, .90, UPPER_EDGE), (.192, .208, .176, .148, .145))
            patterned = 1. / np.hypot(x / width, y / depth)
            radius = (hit - center).dot(direction) if hit else patterned
            fallback += hit is None
            radii[row, sector] = np.clip(radius, patterned * .86, patterned * 1.19)
    for _ in range(2):
        radii = .50 * radii + .25 * np.roll(radii, 1, 1) + .25 * np.roll(radii, -1, 1)
    radii[1:-1] = .55 * radii[1:-1] + .225 * (radii[2:] + radii[:-2])
    waist = np.linspace(0, 1, ROWS)
    radii *= (1 - .055 * np.clip((waist - .91) / .09, 0, 1))[:, None]
    folds = .005 * np.cos(9 * angles + .15 * np.sin(3 * angles))
    radii += (1 - np.linspace(0, 1, ROWS))[:, None] ** .75 * folds
    return np.stack((radii * ux, CENTER_Y + radii * uy, heights), axis=-1), fallback


def sampled_maps(output, material, source, rows):
    tree, points, triangles, coordinates = source
    images = [node.image for node in material.node_tree.nodes if node.type == "TEX_IMAGE"]
    images = {Path(image.filepath).stem: image for image in images}
    names = ("xuan-gu-robe-basecolor", "xuan-gu-robe-metallic-roughness")
    maps = []
    for filename in names:
        image = images[filename]
        width, height = image.size
        raw = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(raw)
        maps.append(raw.reshape(height, width, 4)[:, :, :3].copy())

    width, height = 768, 640
    us = np.arange(width) / (width - 1) * SECTORS
    vs = np.arange(height) / (height - 1)
    hit_uv = np.zeros((height, width, 2), dtype=np.float32)
    for row, v in enumerate(vs):
        v = min(v / UV_INNER, 1.)
        lo = min(int(v * (ROWS - 1)), ROWS - 2)
        t = v * (ROWS - 1) - lo
        for column, u in enumerate(us):
            start = int(u) % SECTORS
            end = (start + 1) % SECTORS
            f = u - int(u)
            near = (1 - t) * rows[lo, (start, end)] + t * rows[lo + 1, (start, end)]
            point = Vector((1 - f) * near[0] + f * near[1])
            direction = Vector((point.x, point.y - CENTER_Y, 0.)).normalized()
            nearest, _, index, _ = tree.ray_cast(point + .20 * direction, -direction, .22)
            if nearest is None:
                nearest, _, index, _ = tree.find_nearest(point)
            triangle = [points[index] for index in triangles[index]]
            uv = barycentric_transform(nearest, *triangle, *coordinates[index])
            hit_uv[row, column] = uv.x, uv.y

    old_height, old_width = maps[0].shape[:2]
    xy = np.clip(hit_uv, 0., 1.) * np.array((old_width - 1, old_height - 1))
    corner = xy.astype(int)
    x, y = corner[:, :, 0], corner[:, :, 1]
    x_next, y_next = np.minimum(x + 1, old_width - 1), np.minimum(y + 1, old_height - 1)
    fx, fy = [(xy[:, :, axis] - corner[:, :, axis])[..., None] for axis in (0, 1)]

    def sample(frame):
        lower = frame[y, x] * (1 - fx) + frame[y, x_next] * fx
        upper = frame[y_next, x] * (1 - fx) + frame[y_next, x_next] * fx
        return lower * (1 - fy) + upper * fy

    color = sample(maps[0])
    # 连续侧后表面使用统一衣料底色，保留原片分襟及暗内摆的可读层次。
    angle = 2 * np.pi * us / SECTORS
    height_t = np.minimum(vs / UV_INNER, 1.)[:, None]
    trim = np.exp(-((np.abs(np.arctan2(np.sin(angle), np.cos(angle))) - (.51 + .29 * (1 - height_t))) / .024) ** 2)
    hem = np.exp(-((height_t - .026) / .006) ** 2)
    fabric = np.sin(670 * height_t + 66 * angle) * np.cos(106 * angle - 370 * height_t)
    color = .67 * color + .33 * np.array((.175, .306, .450))
    color += (.038 * trim + .024 * hem + .006 * fabric)[..., None] * np.array((.70, .90, 1.))
    color[vs > UV_INNER + .011] = np.array((.047, .073, .124))
    normal = np.broadcast_to(np.array((.5, .5, 1.), dtype=np.float32), color.shape)
    roughness = sample(maps[1])
    roughness[:, :, 1] = np.clip(roughness[:, :, 1], .67, .84)
    roughness[:, :, 2] = .012
    material = atlas.make_material(
        atlas.save_image(output, "xuan-gu-continuous-robe-basecolor", np.clip(color, 0., 1.), False),
        atlas.save_image(output, "xuan-gu-continuous-robe-normal", normal, True),
        atlas.save_image(output, "xuan-gu-continuous-robe-metallic-roughness", roughness, True),
    )
    material.name = "XuanGu_ContinuousRobe"
    return material


def shell(rows, material, rig):
    outer = rows.reshape(-1, 3)
    inner = outer.copy()
    inner[:, :2] = (inner[:, :2] - (0, CENTER_Y)) * .965 + (0, CENTER_Y)
    faces = []
    charts = []

    def quad(indices, uvs):
        faces.append(indices)
        charts.append(uvs)

    offset = ROWS * SECTORS
    for layer in (0, 1):
        for row in range(ROWS - 1):
            for sector in range(SECTORS):
                a, b = sector, (sector + 1) % SECTORS
                first = layer * offset + row * SECTORS
                contour = (first + a, first + b, first + SECTORS + b, first + SECTORS + a)
                u, u_next = a / SECTORS, (a + 1) / SECTORS
                if layer == 0:
                    lo, hi = UV_INNER * np.array((row, row + 1)) / (ROWS - 1)
                    quad(contour, ((u, lo), (u_next, lo), (u_next, hi), (u, hi)))
                else:
                    lo, hi = .945, .985
                    quad(contour[::-1], ((u, hi), (u_next, hi), (u_next, lo), (u, lo)))
    for row in (0, ROWS - 1):
        for sector in range(SECTORS):
            a = row * SECTORS + sector
            b = row * SECTORS + (sector + 1) % SECTORS
            color_v = .001 if row == 0 else UV_INNER - .002
            edge = (a, b, b + offset, a + offset)
            marks = ((sector / SECTORS, color_v), ((sector + 1) / SECTORS, color_v),
                     ((sector + 1) / SECTORS, .953), (sector / SECTORS, .953))
            quad(edge[::-1], marks[::-1]) if row == 0 else quad(edge, marks)

    data = bpy.data.meshes.new("XuanGu_ContinuousRobe")
    data.from_pydata(np.vstack((outer, inner)).tolist(), (), faces)
    data.update()
    uv = data.uv_layers.new()
    for face, corners in zip(data.polygons, charts, strict=True):
        face.use_smooth = True
        for loop, value in zip(face.loop_indices, corners, strict=True):
            uv.data[loop].uv = value
    mesh = bmesh.new()
    mesh.from_mesh(data)
    bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
    mesh.to_mesh(data)
    mesh.free()

    obj = bpy.data.objects.new(data.name, data)
    bpy.context.scene.collection.objects.link(obj)
    data.materials.append(material)
    hips = obj.vertex_groups.new(name="Hips")
    hips.add(list(range(len(data.vertices))), 1., "REPLACE")
    add_deformer(obj, rig)
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source, output = args.source.resolve(), args.output.resolve()
    if file_sha256(source) != SOURCE_SHA:
        raise ValueError("玄骨 v7 底稿指纹不一致")
    output.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(source))
    rig = bpy.data.objects["XuanGu_Rig"]
    parts = [bpy.data.objects[f"XuanGu_{name}"] for name in OUTER]
    body, *old_robe = parts
    shirt_vertices = len(body.data.vertices)
    provenance = original_outer(parts)
    rows, fallback = ring_rows(provenance[0])
    material = sampled_maps(output, body.data.materials[0], provenance, rows)
    trim_upper(body)
    garment = shell(rows, material, rig)
    for obj in old_robe:
        bpy.data.objects.remove(obj, do_unlink=True)
    parts = [object_mesh_report(obj, WELD) for obj in (body, garment)]
    if any(part["status"] != "PASS" or part["normalized"]["inward_components"] for part in parts):
        raise ValueError(f"玄骨腰线和新下袍须为外向闭壳，实测 {parts}")
    model = output / "XuanGu-robe-v8.glb"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(model.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", export_skins=True,
                              export_animations=False, export_all_influences=True)
    receipt = {
        "source_sha256": SOURCE_SHA, "asset_sha256": file_sha256(model),
        "replaced_shells": list(OUTER[1:]), "upper_vertices_before": shirt_vertices,
        "upper_vertices_after": len(body.data.vertices), "new_robe_vertices": len(garment.data.vertices),
        "rest_pattern_fallback_samples": fallback, "rig_bones": len(rig.data.bones),
        "checks": parts, "paid_points": 0,
    }
    (output / "robe-generation.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
