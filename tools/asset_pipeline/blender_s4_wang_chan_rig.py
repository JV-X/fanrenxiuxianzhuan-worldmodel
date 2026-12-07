"""在保留王蝉闭合白模部件及顶点顺序的前提下绑定 Humanoid。"""

import argparse
import hashlib
import heapq
import json
import sys
from collections import defaultdict
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_rig import (
    MAX_DISTORTED_EDGE_FRACTION, add_chains, add_deformer, import_asset,
    measure_deformation, mesh_snapshot, new_armature, reset_pose, rotate_bone, select_active,
)
from blender_qc import object_mesh_report


PARTS = {f"WangChan_{index:02}" for index in range(34)}
SIDES = ((1, "Left"), (-1, "Right"))
RIM_FANS = (109, 143, 628, 2924)


def repair_robe_rims(robe):
    """将横跨手脚的补面换成连结双层布料的窄裙边和袖边。"""
    snapshot = mesh_snapshot(robe)
    half = len(snapshot.points) // 2
    thickness = np.linalg.norm(snapshot.points[:half] - snapshot.points[half:], axis=1)
    if len(snapshot.points) != 7828 or not np.allclose(thickness, .00062, atol=.00001):
        raise ValueError("王蝉衣袍内外壳顺序已变，请重新确认补面与裙边")
    source_polygons = {tuple(sorted(face.vertices)): face.index for face in robe.data.polygons}
    source_loop_uv = {layer.name: [tuple(loop.uv) for loop in layer.data] for layer in robe.data.uv_layers}
    source_corners = [{robe.data.loops[index].vertex_index: index for index in face.loop_indices}
                      for face in robe.data.polygons]
    bm = bmesh.new()
    bm.from_mesh(robe.data)
    try:
        source_vertex = bm.verts.layers.int.new("wang_chan_source_vertex")
        bm.verts.ensure_lookup_table()
        vertices = list(bm.verts)
        for index, vertex in enumerate(vertices):
            vertex[source_vertex] = index
        centers = [vertices[i + offset] for offset in (0, half) for i in RIM_FANS]
        removed = {face for center in centers for face in center.link_faces}
        removed_ids = sorted(source_polygons[tuple(sorted(vertex[source_vertex] for vertex in face.verts))]
                             for face in removed)
        if len(removed) != 144:
            raise ValueError("王蝉袍口补面数量已变，请重新核对原模型")
        border = {edge for face in removed for edge in face.edges
                  if all(vertex.index < half for vertex in edge.verts)
                  and sum(neighbor in removed for neighbor in edge.link_faces) == 1}
        bmesh.ops.delete(bm, geom=list(removed), context="FACES_ONLY")
        if not border or any(not edge.is_boundary for edge in border):
            raise ValueError("王蝉袍口边缘未露出完整的封边环")
        uv_layers = list(bm.loops.layers.uv.values())
        for edge in sorted(border, key=lambda item: tuple(sorted(vertex.index for vertex in item.verts))):
            outer_start, = edge.link_loops
            outer_end = outer_start.link_loop_next
            start, end = outer_start.vert, outer_end.vert
            inner_start, inner_end = (vertices[vertex.index + half] for vertex in (start, end))
            inner_edge = bm.edges.get((inner_start, inner_end))
            if inner_edge is None or not inner_edge.is_boundary:
                raise ValueError("王蝉袍口内外层边缘不对应")
            inner, = inner_edge.link_loops
            corners = {loop.vert: loop for loop in (outer_start, outer_end, inner, inner.link_loop_next)}
            bridge = bm.faces.new((end, start, inner_start, inner_end))
            bridge.material_index = outer_start.face.material_index
            bridge.smooth = outer_start.face.smooth
            for loop in bridge.loops:
                for layer in uv_layers:
                    loop[layer].uv = corners[loop.vert][layer].uv
        if any(center.link_faces for center in centers):
            raise ValueError("被拆下的补面中心仍与衣袍相连")
        bmesh.ops.delete(bm, geom=centers, context="VERTS")
        if any(not edge.is_manifold or not edge.is_contiguous for edge in bm.edges):
            raise ValueError("王蝉裙边封口未闭合")
        bm.to_mesh(robe.data)
    finally:
        bm.free()
    robe.data.update()
    qc = object_mesh_report(robe, 1e-6)
    if qc["status"] != "PASS" or qc["normalized"]["inward_components"]:
        raise ValueError("王蝉裙边未通过闭合与法线检测")
    vmap = [item.value for item in robe.data.attributes["wang_chan_source_vertex"].data]
    face_map = [source_polygons.get(tuple(sorted(vmap[vertex] for vertex in face.vertices)), -1)
                for face in robe.data.polygons]
    retained_uv = 0
    for layer in robe.data.uv_layers:
        original_uv = source_loop_uv[layer.name]
        for face in robe.data.polygons:
            source = face_map[face.index]
            if source < 0:
                continue
            for index in face.loop_indices:
                source_vertex_id = vmap[robe.data.loops[index].vertex_index]
                original = source_corners[source][source_vertex_id]
                if tuple(layer.data[index].uv) != original_uv[original]:
                    raise ValueError(f"王蝉衣袍原面 {source} 的 UV 顶点变动")
                retained_uv += 1
    robe.data.attributes.remove(robe.data.attributes["wang_chan_source_vertex"])
    return {"removed_faces": removed_ids, "bridge_faces": [index for index, source in enumerate(face_map) if source < 0],
            "face_source_ids": face_map, "verified_uv_corners": retained_uv}


