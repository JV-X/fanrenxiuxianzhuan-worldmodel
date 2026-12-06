"""在 Blender 后台检查绑骨姿态，并按需导出静止姿态的 GLB 和 FBX。"""

import argparse
import hashlib
import itertools
import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import addon_utils
import bpy
import numpy as np
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree


UP = Vector((0, 0, 1))
FORWARD_YAW = {"-y": 0, "+x": -90, "+y": 180, "-x": 90}
MASK_NAMES = {"sleeve_left", "sleeve_right", "hem_left", "hem_right", "hair"}
STRETCH_RATIO = 1.5
COMPRESSION_RATIO = 0.5
MAX_DISTORTED_EDGE_FRACTION = 0.01
HUMAN_BONES = (
    "Hips", "Spine", "Head", "Left_UpperArm", "Left_LowerArm", "Left_Hand",
    "Right_UpperArm", "Right_LowerArm", "Right_Hand", "Left_UpperLeg",
    "Left_LowerLeg", "Left_Foot", "Right_UpperLeg", "Right_LowerLeg", "Right_Foot",
)
CAMERAS = {
    "front": (0, -1, 0.06),
    "side": (1, 0, 0.07),
    "rear": (0.36, 1, 0.13),
    "high": (0.20, -0.48, 0.86),
}


@dataclass
class MeshSnapshot:
    points: np.ndarray
    edges: np.ndarray
    face_corners: np.ndarray
    face_sizes: np.ndarray
    triangles: np.ndarray


