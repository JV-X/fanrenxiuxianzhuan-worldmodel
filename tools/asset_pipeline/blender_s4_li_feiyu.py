"""在保留厉飞雨白模头身的基础上收窄前臂，补护腕并输出本地角色试件。"""
import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, load_glb, object_mesh_report
from blender_rig import (MAX_DISTORTED_EDGE_FRACTION, add_chains, add_deformer, new_armature,
                         rotate_bone, mesh_snapshot, measure_deformation)

ARMS = ((-1, "Right"), (1, "Left"))
SHOULDER = Vector((.166, .022, 1.421))
ELBOW = Vector((.289, .025, 1.175))
WRIST = Vector((.414, .011, .918))
HAND = Vector((.452, .004, .830))
ARM_AXIS = (WRIST - SHOULDER).normalized()
ARM_SIDE = ARM_AXIS.cross(Vector((0, 1, 0))).normalized()
ARM_LENGTH = (WRIST - SHOULDER).length


def smooth(start, end, value):
    t = max(0., min(1., (value - start) / (end - start)))
    return t * t * (3 - 2 * t)


def mix(a, b, t):
    return a * (1 - t) + b * t


def arm_coordinates(point):
    delta = Vector((abs(point.x), point.y, point.z)) - SHOULDER
    return delta.dot(ARM_AXIS), delta.dot(ARM_SIDE), delta.y


def make_mesh(name, vertices, faces, material):
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, [], faces)
    data.update()
    edit = bmesh.new()
    try:
        edit.from_mesh(data)
        bmesh.ops.recalc_face_normals(edit, faces=list(edit.faces))
        edit.to_mesh(data)
    finally:
        edit.free()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    data.materials.append(material)
    for polygon in data.polygons:
        polygon.use_smooth = True
    return obj


def clay():
    return material_nodes("白模灰泥", (.47, .51, .55), .74, 0, False)


def normalized_model(source):
    load_glb(source)
    model = next(obj for obj in bpy.context.scene.objects if obj.type == "MESH")
    model.name = "LiFeiyu"
    bpy.context.view_layer.objects.active = model
    if "normalized" not in source.name:
        model.matrix_world = Matrix.Rotation(math.pi, 4, 'Z') @ Matrix.Scale(1.78, 4) @ model.matrix_world
        bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
        bpy.context.view_layer.update()
        vertices = [model.matrix_world @ vertex.co for vertex in model.data.vertices]
        lows = [min(point[a] for point in vertices) for a in range(3)]
        highs = [max(point[a] for point in vertices) for a in range(3)]
        model.location -= Vector((mix(lows[0], highs[0], .5), mix(lows[1], highs[1], .5), lows[2]))
        bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
    return model


def reshape_model(model):
    reference = [vertex.co.copy() for vertex in model.data.vertices]
    sleeve = select_sleeves(model, reference)
    for vertex in model.data.vertices:
        p = vertex.co.copy()
        along, radial, depth = arm_coordinates(p)
        side = 1 if p.x > 0 else -1
        arm = sleeve[vertex.index] * smooth(.820, .863, p.z)
        lower_sleeve = sleeve[vertex.index] * smooth(.827, .852, p.z) * (1 - smooth(1.06, 1.205, p.z))
        hand = smooth(.384, .423, abs(p.x)) * (1 - smooth(.905, .946, p.z))
        amount = max(arm * smooth(.055, .20, along), lower_sleeve) * (1 - hand)
        if amount:
            capped_along = min(along, .531 + .22 * max(0., along - .531))
            sleeve_radius = .049 - .020 * smooth(.30, .535, along)
            sleeve_cross = math.copysign(sleeve_radius * math.tanh(abs(radial) / sleeve_radius), radial)
            reduced = SHOULDER + ARM_AXIS * mix(along, capped_along, amount) + ARM_SIDE * mix(radial, sleeve_cross, amount)
            reduced.y += depth * mix(1., .36, amount)
            p.x, p.y, p.z = side * reduced.x, reduced.y, reduced.z

        # 保留头部和后发，把胸前多余发束收进肩颈轮廓。
        facial = smooth(1.337, 1.38, p.z) * (1 - smooth(1.529, 1.574, p.z))
        facial *= smooth(.025, .042, abs(p.x)) * (1 - smooth(.086, .119, abs(p.x)))
        p.y = mix(p.y, max(p.y, -.038 - .30 * max(0, .075 - abs(p.x))), .83 * facial)
        if 1.33 < p.z < 1.50 and abs(p.x) < .12 and p.y < -.028:
            p.z += .017 * facial

        # 原作袍下可见裤腿。收两边裙幅的外张，保留两条靴和后袍面。
        if p.z < .83:
            lower = smooth(.12, .31, p.z) * (1 - smooth(.62, .86, p.z))
            outer = smooth(.14, .27, abs(p.x))
            p.x *= 1 - .15 * lower * outer
            if p.y < -.035 and abs(p.x) > .105:
                p.z += .06 * lower * smooth(.10, .22, abs(p.x))
        vertex.co = p
    smooth_arm_patches(model, reference)