def build_rig():
    specs = [
        ("Hips", None, (0, -.013, .935), (0, -.012, 1.090)),
        ("Spine", "Hips", (0, -.012, 1.090), (0, -.002, 1.290)),
        ("Chest", "Spine", (0, -.002, 1.290), (0, .011, 1.466)),
        ("Neck", "Chest", (0, .011, 1.466), (0, .011, 1.555)),
        ("Head", "Neck", (0, .011, 1.555), (0, .035, 1.729)),
        ("HairBack", "Head", (0, .068, 1.665), (0, .141, 1.408)),
        ("HairBackTip", "HairBack", (0, .141, 1.408), (0, .186, 1.172)),
    ]
    for side, prefix in SIDES:
        def append_chain(parent, chain):
            for (name, start), (_, end) in zip(chain, chain[1:]):
                bone = f"{prefix}_{name}"
                specs.append((bone, parent, (side * start[0], *start[1:]), (side * end[0], *end[1:])))
                parent = bone

        append_chain("Chest", (
            ("Shoulder", (.057, .009, 1.435)),
            ("UpperArm", (.163, .004, 1.431)),
            ("LowerArm", (.255, -.015, 1.213)),
            ("Hand", (.379, -.101, 1.004)),
            ("End", (.440, -.132, .875)),
        ))
        append_chain("Hips", (
            ("UpperLeg", (.097, -.012, .935)),
            ("LowerLeg", (.128, -.040, .513)),
            ("Foot", (.151, -.009, .118)),
            ("Toes", (.184, -.130, .032)),
            ("End", (.206, -.202, .026)),
        ))
        specs.extend((
            (f"{prefix}_Sleeve", f"{prefix}_LowerArm", (side * .366, -.071, 1.040),
             (side * .358, -.055, .927)),
            (f"{prefix}_HairFront", "Head", (side * .058, -.045, 1.607),
             (side * .050, -.141, 1.342)),
        ))
    rig = new_armature("WangChan_Rig")
    add_chains(rig, specs)
    rig.show_in_front = True
    return rig


def smoothstep(low, high, value):
    t = min(1., max(0., (value - low) / (high - low)))
    return t * t * (3 - 2 * t)


def merge(weights, target, amount):
    for name, value in weights.items():
        target[name] += value * amount


def torso_weights(z):
    spine = smoothstep(.995, 1.173, z)
    chest = smoothstep(1.155, 1.346, z)
    neck = smoothstep(1.472, 1.580, z)
    return {"Hips": (1 - spine) * (1 - chest), "Spine": spine * (1 - chest),
            "Chest": (1 - neck) * chest, "Neck": neck * chest}


