"""制作第 096／106 集小体啼魂兽的三档模型和关键动作。"""

import argparse
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, inspect_loaded_asset, object_mesh_report, profile_values
from blender_rig import add_chains, add_deformer, measure_deformation, mesh_snapshot, new_armature, rotate_bone, select_active
from blender_s4_beasts import Beast, color_image, use_beast_maps, verify_export
from blender_s4_crying_soul_appearance import REFINED_COLORS, brush_tail, comb_mantle, fur_pattern, sculpt_face, sweep_lock


SIDES = (("L", -1), ("R", 1))
RESOLUTIONS = (28, 18, 12)
MOVES = {"look-and-guard": "探看抬手", "tail-sweep": "卷尾偏转"}
SOURCE_RECORDS = ("crying-soul-beast-ep096", "crying-soul-beast-ep106")
COLORS = {
    "gold": ((.155, .089, .009), .72), "gold-light": ((.24, .14, .014), .69),
    "guard-hair": ((.083, .045, .007), .74), "cream": ((.31, .25, .117), .73),
    "skin": ((.035, .17, .271), .49), "nose": ((.249, .026, .032), .35),
    "mouth": ((.046, .017, .029), .49), "eyelid": ((.017, .042, .071), .44),
    "iris": ((.62, .272, .026), .29), "pupil": ((.012, .009, .007), .17),
    "claw": ((.12, .174, .205), .46), "red-fur": ((.35, .019, .012), .67),
}


def bones_for_soul():
    core = [
        ("Hips", None, (0, .009, .233), (0, .018, .313)),
        ("Chest", "Hips", (0, .018, .313), (0, .003, .445)),
        ("Head", "Chest", (0, .003, .445), (0, -.011, .635)),
        ("Jaw", "Head", (0, -.050, .505), (0, -.137, .501)),
    ]
    tail = [(0, .080, .275), (.025, .166, .215), (.075, .252, .195), (.107, .326, .231),
            (.112, .356, .313), (.091, .338, .399), (.051, .281, .470), (.037, .219, .469)]
    return core, tail


def fur(geometry, bone, start, end, width, color):
    geometry.loft(bone, start, end, width, width * .61, color,
                  ((0, .51), (.22, 1), (.57, .72), (.85, .31), (1, .058)), direction_hint=(0, 1, 0), lobes=3)


def fine_fur(q, bone, start, end, width, color):
    start, end = Vector(start), Vector(end)
    middle = start.lerp(end, .42)
    middle.y -= width * .42
    lateral = (1, 0, 0) if abs((end - start).normalized().x) < .83 else (0, 0, 1)
    q.sweep(bone, ((start, width * .55, width * .38), (middle, width, width * .53),
                  (end, width * .08, width * .14)), color, lateral=lateral)


