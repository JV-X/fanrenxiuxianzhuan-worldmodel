"""精修南宫婉眼鼻和银饰，绑定彩版、分件和长裙，输出同机位复验素材。"""

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))


from blender_qc import file_sha256, object_mesh_report
from blender_rig import (add_chains, add_deformer, import_asset, measure_deformation, mesh_snapshot,
                         new_armature, reset_pose, rotate_bone, seam_pairs, select_active)
from blender_s4_nan_gong_wan_collar import (CHARACTER, OUTPUT as COLLAR, curve, material, mesh_part,
                                           read_glb_payload, render_stage, tube)


SOURCE = COLLAR / "material.glb"
SOURCE_SHA = "e94ca855337823137d6c4e8ae2c68ceb237efcac6871d87d2be89b2da30be46e"
OUTPUT = CHARACTER / "rig-local-v4"
BODY = "NanGongWan_HD35"
BOOT_CUT = .265
VIEWS = (("front", (.003, -.051, 1.535), (.07, -1, .05), .345),
         ("oblique", (.003, -.028, 1.53), (-.54, -1, .07), .345),
         ("side", (.009, -.028, 1.53), (-1, -.25, .05), .345),
         ("reverse", (.003, -.051, 1.535), (.60, -1, .06), .345),
         ("whole", (0, -.020, .85), (-.44, -1, .06), 1.96))


