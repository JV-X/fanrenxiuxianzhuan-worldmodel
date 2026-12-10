"""为闭合慕兰配角彩版制作可复跑的本地人形骨架和肩部细件。"""

import argparse
import json
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, load_glb
from blender_rig import (MAX_DISTORTED_EDGE_FRACTION, add_chains, add_deformer, measure_deformation,
                         mesh_snapshot, new_armature, reset_pose, rotate_bone, seam_pairs)
from blender_s4_qu_hun_material import smooth
from blender_s4_zi_ling_rig import rest_geometry


SOURCES = {
    "bi-shen-shi": ("BiShenShi", "5591b9c031e23c84c241719c1938e50e2773ef8badc20248b0b94cc2b54385d4"),
    "ku-yao": ("KuYao", "4930ce4b39e24b3aad8b3f7526c86fd400ba8d1c7b7728171d729b6cc75ef592"),
}


def make_rig(role, name):
    bi = role == "bi-shen-shi"
    waist, chest, neck, head = (1.079, 1.247, 1.46, 1.571) if bi else (1.093, 1.279, 1.518, 1.600)
    trunk = ((0, -.007, waist), (0, -.009, waist+.095), (0, -.019, chest), (0, -.021, neck),
             (0, -.035, head), (0, -.027, head+.168))
    names = ("Hips", "Spine", "Chest", "Neck", "Head")
    joints = [(label, names[index-1] if index else None, trunk[index], trunk[index+1])
              for index, label in enumerate(names)]
    arms = ((.085, -.023, 1.45), (.183, -.021, 1.423), (.299, -.045, 1.163),
            (.367, -.081, .965), (.388, -.110, .846)) if bi else (
            (.079, -.014, 1.47), (.173, -.023, 1.435), (.282, -.047, 1.203),
            (.374, -.120, .989), (.396, -.161, .841))
    legs = ((.146, .004, .996), (.205, .018, .516), (.258, .023, .117),
            (.289, -.087, .038), (.320, -.154, .028)) if bi else (
            (.134, -.009, .990), (.166, .005, .507), (.199, .019, .098),
            (.216, -.101, .033), (.236, -.174, .022))
    for side, sign in (("Left", 1), ("Right", -1)):
        for parent, labels, points in (
            ("Chest", ("Shoulder", "UpperArm", "LowerArm", "Hand"), arms),
            ("Hips", ("UpperLeg", "LowerLeg", "Foot", "Toes"), legs),
        ):
            flipped = tuple((sign*x, y, z) for x, y, z in points)
            for label, start, end in zip(labels, flipped[:-1], flipped[1:], strict=True):
                name_for_side = f"{side}_{label}"
                joints.append((name_for_side, parent, start, end))
                parent = name_for_side
    rig = new_armature(name + "_Rig")
    add_chains(rig, joints)
    return rig