def soul_material(name, *, refined=False):
    colors = {**COLORS, **REFINED_COLORS} if refined else COLORS
    color, rough = colors[name]
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1)
    material.use_nodes = True
    axis = np.arange(384, dtype=np.float32) / 384
    u, v = np.meshgrid(axis, axis)
    flow = np.sin(math.tau * (52 * u + .94 * np.sin(math.tau * (3 * v + u))))
    fine = .40 * np.cos(math.tau * (97 * u + 12 * v)) + .60 * flow
    cloud = .59 * np.sin(math.tau * (3 * u + 2 * v)) + .41 * np.cos(math.tau * (5 * u - 3 * v))
    hairs = name in {"gold", "gold-light", "guard-hair", "cream", "red-fur", "forehead-red"}
    if hairs and refined:
        value, height = fur_pattern(u, v)
    elif hairs:
        value = .73 + .28 * fine + .14 * cloud
        height = .012 * fine + .007 * cloud
    elif name == "iris":
        x, y = u - .5, v - .5
        radial = np.arctan2(x, y)
        detail = np.cos(25 * radial + 7 * np.hypot(x, y))
        value = .79 + .20 * detail + .13 * cloud
        height = .005 * detail
    else:
        value = .92 + .034 * cloud + .018 * fine
        height = .004 * fine
    texture = color_image(value[..., None] * np.array(color))
    dy, dx = np.gradient(height)
    normal = np.stack((-dx * 18, -dy * 18, np.ones_like(dx)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    mask = np.stack((np.ones_like(u), np.clip(rough + .064 * cloud - .038 * fine, .15, .95), np.zeros_like(u)), axis=-1)
    use_beast_maps(material, texture, normal * .5 + .5, mask, None)
    return material


def make_face(q, lod):
    q.loft("Head", (0, .007, .437), (0, .008, .692), .135, .143, "gold", (
        (0, .40), (.13, .68), (.33, .94), (.52, 1), (.70, .95), (.86, .70), (1, .15),
    ), direction_hint=(1, 0, 0), lobes=5)
    q.shell("Head", (0, -.093, .560), .104, .075, .107, "skin")
    q.shell("Head", (0, -.122, .526), .102, .041, .072, "skin")
    q.shell("Jaw", (0, -.126, .502), .092, .023, .064, "skin")
    q.shell("Head", (0, -.166, .555), .038, .019, .026, "nose")
    fur(q, "Head", (.003, .023, .648), (.027, .062, .747), .035, "gold-light")
    for i in range(3):
        fine_fur(q, "Head", ((i - 1) * .006, -.085, .669), ((i - 1) * .003, -.108, .637), .005, "red-fur")
    for label, side in SIDES:
        eye_axis = (side * .16, -1, .012)
        q.shell("Head", (side * .058, -.118, .582), .052, .038, .040, "eyelid", axis=eye_axis)
        q.shell("Head", (side * .057, -.142, .581), .022, .029, .030, "iris", axis=eye_axis)
        q.shell("Head", (side * .055, -.152, .588), .011, .018, .019, "pupil", axis=eye_axis)
        q.shell("Head", (side * .013, -.183, .550), .008, .0064, .0067, "mouth", axis=(0, -1, 0))
        q.shell("Head", (side * .126, -.014, .552), .045, .022, .017, "skin", axis=(side * .81, -.12, .04))
        q.shell("Head", (side * .138, -.020, .551), .013, .015, .011, "eyelid", axis=(side, -.40, .04))
        q.sweep("Jaw", [((side * x, y, z), w, w * .56) for x, y, z, w in (
            (.001, -.169, .512, .0032), (.027, -.169, .509, .0034), (.053, -.155, .499, .0043),
            (.064, -.152, .499, .0044), (.070, -.144, .506, .0034),
        )], "mouth", lateral=(0, 1, 0))
        for i in range((8, 5, 3)[lod]):
            factor = i / ((8, 5, 3)[lod] - 1)
            root = (side * (.024 + .056 * factor), -.111 + .010 * factor, .625 - .003 * factor)
            end = (side * (.042 + .052 * factor), -.109 + .026 * factor, .639 + .002 * math.sin(i * 1.77))
            fine_fur(q, "Head", root, end, .008 if lod < 2 else .010, "cream")
        for i in range((21, 13, 8)[lod]):
            row = i / ((21, 13, 8)[lod] - 1)
            x = .070 + .048 * math.sin(math.pi * row * .84)
            z = .491 + .153 * row
            y = -.108 + .065 * row
            root = (side * x, y + .016, z)
            end = (side * (x + .020 + .005 * math.sin(i * 8.31)), y + .013, z - .010 + .007 * math.sin(i * 3.83))
            fine_fur(q, "Head", root, end, .007 if lod < 2 else .009, "cream" if row < .41 else "gold-light")
        for i in range((8, 5, 3)[lod]):
            x = .006 + .004 * i
            fine_fur(q, "Jaw", (side * x, -.104, .486), (side * (x + .005), -.117, .467 - .003 * math.sin(i)), .005, "cream")


def make_torso(q, lod, corrections, *, refined=False):
    soft_sweep(q, ("Hips", "Chest"), (
        ((0, .022, .159), .046, .041, (("Hips", 1),)),
        ((0, .019, .196), .091, .072, (("Hips", 1),)),
        ((0, .014, .249), .102, .087, (("Hips", .95), ("Chest", .05))),
        ((0, .010, .298), .115, .094, (("Hips", .55), ("Chest", .45))),
        ((0, .004, .345), .115, .097, (("Hips", .16), ("Chest", .84))),
        ((0, .004, .386), .103, .090, (("Chest", 1),)),
        ((0, .007, .422), .060, .055, (("Chest", 1),)),
        ((0, .007, .449), .041, .039, (("Chest", 1),)),
    ), "gold", corrections)
    if refined:
        comb_mantle(q, lod)
        return
    count = (32, 21, 13)[lod]
    for k in range(count):
        angle = math.tau * k / count
        x, y = math.cos(angle), math.sin(angle)
        fine_fur(q, "Chest", (.087 * x, .081 * y, .397 + .010 * math.sin(k * 4.21)),
                 (.111 * x, .096 * y, .351 + .014 * math.sin(k * 8.11)), .010, "cream" if y < -.90 else "gold-light")
    for label, side in SIDES:
        for i in range(4 - lod):
            fine_fur(q, "Chest", (side * (.044 + .014 * i), -.087 + .005 * i, .373),
                     (side * (.053 + .015 * i), -.095 + .005 * i, .316 + .007 * i), .014, "gold-light")


def soft_sweep(q, bone_names, stations, material, corrections):
    start = len(q.points)
    q.sweep(bone_names[0], [station[:3] for station in stations], material)
    q.weight_spans.pop()
    for i, station in enumerate(stations):
        for group, weight in station[3]:
            if weight > 0:
                corrections.append((group, range(start + i * q.resolution, start + (i + 1) * q.resolution), weight))


def make_limb(q, label, side, corrections, *, refined=False):
    point = lambda x, y, z: (side * x, y, z)
    arm = (point(.096, .008, .389), point(.150, -.017, .297), point(.157, -.073, .239), point(.152, -.105, .202))
    upper, lower, hand = (f"{name}.{label}" for name in ("Arm", "Forearm", "Hand"))
    q.bones.extend([(upper, "Chest", arm[0], arm[1]), (lower, upper, arm[1], arm[2]), (hand, lower, arm[2], arm[3])])
    soft_sweep(q, (upper, lower), (
        (point(.077, .009, .397), .037, .042, ((upper, 1),)), (point(.116, .002, .366), .044, .043, ((upper, 1),)),
        (point(.138, -.008, .328), .043, .041, ((upper, .89), (lower, .11))),
        (arm[1], .038, .042, ((upper, .51), (lower, .49))),
        (point(.154, -.044, .271), .038, .035, ((upper, .11), (lower, .89))),
        (arm[2], .026, .027, ((lower, 1),)), (point(.157, -.079, .231), .022, .022, ((lower, 1),)),
    ), "gold", corrections)
    for i in range(3):
        if refined:
            sweep_lock(q, upper, point(.105 + .009 * i, -.022 + .006 * i, .382 - .007 * i),
                       point(.133 + .009 * i, -.025 + .009 * i, .343 - .010 * i), .012, "gold")
        else:
            fur(q, upper, point(.110 + .008 * i, -.021 + .006 * i, .379 - .005 * i),
                point(.143 + .008 * i, -.030 + .006 * i, .342 - .009 * i), .016, "gold-light")
    q.shell(hand, point(.158, -.088, .222), .067, .035, .022, "skin", axis=(side * -.04, -.62, -1), direction_hint=(1, 0, 0))
    for i in range(4):
        f = .129 + i * .016
        q.sweep(hand, ((point(f, -.090, .217), .010, .010), (point(f, -.110, .194), .009, .009),
                       (point(f - .003, -.119, .177 + .004 * abs(i - 1)), .006, .007)), "skin", lateral=(1, 0, 0))
        q.shell(hand, point(f - .003, -.124, .184 + .004 * abs(i - 1)), .020, .0055, .007, "claw", axis=(0, -.48, -1))
    q.limb(hand, point(.137, -.085, .225), point(.118, -.112, .206), .012, .012, "skin")

    leg = (point(.063, .025, .231), point(.080, -.012, .132), point(.079, .009, .037), point(.081, -.078, .020))
    thigh, shin, toe = (f"{name}.{label}" for name in ("Thigh", "Shin", "Toe"))
    q.bones.extend([(thigh, "Hips", leg[0], leg[1]), (shin, thigh, leg[1], leg[2]), (toe, shin, leg[2], leg[3])])
    soft_sweep(q, (thigh, shin), (
        (leg[0], .045, .042, ((thigh, 1),)), (point(.065, .024, .192), .056, .049, ((thigh, 1),)),
        (point(.075, .003, .161), .045, .041, ((thigh, .86), (shin, .14))),
        (leg[1], .039, .033, ((thigh, .51), (shin, .49))),
        (point(.078, .004, .094), .037, .034, ((thigh, .14), (shin, .86))),
        (point(.079, .010, .058), .031, .031, ((shin, 1),)), (leg[2], .023, .025, ((shin, 1),)),
    ), "gold", corrections)
    q.shell(toe, point(.082, -.028, .026), .100, .036, .024, "skin", axis=(0, -1, 0), direction_hint=(1, 0, 0))
    for i in range(4):
        x = .061 + .0148 * i
        q.limb(toe, point(x, -.059, .021), point(x - .001, -.094 + .005 * i, .015), .0085, .0085, "skin")


def make_tail(q, tail, corrections, *, refined=False, lod=0):
    names = q.chain("Tail", "Hips", tail[:-1])
    q.bones.append(("TailTuft", names[-1], tail[-2], tail[-1]))
    stations = []
    radius = (.031, .032, .028, .025, .023, .022, .023)
    tail_points = list(map(Vector, tail))
    for i, name in enumerate(names):
        a, b, c, d = [tail_points[index] for index in (max(0, i - 1), i, i + 1, i + 2)]
        previous = names[max(0, i - 1)]
        following = names[min(i + 1, len(names) - 1)]
        for u in (0, .25, .5, .75):
            point = .5 * (2 * b + (-a + c) * u + (2 * a - 5 * b + 4 * c - d) * u**2
                          + (-a + 3 * b - 3 * c + d) * u**3)
            width = radius[i] * (1 - u) + radius[i + 1] * u
            neighbor = previous if u < .5 else following
            mix = abs(u - .5)
            weights = ((name, 1.0),) if neighbor == name else ((name, 1 - mix), (neighbor, mix))
            stations.append((point, width, width * .92, weights))
    stations.append((tail_points[-2], radius[-1], radius[-1] * .92, ((names[-1], 1),)))
    soft_sweep(q, names, stations, "guard-hair", corrections)
    if refined:
        brush_tail(q, lod)
        return
    q.sweep("TailTuft", (((.063, .301, .454), .017, .019), ((.051, .272, .468), .030, .027),
                         ((.039, .239, .473), .032, .024), ((.030, .212, .462), .027, .020),
                         ((.021, .192, .450), .013, .011), ((.016, .189, .447), .004, .004)), "red-fur")
    for i in range(7):
        x = .011 + i * .0074
        fine_fur(q, "TailTuft", (x + .007, .249, .472 + .014 * math.sin(i)),
                 (x - .010, .193 + .005 * abs(i-3), .459 + .013 * math.sin(i)), .007, "red-fur")


def build_soul_beast(lod, *, textured=False, refined=False):
    design = Beast(RESOLUTIONS[lod])
    design.bones, tail = bones_for_soul()
    corrections = []
    make_torso(design, lod, corrections, refined=refined)
    shape_face = sculpt_face if refined else make_face
    shape_face(design, lod)
    for label, side in SIDES:
        make_limb(design, label, side, corrections, refined=refined)
    make_tail(design, tail, corrections, refined=refined, lod=lod)
    offset = Vector((0, 0, min(point.z for point in design.points)))
    mesh = bpy.data.meshes.new("CryingSoulBeast")
    mesh.from_pydata([point - offset for point in design.points], [], design.faces)
    temporary = bmesh.new()
    try:
        temporary.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(temporary, faces=list(temporary.faces))
        temporary.to_mesh(mesh)
    finally:
        temporary.free()
    material_indices = {}
    if textured:
        for color in dict.fromkeys(design.materials):
            material_indices[color] = len(mesh.materials)
            mesh.materials.append(soul_material(color, refined=refined))
        uv = mesh.uv_layers.new(name="Surface")
        for face, vertices, coords, color in zip(mesh.polygons, design.faces, design.uv_faces, design.materials, strict=True):
            layer = dict(zip(vertices, coords, strict=True))
            face.material_index = material_indices[color]
            for loop, vertex in zip(face.loop_indices, face.vertices, strict=True):
                uv.uv[loop].vector = layer[vertex]
    for face in mesh.polygons:
        face.use_smooth = len(face.vertices) == 4
    actor = bpy.data.objects.new("CryingSoulBeast", mesh)
    bpy.context.collection.objects.link(actor)
    rig = new_armature("CryingSoulRig")
    add_chains(rig, [(name, parent, Vector(head) - offset, Vector(end) - offset) for name, parent, head, end in design.bones])
    groups = {bone.name: actor.vertex_groups.new(name=bone.name) for bone in rig.data.bones}
    for bone, vertices in design.weight_spans:
        groups[bone].add(list(vertices), 1.0, "REPLACE")
    for bone, vertices, weight in corrections:
        groups[bone].add(list(vertices), weight, "REPLACE")
    add_deformer(actor, rig)
    return rig, actor


def pose_beast(rig, action=None, amount=1):
    for bone in rig.pose.bones:
        bone.rotation_mode = "QUATERNION"
        bone.rotation_quaternion = (1, 0, 0, 0)
    bpy.context.view_layer.update()
    if action is None:
        return
    x, y, z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
    movements = {
        "look-and-guard": (("Head", x, -11), ("Head", z, 15), ("Arm.R", x, -43), ("Forearm.R", x, -29),
                           ("Hand.R", y, 11), ("Arm.L", x, -11), ("Jaw", x, 3)),
        "tail-sweep": (("Head", z, -17), ("Chest", y, 7), ("Arm.L", x, -13), ("Tail.00", z, 22),
                       ("Tail.01", z, 11), ("Tail.02", x, -10), ("Tail.03", z, -17),
                       ("Tail.04", y, 7), ("Tail.05", z, -12), ("TailTuft", y, 12)),
    }
    for name, axis, rotation in movements[action]:
        rotate_bone(rig, name, axis, rotation * amount)
    bpy.context.view_layer.update()


def validate_pose(rig, actor):
    pose_beast(rig)
    rest = mesh_snapshot(actor)
    topology = object_mesh_report(actor, 1e-6)
    if topology["status"] != "PASS" or topology["normalized"]["inward_components"]:
        raise ValueError("啼魂兽有开口、非流形边或反面")
    weights = sum(not math.isclose(sum(w.weight for w in v.groups), 1.0, abs_tol=1e-5) for v in actor.data.vertices)
    if weights:
        raise ValueError(f"啼魂兽有 {weights} 个权重未归一顶点")
    measurements = {}
    for move in MOVES:
        pose_beast(rig, move)
        data = measure_deformation(rest, mesh_snapshot(actor))
        if (data["max_vertex_motion_m"] < .035 or data["split_seam_vertices"]
                or data["edge_stretch_over_1_5"] or data["edge_compression_under_0_5"]):
            raise ValueError(f"啼魂兽 {move} 形变未过：{data}")
        measurements[move] = data
    pose_beast(rig)
    return {"topology": topology, "poses": measurements, "minimum_height_m": float(rest.points[:, 2].min())}


def animate_beast(rig):
    scene = bpy.context.scene
    scene.render.fps = 24
    scene.frame_start, scene.frame_end = 1, 73
    rig.animation_data_create()
    for clip in MOVES:
        animation = rig.animation_data
        action = bpy.data.actions.new(clip)
        animation.action = action
        for frame, amount in ((1, 0), (13, .5), (25, 1), (43, .68), (57, 0), (65, -.18), (73, 0)):
            pose_beast(rig, clip, amount)
            for bone in rig.pose.bones:
                bone.keyframe_insert("rotation_quaternion", frame=frame, group=bone.name)
        slot = animation.action_slot
        animation.action = None
        track = animation.nla_tracks.new()
        track.name = clip
        track.strips.new(clip, 1, action).action_slot = slot
    scene.frame_set(1)


def inspect_export(path, expected_bones, profile):
    result = verify_export(path, set(expected_bones), set(MOVES))
    gate = inspect_loaded_asset(path, 1e-6, profile, None, "production")
    gate.pop("meshes")
    reasons = [key for key, status in gate["checks"].items() if status["status"] == "FAIL"]
    if reasons:
        raise ValueError(f"{path.name} 关卡 A 未通过：{reasons}")
    rig = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
    actor = next(obj for obj in bpy.context.scene.objects if obj.type == "MESH")
    animation = rig.animation_data
    if animation is None:
        raise ValueError(f"{path.name} 已导出但重导入缺少动画")
    animation.action = None
    clips = {}
    for clip, probe in (("look-and-guard", "Hand.R"), ("tail-sweep", "TailTuft")):
        for track in animation.nla_tracks:
            track.mute = track.name != clip
        start = round(animation.nla_tracks[clip].strips[0].frame_start)
        scene = bpy.context.scene
        scene.frame_set(start)
        origin = rig.pose.bones[probe].tail.copy()
        scene.frame_set(start + 24)
        travel = (rig.pose.bones[probe].tail - origin).length
        scene.frame_set(start + 72)
        seam = (rig.pose.bones[probe].tail - origin).length
        if travel < .035 or seam > 1e-5:
            raise ValueError(f"{path.name} {clip} 动作回读异常：位移 {travel:.5f} 米，循环偏差 {seam:.5f} 米")
        clips[clip] = {"bone": probe, "travel_m": travel, "loop_seam_m": seam}
    rig.animation_data_clear()
    deformation = validate_pose(rig, actor)
    return {**result, "gate_a": gate, "roundtrip_poses": deformation["poses"], "roundtrip_clips": clips}


def render_views(out, *, refined=False):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig, body = build_soul_beast(0, textured=True, refined=refined)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 16
    scene.cycles.use_denoising = True
    scene.render.resolution_x, scene.render.resolution_y = 720, 648
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.world = bpy.data.worlds.new("Neutral Scene")
    scene.world.use_nodes = True
    background = scene.world.node_tree.nodes["Background"]
    background.inputs["Color"].default_value = (.24, .27, .30, 1)
    background.inputs["Strength"].default_value = .39
    floor = bpy.data.materials.new("Neutral Ground")
    floor.diffuse_color = (.105, .114, .127, 1)
    floor.use_nodes = True
    floor.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = floor.diffuse_color
    bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, -.001))
    bpy.context.object.data.materials.append(floor)
    for label, position, strength, size in (("Key", (-1.0, -1.4, 2.4), 115, 1.10),
                                             ("Fill", (1.2, -.57, 1.51), 72, .94),
                                             ("Rim", (.4, 1.42, 1.5), 100, .64)):
        light = bpy.data.lights.new(label, "AREA")
        light.energy, light.size = strength, size
        lamp = bpy.data.objects.new(label, light)
        bpy.context.collection.objects.link(lamp)
        lamp.location = position
        lamp.rotation_euler = (Vector((0, 0, .43)) - lamp.location).to_track_quat("-Z", "Y").to_euler()
    data = bpy.data.cameras.new("Camera")
    data.type = "ORTHO"
    scene.camera = bpy.data.objects.new("Camera", data)
    bpy.context.collection.objects.link(scene.camera)
    poses = (
        ("rest.png", None, (.87, -1.71, .79), (0, .02, .381), .90),
        ("face.png", None, (.153, -1.53, .67), (0, -.063, .579), .425),
        ("back.png", None, (.86, 1.57, .80), (0, .10, .374), .90),
        ("guard.png", "look-and-guard", (.73, -1.55, .72), (0, .008, .38), .89),
        ("tail.png", "tail-sweep", (1.52, -.39, .66), (0, .09, .381), .89),
    )
    views = []
    for name, pose, location, target, scale in poses:
        pose_beast(rig, pose)
        scene.camera.location = location
        scene.camera.rotation_euler = (Vector(target) - scene.camera.location).to_track_quat("-Z", "Y").to_euler()
        data.ortho_scale = scale
        shot = out / name
        scene.render.filepath = str(shot.resolve())
        bpy.ops.render.render(write_still=True)
        views.append({"file": name, "pose": MOVES.get(pose, "休止"), "sha256": file_sha256(shot)})
    return views