def mesh_snapshot(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        points = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", points)
        world = np.asarray(evaluated.matrix_world, dtype=np.float64)
        points = points.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
        edges = np.empty(len(mesh.edges) * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", edges)
        corners = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", corners)
        face_sizes = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("loop_total", face_sizes)
        mesh.calc_loop_triangles()
        triangles = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", triangles)
        return MeshSnapshot(points, edges.reshape(-1, 2), corners, face_sizes, triangles.reshape(-1, 3))
    finally:
        evaluated.to_mesh_clear()


def mesh_bounds(objects):
    all_points = np.concatenate([mesh_snapshot(obj).points for obj in objects])
    return Vector(all_points.min(axis=0)), Vector(all_points.max(axis=0))


def tree_points(points):
    tree = KDTree(len(points))
    for index, point in enumerate(points):
        tree.insert(point, index)
    tree.balance()
    return tree


def seam_pairs(reference, weld_distance):
    counts = {}
    for first, second in itertools.chain(
        reference.triangles[:, (0, 1)],
        reference.triangles[:, (1, 2)],
        reference.triangles[:, (2, 0)],
    ):
        edge = (min(first, second), max(first, second))
        counts[edge] = counts.get(edge, 0) + 1
    border = sorted({index for edge, count in counts.items() if count == 1 for index in edge})
    if not border:
        return np.empty((0, 2), dtype=np.int32)

    tree = tree_points(reference.points[border])
    pairs = []
    for index, point in enumerate(reference.points[border]):
        for _, other, _ in tree.find_range(point, weld_distance):
            if index < other:
                pairs.append((border[index], border[other]))
    return np.asarray(pairs, dtype=np.int32).reshape(-1, 2)


def measure_deformation(reference, pose, pairs=None):
    if len(reference.points) != len(pose.points) or not all(
        np.array_equal(getattr(reference, field), getattr(pose, field))
        for field in ("edges", "face_corners", "face_sizes")
    ):
        raise ValueError("摆姿态后顶点连接关系发生变化，无法比较同一个网格")
    if not np.isfinite(pose.points).all():
        raise ValueError("姿态网格含非有限坐标")
    vertices = reference.edges
    reference_length = np.linalg.norm(reference.points[vertices[:, 0]] - reference.points[vertices[:, 1]], axis=1)
    pose_length = np.linalg.norm(pose.points[vertices[:, 0]] - pose.points[vertices[:, 1]], axis=1)
    body_span = float(np.linalg.norm(np.ptp(reference.points, axis=0)))
    measurable = reference_length > max(1e-7, body_span * 1e-6)
    ratios = pose_length[measurable] / reference_length[measurable]
    if pairs is None:
        pairs = seam_pairs(reference, max(1e-6, body_span * 1e-6))
    gaps = np.linalg.norm(pose.points[pairs[:, 0]] - pose.points[pairs[:, 1]], axis=1)
    opens = gaps > max(0.0001, body_span * 0.00005)
    split = np.unique(pairs[opens]).size
    stretch = ratios > STRETCH_RATIO
    compression = ratios < COMPRESSION_RATIO
    edge_candidates = np.flatnonzero(stretch)
    worst = edge_candidates[np.argsort(ratios[edge_candidates])[-5:][::-1]]
    measured_edges = vertices[measurable]
    return {
        "vertices": len(reference.points),
        "measured_edges": len(ratios),
        "edge_ratio_p99": round(float(np.quantile(ratios, 0.99)), 5) if len(ratios) else None,
        "max_edge_ratio": round(float(np.max(ratios)), 5) if len(ratios) else None,
        "edge_stretch_over_1_5": int(np.count_nonzero(stretch)),
        "edge_compression_under_0_5": int(np.count_nonzero(compression)),
        "worst_stretched_edges": [
            {"vertex_indices": measured_edges[i].tolist(), "ratio": round(float(ratios[i]), 5),
             "center_blender_m": np.round(pose.points[measured_edges[i]].mean(axis=0), 6).tolist()}
            for i in worst
        ],
        "split_seam_vertices": int(split),
        "split_seam_pairs": int(np.count_nonzero(opens)),
        "max_seam_gap_m": round(float(gaps.max(initial=0)), 7),
        "max_vertex_motion_m": round(
            float(np.linalg.norm(pose.points - reference.points, axis=1).max(initial=0)), 6
        ),
    }


def intersection_overlaps(snapshots, pairs, reference):
    geometry = {}
    for name, snapshot in snapshots.items():
        triangles = reference[name].triangles
        if not len(triangles):
            continue
        attached = {index: {index} for index in range(len(snapshot.points))}
        for first, second in pairs[name]:
            attached[first].add(second)
            attached[second].add(first)
        triangle_links = [
            set.union(*(attached[index] for index in triangle))
            for triangle in triangles
        ]
        tree = BVHTree.FromPolygons(
            snapshot.points, triangles.tolist(), all_triangles=True
        )
        geometry[name] = (tree, triangles, triangle_links)
    found = {}
    for first, second in itertools.combinations_with_replacement(geometry, 2):
        first_tree, first_triangles, first_links = geometry[first]
        second_tree, second_triangles, _ = geometry[second]
        overlaps = first_tree.overlap(second_tree)
        if first == second:
            found[(first, second)] = {
                (i, j) for i, j in overlaps if i < j and
                not first_links[i].intersection(first_triangles[j])
            }
        else:
            found[(first, second)] = set(overlaps)
    return found


def overlap_summary(reference, posed):
    return [
        {"meshes": [first, second], "rest_pairs": len(reference[first, second]),
         "pose_pairs": len(pairs), "new_pairs": len(pairs - reference[first, second]),
         "lost_all_contacts": first != second and bool(reference[first, second]) and not pairs}
        for (first, second), pairs in posed.items()
        if pairs or reference[first, second]
    ]


def addon_status():
    candidates = sorted(module.__name__ for module in addon_utils.modules()
                        if "auto_rig" in module.__name__.lower() or
                        "autorig" in module.__name__.lower())
    enabled = bpy.context.preferences.addons.keys()
    return {"discovered": candidates, "enabled": [name for name in candidates if name in enabled]}


def asset_meshes(rig):
    shapes = {bone.custom_shape for bone in rig.pose.bones if bone.custom_shape} if rig else set()
    return [obj for obj in bpy.context.scene.objects if obj.type == "MESH" and obj not in shapes]


def import_asset(source):
    if source.suffix.lower() == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False)
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        if source.suffix.lower() == ".fbx":
            bpy.ops.import_scene.fbx(filepath=str(source))
        else:
            gltf_options = bpy.ops.import_scene.gltf.get_rna_type().properties
            hide_shapes = {"disable_bone_shape": True} if "disable_bone_shape" in gltf_options else {}
            bpy.ops.import_scene.gltf(filepath=str(source), **hide_shapes)
    bpy.context.view_layer.update()
    rigs = [obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE"]
    if len(rigs) > 1:
        raise ValueError("需要单角色网格及至多一套骨架")
    rig = rigs[0] if rigs else None
    meshes = asset_meshes(rig)
    if not meshes or any(not obj.data.vertices or not obj.data.polygons for obj in meshes):
        raise ValueError("需要包含顶点及面的角色网格")
    return meshes, rig


def reset_pose(armature):
    armature.animation_data_clear()
    armature.data.pose_position = "POSE"
    for bone in armature.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()


def normalize_asset(meshes, armature, source_forward, target_size, kind):
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0
    if armature:
        reset_pose(armature)
    objects = [*meshes, armature] if armature else meshes
    world = {obj: obj.matrix_world.copy() for obj in objects}
    rotate = Matrix.Rotation(math.radians(FORWARD_YAW[source_forward]), 4, "Z")
    rotated = np.concatenate([mesh_snapshot(mesh).points for mesh in meshes])
    rotated = rotated @ np.array(rotate.to_3x3()).T
    min_x, min_y, min_z = rotated.min(axis=0)
    max_x, max_y, max_z = rotated.max(axis=0)
    span = max_z - min_z if kind == "han-li" else max(max_x - min_x, max_y - min_y)
    if span <= 1e-6:
        raise ValueError("网格没有有效的目标方向尺寸")
    scale = target_size / span if target_size else 1
    origin = Vector(((min_x + max_x) / 2, (min_y + max_y) / 2, min_z))
    transform = Matrix.Scale(scale, 4) @ Matrix.Translation(-origin) @ rotate
    for obj in objects:
        if obj.parent in objects:
            continue
        obj.parent = None
        obj.matrix_world = transform @ world[obj]
        bpy.context.view_layer.update()
    return scale


def select_active(obj):
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def new_armature(name):
    rig = bpy.data.objects.new(name, bpy.data.armatures.new(name))
    bpy.context.collection.objects.link(rig)
    rig.show_in_front = True
    return rig


def add_chains(rig, specs):
    names = [spec[0] for spec in specs]
    if len(set(names)) != len(names) or any(rig.data.bones.get(name) for name in names):
        raise ValueError("导向文件定义了重复的骨骼名")
    select_active(rig)
    world_to_rig = rig.matrix_world.inverted()
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        for name, parent_name, start, end in specs:
            head, tail = world_to_rig @ Vector(start), world_to_rig @ Vector(end)
            if (head - tail).length <= 1e-6:
                raise ValueError(f"{name} 骨骼头尾重合")
            bone = rig.data.edit_bones.new(name)
            bone.head, bone.tail = head, tail
            if parent_name is not None:
                bone.parent = rig.data.edit_bones[parent_name]
                bone.use_connect = (bone.parent.tail - head).length < 1e-6
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()


def add_deformer(mesh, rig):
    if not any(mod.type == "ARMATURE" and mod.object == rig for mod in mesh.modifiers):
        modifier = mesh.modifiers.new("Rig deform", "ARMATURE")
        modifier.object = rig
    if mesh.parent != rig:
        world = mesh.matrix_world.copy()
        mesh.parent = rig
        mesh.matrix_world = world
    bpy.context.view_layer.update()


def smooth_chain_weights(mesh, rig, chain, vertices, blend_at_root=None):
    starts = np.asarray([rig.matrix_world @ rig.data.bones[name].head_local for name in chain])
    ends = np.asarray([rig.matrix_world @ rig.data.bones[name].tail_local for name in chain])
    segments = ends - starts
    lengths = np.linalg.norm(segments, axis=1)
    mileage = np.r_[0, np.cumsum(lengths)]
    centers = (mileage[:-1] + mileage[1:]) / 2
    names = ([blend_at_root] if blend_at_root else []) + chain
    centers = np.r_[0, centers] if blend_at_root else centers
    groups = [mesh.vertex_groups.get(name) or mesh.vertex_groups.new(name=name) for name in names]
    points = np.asarray([mesh.matrix_world @ mesh.data.vertices[i].co for i in vertices]).reshape(-1, 3)
    # 先投影到沿身体的长度，再在相邻骨骼间分配，避免靠得近的尾尖与躯干互相拉扯。
    offsets = points[:, None, :] - starts
    projection = np.clip(np.einsum("vbi,bi->vb", offsets, segments) / lengths**2, 0, 1)
    distances = np.sum((offsets - projection[:, :, None] * segments)**2, axis=2)
    nearest = distances.argmin(axis=1)
    position = mileage[nearest] + projection[np.arange(len(vertices)), nearest] * lengths[nearest]
    latter = np.clip(np.searchsorted(centers, position), 1, len(groups) - 1) if len(groups) > 1 else None
    for i, vertex in enumerate(vertices):
        if latter is None:
            groups[0].add([vertex], 1, "REPLACE")
            continue
        first, second = latter[i] - 1, latter[i]
        fraction = float(np.clip((position[i] - centers[first]) / (centers[second] - centers[first]), 0, 1))
        if fraction < 1:
            groups[first].add([vertex], 1 - fraction, "REPLACE")
        if fraction > 0:
            groups[second].add([vertex], fraction, "REPLACE")


def sample_centerline(points, count):
    line = np.asarray(points, dtype=np.float64)
    if line.ndim != 2 or line.shape[1] != 3 or len(line) < 2 or not np.isfinite(line).all():
        raise ValueError("墨蛟中心线须为从尾尖到头部的三维点列")
    length = np.linalg.norm(np.diff(line, axis=0), axis=1)
    if np.any(length < 1e-5):
        raise ValueError("墨蛟中心线存在重复点或过短点距")
    mileage = np.r_[0, np.cumsum(length)]
    target = np.linspace(0, mileage[-1], count + 1)
    return np.stack([np.interp(target, mileage, line[:, axis]) for axis in range(3)], axis=1)


def build_dragon(meshes, guide):
    count = guide.get("segments", 24)
    if not isinstance(count, int) or not 12 <= count <= 64:
        raise ValueError("墨蛟主链骨骼数须为 12 至 64")
    points = sample_centerline(guide["centerline_blender_m"], count)
    chain = [f"Spine_{index + 1:02}" for index in range(count)]
    specs = [(name, chain[index-1] if index else None, points[index], points[index+1])
             for index, name in enumerate(chain)]
    branches = {}
    for entry in guide.get("branches", []):
        if entry["mesh"] in branches:
            raise ValueError(f"重复的附件分支网格：{entry['mesh']}")
        branch = chain_specs(entry["name"], entry["parent"], entry["points_blender_m"])
        if not branch:
            raise ValueError(f"附件分支 {entry['name']} 至少需要两个端点")
        specs.extend(branch)
        branches[entry["mesh"]] = ([spec[0] for spec in branch], entry["parent"])
    rig = new_armature("MoJiao_Rig")
    add_chains(rig, specs)
    assignments = {entry["mesh"]: entry["bone"] for entry in guide.get("attachments", [])}
    missing = (assignments.keys() | branches.keys()) - {mesh.name for mesh in meshes}
    if missing:
        raise ValueError(f"墨蛟附件网格找不到：{sorted(missing)}")
    if assignments.keys() & branches.keys():
        raise ValueError("同一附件网格须指定一种绑定方式")
    for mesh in meshes:
        add_deformer(mesh, rig)
        for group in list(mesh.vertex_groups):
            mesh.vertex_groups.remove(group)
        vertices = list(range(len(mesh.data.vertices)))
        if mesh.name in assignments:
            bone = assignments[mesh.name]
            if bone not in rig.data.bones:
                raise ValueError(f"网格 {mesh.name} 所指定的附件骨骼 {bone} 不存在")
            smooth_chain_weights(mesh, rig, [bone], vertices)
        elif mesh.name in branches:
            branch, parent = branches[mesh.name]
            smooth_chain_weights(mesh, rig, branch, vertices, parent)
        else:
            smooth_chain_weights(mesh, rig, chain, vertices)
    return rig, chain


def chain_specs(name, parent, points):
    return [(f"{name}_{i + 1:02}", parent if i == 0 else f"{name}_{i:02}", start, end)
            for i, (start, end) in enumerate(itertools.pairwise(points))]


def build_human(meshes, guide):
    if not guide:
        raise ValueError("未绑骨韩立需要人体关节导向文件")
    specs = [(entry["name"], entry.get("parent"), *entry["points_blender_m"])
             for entry in guide["bones"]]
    rig = new_armature("HanLi_Rig")
    add_chains(rig, specs)
    secondary_meshes = {
        entry["mesh"] for entry in guide.get("secondary", []) if not entry.get("mask_group")
    }
    for mesh in meshes:
        if mesh.name in secondary_meshes:
            continue
        select_active(rig)
        mesh.select_set(True)
        bpy.ops.object.parent_set(type="ARMATURE_AUTO")
    return rig


def add_human_secondary(meshes, rig, entries):
    objects = {mesh.name: mesh for mesh in meshes}
    parts = set()
    claimed = {}
    for entry in entries:
        part, name = entry["part"], entry["mesh"]
        if part in parts or part not in MASK_NAMES or name not in objects or not rig.data.bones.get(entry["parent"]):
            raise ValueError(f"次级骨骼分区或父骨骼错误：{part} / {name}")
        mesh = objects[name]
        mask = mesh.vertex_groups.get(entry["mask_group"]) if entry.get("mask_group") else None
        if entry.get("mask_group") and not mask:
            raise ValueError(f"{name} 缺少顶点遮罩 {entry['mask_group']}")
        selected = [(vertex.index, next((group.weight for group in vertex.groups
                                         if group.group == mask.index), 0.0) if mask else 1.0)
                    for vertex in mesh.data.vertices]
        selected = [(index, weight) for index, weight in selected if weight > 1e-5]
        if not selected or len(entry["points_blender_m"]) < 2:
            raise ValueError(f"次级骨骼分区无可用顶点或骨骼端点：{part}")
        occupied = claimed.setdefault(name, set())
        if occupied.intersection(index for index, _ in selected):
            raise ValueError(f"{name} 的次级骨骼分区在 {part} 重叠")
        occupied.update(index for index, _ in selected)
        specs = chain_specs(part, entry["parent"], entry["points_blender_m"])
        add_chains(rig, specs)
        add_deformer(mesh, rig)
        deform_groups = {group.index: group for group in mesh.vertex_groups
                         if rig.data.bones.get(group.name) and rig.data.bones[group.name].use_deform}
        group_weights = {
            index: [(deform_groups[group.group], group.weight * (1 - weight))
                    for group in mesh.data.vertices[index].groups if group.group in deform_groups]
            for index, weight in selected
        }
        for index, _ in selected:
            for group, _ in group_weights[index]:
                group.remove([index])
        # 用独立骨链赋权。遮罩小于 1 时保留一定的主骨架权重。
        names = [spec[0] for spec in specs]
        smooth_chain_weights(mesh, rig, names, [index for index, _ in selected], entry["parent"])
        affected = [mesh.vertex_groups[bone] for bone in [entry["parent"], *names]]
        for index, weight in selected:
            previous = group_weights[index]
            if not any(amount > 0 for _, amount in previous):
                continue
            contributions = {}
            for group in affected:
                contribution = next((item.weight for item in mesh.data.vertices[index].groups
                                     if item.group == group.index), 0.0)
                contributions[group] = contribution * weight
            for group, amount in previous:
                contributions[group] = contributions.get(group, 0.0) + amount
            total = sum(contributions.values())
            for group, amount in contributions.items():
                if amount > 0:
                    group.add([index], amount / total, "REPLACE")
        parts.add(part)
    return sorted(parts)


def rotate_bone(rig, name, world_axis, degrees):
    bone = rig.pose.bones[name]
    basis = (rig.matrix_world @ bone.bone.matrix_local).to_quaternion()
    local_axis = basis.inverted() @ Vector(world_axis)
    bone.rotation_mode = "QUATERNION"
    bone.rotation_quaternion = Quaternion(local_axis, math.radians(degrees)) @ bone.rotation_quaternion


def dragon_poses(chain):
    active = chain[2:-2]
    tail = chain[1:len(chain)//3]
    head = chain[-(len(chain) // 4):]
    return {
        "coil": [(name, UP, 230 / len(active)) for name in active],
        "head-up-tail-sweep": (
            [(name, UP, -73 / len(tail)) for name in tail]
            + [(name, (-1, 0, 0), 49 / len(head)) for name in head]
        ),
    }


def anchor_dragon_trunk(rig, chain, target):
    anchor = rig.pose.bones[chain[len(chain) // 2]]
    root = rig.pose.bones[chain[0]]
    root.matrix = target @ anchor.matrix.inverted() @ root.matrix
    bpy.context.view_layer.update()


def apply_dragon_pose(rig, chain, rest_anchor, rotations):
    reset_pose(rig)
    for name, axis, degrees in rotations:
        rotate_bone(rig, name, axis, degrees)
    bpy.context.view_layer.update()
    anchor_dragon_trunk(rig, chain, rest_anchor)


def write_dragon_motion(glb, output, chain):
    with glb.open("rb") as stream:
        fingerprint = hashlib.file_digest(stream, "sha256").hexdigest()
    _, rig = import_asset(glb)
    if rig is None or any(name not in rig.data.bones for name in chain):
        raise ValueError("GLB 中找不到原有墨蛟骨链")
    if any(rig.data.bones[child].parent != rig.data.bones[parent]
           for parent, child in itertools.pairwise(chain)):
        raise ValueError("GLB 重读后的墨蛟骨链顺序不同")
    reset_pose(rig)
    anchor = chain[len(chain) // 2]
    rest_anchor = rig.pose.bones[anchor].matrix.copy()

    def point(vector):
        return dict(zip("xyz", map(float, vector)))

    def landmarks():
        joints = {"tail_joint": chain[0], "anchor_joint": anchor, "head_joint": chain[-1]}
        return {label: point(rig.matrix_world @ rig.pose.bones[bone].head)
                for label, bone in joints.items()}

    rest = landmarks()
    poses = []
    for name, rotations in dragon_poses(chain).items():
        apply_dragon_pose(rig, chain, rest_anchor, rotations)
        poses.append({
            "name": name,
            "rotations": [{"bone": bone, "axis_blender_world": point(axis), "degrees": degrees}
                          for bone, axis, degrees in rotations],
            "landmarks_blender_m": landmarks(),
        })
    reset_pose(rig)
    manifest = {
        "schema": 1, "model_sha256": fingerprint, "chain_bones": chain, "anchor_bone": anchor,
        "rest_landmarks_blender_m": rest, "poses": poses,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return fingerprint


def human_poses(rig, guide, secondary):
    bones = {name: guide.get("bone_aliases", {}).get(name, name) for name in HUMAN_BONES}
    required = set(bones.values()) - set(rig.data.bones.keys())
    if required:
        raise ValueError(f"人体骨骼映射缺失：{sorted(required)}")
    toward_left = rig.matrix_world.to_3x3() @ (
        rig.data.bones[bones["Left_UpperArm"]].head_local -
        rig.data.bones[bones["Right_UpperArm"]].head_local
    )
    left_sign = 1 if toward_left.x > 0 else -1
    return {
        "arms-raised": [
            (bones["Left_UpperArm"], (0, 1, 0), -95 * left_sign),
            (bones["Right_UpperArm"], (0, 1, 0), 76 * left_sign),
            (bones["Left_LowerArm"], (-1, 0, 0), 28),
            (bones["Right_LowerArm"], (-1, 0, 0), 22),
        ],
        "knee-bent": [
            (bones["Left_UpperLeg"], (-1, 0, 0), 63),
            (bones["Left_LowerLeg"], (1, 0, 0), 95),
            (bones["Right_UpperLeg"], (1, 0, 0), 16),
            (bones["Right_LowerLeg"], (1, 0, 0), 24),
        ],
        "turn": [
            (bones["Hips"], UP, 22), (bones["Spine"], UP, 38), (bones["Head"], UP, 23),
        ] + [(bone.name, (1, 0, 0), 15) for bone in rig.data.bones
             if any(bone.name.startswith(prefix + "_") for prefix in secondary)],
    }


def render_views(meshes, output, pose):
    scene = bpy.context.scene
    if scene.camera is None or scene.camera.name != "Rig preflight camera":
        scene.camera = bpy.data.objects.new("Rig preflight camera", bpy.data.cameras.new("Rig preflight"))
        scene.collection.objects.link(scene.camera)
    camera = scene.camera
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = scene.render.resolution_y = 640
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    display = scene.display.shading
    display.light = "STUDIO"
    display.color_type = "MATERIAL"
    display.background_type = "WORLD"
    display.show_cavity = True
    display.cavity_type = "BOTH"
    if scene.world is None:
        scene.world = bpy.data.worlds.new("Rig preflight")
    scene.world.color = (0.16, 0.16, 0.16)
    for obj in scene.objects:
        if obj not in meshes and obj.type in {"MESH", "LIGHT", "CURVES", "CURVE", "SURFACE", "FONT"}:
            obj.hide_render = True

    low, high = mesh_bounds(meshes)
    center = (low + high) / 2
    extent = (high - low).length
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = extent * 1.15
    camera.data.clip_end = max(100, extent * 10)
    rendered = []
    for view, direction in CAMERAS.items():
        vector = Vector(direction).normalized()
        camera.location = center + vector * extent * 2.5
        camera.rotation_euler = (-vector).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(output / f"{pose}-{view}.png")
        bpy.ops.render.render(write_still=True)
        rendered.append(Path(scene.render.filepath).name)
    return rendered


def export_asset(meshes, rig, output):
    select_active(rig)
    for mesh in meshes:
        mesh.select_set(True)
    glb = output / "rigged.glb"
    fbx = output / "rigged.fbx"
    bpy.ops.export_scene.gltf(
        filepath=str(glb), export_format="GLB", use_selection=True, export_yup=True,
        export_animations=False, export_all_influences=False, export_apply=False,
    )
    bpy.ops.export_scene.fbx(
        filepath=str(fbx), use_selection=True, axis_forward="-Z", axis_up="Y",
        apply_unit_scale=True, apply_scale_options="FBX_SCALE_UNITS", use_mesh_modifiers=False,
        add_leaf_bones=False, bake_anim=False, path_mode="COPY", embed_textures=True,
        object_types={"ARMATURE", "MESH"},
    )
    return [glb.name, fbx.name]


def constrain_skin_for_export(meshes, rig):
    deform = {bone.name for bone in rig.data.bones if bone.use_deform}
    result = {}
    for mesh in meshes:
        groups = {group.index: group for group in mesh.vertex_groups if group.name in deform}
        trimmed, unweighted = 0, 0
        for vertex in mesh.data.vertices:
            weights = [(item.weight, item.group) for item in vertex.groups
                       if item.group in groups and item.weight > 0]
            unweighted += not weights
            if len(weights) <= 4:
                continue
            weights.sort(reverse=True)
            total = sum(weight for weight, _ in weights[:4])
            for weight, group in weights[:4]:
                groups[group].add([vertex.index], weight / total, "REPLACE")
            for _, group in weights[4:]:
                groups[group].remove([vertex.index])
            trimmed += 1
        deformed = any(mod.type == "ARMATURE" and mod.object == rig for mod in mesh.modifiers)
        result[mesh.name] = {
            "armature_modifier": deformed,
            "unweighted_vertices": unweighted,
            "vertices_trimmed_to_four_influences": trimmed,
        }
    bpy.context.view_layer.update()
    return result


def joint_points(rig):
    return np.asarray([rig.matrix_world @ bone.tail for bone in rig.pose.bones])


def run_preflight(kind, source, output, forward, size, guide_path, humanoid_guide_path,
                  *, render, export, motion_json=None):
    if source in {output / "rigged.fbx", output / "rigged.glb"}:
        raise ValueError("输出不能覆盖源文件")
    if motion_json is not None:
        if kind != "mo-jiao" or (not export and source.suffix.lower() != ".glb"):
            raise ValueError("动作清单须使用墨蛟 GLB 或通过 --export 导出墨蛟 GLB")
        if motion_json.suffix.lower() != ".json" or motion_json == output / "rig_report.json":
            raise ValueError("动作清单需要独立于绑骨报告的 JSON 路径")
    discovered = addon_status()
    meshes, rig = import_asset(source)
    # 蒙皮资产导出基础网格，预检和截图也必须使用同一套基础网格。
    unapplied = [
        f"{mesh.name} / {modifier.name} ({modifier.type})"
        for mesh in meshes
        for modifier in mesh.modifiers
        if modifier.type != "ARMATURE" and (modifier.show_viewport or modifier.show_render)
    ]
    if unapplied:
        raise ValueError("请应用或移除以下启用的非骨架修改器后重试，此处需要保证预检与导出网格一致："
                         + "、".join(unapplied))
    output.mkdir(parents=True, exist_ok=True)
    scale = normalize_asset(meshes, rig, forward, size, kind)
    guide_file = guide_path if kind == "mo-jiao" else humanoid_guide_path
    guide = json.loads(guide_file.read_text(encoding="utf-8")) if guide_file else {}
    if kind == "mo-jiao":
        if rig:
            chain = guide.get("chain_bones", sorted(name for name in rig.data.bones.keys()
                                                    if name.startswith("Spine_")))
            if len(chain) < 12 or any(not rig.data.bones.get(name) for name in chain):
                raise ValueError("已绑骨墨蛟须提供至少 12 节主链骨骼，顺序由尾到头")
            if any(rig.data.bones[child].parent != rig.data.bones[parent]
                   for parent, child in itertools.pairwise(chain)):
                raise ValueError("墨蛟主链须由尾到头逐节相连")
        else:
            if not guide:
                raise ValueError("未绑骨墨蛟需要从尾尖到头部的中心线导向文件")
            rig, chain = build_dragon(meshes, guide)
        secondary = []
        poses = dragon_poses(chain)
    else:
        rig = rig or build_human(meshes, guide)
        secondary = add_human_secondary(meshes, rig, guide.get("secondary", []))
        poses = human_poses(rig, guide, secondary)

    reset_pose(rig)
    weights = constrain_skin_for_export(meshes, rig)
    reference = {mesh.name: mesh_snapshot(mesh) for mesh in meshes}
    low, high = mesh_bounds(meshes)
    pairs = {name: seam_pairs(snapshot, max(1e-6, float(np.linalg.norm(np.ptp(snapshot.points, axis=0))) * 1e-6))
             for name, snapshot in reference.items()}
    rest_overlaps = intersection_overlaps(reference, pairs, reference)
    rest_joints = joint_points(rig)
    trunk_rest = rig.pose.bones[chain[len(chain) // 2]].matrix.copy() if kind == "mo-jiao" else None
    failures = any(details["unweighted_vertices"] or not details["armature_modifier"]
                   for details in weights.values())
    report = {
        "asset": source.name, "kind": kind, "blender_version": bpy.app.version_string,
        "auto_rig_pro": discovered,
        "axis_in_blender": {"up": "+Z", "front": "-Y"},
        "axis_for_unity": {"up": "+Y", "front": "+Z", "metres_per_unit": 1},
        "source_forward_in_blender": forward, "applied_scale": scale,
        "rest_bounds_blender_m": {"min": list(low), "max": list(high)},
        "bone_count": len(rig.data.bones), "skin": weights,
        "edge_ratio_limits": {"stretch": STRETCH_RATIO, "compression": COMPRESSION_RATIO,
                              "max_fraction_outside": MAX_DISTORTED_EDGE_FRACTION},
        "secondary_parts": secondary,
        "missing_secondary_parts": sorted(MASK_NAMES - set(secondary)) if kind == "han-li" else [],
        "rest_images": render_views(meshes, output, "rest") if render else [],
        "poses": {},
    }
    for pose, rotations in poses.items():
        if trunk_rest is not None:
            apply_dragon_pose(rig, chain, trunk_rest, rotations)
        else:
            reset_pose(rig)
            for name, axis, degrees in rotations:
                rotate_bone(rig, name, axis, degrees)
            bpy.context.view_layer.update()
        posed = {mesh.name: mesh_snapshot(mesh) for mesh in meshes}
        measures = {name: measure_deformation(reference[name], snapshot, pairs[name])
                    for name, snapshot in posed.items()}
        motion = float(np.linalg.norm(joint_points(rig) - rest_joints, axis=1).max())
        mesh_motion = max(measure["max_vertex_motion_m"] for measure in measures.values())
        no_motion = motion < 1e-5 or mesh_motion < 1e-5
        failures |= no_motion or any(
            measure["split_seam_vertices"]
            or measure["edge_stretch_over_1_5"] > MAX_DISTORTED_EDGE_FRACTION * measure["measured_edges"]
            or measure["edge_compression_under_0_5"] > MAX_DISTORTED_EDGE_FRACTION * measure["measured_edges"]
            for measure in measures.values()
        )
        report["poses"][pose] = {
            "joint_motion_m": round(motion, 6),
            "meshes": measures,
            "triangle_contacts": overlap_summary(rest_overlaps, intersection_overlaps(posed, pairs, reference)),
            "images": render_views(meshes, output, pose) if render else [],
        }
        if trunk_rest is not None:
            report["poses"][pose]["landmarks_blender_m"] = {
                "tail_tip": list(rig.matrix_world @ rig.pose.bones[chain[0]].head),
                "trunk": list(rig.matrix_world @ rig.pose.bones[chain[len(chain) // 2]].head),
                "head": list(rig.matrix_world @ rig.pose.bones[chain[-1]].tail),
            }
    reset_pose(rig)
    report["status"] = "FAIL" if failures else "NEEDS_VISUAL_REVIEW"
    # 保留不合格样本的证据，便于复核；报告状态用于决定是否进入下一工序。
    report["exports"] = export_asset(meshes, rig, output) if export else []
    if motion_json is not None:
        glb = output / "rigged.glb" if export else source
        fingerprint = write_dragon_motion(glb, motion_json, chain)
        report["motion_manifest"] = {"file": str(motion_json), "model_sha256": fingerprint}
    (output / "rig_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("mo-jiao", "han-li"))
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-forward", choices=tuple(FORWARD_YAW), required=True,
                        help="文件导入 Blender 后模型实际正面所在方向，例如 --source-forward=-y")
    parser.add_argument("--size-m", type=float, help="墨蛟水平最长尺寸或韩立身高，单位米")
    parser.add_argument("--dragon-guide", type=Path)
    parser.add_argument("--human-guide", type=Path)
    parser.add_argument("--no-render", action="store_true")
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--motion-json", type=Path, help="以实际墨蛟 GLB 写动作清单及三处关节点")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if not args.source.is_file() or args.source.suffix.lower() not in {".blend", ".glb", ".fbx"}:
        parser.error("请提供已存在的 .blend、.glb 或 .fbx 文件")
    if args.size_m is not None and (not math.isfinite(args.size_m) or args.size_m <= 0):
        parser.error("目标尺寸须为正有限值")
    report = run_preflight(
        args.kind, args.source.resolve(), args.output.resolve(), args.source_forward, args.size_m,
        args.dragon_guide, args.human_guide, render=not args.no_render, export=args.export,
        motion_json=args.motion_json.resolve() if args.motion_json else None,
    )
    print(f"绑骨检查结果 {report['status']}，报告 {args.output / 'rig_report.json'}")
    if report["status"] == "FAIL":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