def smooth(low, high, values):
    t = np.clip((values - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


def make_rig():
    joints = [
        ("Hips", None, (0, -.010, .930), (0, -.022, 1.071)),
        ("Spine", "Hips", (0, -.022, 1.071), (0, -.025, 1.238)),
        ("Chest", "Spine", (0, -.025, 1.238), (0, -.035, 1.376)),
        ("Neck", "Chest", (0, -.035, 1.376), (0, -.045, 1.459)),
        ("Head", "Neck", (0, -.045, 1.459), (0, -.024, 1.625)),
        ("Hair", "Head", (0, .037, 1.480), (0, .077, 1.126)),
        ("HairTip", "Hair", (0, .077, 1.126), (0, .079, .760)),
    ]
    for side, sign in (("Left", 1), ("Right", -1)):
        for parent, chain in (
            ("Chest", (("Shoulder", (.047, -.039, 1.368)), ("UpperArm", (.123, -.042, 1.355)),
                       ("LowerArm", (.210, -.063, 1.115)), ("Hand", (.289, -.097, .901)),
                       ("FingerEnd", (.319, -.118, .819)))),
            ("Hips", (("UpperLeg", (.085, -.011, .933)), ("LowerLeg", (.090, -.037, .488)),
                      ("Foot", (.089, .017, .079)), ("Toes", (.093, -.077, .026)),
                      ("ToeEnd", (.093, -.141, .021)))),
        ):
            for (name, head), (_, tail) in zip(chain[:-1], chain[1:], strict=True):
                name = f"{side}_{name}"
                joints.append((name, parent, (sign * head[0], *head[1:]), (sign * tail[0], *tail[1:])))
                parent = name
    rig = new_armature("NanGongWan_Rig")
    add_chains(rig, joints)
    return rig


def face_surface(body):
    world = body.matrix_world.copy()
    inverse = world.inverted()
    points = np.array([world @ vertex.co for vertex in body.data.vertices])
    x, y, z = points.T
    front = 1 - smooth(-.111, -.101, y)
    # 向前推开双侧鼻翼，内下方浅退形成鼻孔缘。额心、嘴唇和刘海保持原位。
    alae = np.zeros(len(points))
    for center in (-.008, .015):
        wing = np.exp(-(((x - center) / .0065) ** 2 + ((z - 1.497) / .0050) ** 2))
        groove = np.exp(-(((x - center * .70) / .0040) ** 2 + ((z - 1.490) / .0038) ** 2))
        alae += .0041 * wing - .0020 * groove
    face = front * (1 - smooth(.020, .029, np.abs(x))) * smooth(1.483, 1.490, z) * (
        1 - smooth(1.505, 1.513, z))
    displacement = face * alae
    for vertex, point, delta in zip(body.data.vertices, points, displacement, strict=True):
        if abs(delta) > 1e-6:
            vertex.co = inverse @ Vector((point[0], point[1] - delta, point[2]))
    body.data.update()
    tree = BVHTree.FromPolygons([world @ vertex.co for vertex in body.data.vertices],
                                [tuple(face.vertices) for face in body.data.polygons])
    return tree, {"vertices_moved": int(np.count_nonzero(np.abs(displacement) > 1e-6)),
                  "maximum_nose_change_m": float(np.max(np.abs(displacement)))}


def front_point(tree, x, z, relief=0):
    point, _, _, _ = tree.ray_cast(Vector((x, -1, z)), Vector((0, 1, 0)), 2)
    if point is None:
        raise ValueError(f"脸部参考点未贴到原网格 {(x, z)}")
    return point - Vector((0, relief, 0))


def eye_patch(name, point, boundary, color, relief):
    count = len(boundary)
    vertices = [point(0, 0, relief)]
    for radius in (.32, .65, 1):
        vertices.extend(point(x * radius, z * radius, relief * (1 - .30 * radius ** 2))
                        for x, z in boundary)
    vertices.append(point(0, 0, -.0012))
    faces = [(0, 1 + index, 1 + (index + 1) % count) for index in range(count)]
    for ring in range(2):
        for index in range(count):
            a = 1 + ring * count + index
            b = 1 + ring * count + (index + 1) % count
            faces.append((a, a + count, b + count, b))
    faces.extend((len(vertices) - 1, 1 + count * 2 + (index + 1) % count, 1 + count * 2 + index)
                 for index in range(count))
    return mesh_part(name, vertices, faces, color)


def tapered_lid(name, points, radius, material):
    sides = 8
    vertices = []
    for i, point in enumerate(points):
        tangent = (points[min(i + 1, len(points) - 1)] - points[max(0, i - 1)]).normalized()
        cross = tangent.cross(Vector((0, -1, 0))).normalized()
        normal = tangent.cross(cross)
        thickness = radius * (.20 + .80 * math.sin(math.pi * i / (len(points) - 1)) ** .60)
        for side in range(sides):
            angle = math.tau * side / sides
            vertices.append(point + thickness * (cross * math.cos(angle) + .58 * normal * math.sin(angle)))
    faces = []
    for ring in range(len(points) - 1):
        for side in range(sides):
            a = ring * sides + side
            b = ring * sides + (side + 1) % sides
            faces.append((a, b, b + sides, a + sides))
    faces.extend((tuple(reversed(range(sides))), tuple(range(len(vertices) - sides, len(vertices)))))
    return mesh_part(name, vertices, faces, material)


def eyes(tree):
    sclera = material("Eye_Ivory", (.26, .22, .19), .35)
    iris = material("Eye_WarmBrown", (.055, .030, .020), .27)
    pupil = material("Eye_Pupil", (.012, .009, .008), .24)
    edge = material("Eye_UpperLid", (.046, .025, .019), .56)
    under = material("Eye_LowerLid", (.31, .171, .131), .61)
    pieces = []
    for side, center, width, angle in (("L", -.028, .0133, -.155), ("R", .0295, .0127, .147)):
        height = .00325
        def project(x, z, relief):
            return front_point(tree, center + x, 1.5325 + z + angle * x, relief)

        circumference = [(width * math.cos(t), height * math.sin(t) * (1.15 if math.sin(t) > 0 else .75))
                         for t in np.linspace(0, math.tau, 32, endpoint=False)]
        pieces.append(eye_patch(f"EyeSclera_{side}", project, circumference, sclera, .00102))
        for name, color, rx, rz, relief in (("Iris", iris, .00335, .00292, .00137),
                                             ("Pupil", pupil, .00158, .00211, .00162)):
            circle = [(rx * math.cos(t), rz * math.sin(t))
                      for t in np.linspace(0, math.tau, 28, endpoint=False)]
            def centered(x, z, depth):
                return project(x + .00070, z + .00024, depth)
            pieces.append(eye_patch(f"Eye{name}_{side}", centered, circle, color, relief))
        for title, start, end, radius, color, lift in (
            ("UpperLid", .015, math.pi-.015, .00056, edge, .00103),
            ("LowerLid", math.pi+.05, math.tau-.05, .00043, under, .00063),
        ):
            offsets = [project(width * math.cos(t), height * math.sin(t) * (1.15 if t < math.pi else .75), lift)
                       for t in np.linspace(start,end,33)]
            pieces.append(tapered_lid(f"{title}_{side}", offsets, radius, color))
    return pieces


def silver(tree):
    metal = material("HairOrnament_Silver", (.36, .47, .59), .28, .78)
    pearl = material("HairOrnament_Pearl", (.61, .66, .71), .25, .28)
    profiles = (
        ("Crown", ((.022, -.048, 1.665), (.044, -.037, 1.673), (.069, -.035, 1.668),
                   (.087, -.052, 1.651), (.091, -.067, 1.623), (.078, -.090, 1.603),
                   (.065, -.103, 1.597)), .00142),
        ("CrownRim", ((.036, -.048, 1.666), (.059, -.039, 1.662), (.076, -.051, 1.649),
                     (.082, -.071, 1.626), (.074, -.094, 1.608), (.066, -.103, 1.599)), .00082),
        ("Branch", ((.032, -.044, 1.660), (.053, -.058, 1.649), (.056, -.073, 1.628),
                    (.068, -.093, 1.613), (.084, -.088, 1.615), (.089, -.068, 1.634)), .00095),
        ("Pendant", ((.066, -.106, 1.600), (.079, -.109, 1.591), (.080, -.109, 1.580),
                     (.071, -.113, 1.575), (.061, -.117, 1.585), (.065, -.118, 1.593),
                     (.074, -.114, 1.588), (.070, -.117, 1.580)), .00114),
        ("Chain", ((.070, -.113, 1.577), (.073, -.110, 1.567), (.074, -.105, 1.553)), .00060),
        ("InnerChain", ((.066, -.115, 1.578), (.063, -.114, 1.569), (.064, -.113, 1.561)), .00052),
    )
    pieces = []
    for side, sign, depth, scale, descent in (("L", -1, -.001, 1, 0), ("R", 1, .004, .89, -.006)):
        for label, controls, radius in profiles:
            points = []
            for sample in curve([(sign * (.065 + scale * (x - .065)), y + depth, z + descent)
                                 for x, y, z in controls], 40):
                hit, _, _, _ = tree.ray_cast(Vector((sample.x, -1, sample.z)), Vector((0, 1, 0)), 2)
                if hit is not None:
                    sample.y = min(sample.y, hit.y - .0028)
                points.append(sample)
            for _ in range(3):
                points = [points[0], *(points[i-1] * .24 + points[i] * .52 + points[i+1] * .24
                                       for i in range(1, len(points)-1)), points[-1]]
            pieces.append(tube(f"Silver{label}_{side}", points, radius, metal, radius * .63))
            if label.endswith("Chain"):
                for index, size in ((-11, .00114), (-4, .00132), (-1, .00194)):
                    bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=size, location=points[index])
                    bead = bpy.context.object
                    bead.name = f"Pearl_{side}_{label}_{-index}"
                    bead.scale.z = 1.2
                    bead.data.materials.append(pearl)
                    for face in bead.data.polygons:
                        face.use_smooth = True
                    pieces.append(bead)
    return pieces


def collar_weights(z):
    neck = .45 * smooth(1.352, 1.456, z)
    chest = smooth(1.199, 1.344, z)
    return {"Spine": (1 - chest) * (1 - neck), "Chest": chest * (1 - neck), "Neck": neck}


def separate_boots(body):
    # 两条靴筒在裙腔内保持独立，约在 30 厘米以上才与坠布融接。
    topology = bmesh.new()
    topology.from_mesh(body.data)
    bmesh.ops.remove_doubles(topology, verts=list(topology.verts), dist=1e-6)

    def boot_vertices(mesh, sign):
        seed = min((v for v in mesh.verts if sign * v.co.x > .045), key=lambda v: v.co.z)
        found = {seed}
        queue = [seed]
        for vertex in queue:
            for edge in vertex.link_edges:
                other = edge.other_vert(vertex)
                if other not in found and other.co.z <= BOOT_CUT + 1e-6:
                    found.add(other)
                    queue.append(other)
        if len(found) < 100 or any(sign * v.co.x < .025 or abs(v.co.y + .027) > .135 for v in found):
            raise ValueError("靴筒与裙摆无法沿原截面拆开")
        return found

    feet = boot_vertices(topology, -1) | boot_vertices(topology, 1)
    edges = {edge for vertex in feet for edge in vertex.link_edges}
    faces = {face for vertex in feet for face in vertex.link_faces}
    cutting = sorted(feet, key=lambda item: item.index) + sorted(edges, key=lambda item: item.index) + sorted(
        faces, key=lambda item: item.index)
    bmesh.ops.bisect_plane(topology, geom=cutting, dist=1e-6,
                          plane_co=(0, 0, BOOT_CUT), plane_no=(0, 0, 1))
    boots = []
    for side, sign in (("Left", 1), ("Right", -1)):
        shell = topology.copy()
        retained = boot_vertices(shell, sign)
        bmesh.ops.delete(shell, geom=[vertex for vertex in shell.verts if vertex not in retained], context="VERTS")
        rim = [edge for edge in shell.edges if edge.is_boundary]
        cap = bmesh.ops.holes_fill(shell, edges=rim, sides=0)["faces"]
        if len(cap) != 1 or not all(abs(v.co.z - BOOT_CUT) < 2e-6 for v in cap[0].verts):
            raise ValueError("靴筒截面未形成闭环")
        bmesh.ops.triangulate(shell, faces=cap)
        data = bpy.data.meshes.new("NanGongWan_Boot_" + side)
        shell.to_mesh(data)
        shell.free()
        data.materials.append(body.data.materials[0])
        data.update()
        obj = bpy.data.objects.new(data.name, data)
        bpy.context.collection.objects.link(obj)
        boots.append(obj)
    foot_ends = boot_vertices(topology, -1) | boot_vertices(topology, 1)
    bmesh.ops.delete(topology, geom=[v for v in topology.verts if v in foot_ends and v.co.z < BOOT_CUT - 2e-6],
                     context="VERTS")
    rim = [edge for edge in topology.edges if edge.is_boundary]
    caps = bmesh.ops.holes_fill(topology, edges=rim, sides=0)["faces"]
    if len(caps) != 2:
        raise ValueError("裙腔内拆靴开口未闭合")
    bmesh.ops.triangulate(topology, faces=caps)
    topology.to_mesh(body.data)
    topology.free()
    body.data.update()
    return boots


def make_leggings():
    fabric = material("BootInner_Indigo", (.012, .028, .052), .68, .06)
    # 补原裙腔覆盖的位置，避免轻跳露出截断的靴筒。
    profile = ((.245, .084, .002, .034, .043), (.318, .087, .000, .041, .043),
               (.432, .091, -.023, .048, .046), (.510, .092, -.036, .044, .045),
               (.610, .090, -.026, .043, .045), (.752, .086, -.014, .053, .051),
               (.854, .082, -.013, .061, .068), (.906, .081, -.011, .056, .061))
    count = 24
    result = []
    for side, sign in (("Left", 1), ("Right", -1)):
        points = [(sign * x + width * math.cos(turn), y + depth * math.sin(turn), z)
                  for z, x, y, width, depth in profile for turn in np.linspace(0, math.tau, count, endpoint=False)]
        faces = [(row * count + i, row * count + (i + 1) % count, (row + 1) * count + (i + 1) % count,
                  (row + 1) * count + i) for row in range(len(profile) - 1) for i in range(count)]
        faces.extend((tuple(reversed(range(count))), tuple(range(len(points) - count, len(points)))))
        result.append(mesh_part("NanGongWan_Legging_" + side, points, faces, fabric))
    return result


def leg_weights(obj, z, y):
    side = obj.name.rsplit("_", 1)[1]
    foot = 1 - smooth(.053, .146, z)
    toe = 1 - smooth(-.108, -.061, y)
    thigh = smooth(.404, .565, z)
    waist = smooth(.802, .911, z)
    return {side + "_Foot": foot * (1 - toe), side + "_Toes": foot * toe,
            side + "_LowerLeg": (1 - foot) * (1 - thigh),
            side + "_UpperLeg": (1 - foot) * thigh * (1 - waist), "Hips": (1 - foot) * thigh * waist}


def body_weights(points):
    x, y, z = points.T
    width = np.abs(x)
    skirt = 1 - smooth(.865, 1.040, z)
    split = smooth(-.140, .140, x)
    follow_leg = .14 * (1 - smooth(.23, .90, z))

    arm_line = np.interp(z, (.73, .85, .99, 1.14, 1.24, 1.39),
                        (.34, .206, .181, .143, .110, .074))
    arm = smooth(arm_line - .058, arm_line + .061, width) * smooth(.625, .900, z) * (
        1 - smooth(1.361, 1.460, z))
    skirt *= 1 - arm
    lower_arm = 1 - smooth(.985, 1.246, z + .26 * (.212 - width))
    hand = (1 - smooth(.835, .960, z)) * smooth(.232, .312, width) * (1 - smooth(-.056, -.014, y))
    shoulder = smooth(1.27, 1.390, z) * (1 - smooth(.092, .151, width))
    hair_width = np.interp(z, (.73, .87, 1.06, 1.29, 1.48), (.031, .076, .081, .076, .064))
    hair = smooth(.045, .088, y) * (1 - smooth(hair_width - .018, hair_width + .029, width))
    hair *= smooth(.72, .87, z) * (1 - smooth(1.434, 1.543, z)) * (1 - arm - skirt)
    hair_tip = 1 - smooth(1.018, 1.218, z)
    core = np.maximum(1 - arm - skirt - hair, 0)
    pelvis = 1 - smooth(.968, 1.138, z)
    upper_chest = smooth(1.163, 1.319, z)
    upper_neck = smooth(1.351, 1.451, z)
    head = smooth(1.412, 1.488, z)
    weights = {
        "Hips": core * pelvis + skirt * (1 - follow_leg),
        "Spine": core * (1 - pelvis) * (1 - upper_chest),
        "Chest": core * (1 - pelvis) * upper_chest * (1 - upper_neck),
        "Neck": core * (1 - pelvis) * upper_chest * upper_neck * (1 - head),
        "Head": core * (1 - pelvis) * upper_chest * upper_neck * head,
        "Hair": hair * (1 - hair_tip), "HairTip": hair * hair_tip,
    }
    for side, selected, portion in (("Left", x >= 0, split), ("Right", x < 0, 1 - split)):
        upper = arm * selected * (1 - lower_arm) * (1 - hand)
        weights[side + "_Shoulder"] = upper * shoulder
        weights[side + "_UpperArm"] = upper * (1 - shoulder)
        weights[side + "_LowerArm"] = arm * selected * lower_arm * (1 - hand)
        weights[side + "_Hand"] = arm * selected * hand
        weights[side + "_UpperLeg"] = skirt * follow_leg * portion
    return weights


def bind(obj, rig, weights, geometry=None):
    names = tuple(weights)
    values = np.stack([weights[name] for name in names], axis=1)
    if geometry is not None:
        # 对同坐标 UV 接缝一起平滑，保持贴图分点和实际接缝一致。
        _, source, lookup = np.unique(np.round(geometry.points * 1e6).astype(np.int64),
                                      axis=0, return_index=True, return_inverse=True)
        values = values[source]
        edges = np.unique(np.sort(lookup[geometry.edges], axis=1), axis=0)
        first, second = edges[edges[:, 0] != edges[:, 1]].T
        degrees = np.bincount(np.r_[first, second], minlength=len(values))
        for _ in range(24):
            sum_neighbors = np.zeros_like(values)
            np.add.at(sum_neighbors, first, values[second])
            np.add.at(sum_neighbors, second, values[first])
            values = .64 * values + .36 * sum_neighbors / np.maximum(degrees, 1)[:, None]
        values = values[lookup]
    top = np.argsort(-values, axis=1, kind="stable")[:, :4]
    selected = np.take_along_axis(values, top, axis=1)
    selected[selected < 1e-5] = 0
    if np.any(selected.sum(axis=1) <= 0):
        raise ValueError(f"{obj.name} 存在无权重点")
    selected /= selected.sum(axis=1)[:, None]
    groups = [obj.vertex_groups.new(name=name) for name in names]
    for vertex, (columns, amounts) in enumerate(zip(top, selected, strict=True)):
        for column, amount in zip(columns, amounts, strict=True):
            if amount > 0:
                groups[column].add([vertex], float(amount), "REPLACE")
    add_deformer(obj, rig)


def join_parts(name, meshes):
    select_active(meshes[0])
    for obj in meshes[1:]:
        obj.select_set(True)
    bpy.ops.object.join()
    merged = bpy.context.object
    merged.name = name
    merged.data.name = name
    return merged


def audit_pose(body, collar, head, rig):
    surfaces = (body, collar, head)
    rests = {obj.name: mesh_snapshot(obj) for obj in surfaces}
    seams = {name: seam_pairs(rest, 2e-6) for name, rest in rests.items()}
    poses = {
        "walk": (("Left_UpperLeg", -21), ("Left_LowerLeg", 26), ("Right_UpperLeg", 15),
                 ("Right_LowerLeg", 11), ("Right_Toes", 16), ("Left_UpperArm", 15), ("Right_UpperArm", -16)),
        "run": (("Right_UpperLeg", -34), ("Right_LowerLeg", 58), ("Left_UpperLeg", 27),
                ("Left_LowerLeg", 28), ("Left_Toes", 19), ("Left_UpperArm", -29), ("Right_UpperArm", 28)),
        "jump": (("Left_UpperLeg", -36), ("Right_UpperLeg", -24), ("Left_LowerLeg", 51),
                 ("Right_LowerLeg", 58), ("Right_UpperArm", 12), ("Left_UpperArm", -12)),
        "strike": (("Left_UpperArm", 22), ("Right_UpperArm", -65), ("Right_LowerArm", -47),
                   ("Chest", -15), ("Neck", 12), ("Head", 28)),
    }
    report = {}
    for name, joints in poses.items():
        reset_pose(rig)
        for bone, angle in joints:
            axis = (0, 0, 1) if bone in {"Chest", "Neck", "Head"} else (1, 0, 0)
            rotate_bone(rig, bone, axis, angle)
        bpy.context.view_layer.update()
        report[name] = {obj.name: measure_deformation(rests[obj.name], mesh_snapshot(obj), seams[obj.name])
                        for obj in surfaces}
    reset_pose(rig)
    bpy.context.view_layer.update()
    return report


def stable_bead_order(path):
    # Blender 多线程导出有时重排行列相同的球面三角形。只固定珠坠索引，
    # 保留绕向并且不重排身体、裙面和配件的其他材质图元。
    data = bytearray(path.read_bytes())
    json_size = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20:20 + json_size])
    pearl = next(i for i, value in enumerate(doc["materials"]) if value["name"] == "HairOrnament_Pearl")
    head = next(mesh for mesh in doc["meshes"] if mesh["name"] == "NanGongWan_HeadAccessories")
    primitive = next(entry for entry in head["primitives"] if entry["material"] == pearl)
    access = doc["accessors"][primitive["indices"]]
    view = doc["bufferViews"][access["bufferView"]]
    start = 28 + json_size + view.get("byteOffset", 0) + access.get("byteOffset", 0)
    dtype = {5123: "<u2", 5125: "<u4"}[access["componentType"]]
    triangles = np.frombuffer(data, dtype=dtype, count=access["count"], offset=start).reshape(-1, 3)
    pivot = triangles.argmin(axis=1)
    ordered = triangles[np.arange(len(triangles))[:, None], (pivot[:, None] + np.arange(3)) % 3]
    triangles[:] = ordered[np.lexsort((ordered[:, 2], ordered[:, 1], ordered[:, 0]))]
    return data


