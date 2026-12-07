"""制作并验收天南四足、双翼飞禽和多足兽的 Blender 关节原型。"""

import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, glb_document, load_glb, object_mesh_report
from blender_rig import add_chains, add_deformer, measure_deformation, mesh_bounds, mesh_snapshot, new_armature, rotate_bone, select_active


X = (1, 0, 0)
Y = (0, 1, 0)
Z = (0, 0, 1)
SIDES = (("L", -1), ("R", 1))
SEGMENTS = (24, 16, 10)

ARCHETYPES = {
    "tiger-puppet": {
        "name": "红金虎形傀儡关节原型", "record": "ep017-red-tiger-puppet",
        "limits": "虎首红金叠片取自第 017 集。四足比例、关节连接和尾部按可动原型补全。",
        "moves": ("步态", "前扑"),
    },
    "mountain-crow": {
        "name": "山鸦双翼关节原型", "record": None,
        "limits": "自由试制。山鸦外形用于测试独立翼骨和飞羽，不对应具体原作妖兽。",
        "moves": ("振翅", "收翅"),
    },
    "cave-spider": {
        "name": "洞内赤红巨蛛关节原型", "record": "glowing-red-spider-ep026",
        "limits": "前部抬足、橙红外形取自第 026 集。中性材质、腹背细节及四对步足比例为试制。",
        "moves": ("交替爬行", "伏地抬足"),
    },
}

PALETTE = {
    "red": ((.42, .045, .021), .35, .38),
    "dark-red": ((.125, .017, .011), .15, .5),
    "bronze": ((.57, .28, .064), .68, .32),
    "iron": ((.09, .074, .056), .68, .35),
    "bone": ((.78, .63, .38), .1, .34),
    "glow": ((.95, .29, .018), .06, .26),
    "wing-dark": ((.043, .064, .083), .13, .51),
    "wing-blue": ((.073, .134, .176), .13, .43),
    "wing-light": ((.16, .25, .29), .09, .47),
    "spider": ((.36, .045, .02), .13, .44),
    "spider-light": ((.56, .107, .031), .14, .52),
}


def build_materials(names):
    materials = {}
    for name in names:
        color, metal, roughness = PALETTE[name]
        mat = bpy.data.materials.new(name)
        mat.diffuse_color = (*color, 1.0)
        mat.use_nodes = True
        surface = mat.node_tree.nodes.get("Principled BSDF")
        surface.inputs["Base Color"].default_value = mat.diffuse_color
        surface.inputs["Metallic"].default_value = metal
        surface.inputs["Roughness"].default_value = roughness
        if name == "glow":
            surface.inputs["Emission Color"].default_value = (.77, .17, .002, 1)
            surface.inputs["Emission Strength"].default_value = .65
        materials[name] = mat
    return materials


