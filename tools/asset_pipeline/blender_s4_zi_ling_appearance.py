"""修整紫灵绑定版的贴肩金片和前裙垂褶，复用披帛、面纱和原骨架。"""

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, load_glb
from blender_s4_ji_yin_material import srgb
from blender_s4_zi_ling_material import atlas, channels
from blender_s4_zi_ling_rig import bind, rest_drift, rest_geometry


MODEL = "ZiLing-P2-rigged"
BODY = "ZiLingP2_00"
SHOULDERS = ("ZiLingP2_20", "ZiLingP2_21")
ARCHIVE_BLEND_SHA = "dbc99e5f0afaf72459b1bcd932e93bb5bf02c50dbffabfebcafb2a557e71e037"


def points_world(obj):
    return np.asarray([tuple(obj.matrix_world @ vertex.co) for vertex in obj.data.vertices])


def surface_tree(obj, lower, upper):
    points = points_world(obj)
    obj.data.calc_loop_triangles()
    faces = [tuple(tri.vertices) for tri in obj.data.loop_triangles
             if np.any((points[tri.vertices[:], 2] > lower) & (points[tri.vertices[:], 2] < upper))]
    return BVHTree.FromPolygons(points.tolist(), faces, all_triangles=True)


def fit_shoulder(obj, skin):
    points = points_world(obj)
    x, y, z = points.T
    heights = np.full(len(points), np.nan)
    for index, (px, py) in enumerate(zip(x, y, strict=True)):
        contact, _, _, _ = skin.ray_cast(Vector((px, py, 1.405)), Vector((0, 0, -1)), .15)
        if contact is not None:
            heights[index] = contact.z
    x = (np.abs(x) - .137) * 30
    y = (y + .118) * 30
    basis = np.column_stack((np.ones_like(x), x, y, x*x, x*y, y*y))
    on_shoulder = np.isfinite(heights) & (heights > 1.29)
    fit = np.linalg.lstsq(basis[on_shoulder], heights[on_shoulder], rcond=None)[0]
    # 用平滑肩面压低卷边，同时在高曲率两端留下原分片轮廓。
    shift = np.clip(.58 * (basis @ fit + .003 - z), -.030, .007)
    neighborhood = KDTree(len(points))
    for index, point in enumerate(points):
        neighborhood.insert(Vector(point), index)
    neighborhood.balance()
    normal_gradient = np.zeros((len(points), 2))
    for index, point in enumerate(points):
        nearby = [other for _, other, _ in neighborhood.find_range(Vector(point), .007)]
        design = np.column_stack((points[nearby, :2] - point[:2], np.ones(len(nearby))))
        slope = np.linalg.lstsq(design, shift[nearby], rcond=.02)[0]
        normal_gradient[index] = slope[:2]
    adjusted = points.copy()
    adjusted[:, 2] += shift
    normals = np.asarray([tuple(normal.vector) for normal in obj.data.corner_normals])
    loops = np.asarray([loop.vertex_index for loop in obj.data.loops])
    normals[:, :2] -= normal_gradient[loops] * normals[:, 2, None]
    apply_geometry(obj, adjusted, normals)
    original_gap = (z - heights)[on_shoulder]
    adjusted_gap = original_gap + shift[on_shoulder]
    return {"samples": int(on_shoulder.sum()),
            "old_gap_median_mm": float(np.median(original_gap) * 1000),
            "new_gap_median_mm": float(np.median(adjusted_gap) * 1000),
            "old_gap_p95_mm": float(np.quantile(original_gap, .95) * 1000),
            "new_gap_p95_mm": float(np.quantile(adjusted_gap, .95) * 1000)}


def apply_geometry(obj, points, normals):
    inverse = obj.matrix_world.inverted()
    for vertex, point in zip(obj.data.vertices, points, strict=True):
        vertex.co = inverse @ Vector(point)
    normals /= np.maximum(np.linalg.norm(normals, axis=1)[:, None], 1e-12)
    obj.data.update()
    obj.data.normals_split_custom_set(normals.tolist())


def skirt_base(points):
    x, y, z = points.T
    width = np.interp(z, (.04, .27, .51, .72, .90, 1.07), (.239, .221, .198, .175, .150, .129))
    across = (x + .003) / width
    center = np.interp(z, (.04, .25, .50, .75, .97, 1.11), (-.335, -.318, -.309, -.296, -.280, -.275))
    depth = center + .095 * across**2 + .007 * np.cos(9.8 * across + 1.4)
    front = 1 - atlas.smooth(-.273, -.156, y)
    vertical = 1 - atlas.smooth(1., 1.12, z)
    side = 1 - atlas.smooth(.83, 1.15, np.abs(across))
    shaped = points.copy()
    shaped[:, 1] += .94 * front * vertical * side * (depth - y)
    return shaped