def body_weights(role, points):
    x, y, z = points.T
    width = abs(x)
    bi = role == "bi-shen-shi"
    # 两人的下袍与双袖都在一个闭壳中。袖口和袍脚用高度、横距及前后位置共同识别。
    sleeve_edge = np.interp(z, (.76, .92, 1.03, 1.14, 1.27, 1.43),
                           (.31, .30, .264, .218, .204, .199))
    sleeve = smooth(sleeve_edge - .058, sleeve_edge + .070, width) * smooth(.734, .824, z)
    sleeve *= (1 - smooth(1.360, 1.497, z)) * (1 - smooth(.075, .158, y) * smooth(1.04, 1.30, z))
    hand_core = smooth(.310, .395, width) * smooth(.747, .816, z) * (1 - smooth(.974, 1.070, z))
    sleeve = np.maximum(sleeve, hand_core)
    if bi:
        shoulder = smooth(1.280, 1.401, z) * smooth(.132, .227, -x)
        sleeve *= 1 - .84 * shoulder
    else:
        shoulder = smooth(1.274, 1.412, z) * smooth(.131, .231, width)
        sleeve *= 1 - .87 * shoulder
    wrist = 1 - smooth(.887, 1.015, z)
    elbow = 1 - smooth(1.089, 1.265, z)

    lower = (1 - smooth(.978, 1.120, z)) * (1 - sleeve)
    leg = lower * (.36 + .64 * (1 - smooth(.180, .321, z)))
    knee = 1 - smooth(.407, .593, z)
    foot = (1 - smooth(.101, .250 if bi else .188, z))
    toe = 1 - smooth(-.149, -.076, y)
    head = smooth(1.496 if bi else 1.553, 1.584 if bi else 1.628, z)
    head *= 1 - smooth(.081, .129, width)
    neck = smooth(1.458 if bi else 1.504, 1.542 if bi else 1.576, z) * (1 - head)
    neck *= 1 - smooth(.065, .112, width)
    spine = 1 - smooth(1.155, 1.313 if bi else 1.341, z)
    upper = 1 - sleeve - lower
    core = upper * (1 - head - neck)
    fields = {
        "Head": upper * head,
        "Neck": upper * neck,
        "Chest": core * (1-spine),
        "Spine": core * spine * smooth(1.067, 1.156, z),
        "Hips": core * spine * (1 - smooth(1.067, 1.156, z)) + lower - leg,
    }
    left = smooth(-.115, .115, x)
    for side, mask, share in (("Left", x >= 0, left), ("Right", x < 0, 1-left)):
        arm = sleeve * mask
        shin = leg * share * knee
        fields.update({
            f"{side}_UpperArm": arm * (1-wrist) * (1-elbow),
            f"{side}_LowerArm": arm * (1-wrist) * elbow,
            f"{side}_Hand": arm * wrist,
            f"{side}_UpperLeg": leg * share * (1-knee),
            f"{side}_LowerLeg": shin * (1-foot),
            f"{side}_Foot": shin * foot * (1-toe),
            f"{side}_Toes": shin * foot * toe,
        })
    return fields


def body_skin(role, snapshot):
    # GLB 的 UV 接缝会拆点，先按位置合并用于平滑，再映射到原网格。
    _, indices, restore = np.unique(np.round(snapshot.points * 1e6).astype(np.int64),
                                    axis=0, return_index=True, return_inverse=True)
    fields = body_weights(role, snapshot.points[indices])
    if role == "ku-yao":
        return {name: values[restore] for name, values in fields.items()}
    edges = np.unique(np.sort(restore[snapshot.edges], axis=1), axis=0)
    first, second = edges[edges[:, 0] != edges[:, 1]].T
    counts = np.bincount(np.r_[first, second], minlength=len(indices))
    weights = np.stack(list(fields.values()), axis=1)
    z = snapshot.points[indices, 2]
    width = abs(snapshot.points[indices, 0])
    strength = .59 * smooth(.254, .367, width) * smooth(.723, .840, z) * (1 - smooth(1.294, 1.349, z))
    for _ in range(8):
        totals = np.zeros_like(weights)
        np.add.at(totals, first, weights[second])
        np.add.at(totals, second, weights[first])
        smoothed = np.divide(totals, np.maximum(counts, 1)[:, None])
        weights += strength[:, None] * (smoothed - weights)
    return dict(zip(fields, weights[restore].T, strict=True))


def bind(obj, rig, fields):
    weights = np.stack(list(fields.values()), axis=1)
    if np.any(weights < -1e-6) or not np.allclose(weights.sum(axis=1), 1):
        raise ValueError(f"{obj.name} 蒙皮权重未归一")
    indices = np.argsort(-weights, axis=1, kind="stable")[:, :4]
    amounts = np.take_along_axis(weights, indices, axis=1)
    amounts[amounts < 1e-5] = 0
    amounts /= amounts.sum(axis=1, keepdims=True)
    names = tuple(fields)
    groups = {slot: obj.vertex_groups.new(name=names[slot]) for slot in sorted(set(indices[amounts > 0]))}
    for vertex, (slots, values) in enumerate(zip(indices, amounts, strict=True)):
        for slot, value in zip(slots, values, strict=True):
            if value:
                groups[slot].add([vertex], float(value), "REPLACE")
    add_deformer(obj, rig)


def closed_detail(name, points, faces, material):
    surface = bpy.data.meshes.new(name)
    surface.from_pydata(points, [], faces)
    mesh = bmesh.new()
    try:
        mesh.from_mesh(surface)
        bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
        for face in mesh.faces:
            face.smooth = True
        mesh.to_mesh(surface)
    finally:
        mesh.free()
    obj = bpy.data.objects.new(name, surface)
    bpy.context.collection.objects.link(obj)
    surface.materials.append(material)
    return obj