class Beast:
    def __init__(self, resolution):
        self.resolution = resolution
        self.bones = []
        self.points = []
        self.faces = []
        self.materials = []
        self.weight_spans = []

    def chain(self, prefix, parent, positions):
        names = []
        for i, (start, end) in enumerate(zip(positions, positions[1:])):
            name = f"{prefix}.{i:02}"
            self.bones.append((name, parent, start, end))
            names.append(name)
            parent = name
        return names

    def loft(self, bone, a, b, width, depth, material, profile, *, direction_hint=Z, lobes=0):
        start, end = Vector(a), Vector(b)
        tangent = (end - start).normalized()
        hint = Vector(direction_hint)
        cross = hint - tangent * hint.dot(tangent)
        axis_a = cross.normalized() if cross.length > .001 else tangent.orthogonal().normalized()
        axis_b = tangent.cross(axis_a)
        n, first = self.resolution, len(self.points)
        for along, scale in profile:
            center = start.lerp(end, along)
            for i in range(n):
                angle = i * math.tau / n
                shape = 1 + .053 * math.cos(lobes * angle) if lobes else 1
                self.points.append(center + scale * shape * (
                    math.cos(angle) * width * axis_a + math.sin(angle) * depth * axis_b
                ))
        quads = [
            (first + j * n + i, first + j * n + (i + 1) % n,
             first + (j + 1) * n + (i + 1) % n, first + (j + 1) * n + i)
            for j in range(len(profile) - 1) for i in range(n)
        ]
        self.faces.extend(quads)
        self.faces.append(tuple(reversed(range(first, first + n))))
        self.faces.append(tuple(range(len(self.points) - n, len(self.points))))
        self.materials.extend([material] * (len(quads) + 2))
        self.weight_spans.append((bone, range(first, len(self.points))))

    def shell(self, bone, center, length, width, depth, material, axis=Y, *, direction_hint=Z):
        extent = Vector(axis).normalized() * length / 2
        self.loft(bone, Vector(center) - extent, Vector(center) + extent, width, depth, material,
                  ((0, .16), (.16, .72), (.36, 1), (.65, .98), (.86, .64), (1, .16)),
                  direction_hint=direction_hint)

    def limb(self, bone, a, b, width, depth, material, *, tapered=False):
        profile = ((-.10, .72), (.05, 1), (.37, .94), (.69, .75), (.94, .54), (1.07, .43))
        if tapered:
            profile = ((-.07, .74), (.09, 1), (.31, .89), (.58, .61), (.83, .33), (1.02, .075))
        self.loft(bone, a, b, width, depth, material, profile, direction_hint=X, lobes=4)


def tiger(resolution):
    q = Beast(resolution)
    q.bones.extend([
        ("Trunk", None, (0, .52, 1.18), (0, -.40, 1.34)),
        ("Neck", "Trunk", (0, -.40, 1.34), (0, -.80, 1.53)),
        ("Head", "Neck", (0, -.80, 1.53), (0, -1.15, 1.51)),
        ("Jaw", "Head", (0, -.91, 1.38), (0, -1.29, 1.34)),
    ])
    q.shell("Trunk", (0, .12, 1.28), 1.88, .40, .46, "dark-red")
    q.shell("Trunk", (0, .58, 1.26), .85, .39, .42, "red")
    for y, z, size in ((-.45, 1.38, .46), (-.13, 1.43, .45), (.20, 1.43, .41), (.48, 1.37, .39)):
        q.shell("Trunk", (0, y, z), .47, size, .47 - abs(y) * .13, "red")
        q.shell("Trunk", (0, y - .13, z + .025), .07, size * .98, .47 - abs(y) * .13, "bronze")
    q.shell("Neck", (0, -.62, 1.41), .74, .40, .42, "iron")
    q.shell("Head", (0, -.96, 1.61), .68, .35, .34, "red")
    q.shell("Head", (0, -1.262, 1.48), .34, .174, .251, "red")
    q.shell("Head", (0, -1.40, 1.54), .105, .098, .18, "iron")
    q.shell("Jaw", (0, -1.157, 1.327), .58, .13, .26, "dark-red")
    for side, sign in SIDES:
        x = sign
        q.shell("Head", (x * .244, -.912, 1.86), .37, .12, .165, "bronze", (x * .3, .06, 1), direction_hint=Y)
        q.shell("Head", (x * .251, -.982, 1.878), .27, .107, .118, "dark-red", (x * .3, .06, 1), direction_hint=Y)
        q.shell("Head", (x * .208, -1.18, 1.66), .28, .102, .09, "bronze", (x * .72, .36, .12))
        q.shell("Head", (x * .239, -1.237, 1.65), .13, .056, .055, "glow", (x * .42, .75, .10))
        q.loft("Head", (x * .173, -1.305, 1.457), (x * .176, -1.353, 1.279), .052, .053, "bone",
               ((0, .82), (.20, 1), (.62, .62), (1, .07)))
        q.shell("Head", (x * .303, -1.031, 1.525), .44, .22, .105, "red", (x * .13, .18, -1), direction_hint=Y)
        for name, points in (
            ("Front", ((x * .35, -.45, 1.25), (x * .44, -.48, .71), (x * .41, -.52, .235),
                       (x * .41, -.75, .13))),
            ("Rear", ((x * .37, .61, 1.24), (x * .50, .82, .71), (x * .46, .67, .225),
                      (x * .46, .48, .13))),
        ):
            chain = q.chain(f"Leg{name}.{side}", "Trunk", points)
            for i, bone in enumerate(chain):
                if i == 2:
                    q.shell(bone, points[i], .20, .105, .112, "bronze", Z, direction_hint=X)
                    q.limb(bone, points[i], points[i + 1], .099, .119, "red")
                    q.shell(bone, points[-1], .36, .13, .167, "iron")
                    q.shell(bone, (points[-1][0], points[-1][1] - .10, .096), .175, .082, .155, "bronze")
                else:
                    q.limb(bone, points[i], points[i + 1], .17 - .039 * i, .19 - .032 * i, "red")
                    q.shell(bone, points[i], .26 - .04 * i, .17 - .025 * i, .16 - .015 * i, "bronze", Z,
                            direction_hint=X)
            q.shell("Trunk", (x * .45, -.39, 1.40), .37, .24, .27, "iron")
            q.shell("Trunk", (x * .44, -.43, 1.47), .31, .19, .285, "bronze")
    points = ((0, .93, 1.40), (0, 1.29, 1.52), (.04, 1.57, 1.66), (.14, 1.79, 1.79))
    for i, bone in enumerate(q.chain("Tail", "Trunk", points)):
        q.limb(bone, points[i], points[i + 1], .110 - .023 * i, .100 - .021 * i, "red", tapered=i == 2)
    return q