def soften_return_shell(body):
    points = points_world(body)
    normals = np.asarray([tuple(normal.vector) for normal in body.data.corner_normals])
    loops = np.asarray([loop.vertex_index for loop in body.data.loops])
    # 用形变雅可比的逆转置同步回写法线，保持未改的脸、发、肩肤的原光照。
    step = np.eye(3) * .0005
    dx, dy, dz = [
        1000 * (skirt_base(points + delta)[:, 1] - skirt_base(points - delta)[:, 1])[loops]
        for delta in step
    ]
    dy = np.maximum(.1, dy)
    nx, ny, nz = normals.T
    adjusted = np.column_stack((dy*nx - dx*ny, ny, dy*nz - dz*ny))
    apply_geometry(body, skirt_base(points), adjusted)


def skirt_width(z):
    return np.interp(z, (.057, .23, .51, .72, .90, 1.03, 1.16), (.195, .167, .149, .125, .107, .086, .066))


def skirt_depth(u, z):
    center = np.interp(z, (.055, .25, .50, .75, .92, 1.03, 1.16),
                      (-.350, -.329, -.320, -.311, -.293, -.282, -.277))
    return center + .054*u*u + .006*np.cos(11.1*u + .63*z + .14) + .0018*np.sin(z*18 - 7*u)


def new_skirt_surface(body):
    """在旧裁片断边区域补上连贯的经向布面，两边叠进原布片。"""
    old_surface = surface_tree(body, .04, 1.18)
    columns, rows = 33, 36
    uu, tt = np.meshgrid(np.linspace(-1, 1, columns), np.linspace(0, 1, rows))
    u, t = uu.ravel(), tt.ravel()
    z = (.057 + .007*np.sin(6*u) + .009*u*u) * (1 - t) + 1.160*t
    x = u * skirt_width(z) - .003
    y = skirt_depth(u, z)
    for index, (px, pz) in enumerate(zip(x, z, strict=True)):
        contact, _, _, _ = old_surface.ray_cast(Vector((px, -.8, pz)), Vector((0, 1, 0)), .9)
        if contact is None:
            continue
        seam = max(float(atlas.smooth(.83, 1, abs(u[index]))), float(atlas.smooth(.995, 1.16, pz)))
        y[index] = (1-seam)*min(y[index], contact.y-.0025) + seam*(contact.y+.007)
    outside = np.column_stack((x, y, z))
    vertices = np.concatenate((outside, outside + (0, .0021, 0)))
    count = len(outside)
    faces = []
    for row in range(rows-1):
        for col in range(columns-1):
            start = row*columns + col
            face = (start, start+1, start+1+columns, start+columns)
            faces.extend((face, tuple(index+count for index in reversed(face))))
    edge = list(range(columns))
    edge.extend(row*columns + columns-1 for row in range(1, rows))
    edge.extend(range(count-2, count-columns-1, -1))
    edge.extend(row*columns for row in range(rows-2, 0, -1))
    faces.extend((right, left, left+count, right+count) for left, right in zip(edge, edge[1:] + edge[:1]))
    data = bpy.data.meshes.new("ZiLing-Front-Skirt")
    data.from_pydata(vertices.tolist(), [], faces)
    data.update()
    obj = bpy.data.objects.new("ZiLingP2_Skirt_00", data)
    bpy.context.collection.objects.link(obj)
    uv_coords = np.column_stack(((u+1)/2, t))
    uv = data.uv_layers.new(name=body.data.uv_layers.active.name)
    for loop in data.loops:
        uv.data[loop.index].uv = uv_coords[loop.vertex_index % count]
    for face in data.polygons:
        face.use_smooth = True
    return obj, y.reshape(rows, columns)


def paint_skirt(obj, depth, output, reference):
    tex_t, tex_u = np.meshgrid(np.linspace(0, 1, 1024), np.linspace(-1, 1, 512), indexing="ij")
    z = (.057+.007*np.sin(6*tex_u)+.009*tex_u*tex_u)*(1-tex_t)+1.160*tex_t
    x = tex_u*skirt_width(z)-.003
    # 光泽沿布面保留同款紫绸与金线，取样于修好的新布深度。
    rows, cols = depth.shape
    horizontal = np.array([np.interp(tex_u[0], np.linspace(-1, 1, cols), line) for line in depth])
    y = np.array([np.interp(tex_t[:, 0], np.linspace(0, 1, rows), line)
                  for line in horizontal.T]).T
    positions = np.column_stack((x.ravel(), y.ravel(), z.ravel()))
    normals = np.broadcast_to((0., -1., 0.), positions.shape)
    color, roughness, metallic, relief = channels(0, positions, normals, reference)
    shape = tex_u.shape
    dy, dx = np.gradient(relief.reshape(shape))
    normal = np.stack((-42*dx, -42*dy, np.ones(shape)), axis=2)
    normal = .5 + .5*normal / np.linalg.norm(normal, axis=2, keepdims=True)
    mr = np.stack((np.ones(shape), roughness.reshape(shape), metallic.reshape(shape)), axis=2)
    base = atlas.save_image(output, "zi-ling-front-silk-basecolor", srgb(color.reshape(*shape, 3)), False)
    detail = atlas.save_image(output, "zi-ling-front-silk-normal", normal, True)
    packed = atlas.save_image(output, "zi-ling-front-silk-metallic-roughness", mr, True)
    material = atlas.make_material(base, detail, packed)
    material.name = "ZiLing-front-silk"
    obj.data.materials.append(material)