def legs_weights(x, y, z, robe=False):
    left = smoothstep(-.047 if robe else -.030, .047 if robe else .030, x)
    pelvis = smoothstep(.695, 1.040, z) if robe else smoothstep(.743, .995, z)
    # 后摆靠近屈膝时的小腿，增加随动以减少布面截入下身。
    knee_height = z - .20 * abs(y) if robe else z
    knee_follow = .63 + .27 * smoothstep(0, .165, y) if robe else 1.
    knee = (1 - smoothstep(.337, .641, knee_height)) * knee_follow
    ankle = 0. if robe else 1 - smoothstep(.064, .159, z)
    toes = 0. if robe else (1 - smoothstep(-.161, -.104, y)) * (1 - smoothstep(.055, .091, z))
    weights = defaultdict(float, Hips=pelvis)
    for side, factor in (("Left", left), ("Right", 1 - left)):
        merge({
            f"{side}_UpperLeg": (1 - knee) * (1 - ankle),
            f"{side}_LowerLeg": knee * (1 - ankle),
            f"{side}_Foot": ankle * (1 - toes),
            f"{side}_Toes": ankle * toes,
        }, weights, (1 - pelvis) * factor)
    return weights


def arm_weights(side, x, y, z, sleeve=False):
    # 以沿 A 姿臂轴的距离做交界过渡，衣袖的下沿与同侧前臂同动。
    axis = .43 * (x - .163) - .16 * (y - .004) - .88 * (z - 1.431)
    elbow = smoothstep(.172, .322, axis)
    wrist = smoothstep(.433, .540, axis) if not sleeve else 0.
    drape = .43 * smoothstep(.385, .527, axis) if sleeve else 0.
    return {f"{side}_UpperArm": (1 - elbow) * (1 - wrist),
            f"{side}_LowerArm": elbow * (1 - wrist) * (1 - drape),
            f"{side}_Sleeve": elbow * drape, f"{side}_Hand": wrist}


def sleeve_masks(snap):
    points = snap.points
    neighbors = [[] for _ in points]
    for (first, second), distance in zip(snap.edges, np.linalg.norm(
            points[snap.edges[:, 0]] - points[snap.edges[:, 1]], axis=1), strict=True):
        neighbors[first].append((second, distance))
        neighbors[second].append((first, distance))

    # 肩腋以下袖壳和袍脚之间有空气间隙，沿网格找连通袖壳可避开大袖横跨裙摆的投影。
    lower = {index for index, point in enumerate(points) if point[2] < 1.193}
    left, right = [], []
    while lower:
        pending = [lower.pop()]
        section = []
        while pending:
            node = pending.pop()
            section.append(node)
            for adjacent, _ in neighbors[node]:
                if adjacent in lower:
                    lower.remove(adjacent)
                    pending.append(adjacent)
        x = points[section, 0]
        if x.min() > .128 and x.max() > .37:
            left.extend(section)
        if x.max() < -.128 and x.min() < -.37:
            right.extend(section)
    if min(len(left), len(right)) < 120:
        raise ValueError("王蝉宽袖定位失败，检查白模网格或站姿是否变更")

    excluded = set(left + right)
    torso = [index for index, (x, _, z) in enumerate(points)
             if index not in excluded and (z < 1.150 or abs(x) < .079)]

    def distances(seeds):
        best = np.full(len(points), np.inf)
        best[seeds] = 0
        queue = [(0., index) for index in seeds]
        heapq.heapify(queue)
        while queue:
            total, node = heapq.heappop(queue)
            if total > best[node]:
                continue
            for adjacent, distance in neighbors[node]:
                candidate = total + distance
                if candidate < best[adjacent]:
                    best[adjacent] = candidate
                    heapq.heappush(queue, (candidate, adjacent))
        return best

    arm = np.minimum(distances(left), distances(right))
    body = distances(torso)
    if not np.isfinite(arm + body).all():
        raise ValueError("王蝉衣袍网格不能从袖口连到衣身")
    return np.array([smoothstep(0, 1, distance) for distance in body / (arm + body)])