def detail_material(name, color, roughness, metallic):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1)
    material.use_nodes = True
    node = material.node_tree.nodes.get("Principled BSDF")
    node.inputs["Base Color"].default_value = (*color, 1)
    node.inputs["Roughness"].default_value = roughness
    node.inputs["Metallic"].default_value = metallic
    return material


def surface_at(tree, x, z, rear):
    start, direction = (.7, -1) if rear else (-.7, 1)
    point, _, _, _ = tree.ray_cast(Vector((x, start, z)), Vector((0, direction, 0)))
    if point is None:
        raise ValueError("衣甲细件超出已核闭壳轮廓")
    return point.y


def shoulder_detail(tree):
    # 在闭壳兽首上方补前额翠石及深金座，两层闭合并随胸甲。
    iris = detail_material("BiShenShi_ShoulderJade", (.020, .137, .072), .33, .24)
    frame = detail_material("BiShenShi_ChasedBronze", (.238, .119, .027), .42, .65)
    x, z = -.218, 1.491
    y = surface_at(tree, x, z, rear=False)
    result = []
    for name, radius, depth, material in (("JadeSocket", .025, .006, frame), ("ShoulderJade", .018, .010, iris)):
        points = []
        rings = ((-1., 0.), (-.78, .62), (0, 1.), (.79, .62), (1., 0.))
        for along, ring in rings:
            count = 1 if not ring else 24
            for index in range(count):
                angle = 2*np.pi*index/24
                points.append((x + radius*ring*np.cos(angle),
                               y - depth + along*.010 - .009,
                               z + radius*.68*ring*np.sin(angle)))
        faces = [(0, 1+j, 1+(j+1)%24) for j in range(24)]
        for offset in (1, 25):
            faces.extend((offset+j, offset+(j+1)%24, offset+(j+1)%24+24, offset+j+24) for j in range(24))
        faces.extend((49+j, 49+(j+1)%24, len(points)-1) for j in range(24))
        result.append(closed_detail(name, points, faces, material))
    return result