def crow(resolution):
    q = Beast(resolution)
    q.bones.extend([
        ("Trunk", None, (0, .28, .96), (0, -.24, 1.04)),
        ("Head", "Trunk", (0, -.24, 1.04), (0, -.58, 1.16)),
        ("Tail", "Trunk", (0, .32, .94), (0, .99, .88)),
    ])
    q.shell("Trunk", (0, .04, .97), 1.04, .285, .231, "wing-dark")
    q.shell("Head", (0, -.43, 1.15), .49, .182, .171, "wing-blue")
    q.loft("Head", (0, -.57, 1.133), (0, -.84, 1.080), .094, .099, "iron",
           ((0, 1), (.3, .76), (.69, .51), (1, .065)))
    for side, sign in SIDES:
        s = sign
        q.shell("Head", (s * .143, -.505, 1.191), .106, .046, .054, "iron", (s * .71, -.69, 0))
        q.shell("Head", (s * .165, -.528, 1.20), .067, .029, .031, "glow", (s * .77, -.64, 0))
        wing = [(s * .182, -.16, 1.07), (s * .68, -.07, 1.105), (s * 1.14, -.31, 1.08), (s * 1.71, -.23, 1.02)]
        bones = q.chain(f"Wing.{side}", "Trunk", wing)
        for i, bone in enumerate(bones):
            q.limb(bone, wing[i], wing[i + 1], (.135, .12, .09)[i], (.24, .205, .16)[i],
                   "wing-blue" if i == 0 else "wing-dark", tapered=i == 2)
        for i in range(7):
            a = (s * (.24 + i * .119), -.077 + .029 * i, 1.063 - i * .005)
            b = (s * (.36 + i * .145), .58 - .023 * i, 1.016 - .02 * i)
            q.loft(bones[0 if i < 4 else 1], a, b, .104, .039, "wing-blue" if i % 3 else "wing-light",
                   ((0, .5), (.2, .92), (.47, 1), (.74, .84), (.96, .31), (1, .10)), direction_hint=X)
        for i in range(6):
            a = (s * (1.04 + i * .083), -.255 + i * .019, 1.062 - i * .006)
            b = (s * (1.54 + i * .11), .44 - i * .075, .977 - i * .014)
            q.loft(bones[1 if i < 2 else 2], a, b, .094 - .007 * i, .031, "wing-dark" if i % 3 else "wing-light",
                   ((0, .52), (.19, .93), (.45, 1), (.75, .65), (.94, .29), (1, .055)), direction_hint=X)
        points = ((s * .101, .127, .78), (s * .117, .239, .57), (s * .128, .154, .10), (s * .132, -.12, .064))
        for i, bone in enumerate(q.chain(f"Talons.{side}", "Trunk", points)):
            q.limb(bone, points[i], points[i + 1], .069 - .017 * i, .067 - .014 * i, "iron", tapered=i == 2)
            if i != 2:
                continue
            for finger in (-1, 1):
                toe = Vector(points[-1]) + Vector((s * finger * .045, -.071, -.008))
                q.limb(bone, points[-2], toe, .022, .019, "iron", tapered=True)
    for i in range(-2, 3):
        q.loft("Tail", (i * .043, .33, .944), (i * .128, 1.052 - abs(i) * .04, .9),
               .097, .036, "wing-dark" if i % 2 else "wing-blue",
               ((0, .6), (.37, 1), (.69, .97), (.92, .71), (1, .40)), direction_hint=X)
    return q