def read_evidence(path):
    data = json.loads(path.read_text(encoding="utf-8"))["assets"]
    records = [record for record in data if record["asset_id"] in SOURCE_RECORDS]
    if not records:
        raise ValueError("正式白名单缺少第 096／106 集的啼魂兽记录")
    repo = Path(__file__).resolve().parents[2]
    evidence = []
    for record in records:
        production = record["evidence_layers"]["原片实证"]["frames"]
        holdout = record["holdout"]["frames"]
        if not production or not holdout or {p["sha256"] for p in production} & {p["sha256"] for p in holdout}:
            raise ValueError(f"制作与留验帧不独立：{record['asset_id']}")
        for entry in (*production, *holdout):
            if file_sha256(repo / entry["file"]) != entry["sha256"]:
                raise ValueError(f"启用的啼魂兽原片帧与白名单指纹不符：{entry['file']}")
        evidence.append({"record": record["asset_id"], "episode": record["episode"], "production": production, "holdout": holdout})
    return evidence


def produce(out, evidence, render, *, refined=False):
    out.mkdir(exist_ok=True, parents=True)
    document = {"name": "啼魂兽", "variant": "小体灵兽常态", "source_records": evidence, "moves": MOVES,
                "limits": "按星海篇确证的小体金毛、青蓝面掌、金瞳和红尾簇制作。遮挡毛层、掌趾与尺度为游戏补全。",
                "levels": {}}
    if refined:
        document["appearance_revision"] = 2
    for lod in range(3):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, mesh = build_soul_beast(lod, textured=True, refined=refined)
        rest = validate_pose(rig, mesh)
        bones = {bone.name: {"head": list(bone.head_local), "tail": list(bone.tail_local),
                             "parent": bone.parent.name if bone.parent else None} for bone in rig.data.bones}
        animate_beast(rig)
        select_active(rig)
        mesh.select_set(True)
        path = out / f"LOD{lod}.glb"
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True,
                                  export_animation_mode="NLA_TRACKS", export_anim_slide_to_zero=True)
        profile = profile_values({"max_components": rest["topology"]["face_components"],
                                  "dimensions_min_m": [.26, .46, .68], "dimensions_max_m": [.50, .65, .83]})
        row = inspect_export(path, bones, profile)
        row.update(bones_blender_xyz_m=bones, topology=rest["topology"])
        document["levels"][path.stem] = row
        print(path.stem, f"{row['triangles']} 个三角面，{len(bones)} 节骨骼，双动作通过", flush=True)
    levels = list(document["levels"].values())
    if not levels[0]["triangles"] > levels[1]["triangles"] > levels[2]["triangles"]:
        raise ValueError("啼魂兽三档面数未递减")
    if render:
        document["previews"] = render_views(out, refined=refined)
    return document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--appearance-v2", action="store_true", help="生成收窄眼形和顺毛版，输出应使用独立候选目录")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    output = args.output.resolve()
    result = produce(output, read_evidence(args.catalog), args.render, refined=args.appearance_v2)
    (output / "beast-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