def select_sleeves(model, reference):
    # 手与袍下缘的投影会交叠。用连接关系锁定与掌部相连的袖壳。
    edges = [[] for _ in reference]
    for edge in model.data.edges:
        a, b = edge.vertices
        edges[a].append(b)
        edges[b].append(a)
    allowed = {i for i, point in enumerate(reference) if point.z < 1.19 and abs(point.x) > .128}
    result = np.zeros(len(reference), dtype=float)
    while allowed:
        pending = [allowed.pop()]
        group = []
        while pending:
            node = pending.pop()
            group.append(node)
            for target in edges[node]:
                if target in allowed:
                    allowed.remove(target)
                    pending.append(target)
        if max(abs(reference[i].x) for i in group) > .411:
            result[group] = 1.
    for i, point in enumerate(reference):
        result[i] *= 1 - smooth(1.166, 1.19, point.z)
        result[i] += smooth(1.11, 1.19, point.z) * smooth(.176, .244, abs(point.x))
    # 袖与胸的过渡沿原网格缓和，防止把连接处压成硬折线。
    for _ in range(11):
        result = .70 * result + .30 * np.array([np.mean(result[nearby]) for nearby in edges])
    return np.clip(result, 0, 1)


def smooth_arm_patches(model, reference):
    # 放松从旧垂袖折叠而来的窄小接缝，锁住手、胸襟与可用肩线。
    original = np.array([tuple(point) for point in reference])
    points = np.array([tuple(vertex.co) for vertex in model.data.vertices])
    x, _, z = original.T
    use = np.array([
        smooth(.188, .268, abs(a)) * smooth(.840, .901, b) * (1 - smooth(1.18, 1.31, b))
        * (1 - smooth(.394, .432, abs(a)) * (1 - smooth(.906, .957, b)))
        for a, b in zip(x, z)
    ])
    first, second = np.array([tuple(edge.vertices) for edge in model.data.edges]).T
    count = len(points)
    degree = np.maximum(1, np.bincount(first, minlength=count) + np.bincount(second, minlength=count))
    for _ in range(16):
        totals = np.column_stack([np.bincount(first, points[second, k], minlength=count) +
                                  np.bincount(second, points[first, k], minlength=count) for k in range(3)])
        points += .36 * (totals / degree[:, None] - points) * use[:, None]
    model.data.vertices.foreach_set("co", np.asarray(points, dtype=np.float32).ravel())
    model.data.update()


def cuff(model_material, side, label):
    start = SHOULDER + ARM_AXIS * .318
    end = SHOULDER + ARM_AXIS * .535
    rings = ((0, .047, .050), (.047, .050, .053), (.12, .046, .049), (.61, .040, .041),
             (.92, .033, .037), (.96, .036, .039), (1, .034, .037))
    vertices = []
    for along, across, depth in rings:
        center = start.lerp(end, along)
        for step in range(36):
            angle = step * math.tau / 36
            point = center + ARM_SIDE * (across * math.cos(angle)) + Vector((0, depth * math.sin(angle), 0))
            point.x *= side
            vertices.append(point)
    faces = []
    for row in range(len(rings) - 1):
        faces.extend((row * 36 + i, row * 36 + (i + 1) % 36, (row + 1) * 36 + (i + 1) % 36,
                      (row + 1) * 36 + i) for i in range(36))
    faces.extend((tuple(reversed(range(36))), tuple(range(len(vertices) - 36, len(vertices)))))
    return make_mesh(f"{label}_Bracer", vertices, faces, model_material)