def spider(resolution):
    q = Beast(resolution)
    q.bones.extend([
        ("Trunk", None, (0, .36, .93), (0, -.21, .95)),
        ("Abdomen", "Trunk", (0, .19, .99), (0, .85, 1.07)),
        ("Face", "Trunk", (0, -.21, .95), (0, -.67, .88)),
    ])
    q.shell("Abdomen", (0, .51, 1.10), 1.48, .53, .56, "spider")
    q.shell("Abdomen", (0, .56, 1.32), 1.25, .41, .48, "dark-red")
    q.shell("Trunk", (0, -.177, .965), .92, .395, .43, "spider")
    q.shell("Face", (0, -.507, .93), .62, .31, .369, "spider-light")
    for side, sign in SIDES:
        s = sign
        q.bones.append((f"Fang.{side}", "Face", (s * .17, -.66, .86), (s * .22, -.89, .57)))
        q.limb(f"Fang.{side}", (s * .18, -.65, .852), (s * .235, -.94, .548), .092, .106, "bone", tapered=True)
        for i in range(3):
            q.shell("Face", (s * (.15 + i * .087), -.761 + i * .048, 1.03 + i * .056), .13 - i * .028,
                    .053 - i * .009, .065 - i * .009, "glow", (s * .34, -.77, .43))
        for i, (base_y, middle_y, tip_y) in enumerate(((-.42, -1.06, -1.37), (-.17, -.46, -.67),
                                                         (.11, .29, .24), (.36, .94, 1.28)), 1):
            points = ((s * (.31 if i == 1 else .39), base_y, .98), (s * .75, middle_y * .71, 1.56),
                      (s * (1.16 + .05 * (i in (2, 3))), middle_y, .94 + i * .034),
                      (s * (1.52 + .072 * (i in (2, 3))), tip_y, .055))
            chain = q.chain(f"Leg{i}.{side}", "Trunk", points)
            for index, bone in enumerate(chain):
                q.limb(bone, points[index], points[index + 1], .16 - .036 * index, .172 - .047 * index,
                       "spider-light" if index == 0 else "spider", tapered=index > 0)
                if index:
                    q.shell(bone, points[index], .22, .129 - index * .013, .123 - index * .01,
                            "spider-light", (s * .8, .23, -.35))
        for i in range(3):
            q.shell("Abdomen", (s * (.23 + i * .041), .44 + .14 * i, 1.475 - i * .065), .59,
                    .081, .096, "spider-light", (s * -.45, .89, -.02))
    return q


BUILDERS = {"tiger-puppet": tiger, "mountain-crow": crow, "cave-spider": spider}