def robe_weights(x, y, z, arm):
    weights = defaultdict(float)
    if z < 1.061:
        leg = 1 - smoothstep(.92, 1.061, z)
        merge(legs_weights(x, y, z, robe=True), weights, leg)
        merge(torso_weights(z), weights, 1 - leg)
    else:
        merge(torso_weights(z), weights, 1)

    side = "Left" if x >= 0 else "Right"
    for name in tuple(weights):
        weights[name] *= 1 - arm
    merge(arm_weights(side, abs(x), y, z, sleeve=True), weights, arm)
    return weights


def part_weights(index, x, y, z):
    if index == 1:
        return legs_weights(x, y, z)
    if index in {6, 7}:
        return arm_weights("Left" if index == 6 else "Right", abs(x), y, z)
    if index in {3, 4, 8, 9, 10, 11, 12, 14, 15}:
        base = 1 - smoothstep(1.452, 1.660, z)
        tip = 1 - smoothstep(1.260, 1.451, z)
        return {"Head": 1 - base, "HairBack": base * (1 - tip), "HairBackTip": base * tip}
    if index in {24, 25}:
        tail = 1 - smoothstep(1.384, 1.568, z)
        return {"Head": 1 - tail, f"{'Left' if index == 25 else 'Right'}_HairFront": tail}
    if index in {2, 22, 23}:
        head = smoothstep(1.497, 1.571, z)
        return {"Head": head, "Neck": 1 - head}
    return {"Head": 1.}


def source_layout(mesh):
    snap = mesh_snapshot(mesh)
    hashes = {}
    for label, array in (("vertex_positions", snap.points), ("triangles", snap.triangles)):
        hashes[label] = hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()
    return {"vertices": len(snap.points), "triangle_count": len(snap.triangles), **hashes}


def bind_mesh(mesh, rig):
    snapshot = mesh_snapshot(mesh)
    index = int(mesh.name[-2:])
    sleeves = sleeve_masks(snapshot) if index == 0 else None
    groups = defaultdict(list)
    for vertex, (x, y, z) in enumerate(snapshot.points):
        weights = robe_weights(x, y, z, sleeves[vertex]) if index == 0 else part_weights(index, x, y, z)
        choices = sorted(weights.items(), key=lambda item: (-item[1], item[0]))
        choices = [(name, value) for name, value in choices[:4] if value > 1e-5]
        total = sum(value for _, value in choices)
        if not total:
            raise ValueError(f"{mesh.name} 第 {vertex} 个顶点没有权重")
        for name, weight in choices:
            groups[name].append((vertex, weight / total))
    for name, points in groups.items():
        vertex_group = mesh.vertex_groups.new(name=name)
        for vertex, weight in points:
            vertex_group.add([vertex], weight, "REPLACE")
    add_deformer(mesh, rig)
    return {name: len(points) for name, points in sorted(groups.items())}


def pose_specs():
    forward = (-1, 0, 0)
    backward = (1, 0, 0)
    return {
        "shoe-toes": [("Left_Toes", backward, 28), ("Right_Toes", backward, 28)],
        "walking-stride": [("Left_UpperLeg", forward, 23), ("Left_LowerLeg", backward, 27),
                           ("Right_UpperLeg", backward, 17), ("Right_LowerLeg", backward, 9),
                           ("Right_Toes", backward, 16), ("Left_UpperArm", backward, 14),
                           ("Right_UpperArm", forward, 16)],
        "running-stride": [("Right_UpperLeg", forward, 41), ("Right_LowerLeg", backward, 50),
                           ("Left_UpperLeg", backward, 26), ("Left_LowerLeg", backward, 35),
                           ("Left_Toes", backward, 22), ("Left_UpperArm", forward, 31),
                           ("Right_UpperArm", backward, 25)],
        "high-knee-robe": [("Left_UpperLeg", forward, 59), ("Left_LowerLeg", backward, 79),
                          ("Right_UpperLeg", backward, 12), ("Right_LowerLeg", backward, 14)],
        "wide-sleeves": [("Left_UpperArm", (0, 1, 0), -44), ("Right_UpperArm", (0, 1, 0), 44),
                         ("Left_LowerArm", forward, 22), ("Right_LowerArm", forward, 22)],
    }