def material_nodes(name, base, roughness, metal, textured):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*base, 1)
    material.use_nodes = True
    surface = material.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (*base, 1)
    surface.inputs["Roughness"].default_value = roughness
    surface.inputs["Metallic"].default_value = metal
    if not textured:
        return material

    # 色、法线和粗糙金属均嵌入 GLB。色纹由局部材质及 UV 生成，不混入参考帧灯光。
    size = 192
    yy, xx = np.mgrid[0:size, 0:size] / size
    thread = np.sin(xx * math.tau * 28) * np.sin(yy * math.tau * 31)
    if name == "金褐刻纹护腕":
        thread = np.cos(math.tau * (yy * 2.5 + .26 * np.sin(xx * math.tau * 5)))
        motif = .74 + .50 * smooth_array(.82, .96, thread)
    else:
        motif = .96 + .055 * thread

    def set_image(suffix, values, color_space):
        image = bpy.data.images.new(f"{name}-{suffix}", width=size, height=size, alpha=False)
        image.colorspace_settings.name = color_space
        image.pixels.foreach_set(np.asarray(values, dtype=np.float32).ravel())
        image.pack()
        node = material.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        return node

    albedo = np.ones((size, size, 4))
    albedo[:, :, :3] = np.clip(np.array(base)[None, None, :] * motif[:, :, None], 0, 1)
    mr = np.ones_like(albedo)
    mr[:, :, 1] = np.clip(roughness + .045 * thread, 0, 1)
    mr[:, :, 2] = np.clip(metal + .025 * thread, 0, 1)
    normal = np.ones_like(albedo)
    normal[:, :, 0] = .5 + .011 * np.gradient(thread, axis=1)
    normal[:, :, 1] = .5 + .011 * np.gradient(thread, axis=0)
    images = (set_image("albedo", albedo, "sRGB"), set_image("orm", mr, "Non-Color"),
              set_image("normal", normal, "Non-Color"))
    material.node_tree.links.new(images[0].outputs["Color"], surface.inputs["Base Color"])
    split = material.node_tree.nodes.new("ShaderNodeSeparateColor")
    material.node_tree.links.new(images[1].outputs["Color"], split.inputs["Color"])
    material.node_tree.links.new(split.outputs["Green"], surface.inputs["Roughness"])
    material.node_tree.links.new(split.outputs["Blue"], surface.inputs["Metallic"])
    normals = material.node_tree.nodes.new("ShaderNodeNormalMap")
    material.node_tree.links.new(images[2].outputs["Color"], normals.inputs["Color"])
    material.node_tree.links.new(normals.outputs["Normal"], surface.inputs["Normal"])
    return material


def smooth_array(start, end, value):
    v = np.clip((value - start) / (end - start), 0, 1)
    return v * v * (3 - 2 * v)


def paint(model, bracers):
    model.data.materials.clear()
    material = material_nodes("七玄门深蓝战袍", (.075, .137, .226), .81, .02, True)
    model.data.materials.append(material)
    uv_wrap(model)
    paint_body_atlas(material)
    bronze = material_nodes("金褐刻纹护腕", (.29, .19, .106), .61, .51, True)
    for brace in bracers:
        brace.data.materials.clear()
        brace.data.materials.append(bronze)
        uv_wrap(brace, arm=True)