def build_beast(kind, lod):
    design = BUILDERS[kind](SEGMENTS[lod])
    mesh = bpy.data.meshes.new(f"{kind}-mesh")
    mesh.from_pydata(design.points, [], design.faces)
    topology = bmesh.new()
    try:
        topology.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
        topology.to_mesh(mesh)
    finally:
        topology.free()
    materials = build_materials(dict.fromkeys(design.materials))
    for mat in materials.values():
        mesh.materials.append(mat)
    indices = {name: index for index, name in enumerate(materials)}
    for polygon, material in zip(mesh.polygons, design.materials, strict=True):
        polygon.material_index = indices[material]
        polygon.use_smooth = len(polygon.vertices) == 4
    obj = bpy.data.objects.new(kind, mesh)
    bpy.context.collection.objects.link(obj)
    rig = new_armature(f"{kind}-rig")
    add_chains(rig, design.bones)
    groups = {name: obj.vertex_groups.new(name=name) for name, *_ in design.bones}
    for bone, span in design.weight_spans:
        groups[bone].add(list(span), 1, "REPLACE")
    add_deformer(obj, rig)
    rig["beast_kind"] = kind
    return rig, obj

def pose_rotations(kind, pose):
    rotations = []
    if kind == "tiger-puppet":
        rotations.extend([("Head", X, -6), ("Tail.00", Z, 17), ("Tail.01", Z, 13)])
        for side, sign in SIDES:
            for limb in ("Front", "Rear"):
                prefix = f"Leg{limb}.{side}"
                if pose == "步态":
                    stride = sign * (1 if limb == "Front" else -1)
                    rotations.extend([(f"{prefix}.00", X, 16 * stride), (f"{prefix}.01", X, -12 * stride)])
                else:
                    attack = 1 if limb == "Front" else -1
                    rotations.extend([(f"{prefix}.00", X, -24 * attack), (f"{prefix}.01", X, 35 * attack)])
        if pose == "前扑":
            rotations.extend([("Neck", X, 12), ("Jaw", X, 20)])
    elif kind == "mountain-crow":
        for side, sign in SIDES:
            if pose == "振翅":
                rotations.extend([(f"Wing.{side}.00", Y, sign * 42), (f"Wing.{side}.01", Y, -sign * 18),
                                  (f"Wing.{side}.02", Y, -sign * 15)])
            else:
                rotations.extend([(f"Wing.{side}.00", Y, sign * 24), (f"Wing.{side}.01", Z, sign * 54),
                                  (f"Wing.{side}.02", Z, sign * 38)])
        rotations.append(("Tail", X, -16 if pose == "振翅" else 14))
    else:
        for side, sign in SIDES:
            for i in range(1, 5):
                leg = f"Leg{i}.{side}"
                if pose == "交替爬行":
                    step = (-1) ** i * sign
                    rotations.extend([(f"{leg}.00", Z, 14 * step), (f"{leg}.01", Y, -sign * 11 * step),
                                      (f"{leg}.02", Y, sign * 9 * step)])
                else:
                    arch = 31 if i <= 2 else -8
                    rotations.extend([(f"{leg}.00", Y, -sign * arch), (f"{leg}.01", Y, sign * arch * .40),
                                      (f"{leg}.02", Z, sign * 10)])
        if pose == "伏地抬足":
            rotations.extend([("Fang.L", X, 19), ("Fang.R", X, 19), ("Abdomen", X, -12)])
    return rotations


def load_pose(rig, pose=None, amplitude=1.0):
    rig.data.pose_position = "POSE"
    for bone in rig.pose.bones:
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = (1, 0, 0, 0)
    bpy.context.view_layer.update()
    if pose is None:
        return
    kind = rig["beast_kind"]
    if pose not in ARCHETYPES[kind]["moves"]:
        raise ValueError(f"{kind} 不支持姿态 {pose}")
    for name, axis, degrees in pose_rotations(kind, pose):
        rotate_bone(rig, name, axis, degrees * amplitude)
    bpy.context.view_layer.update()