def preview_pose(meshes, output, label):
    scene = bpy.context.scene
    if scene.camera is None:
        camera = bpy.data.objects.new("WangChanPoseCamera", bpy.data.cameras.new("WangChanPoseCamera"))
        scene.collection.objects.link(camera)
        scene.camera = camera
        camera.data.type = "ORTHO"
        world = bpy.data.worlds.new("WangChanPoseWorld")
        world.use_nodes = True
        nodes = world.node_tree.nodes
        background = next((node for node in nodes if node.type == "BACKGROUND"), None)
        if not background:
            background = nodes.new("ShaderNodeBackground")
            shader_out = nodes.new("ShaderNodeOutputWorld")
            world.node_tree.links.new(background.outputs[0], shader_out.inputs[0])
        background.inputs[0].default_value = (.54, .58, .64, 1)
        background.inputs[1].default_value = .64
        scene.world = world
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 12
        scene.cycles.use_denoising = True
        scene.render.resolution_x = scene.render.resolution_y = 560
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
    camera = scene.camera
    points = np.concatenate([mesh_snapshot(mesh).points for mesh in meshes])
    lower, upper = points.min(0), points.max(0)
    center = Vector((lower + upper) / 2)
    span = max(upper - lower)
    camera.data.ortho_scale = span * 1.24
    direction = Vector((-.84, -1, .17)).normalized()
    camera.location = center + direction * span * 2.2
    camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = str(output / f"{label}.png")
    bpy.ops.render.render(write_still=True)