def paint_body_atlas(material):
    size = 1024
    v, u = np.mgrid[0:size, 0:size] / (size - 1)
    azimuth = 2 * math.pi * ((u - .057)/.855 - .5)
    facing = -np.sin(azimuth)
    z = v * 1.80
    face_x = np.cos(azimuth) * .088
    rgb = np.empty((size, size, 3))
    rgb[:] = (.091, .146, .241)

    def overlay(color, mask):
        rgb[:] = rgb * (1 - mask[:, :, None]) + np.asarray(color) * mask[:, :, None]

    boots = 1 - smooth_array(.135, .158, z)
    overlay((.055, .072, .102), boots)
    belt = smooth_array(1.063, 1.073, z) * (1-smooth_array(1.151, 1.164, z))
    overlay((.265,.142,.090), belt)
    studs = smooth_array(.85,.98,np.cos(azimuth * 15)) * (1-smooth_array(.008,.012,np.abs(z-1.108))) * belt
    overlay((.53,.36,.122), studs)

    front = smooth_array(.15,.65,facing)
    collar_left = 1 - smooth_array(.009,.016,np.abs(face_x - .33 * (z-1.332)))
    collar_right = 1 - smooth_array(.008,.014,np.abs(face_x + .40 * (z-1.325)))
    collar = np.maximum(collar_left, collar_right) * front * smooth_array(1.231,1.267,z) * (1-smooth_array(1.465,1.49,z))
    overlay((.250,.300,.382), collar)

    hair_tail = smooth_array(.28,.58,-facing) * smooth_array(1.146,1.221,z)
    cap = smooth_array(1.615 + .073 * front, 1.648 + .074 * front, z)
    overlay((.057,.050,.060), np.maximum(hair_tail,cap))
    skin = front * smooth_array(1.463,1.516,z) * (1-smooth_array(1.671,1.711,z))
    overlay((.58,.403,.327), skin)
    eyes = np.exp(-((np.abs(face_x)-.029)/.010)**4 - ((z-1.626)/.0024)**2) * front
    brows = np.exp(-((np.abs(face_x)-.034)/.013)**4 - ((z-1.642)/.0027)**2) * front
    mouth = np.exp(-(face_x / .020)**4 - ((z-1.571)/.0025)**2) * front
    overlay((.102,.077,.071), np.maximum(.57*eyes,.60*brows))
    overlay((.204,.126,.119), .55*mouth)
    # UV 右下独立留给双手，两腕交界不受衣袍图案影响。
    hand = smooth_array(.962,.97,u) * (1-smooth_array(.08,.10,v))
    overlay((.56,.376,.290), hand)
    overlay((.091,.146,.241), 1 - smooth_array(.038,.050,u))
    yarn = .97 + .055 * np.sin(u*math.tau*113) * np.sin(v*math.tau*101) * (1-.93*skin) * (1-.90*hand)
    rgba = np.ones((size,size,4), dtype=np.float32)
    rgba[:,:,:3] = rgb * yarn[:,:,None]
    node = next(node for node in material.node_tree.nodes if node.type == "TEX_IMAGE" and node.image.name.endswith("-albedo"))
    node.image.scale(size, size)
    node.image.pixels.foreach_set(rgba.ravel())
    node.image.pack()


def uv_wrap(obj, arm=False):
    layer = obj.data.uv_layers.new(name="S4 地方材质")
    for polygon in obj.data.polygons:
        for loop in polygon.loop_indices:
            pos = obj.data.vertices[obj.data.loops[loop].vertex_index].co
            if arm:
                along, across, depth = arm_coordinates(pos)
                u, v = math.atan2(depth, across) / math.tau + .50, along * 5
            else:
                if abs(pos.x) > .386 and pos.z < .935:
                    u, v = .982 + pos.y * .06, .044 + (pos.z - .86) * .2
                elif abs(pos.x) > .185 and .941 < pos.z < 1.29:
                    u, v = .022 + pos.y * .07, .361 + (pos.z - 1.0) * .10
                else:
                    u, v = .057 + (math.atan2(pos.y, pos.x) / math.tau + .50) * .855, pos.z / 1.80
            layer.data[loop].uv = (u, v)


def output_glb(path, objects):
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True,
                              export_cameras=False, export_lights=False, export_animations=False)