def inherited_state(meshes, skeleton, anchors):
    def weights(obj):
        return tuple(tuple((obj.vertex_groups[influence.group].name, influence.weight)
                           for influence in vertex.groups) for vertex in obj.data.vertices)
    return {
        "bones": tuple((bone.name, bone.parent.name if bone.parent else None,
                        tuple(tuple(row) for row in bone.matrix_local)) for bone in skeleton.data.bones),
        "anchors": tuple((obj.name, obj.parent_bone, tuple(tuple(row) for row in obj.matrix_world)) for obj in anchors),
        "weights": {obj.name: weights(obj) for obj in meshes},
    }


def save_candidate(source, output, reference):
    if source.parent == output:
        raise ValueError("修形候选应输出到独立目录")
    source_blend_sha = file_sha256(source)
    source_glb_sha = file_sha256(source.with_suffix(".glb"))
    archived = json.loads((source.parent / "rig-report.json").read_text())
    if source_blend_sha != ARCHIVE_BLEND_SHA or source_glb_sha != archived["output_sha256"]:
        raise ValueError("紫灵 v3 绑定源的 Blender 指纹不符")
    bpy.ops.wm.open_mainfile(filepath=str(source))
    output.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    meshes = [obj for obj in scene.objects if obj.type == "MESH"]
    rig = next(obj for obj in scene.objects if obj.type == "ARMATURE")
    anchors = [obj for obj in scene.objects if obj.name.startswith("VeilMount_")]
    original = inherited_state(meshes, rig, anchors)
    original_geometry = rest_geometry(meshes)
    body = scene.objects[BODY]
    skin = surface_tree(body, 1.26, 1.392)
    shoulder_report = {name: fit_shoulder(scene.objects[name], skin) for name in SHOULDERS}
    soften_return_shell(body)
    bpy.context.view_layer.update()
    repaired, depth = new_skirt_surface(body)
    paint_skirt(repaired, depth, output, atlas.read_reference(reference))
    # 与同高度的原裙片使用同一套下身权重，原有权重按顶点逐条保留。
    bind(repaired, rig)
    before_join = inherited_state(meshes, rig, anchors)
    if before_join != original:
        raise ValueError("肩裙修形改动了已有骨链、权重或面纱挂点")
    unchanged = [obj for obj in meshes if obj.name not in {BODY, *SHOULDERS}]
    if {obj.name: original_geometry[obj.name] for obj in unchanged} != rest_geometry(unchanged):
        raise ValueError("肩裙以外的顶点发生变化")
    repaired.data.calc_loop_triangles()
    patch_triangles = len(repaired.data.loop_triangles)
    bpy.ops.object.select_all(action="DESELECT")
    repaired.select_set(True)
    body.select_set(True)
    bpy.context.view_layer.objects.active = body
    bpy.ops.object.join()
    merged = inherited_state(meshes, rig, anchors)
    merged["weights"][BODY] = merged["weights"][BODY][:len(original["weights"][BODY])]
    if merged != original:
        raise ValueError("合并新裙片后原有绑定发生变化")
    bpy.context.view_layer.update()
    scenery = rest_geometry(meshes)
    if set(scenery) != set(original_geometry):
        raise ValueError("紫灵分件数发生变化")
    before = sum(len(faces) for _, faces in original_geometry.values())
    after = sum(len(faces) for _, faces in scenery.values())
    if after != before + patch_triangles:
        raise ValueError("合并前裙时已有三角面意外变化")
    blend_path = output / f"{MODEL}.blend"
    glb_path = output / f"{MODEL}.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    bpy.ops.export_scene.gltf(filepath=str(glb_path), export_format="GLB", export_animations=False,
                              export_all_influences=False, export_apply=False)
    load_glb(glb_path)
    rebound = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    # 有多材质的裙身仍回读为一个蒙皮部件。
    drift = rest_drift(scenery, rest_geometry(rebound))
    if drift > 1e-6:
        raise ValueError(f"紫灵修形版 GLB 回读偏移 {drift:.8f} 米")
    report = {
        "source_sha256": source_glb_sha,
        "source_blend_sha256": source_blend_sha,
        "output_sha256": file_sha256(glb_path),
        "meshes": len(rebound),
        "bones": len(original["bones"]),
        "anchors": sorted(row[0] for row in original["anchors"]),
        "bind_max_vertex_drift_m": drift,
        "triangles": after,
        "front_skirt_added_triangles": patch_triangles,
        "inherited_weights_unchanged": True,
        "shoulders": shoulder_report,
    }
    (output / "rig-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("character", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    character = args.character.resolve()
    source = character / "rig-local-v3" / f"{MODEL}.blend"
    reference = character / "generated/p2-separate-veil-input/ZiLing-P2-Apose-front.png"
    save_candidate(source, args.output.resolve(), reference)


if __name__ == "__main__":
    main()