class RobePoseCorrection:
    """离线保持布边长度，并对已蒙皮的裤腿外壳做接触排斥。"""

    CONTACT_SAMPLES = np.array(((1/3, 1/3, 1/3), (.5, .5, 0), (0, .5, .5), (.5, 0, .5),
                                (.64, .18, .18), (.18, .64, .18), (.18, .18, .64)))

    def __init__(self, robe, trousers):
        halfway = len(robe.points) // 2
        self.outer_count = halfway
        self.outer_faces = robe.triangles[np.all(robe.triangles < halfway, axis=1)]
        self.outer_face_list = self.outer_faces.tolist()
        self.face_vertices = [frozenset(face) for face in self.outer_face_list]
        self.hem_faces = robe.points[self.outer_faces, 2].mean(axis=1) < 1.0
        self.can_contact = np.all(robe.points[self.outer_faces, 2] < .976, axis=1)
        self.skirt = np.flatnonzero(robe.points[:halfway, 2] < .97)
        self.edge_start, self.edge_end = robe.edges[np.all(robe.edges < halfway, axis=1)].T
        self.length = np.linalg.norm(robe.points[self.edge_start] - robe.points[self.edge_end], axis=1)
        self.degree = np.maximum(1, np.bincount(self.edge_start, minlength=halfway) +
                                 np.bincount(self.edge_end, minlength=halfway))[:, None]
        x, _, z = robe.points[:halfway].T
        self.freedom = np.ones(halfway)
        self.freedom[(z > 1.1) & (abs(x) < .11)] = .16
        self.freedom[(z > .94) & (z < 1.2) & (abs(x) < .21)] = .12
        self.edge_freedom = (self.freedom[self.edge_start] + self.freedom[self.edge_end])[:, None]
        self.body_faces = trousers.triangles[np.all(trousers.triangles < len(trousers.points) // 2, axis=1)].tolist()

    def settle(self, robe, trousers, label):
        half = self.outer_count
        first, second = self.edge_start, self.edge_end
        start = (robe.points[:half] + robe.points[half:]) * .5
        offset = robe.points[half:] - robe.points[:half]
        offset *= .00031 / np.maximum(np.linalg.norm(offset, axis=1), .00001)[:, None]
        points = start.copy()
        body = BVHTree.FromPolygons(trousers.points, self.body_faces, all_triangles=True)
        for step in range(240):
            direction = points[first] - points[second]
            length = np.linalg.norm(direction, axis=1)
            wanted = np.clip(length, self.length * .92, self.length * 1.12)
            transfer = (1 - wanted / np.maximum(length, 1e-9))[:, None] * direction / self.edge_freedom
            move = np.stack([np.bincount(second, transfer[:, axis], minlength=half) -
                             np.bincount(first, transfer[:, axis], minlength=half) for axis in range(3)], axis=1)
            points += 1.74 * move * self.freedom[:, None] / self.degree
            points += (start - points) * .0008 * (1 - .60 * self.freedom[:, None])
            if step % 6 != 0 and step != 239:
                continue
            for index in self.skirt:
                points[index] += self.contact_push(body, points[index], .065, .025)
            cloth = BVHTree.FromPolygons(points, self.outer_face_list, all_triangles=True)
            for face in sorted({face for face, _ in cloth.overlap(body) if self.can_contact[face]}):
                vertices = self.outer_faces[face]
                for sample in self.CONTACT_SAMPLES:
                    push = self.contact_push(body, sample @ points[vertices], .055, .022)
                    points[vertices] += .58 * sample[:, None] * push / (sample @ sample)
        outer = points - offset
        self.relax_folds(outer, body)
        # 小步解开跑步的叠襟，避免大步平滑把密集的袖缝拉长。
        if label == "running-stride":
            self.relax_folds(outer, body, hem_only=False, steps=96, strength=.12, spread=0)
        else:
            self.relax_folds(outer, body, hem_only=False)
        return np.concatenate((outer, outer + 2 * offset))

    def self_intersections(self, points, hem_only=True):
        cloth = BVHTree.FromPolygons(points[:self.outer_count], self.outer_face_list, all_triangles=True)
        return [(first, second) for first, second in cloth.overlap(cloth) if first < second and
                (not hem_only or self.hem_faces[first] or self.hem_faces[second]) and
                self.face_vertices[first].isdisjoint(self.face_vertices[second])]

    def relax_folds(self, points, body, *, hem_only=True, steps=24, strength=.24, spread=2):
        first, second = self.edge_start, self.edge_end
        count = self.outer_count

        def average(data):
            return np.column_stack([np.bincount(first, data[second, axis], minlength=count) +
                                    np.bincount(second, data[first, axis], minlength=count)
                                    for axis in range(data.shape[1])]) / self.degree

        for step in range(steps):
            if step % 3 == 0:
                hits = self.self_intersections(points, hem_only=hem_only)
                if not hits:
                    return
                affected = np.zeros((count, 1))
                affected[np.unique(self.outer_faces[np.asarray(hits)])] = 1.
                for _ in range(spread):
                    affected = np.maximum(affected, .56 * average(affected))
            points += (average(points) - points) * strength * affected
            for index in np.flatnonzero(affected[:, 0] > .025):
                points[index] += .7 * self.contact_push(body, points[index], .025, .008)

    @staticmethod
    def contact_push(body, point, distance, maximum):
        nearest, normal, _, _ = body.find_nearest(point, distance)
        if nearest is None:
            return 0.
        direction = np.asarray(normal)
        signed = np.dot(point - np.asarray(nearest), direction)
        return direction * np.clip(.013 - signed, 0., maximum)


def store_pose_correction(robe, rig, label, posed, corrected):
    basis = robe.data.shape_keys.key_blocks[0] if robe.data.shape_keys else robe.shape_key_add(name="Basis")
    to_world = np.asarray(rig.matrix_world)
    to_rig = np.asarray(rig.matrix_world.inverted())
    bone_transforms = [to_world @ np.asarray(rig.pose.bones[group.name].matrix) @
                       np.asarray(rig.data.bones[group.name].matrix_local.inverted()) @ to_rig
                       for group in robe.vertex_groups]
    transforms = np.array([sum(bone_transforms[g.group][:3, :3] * g.weight for g in vertex.groups) /
                           sum(g.weight for g in vertex.groups) for vertex in robe.data.vertices])
    to_mesh = np.asarray(robe.matrix_world.to_3x3().inverted())
    local_delta = np.linalg.solve(transforms, (corrected - posed)[..., None])[..., 0] @ to_mesh.T
    shape = robe.shape_key_add(name=f"WangChan-{label}", from_mix=False)
    shape.data.foreach_set("co", (np.array([tuple(point.co) for point in basis.data]) + local_delta).ravel())
    shape.value = 1.
    bpy.context.view_layer.update()
    error = np.linalg.norm(mesh_snapshot(robe).points - corrected, axis=1).max()
    if error > .00001:
        raise ValueError(f"王蝉 {label} 衣袍修正回放不一致：{error:.6f} m")
    return shape, float(error)


def measure_poses(meshes, rig, output, render):
    # 衣袍与下身和双手在原白模就有重叠，报告原值、动作值与新增量。
    sampled_names = {"WangChan_00", "WangChan_01", "WangChan_06", "WangChan_07"}
    sampled = {mesh.name: mesh for mesh in meshes if mesh.name in sampled_names}
    robe_name, body_name = "WangChan_00", "WangChan_01"
    robe = sampled[robe_name]
    reference = {name: mesh_snapshot(mesh) for name, mesh in sampled.items()}
    cloth = RobePoseCorrection(reference[robe_name], reference[body_name])

    def robe_overlaps(snapshots):
        trees = {name: BVHTree.FromPolygons(snap.points, snap.triangles.tolist(), all_triangles=True)
                 for name, snap in snapshots.items()}
        robe = trees.pop("WangChan_00")
        return {name: len(robe.overlap(tree)) for name, tree in trees.items()}

    robe_rest_before = reference[robe_name]
    full_rest_before = len(cloth.self_intersections(robe_rest_before.points, hem_only=False))
    half = cloth.outer_count
    outer = robe_rest_before.points[:half].copy()
    offset = robe_rest_before.points[half:] - outer
    body_rest = BVHTree.FromPolygons(reference[body_name].points, cloth.body_faces, all_triangles=True)
    cloth.relax_folds(outer, body_rest, hem_only=False)
    result = np.concatenate((outer, outer + offset))
    max_rest_move = np.linalg.norm(result - robe_rest_before.points, axis=1).max()
    if max_rest_move > .012:
        raise ValueError(f"王蝉静止衣襟平整超出一厘米量级：{max_rest_move:.6f} m")
    local = np.asarray(robe.matrix_world.inverted())
    robe.data.vertices.foreach_set("co", (result @ local[:3, :3].T + local[:3, 3]).ravel())
    robe.data.update()
    bpy.context.view_layer.update()
    reference[robe_name] = mesh_snapshot(robe)
    cloth = RobePoseCorrection(reference[robe_name], reference[body_name])
    rest_repair = {"max_displacement_m": float(max_rest_move), "self_overlaps_before": full_rest_before,
                   "self_overlaps_after": len(cloth.self_intersections(reference[robe_name].points, hem_only=False))}
    intersections = robe_overlaps(reference)
    self_contact_rest = len(cloth.self_intersections(reference[robe_name].points))
    robe_self_contact_rest = len(cloth.self_intersections(reference[robe_name].points, hem_only=False))
    report = {}
    for label, angles in pose_specs().items():
        for bone, axis, degrees in angles:
            rotate_bone(rig, bone, axis, degrees)
        bpy.context.view_layer.update()
        posed = {name: mesh_snapshot(mesh) for name, mesh in sampled.items()}
        uncorrected = robe_overlaps(posed)
        self_contact_before = len(cloth.self_intersections(posed[robe_name].points))
        key = None
        replay_error = None
        if label != "shoe-toes":
            solved = cloth.settle(posed[robe_name], posed[body_name], label)
            key, replay_error = store_pose_correction(robe, rig, label, posed[robe_name].points, solved)
            posed[robe_name] = mesh_snapshot(robe)
        deformation = {name: measure_deformation(reference[name], shape) for name, shape in posed.items()}
        edge_gate = all(max(row["edge_stretch_over_1_5"], row["edge_compression_under_0_5"])
                        <= MAX_DISTORTED_EDGE_FRACTION * row["measured_edges"] and not row["split_seam_vertices"]
                        for row in deformation.values())
        overlaps = robe_overlaps(posed)
        self_contact_after = len(cloth.self_intersections(posed[robe_name].points))
        robe_self_contact_after = len(cloth.self_intersections(posed[robe_name].points, hem_only=False))
        if render and label != "shoe-toes":
            preview_pose(meshes, output, label)
        report[label] = {"edge_gate": edge_gate, "contact_gate": not any(intersections.values()) and
                         not any(overlaps.values()) and not (robe_self_contact_rest or robe_self_contact_after),
                         "shape_key": key.name if key else None, "shape_key_replay_error_m": replay_error,
                         "hem_self_overlaps": {"rest": self_contact_rest, "uncorrected_pose": self_contact_before,
                                               "posed": self_contact_after},
                         "full_robe_self_overlaps": {"rest": robe_self_contact_rest, "posed": robe_self_contact_after},
                         "deformation": deformation, "robe_overlaps": {
            name: {"rest": intersections[name], "uncorrected_pose": uncorrected[name], "posed": overlaps[name]}
            for name in overlaps
        }}
        if label == "shoe-toes":
            points = reference["WangChan_01"].points
            delta = np.linalg.norm(posed["WangChan_01"].points - points, axis=1)
            report[label]["toe_movement_m"] = {side: float(delta[
                (points[:, 0] * sign > .1) & (points[:, 2] < .055) & (points[:, 1] < -.16)
            ].max()) for sign, side in SIDES}
        if key:
            key.value = 0.
        reset_pose(rig)
    return report, rest_repair


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = args.source.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    meshes, previous = import_asset(source)
    if previous or {mesh.name for mesh in meshes} != PARTS:
        raise ValueError("王蝉源文件须为未绑骨的 WangChan_00～WangChan_33 网格")
    bpy.context.scene.unit_settings.system = "METRIC"
    rig = build_rig()
    parts = {}
    for mesh in sorted(meshes, key=lambda obj: obj.name):
        layout = source_layout(mesh)
        repair = repair_robe_rims(mesh) if mesh.name == "WangChan_00" else None
        assembled = source_layout(mesh) if repair else layout
        points = mesh_snapshot(mesh).points
        weights = bind_mesh(mesh, rig)
        after = source_layout(mesh)
        if assembled["triangles"] != after["triangles"] or not np.allclose(points, mesh_snapshot(mesh).points, atol=1e-7):
            raise ValueError(f"{mesh.name} 的原白模顶点或三角面顺序变化")
        parts[mesh.name] = {**assembled, "weighted_bones": weights}
        if repair:
            parts[mesh.name]["rim_repair"] = {"source": layout, **repair}
    poses, rest_repair = measure_poses(meshes, rig, output, args.preview)
    parts["WangChan_00"]["rest_repair"] = rest_repair
    parts["WangChan_00"].update(source_layout(next(mesh for mesh in meshes if mesh.name == "WangChan_00")))
    select_active(rig)
    for mesh in meshes:
        mesh.select_set(True)
    blender = output / "WangChan-rigged-whitebox.blend"
    glb = output / "WangChan-rigged-whitebox.glb"
    fbx = output / "WangChan-rigged-whitebox.fbx"
    bpy.ops.wm.save_as_mainfile(filepath=str(blender))
    bpy.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", use_selection=True,
                              export_animations=False, export_all_influences=False, export_apply=False)
    bpy.ops.export_scene.fbx(filepath=str(fbx), use_selection=True, add_leaf_bones=False, bake_anim=False,
                             use_mesh_modifiers=False, object_types={"ARMATURE", "MESH"})
    report = {
        "source": source.name, "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "files": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in (blender, glb, fbx)},
        "part_count": len(parts), "parts": parts,
        "bones": {bone.name: {"parent": bone.parent.name if bone.parent else None,
                 "head_blender_m": list(bone.head_local), "tail_blender_m": list(bone.tail_local)}
                  for bone in rig.data.bones},
        "poses": poses,
        "prescribed_pose_gate": all(pose["edge_gate"] and pose["contact_gate"] for pose in poses.values()),
        "unityReplays": [{"shape": poses[label]["shape_key"], "bones": [
            {"bone": name, "degrees": angle, "axis": dict(zip("xyz", (axis[0], -axis[2], axis[1])))}
            for name, axis, angle in rotations
        ]} for label, rotations in pose_specs().items() if poses[label]["shape_key"]],
    }
    (output / "rig-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