def mantle_detail(tree):
    # 用贴合背壳的两块薄布建立真实搭边，避免肩背仍像一整块硬板。
    cloth = detail_material("KuYao_AshWeave", (.083, .113, .112), .79, .03)
    result = []
    cols, rows = 15, 23
    for sign, label in ((-1, "Right"), (1, "Left")):
        points = []
        for offset in (-.001, .004):
            for row in range(rows):
                down = row/(rows-1)
                for col in range(cols):
                    side = col/(cols-1)
                    x = sign*(.025 + (.151 - .053*down)*side)
                    z = 1.487 - .184*down - .041*(side-.25)**2
                    depth = .006 + (.016 + .013*side)*np.sin(np.pi*down) + .006*side**5
                    y = surface_at(tree, x, z, rear=True) + depth + offset
                    points.append((x, y, z))
        layer = rows*cols
        faces = []
        for row in range(rows-1):
            for col in range(cols-1):
                start = row*cols+col
                ring = (start, start+1, start+1+cols, start+cols)
                faces.extend((ring, tuple(index+layer for index in reversed(ring))))
        border = (list(range(cols)) + [row*cols+cols-1 for row in range(1,rows)] +
                  [layer-cols+col for col in range(cols-2,-1,-1)] + [row*cols for row in range(rows-2,0,-1)])
        faces.extend((nxt, start, start+layer, nxt+layer) for start,nxt in zip(border,border[1:]+border[:1],strict=True))
        result.append(closed_detail(f"BackMantle_{label}", points, faces, cloth))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=SOURCES)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    name, expected = SOURCES[args.role]
    if file_sha256(args.source) != expected:
        raise ValueError("配角彩版指纹与绑定输入不符")
    load_glb(args.source.resolve())
    body, = (obj for obj in bpy.context.scene.objects if obj.type == "MESH")
    body.name = name + "_Body"
    source = mesh_snapshot(body)
    tree = BVHTree.FromPolygons(source.points, source.triangles.tolist(), all_triangles=True)
    details = shoulder_detail(tree) if args.role == "bi-shen-shi" else mantle_detail(tree)
    # 细件共用底色、法线和金属粗糙图，并使用自身独立的材质常量。
    add_detail_maps(details)
    objects = [body, *details]
    baseline = rest_geometry(objects)
    rig = make_rig(args.role, name)
    bind(body, rig, body_skin(args.role, source))
    for item in details:
        bind(item, rig, {"Chest": np.ones(len(item.data.vertices))})
    poses = {}
    seam = seam_pairs(source, 1e-6)
    probes = {
        "elbow": [("Left_LowerArm", (1,0,0), 36), ("Right_UpperArm", (1,0,0), -24)],
        "knee": [("Left_UpperLeg", (-1,0,0), 33), ("Left_LowerLeg", (1,0,0), 55)],
        "turn": [("Chest", (0,0,1), 17), ("Head", (0,0,1), 26)],
    }
    for pose, joints in probes.items():
        for joint, axis, angle in joints:
            rotate_bone(rig, joint, axis, angle)
        report = measure_deformation(source, mesh_snapshot(body), seam)
        allowed = MAX_DISTORTED_EDGE_FRACTION * report["measured_edges"]
        report["edge_probe_passed"] = (report["split_seam_pairs"] == 0 and
            max(report["edge_stretch_over_1_5"], report["edge_compression_under_0_5"]) <= allowed)
        poses[pose] = report
        reset_pose(rig)
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    model = output / (name + "-rigged.glb")
    bpy.ops.wm.save_as_mainfile(filepath=str(model.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", export_animations=False, export_all_influences=False)
    load_glb(model)
    imported = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    drift = rest_position_drift(baseline, rest_geometry(imported))
    if drift > 4e-6:
        raise ValueError(f"导出后绑定位姿偏差 {drift:.8f} 米")
    (output/"rig-report.json").write_text(json.dumps({
        "source_sha256": expected, "output_sha256": file_sha256(model),
        "armature_bones": 21, "skinned_parts": len(imported),
        "details": [obj_name for obj_name in baseline if obj_name != name + "_Body"],
        "bind_max_vertex_drift_m": drift, "poses": poses, "added_tripo_credits": 0,
    }, ensure_ascii=False, indent=2)+"\n")


def rest_position_drift(before, after):
    if before.keys() != after.keys():
        raise ValueError("绑骨导出后分件名变化")
    largest = 0.
    for name, (points, faces) in before.items():
        imported, imported_faces = after[name]
        if len(faces) != len(imported_faces):
            raise ValueError(f"{name} 导出后三角面数变化")
        for reference, observed in ((points, imported), (imported, points)):
            tree = KDTree(len(reference))
            for index, point in enumerate(reference):
                tree.insert(point, index)
            tree.balance()
            largest = max(largest, max(tree.find(point)[2] for point in observed))
    return largest


def add_detail_maps(details):
    # 对每种常量材质建立最小可回读贴图，与主衣面的 PBR 通道一致。
    from blender_s4_qu_hun_material import make_material
    from blender_s4_fracture import image_texture

    def solid(label, rgb, linear):
        rgba = np.ones((16, 16, 4), dtype=np.float32)
        rgba[..., :3] = rgb
        return image_texture(label, rgba, linear=linear)

    for item in details:
        if not item.data.uv_layers:
            item.data.uv_layers.new(name="UVMap")
        coords = np.asarray([tuple(v.co) for v in item.data.vertices])
        span = np.maximum(1e-6, np.ptp(coords[:, (0, 2)], axis=0))
        uv = (coords[:, (0, 2)] - coords[:, (0, 2)].min(axis=0)) / span
        for loop in item.data.loops:
            item.data.uv_layers.active.data[loop.index].uv = uv[loop.vertex_index]
        source = item.active_material
        shader = source.node_tree.nodes.get("Principled BSDF")
        from blender_s4_ji_yin_material import srgb
        base = solid(item.name + "_color", srgb(np.asarray(shader.inputs["Base Color"].default_value[:3])), False)
        norm = solid(item.name + "_normal", (.5, .5, 1), True)
        mr = solid(item.name + "_surface", (1, shader.inputs["Roughness"].default_value,
                                            shader.inputs["Metallic"].default_value), True)
        material = make_material(base, norm, mr)
        material.name = source.name + "_PBR"
        item.data.materials.clear()
        item.data.materials.append(material)


if __name__ == "__main__":
    main()