def rig_fixture(model, bracers):
    hips, spine, chest, neck, head = ((0, .018, z) for z in (.924, 1.081, 1.235, 1.449, 1.541))
    bones = [
        ("Hips", None, hips, spine), ("Spine", "Hips", spine, chest), ("Chest", "Spine", chest, neck),
        ("Neck", "Chest", neck, head), ("Head", "Neck", head, (0, .035, 1.747)),
        ("HairTail", "Head", (0,.108,1.59), (0,.131,1.18)),
        ("RobeBack", "Hips", (0,.105,.965), (0,.114,.36)),
    ]
    for side, name in ARMS:
        chain = (SHOULDER, ELBOW, WRIST, HAND)
        arm_points = [Vector((side * point.x, point.y, point.z)) for point in chain]
        upper, lower, hand = (f"{name}_{kind}" for kind in ("UpperArm", "LowerArm", "Hand"))
        shoulder = f"{name}_Shoulder"
        bones.append((shoulder, "Chest", (side * .056, .021, 1.419), arm_points[0]))
        bones.extend((bone, parent, a, b) for bone, parent, a, b in zip(
            (upper, lower, hand), (shoulder, upper, lower), arm_points[:-1], arm_points[1:], strict=True))
        leg = ((side * .093,.024,.927), (side * .133,.014,.486), (side * .156,.034,.093),
               (side * .169,-.063,.046), (side * .163,-.116,.040))
        upper_leg, lower_leg, foot, toe = (f"{name}_{kind}" for kind in ("UpperLeg", "LowerLeg", "Foot", "Toes"))
        bones.extend((bone, parent, a, b) for bone, parent, a, b in zip(
            (upper_leg, lower_leg, foot, toe), ("Hips", upper_leg, lower_leg, foot), leg[:-1], leg[1:], strict=True))

    rig = new_armature("LiFeiyuRig")
    add_chains(rig, bones)
    weights = {name: model.vertex_groups.new(name=name) for name, *_ in bones}
    for vertex in model.data.vertices:
        x, y, z = vertex.co
        side_name = "Left" if x > 0 else "Right"
        along, _, _ = arm_coordinates(vertex.co)
        abs_x = abs(x)
        arm = smooth(.119, .258, abs_x) * smooth(.77, .88, z) * (1 - smooth(1.425, 1.515, z))
        head_weight = smooth(1.43, 1.57, z)
        leg = 1 - smooth(.87, 1.06, z)
        back = smooth(.064, .102, y) * smooth(1.12, 1.27, z) * (1 - smooth(1.57, 1.64, z))
        spine_mix = smooth(1.075, 1.28, z)
        result = {}

        def add(group, strength):
            if strength > .0001:
                result[group] = result.get(group, 0) + strength

        arm_tip = smooth(.508, .567, along)
        elbow = smooth(.172, .337, along)
        add(f"{side_name}_UpperArm", arm * (1-arm_tip) * (1-elbow))
        add(f"{side_name}_LowerArm", arm * (1-arm_tip) * elbow)
        add(f"{side_name}_Hand", arm * arm_tip)
        add("HairTail", (1-arm) * back)
        add("Head", (1-arm) * (1-back) * head_weight)
        base = (1-arm) * (1-head_weight) * (1-back)
        add("Hips", base * (1-leg) * (1-spine_mix))
        add("Spine", base * (1-leg) * spine_mix * (1-smooth(1.20, 1.40, z)))
        add("Chest", base * (1-leg) * spine_mix * smooth(1.20, 1.40, z))
        robe = smooth(.13,.27,z) * (1-smooth(.75,.970,z))
        # 原件是贯通到裙边的整张闭壳。用连续裙摆骨保护跨两腿的面，避免把同一块袍撕向两边。
        robe_follow = robe * .94
        add("RobeBack", base * leg * robe_follow)
        knee = 1 - smooth(.369,.640,z)
        ankle = 1 - smooth(.069,.156,z)
        front_tip = (1-smooth(-.120,-.057,y)) * (1-smooth(.051,.082,z))
        right_to_left = smooth(-.047,.047,x)
        for suffix, factor in (("Left",right_to_left),("Right",1-right_to_left)):
            portion = base * leg * (1-robe_follow) * factor
            add(f"{suffix}_UpperLeg", portion*(1-knee)*(1-ankle))
            add(f"{suffix}_LowerLeg", portion*knee*(1-ankle))
            add(f"{suffix}_Foot", portion*ankle*(1-front_tip))
            add(f"{suffix}_Toes", portion*ankle*front_tip)
        selected = sorted(result.items(), key=lambda pair: pair[1], reverse=True)[:4]
        total = sum(amount for _, amount in selected)
        for group, amount in selected:
            weights[group].add([vertex.index], amount / total, "REPLACE")

    add_deformer(model, rig)
    for brace, (_, side_name) in zip(bracers, ARMS, strict=True):
        group = brace.vertex_groups.new(name=f"{side_name}_LowerArm")
        group.add([vertex.index for vertex in brace.data.vertices], 1., "REPLACE")
        add_deformer(brace, rig)
    return rig