def validate_rig(kind, rig, mesh):
    load_pose(rig)
    reference = mesh_snapshot(mesh)
    topology = object_mesh_report(mesh, 1e-6)
    if topology["status"] != "PASS" or topology["normalized"]["inward_components"]:
        raise ValueError(f"{kind} 原型网格存在开口或法线翻转")
    deform = {group.index for group in mesh.vertex_groups if group.name in rig.data.bones}
    unweighted = sum(
        not math.isclose(sum(g.weight for g in v.groups if g.group in deform), 1.0, abs_tol=1e-5)
        for v in mesh.data.vertices
    )
    if unweighted:
        raise ValueError(f"{kind} 有 {unweighted} 个未完整绑定的顶点")
    poses = {}
    for pose in ARCHETYPES[kind]["moves"]:
        load_pose(rig, pose)
        measures = measure_deformation(reference, mesh_snapshot(mesh))
        if (measures["max_vertex_motion_m"] < .12 or measures["split_seam_vertices"]
                or measures["edge_stretch_over_1_5"] or measures["edge_compression_under_0_5"]):
            raise ValueError(f"{kind} 的 {pose} 不符合原型动作要求")
        poses[pose] = measures
    load_pose(rig)
    return {"unweighted_vertices": unweighted, "topology": topology, "poses": poses}


def add_animations(kind, rig):
    rig.animation_data_create()
    scene = bpy.context.scene
    scene.render.fps = 24
    for index, pose in enumerate(ARCHETYPES[kind]["moves"], 1):
        action = bpy.data.actions.new(f"{kind}-{index:02}")
        rig.animation_data.action = action
        for frame, scale in ((1, 0), (7, 1), (13, 0), (19, -.65), (25, 0)):
            load_pose(rig, pose, scale)
            for bone in rig.pose.bones:
                bone.keyframe_insert("rotation_quaternion", frame=frame, group=bone.name)
        rig.animation_data.action = None
        track = rig.animation_data.nla_tracks.new()
        track.name = action.name
        strip = track.strips.new(action.name, 1, action)
        strip.action_slot = action.slots[0]
    scene.frame_set(1)


def verify_export(path, rig_names, animation_names):
    doc = glb_document(path)
    if {entry.get("name") for entry in doc.get("animations", ())} != animation_names:
        raise ValueError(f"{path.name} 导出的动画缺失")
    if len(doc.get("skins", ())) != 1:
        raise ValueError(f"{path.name} 导出的蒙皮数量不符")
    imported_names = {doc["nodes"][index].get("name") for index in doc["skins"][0]["joints"]}
    if imported_names != rig_names:
        raise ValueError(f"{path.name} 骨骼名未完整保留")
    load_glb(path)
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if len(meshes) != 1:
        raise ValueError(f"{path.name} 未能重导入为同一个蒙皮网格")
    triangles = 0
    for obj in meshes:
        report = object_mesh_report(obj, 1e-6)
        if report["status"] != "PASS" or report["normalized"]["inward_components"]:
            raise ValueError(f"{path.name} 重导入未通过闭合检查")
        triangles += report["source_triangles"]
    return {"file": path.name, "sha256": file_sha256(path), "triangles": triangles, "animated": True}


def camera_look(obj, target):
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()