def garment_texture_hashes(document, payload):
    garment = next(mat for mat in document["materials"] if mat["name"] == "NanGongWan_BlueWhiteRobe")
    pbr = garment["pbrMetallicRoughness"]
    slots = {"baseColor": pbr["baseColorTexture"], "metallicRoughness": pbr["metallicRoughnessTexture"],
             "normal": garment["normalTexture"]}
    result = {}
    for name, slot in slots.items():
        texture = document["textures"][slot["index"]]
        image = document["images"][texture["source"]]
        view = document["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        result[name] = sha256(payload[start:start + view["byteLength"]]).hexdigest()
    return result


def render_views(path, label, output):
    import_asset(path)
    scene, camera = render_stage()
    scene.render.resolution_x = scene.render.resolution_y = 768
    for name, target, look, span in VIEWS:
        direction = Vector(look).normalized()
        camera.location = Vector(target) + direction * 3
        camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
        camera.data.ortho_scale = span
        scene.render.filepath = str(output / f"{label}-{name}.png")
        bpy.ops.render.render(write_still=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if file_sha256(SOURCE) != SOURCE_SHA:
        raise ValueError("南宫婉立领版底模指纹不符")
    meshes, _ = import_asset(SOURCE)
    body = next(obj for obj in meshes if obj.name == BODY)
    collar_parts = [obj for obj in meshes if obj.name.startswith(("StandingCollar", "Binding", "Embroidery"))]
    if len(collar_parts) != 14:
        raise ValueError("缺少原立领、银边或绣线")
    for obj in meshes:
        if obj.name.startswith("SilverFiligree"):
            bpy.data.objects.remove(obj, do_unlink=True)
    boots = separate_boots(body)
    leggings = make_leggings()
    tree, face = face_surface(body)
    head_parts = eyes(tree) + silver(tree)
    accessory = join_parts("NanGongWan_HeadAccessories", head_parts)
    collar = join_parts("NanGongWan_StandingCollar", collar_parts)
    rig = make_rig()
    layout = mesh_snapshot(body)
    bind(body, rig, body_weights(layout.points), layout)
    bind(collar, rig, collar_weights(mesh_snapshot(collar).points[:, 2]))
    bind(accessory, rig, {"Head": np.ones(len(accessory.data.vertices))})
    for obj in boots + leggings:
        _, y, z = mesh_snapshot(obj).points.T
        bind(obj, rig, leg_weights(obj, z, y))
    pose = audit_pose(body, collar, accessory, rig)
    select_active(rig)
    for obj in [body, collar, accessory, *boots, *leggings]:
        obj.select_set(True)
    destination = output / "rigged.glb"
    with TemporaryDirectory() as directory:
        glb = Path(directory) / destination.name
        bpy.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", use_selection=True,
                                  export_animations=False, export_all_influences=False, export_apply=False)
        destination.write_bytes(stable_bead_order(glb))
    imported, imported_rig = import_asset(destination)
    if imported_rig is None or len(imported_rig.data.bones) != 23:
        raise ValueError("骨架回读异常")
    document, payload = read_glb_payload(destination)
    textures = garment_texture_hashes(document, payload)
    if textures != garment_texture_hashes(*read_glb_payload(SOURCE)):
        raise ValueError("衣身的三张 PBR 贴图与立领版不一致")
    geometry = {}
    for obj in imported:
        result = object_mesh_report(obj, 1e-6)
        if result["status"] != "PASS" or result["normalized"]["inward_components"]:
            raise ValueError((obj.name, result["normalized"]))
        bone_ids = set()
        for vertex in obj.data.vertices:
            active = [weight for weight in vertex.groups if weight.weight > 0]
            if not 1 <= len(active) <= 4 or abs(sum(weight.weight for weight in active) - 1) > 1e-5:
                raise ValueError(f"{obj.name} 回读蒙皮权重异常")
            bone_ids.update(weight.group for weight in active)
        geometry[obj.name] = {"triangles": result["source_triangles"], "topology": result["normalized"],
                              "bones": sorted(obj.vertex_groups[index].name for index in bone_ids)}
    result = {"source_sha256": SOURCE_SHA, "output_sha256": file_sha256(destination), "face": face,
              "geometry": geometry, "poses": pose, "garment_pbr_sha256": textures,
              "materials": [m["name"] for m in document["materials"]]}
    (output / "rig-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    if not args.no_render:
        render_views(SOURCE, "before", output)
        render_views(destination, "after", output)


if __name__ == "__main__":
    main()