def measure_rig(rig, meshes):
    rest = [mesh_snapshot(obj) for obj in meshes]
    x, y, z = (1,0,0), (0,1,0), (0,0,1)
    poses = {
        "左鞋尖": [("Left_Toes", x, 26)], "右鞋尖": [("Right_Toes", x, 26)],
        "转腕抬肘": [("Left_UpperArm", z, 19), ("Left_LowerArm", y, -27), ("Left_Hand", x, 18)],
        "屈膝迈步": [("Left_UpperLeg", x, -32), ("Right_UpperLeg", x, 22), ("Left_LowerLeg", x, 36)],
    }
    output = {}
    for title, pose in poses.items():
        for bone in rig.pose.bones:
            bone.matrix_basis = Matrix.Identity(4)
        for entry in pose:
            rotate_bone(rig, *entry)
        bpy.context.view_layer.update()
        stats = {obj.name: measure_deformation(base, mesh_snapshot(obj)) for obj,base in zip(meshes,rest,strict=True)}
        passed = all(max(row["edge_stretch_over_1_5"], row["edge_compression_under_0_5"])
                     <= row["measured_edges"] * MAX_DISTORTED_EDGE_FRACTION and not row["split_seam_vertices"]
                     for row in stats.values())
        output[title] = {"passed": passed, "meshes": stats}
    for bone in rig.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()
    return {"bones": len(rig.data.bones), "poses": output,
            "unweighted_vertices": sum(not v.groups for obj in meshes for v in obj.data.vertices)}


def render(directory, objects):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 12
    scene.cycles.use_denoising = True
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.use_white_balance = True
    scene.view_settings.white_balance_temperature = 6500
    scene.world = bpy.data.worlds.new("中性世界")
    scene.world.color = (.13, .13, .13)
    for name, where, power, size in (("主光", (-2.8,-3,3.7), 260, 3.5), ("补光", (2.7,2.4,3.3), 150, 3)):
        light = bpy.data.objects.new(name, bpy.data.lights.new(name, "AREA"))
        scene.collection.objects.link(light)
        light.location = where
        light.rotation_euler = (Vector((0,0,.9))-light.location).to_track_quat("-Z","Y").to_euler()
        light.data.energy = power
        light.data.size = size
    camera = bpy.data.objects.new("正交取证", bpy.data.cameras.new("正交取证"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = "ORTHO"
    scene.render.resolution_x = scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    directory.mkdir(exist_ok=True)
    for name, center, heading, span in (
        ("front", (0,0,.89), (0,-1,.07), 1.94), ("left", (0,0,.89), (-1,0,.05), 1.94),
        ("back", (0,0,.89), (0,1,.08), 1.94), ("wrists", (0,0,1.04), (.0,-1,.07), .98),
    ):
        target = Vector(center)
        camera.data.ortho_scale = span
        camera.location = target + Vector(heading).normalized() * 3.8
        camera.rotation_euler = (target-camera.location).to_track_quat("-Z","Y").to_euler()
        scene.render.filepath = str(directory / f"{name}.png")
        bpy.ops.render.render(write_still=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stage", choices=("whitebox", "pbr", "rig"), default="whitebox")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    args.output.mkdir(parents=True, exist_ok=True)
    model = normalized_model(args.source)
    reshape_model(model)
    grey = clay()
    model.data.materials.clear()
    model.data.materials.append(grey)
    bracers = [cuff(grey, *side) for side in ARMS]
    objects = [model, *bracers]
    if args.stage != "whitebox":
        paint(model, bracers)
    rig = rig_fixture(model, bracers) if args.stage == "rig" else None
    target = args.output / f"LiFeiyu-{args.stage}.glb"
    output_glb(target, [*objects, rig] if rig else objects)
    report = {"stage": args.stage, "input_sha256": file_sha256(args.source), "asset_sha256": file_sha256(target),
              "mesh": [object_mesh_report(obj, 1e-6) for obj in objects]}
    if rig:
        report["rig"] = measure_rig(rig, objects)
    (args.output / "local-build.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n")
    render(args.output / "preview", objects)


if __name__ == "__main__":
    main()