def render_poses(rig, mesh, kind, output):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 6
    scene.cycles.use_denoising = True
    scene.render.resolution_percentage = 100
    scene.render.resolution_x = 692
    scene.render.resolution_y = 492
    scene.render.image_settings.file_format = "PNG"
    world = bpy.data.worlds.new("S4 Neutral World")
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (.32, .37, .46, 1)
    background.inputs["Strength"].default_value = .43
    scene.world = world
    camera_data = bpy.data.cameras.new("Camera")
    camera_data.type = "ORTHO"
    camera = bpy.data.objects.new("Camera", camera_data)
    bpy.context.collection.objects.link(camera)
    scene.camera = camera
    low, high = mesh_bounds([mesh])
    span = max(high - low)
    center = (high + low) * .5
    bpy.ops.mesh.primitive_plane_add(size=24, location=(0, 0, low.z - .028))
    floor = build_materials(("wing-dark",))["wing-dark"]
    bpy.context.object.data.materials.append(floor)
    for label, position, energy, size, color in (
        ("Key", (-3.6, -4.2, 6.3), 970, 4.1, (1, .84, .70)),
        ("Fill", (4.8, -1.2, 3.5), 750, 4.6, (.63, .8, 1)),
        ("Rim", (.4, 4.1, 5.1), 1350, 3.1, (.78, .86, 1)),
    ):
        light = bpy.data.lights.new(label, "AREA")
        light.energy = energy
        light.shape = "DISK"
        light.size = size
        light.color = color
        obj = bpy.data.objects.new(label, light)
        bpy.context.collection.objects.link(obj)
        obj.location = Vector(position)
        camera_look(obj, center)
    views = []
    for i, (label, pose) in enumerate(zip(("rest", "motion-1", "motion-2"), (None, *ARCHETYPES[kind]["moves"]), strict=True)):
        load_pose(rig, pose)
        low, high = mesh_bounds([mesh])
        center = (high + low) * .5
        camera.data.ortho_scale = max(max(high - low), span) * 1.30
        angle = (3.8, -7.6, 3.8) if kind != "mountain-crow" else (3.3, -7.5, 4.9)
        if i == 2:
            angle = (-3.5, -7.2, 3.65)
        camera.location = center + Vector(angle)
        camera_look(camera, center)
        target = output / f"{label}.png"
        scene.render.filepath = str(target.resolve())
        bpy.ops.render.render(write_still=True)
        views.append({"file": target.name, "pose": pose or "休止"})
    return views


def produce(kind, output, record, render):
    archetype = ARCHETYPES[kind]
    result = {"kind": kind, "display_name": archetype["name"], "quality_scope": "关节活动开发件，未经正式盲测和 Unity 验收",
              "source_record": archetype["record"], "limits": archetype["limits"], "levels": {}}
    if archetype["record"]:
        result["official_reference"] = record["evidence_layers"]["原片实证"]["frames"]
        result["episode"] = record["episode"]
    previous = None
    for lod in range(len(SEGMENTS)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, mesh = build_beast(kind, lod)
        check = validate_rig(kind, rig, mesh)
        names = {bone.name for bone in rig.data.bones}
        bones = {bone.name: {"head": list(bone.head_local), "tail": list(bone.tail_local),
                             "parent": bone.parent.name if bone.parent else None} for bone in rig.data.bones}
        add_animations(kind, rig)
        path = output / f"LOD{lod}.glb"
        select_active(rig)
        mesh.select_set(True)
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True,
                                  export_animations=True, export_animation_mode="NLA_TRACKS")
        names_in_export = {f"{kind}-{i:02}" for i, _ in enumerate(archetype["moves"], 1)}
        row = verify_export(path, names, names_in_export)
        if previous is not None and row["triangles"] >= previous:
            raise ValueError(f"{kind} 面数未逐档下降")
        previous = row["triangles"]
        result["levels"][path.stem] = {**row, "qc": check}
        if lod == 0:
            result["bones_blender_xyz_m"] = bones
            result["animations"] = dict(zip(sorted(names_in_export), archetype["moves"], strict=True))
    if render:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, mesh = build_beast(kind, 0)
        result["previews"] = render_poses(rig, mesh, kind, output)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path, action="append", required=True)
    parser.add_argument("--kind", choices=ARCHETYPES, action="append")
    parser.add_argument("--render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    records = {row["asset_id"]: row for path in args.catalog
               for row in json.loads(path.read_text(encoding="utf-8"))["assets"]}
    for kind in args.kind or ARCHETYPES:
        output = args.output / kind
        output.mkdir(parents=True, exist_ok=True)
        report = produce(kind, output, records.get(ARCHETYPES[kind]["record"]), args.render)
        (output / "rig_prototype_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{kind}: {len(report['bones_blender_xyz_m'])} 节骨骼 / "
              f"{[level['triangles'] for level in report['levels'].values()]} 三角面数", flush=True)


if __name__ == "__main__":
    main()
