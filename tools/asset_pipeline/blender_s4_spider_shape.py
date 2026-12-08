"""洞穴赤蛛制作参考中的近地头胸、弯钩前足和红色雾焰。"""

import math

import bpy
import numpy as np
from mathutils import Vector


def shell_ribs(spider, bone, profile, material, rib_positions, *, phase):
    points = [Vector((0, y, z)) for y, z, _, _ in profile]
    steps, start = spider.resolution, len(spider.points)
    for row, (center, (_, _, width, depth)) in enumerate(zip(points, profile, strict=True)):
        tangent = (points[min(row + 1, len(points) - 1)] - points[max(0, row - 1)]).normalized()
        across = Vector((1, 0, 0))
        up = across.cross(tangent)
        for column in range(steps):
            angle = math.tau * column / steps
            x, z = math.cos(angle), math.sin(angle)
            crown = max(0, z)
            scallop = .017 * math.sin(3 * angle + phase) + .019 * math.cos(5 * angle - phase)
            lip = rib_positions.get(row, 0)
            taper = .55 + .45 * crown
            stagger = .020 * (1 - z * z) * math.sin(angle * 2 + phase) if 0 < row < len(points) - 1 else 0
            # 同一闭合甲面形成拱沿。弧沟在壳顶较深，向两侧逐渐消退。
            spider.points.append(center + tangent * (stagger + .12 * lip * x * x)
                                 + across * (x * (width * (1 + scallop) + .30 * lip))
                                 + up * (z * depth * (1 + scallop) + crown * taper * lip))
    distance = [0.]
    for first, second in zip(points, points[1:]):
        distance.append(distance[-1] + (second - first).length)
    spider.close_rings(bone, material, start, steps, [value / distance[-1] for value in distance])


def finished_body(spider):
    shell_ribs(spider, "Abdomen", (
        (-.02, 1.03, .27, .30), (.13, 1.11, .39, .39), (.26, 1.17, .459, .425),
        (.31, 1.18, .469, .431), (.36, 1.185, .497, .453), (.49, 1.19, .532, .49),
        (.57, 1.187, .531, .475), (.62, 1.184, .522, .456), (.66, 1.180, .515, .46),
        (.78, 1.163, .496, .465), (.89, 1.143, .459, .405), (.94, 1.126, .423, .385),
        (.99, 1.103, .406, .373), (1.11, 1.058, .266, .266), (1.23, .997, .097, .108),
    ), "spider", {2: .015, 3: -.029, 4: .023, 6: .018, 7: -.027, 8: .019, 10: .014, 11: -.02, 12: .013},
               phase=.6)
    shell_ribs(spider, "Trunk", (
        (-.64, .95, .23, .245), (-.51, .98, .386, .294), (-.40, 1.01, .491, .357),
        (-.34, 1.03, .515, .382), (-.28, 1.048, .567, .402), (-.17, 1.08, .595, .411),
        (-.06, 1.098, .597, .412), (.002, 1.115, .586, .38), (.063, 1.125, .566, .388),
        (.16, 1.14, .523, .364), (.32, 1.132, .412, .291), (.49, 1.08, .177, .151),
    ), "spider", {2: .025, 3: -.040, 4: .014, 6: .023, 7: -.034, 8: .022}, phase=1.7)


def finished_face(spider):
    shell_ribs(spider, "Face", (
        (-.86, .807, .091, .096), (-.815, .865, .200, .129), (-.777, .94, .245, .174),
        (-.744, .994, .286, .167), (-.695, 1.047, .318, .193), (-.645, 1.1, .347, .235),
        (-.565, 1.161, .374, .256), (-.477, 1.202, .386, .264), (-.394, 1.225, .39, .264),
        (-.29, 1.23, .352, .238), (-.208, 1.23, .294, .219), (-.11, 1.212, .190, .154),
    ), "spider", {2: .012, 3: -.019, 4: .018, 7: -.024, 8: .013}, phase=.28)
    shell_ribs(spider, "Face", (
        (-.923, .910, .068, .054), (-.892, .982, .117, .084), (-.854, 1.060, .153, .104),
        (-.815, 1.115, .163, .110), (-.771, 1.165, .178, .121), (-.713, 1.226, .194, .127),
        (-.657, 1.286, .200, .125), (-.599, 1.317, .195, .115), (-.556, 1.349, .196, .112),
        (-.494, 1.383, .190, .098), (-.437, 1.409, .178, .086), (-.398, 1.424, .156, .076),
        (-.354, 1.438, .154, .081), (-.279, 1.438, .126, .065), (-.217, 1.445, .076, .045),
    ), "spider", {2: .013, 3: -.013, 4: .013, 6: .018, 7: -.021, 8: .015, 10: .018, 11: -.025, 12: .012},
               phase=2.25)


def carapace(spider, *, finished=False):
    if finished:
        finished_body(spider)
    else:
        spider.sweep("Abdomen", (
            ((0, -.02, 1.03), .27, .32), ((0, .21, 1.13), .43, .45),
            ((0, .48, 1.19), .54, .49), ((0, .79, 1.17), .50, .47),
            ((0, 1.03, 1.082), .38, .35), ((0, 1.23, .997), .097, .115),
        ), "spider")
        spider.sweep("Trunk", (
            ((0, -.64, .95), .23, .26), ((0, -.43, .99), .49, .36), ((0, -.19, 1.06), .61, .43),
            ((0, .09, 1.13), .57, .40), ((0, .32, 1.13), .41, .30), ((0, .49, 1.08), .19, .16),
        ), "spider")
    start = spider.weight_spans[-1][1].start
    for side in (-1, 1):
        spider.sweep("Trunk", (
            ((side * .32, -.50, .66), .095, .083), ((side * .49, -.35, .75), .119, .136),
            ((side * .57, -.10, .92), .120, .129), ((side * .52, .13, 1.05), .101, .110),
            ((side * .39, .32, 1.22), .055, .065),
        ), "dark-red", lateral=(1, 0, 0))
    spider.mark_armor("Thorax", "Trunk", start)

    start = len(spider.points)
    if finished:
        finished_face(spider)
    else:
        spider.sweep("Face", (
            ((0, -.84, .82), .12, .11), ((0, -.78, .91), .24, .17), ((0, -.71, 1.03), .32, .24),
            ((0, -.56, 1.16), .39, .29), ((0, -.39, 1.22), .40, .29),
            ((0, -.23, 1.23), .33, .24), ((0, -.11, 1.21), .20, .16),
        ), "dark-red")
        spider.sweep("Face", (
            ((0, -.893, .905), .091, .066), ((0, -.840, 1.025), .145, .099),
            ((0, -.741, 1.162), .183, .13), ((0, -.568, 1.312), .210, .118),
            ((0, -.375, 1.410), .181, .091), ((0, -.217, 1.447), .092, .048),
        ), "spider-light")
    for side in (-1, 1):
        spider.sweep("Face", (
            ((side * .08, -.849, .927), .06, .056), ((side * .17, -.821, 1.023), .083, .064),
            ((side * .258, -.733, 1.139), .101, .072), ((side * .314, -.590, 1.274), .094, .066),
            ((side * .291, -.437, 1.399), .069, .066), ((side * .254, -.273, 1.443), .045, .036),
        ), "spider")
        for x, y, z, size in ((.208, -.813, 1.090, .069), (.301, -.727, 1.188, .051)):
            eye_axis = (side * .30, -.91, .26)
            spider.shell("Face", (side * x, y + .013, z), .106, size, size * .82, "dark-red", eye_axis)
            spider.shell("Face", (side * x, y - .036, z + .012), .077, size * .66, size * .73, "glow", eye_axis)
    spider.mark_armor("EyeShield", "Face", start)


def fang(spider, label, side, *, finished=False):
    bone = f"Fang.{label}"
    spider.bones.append((bone, "Face", (side * .237, -.68, .864), (side * .15, -.96, .44)))
    start = len(spider.points)
    tooth = (
        (.24, -.67, .873, .083, .101), (.25, -.76, .790, .100, .096),
        (.29, -.864, .680, .076, .070), (.296, -.932, .574, .052, .049),
        (.258, -.967, .495, .035, .031), (.157, -.954, .438, .012, .012),
    )
    palp = (
        (.327, -.573, .906, .064, .065), (.364, -.656, .786, .068, .064),
        (.374, -.738, .620, .055, .055), (.348, -.816, .493, .040, .047),
        (.320, -.841, .398, .012, .014),
    )
    if finished:
        tooth = (
            (.185, -.696, .879, .045, .060), (.196, -.773, .837, .071, .078),
            (.235, -.854, .771, .083, .065), (.252, -.913, .692, .066, .058),
            (.249, -.970, .619, .052, .043), (.211, -.995, .564, .042, .031),
            (.163, -1.003, .526, .024, .020), (.106, -.993, .489, .0036, .0043),
        )
        palp = (
            (.310, -.560, .919, .076, .068), (.358, -.633, .832, .077, .070),
            (.403, -.697, .737, .062, .050), (.416, -.742, .631, .052, .042),
            (.410, -.761, .540, .042, .034), (.387, -.783, .454, .027, .024),
            (.333, -.826, .401, .0052, .0046),
        )
    spider.sweep(bone, [((side * x, y, z), w, d) for x, y, z, w, d in tooth], "bone")
    spider.mark_armor(bone, bone, start)
    spider.sweep("Face", [((side * x, y, z), w, d) for x, y, z, w, d in palp], "spider-light")


def texture_finished_spider(materials, *, resolution, encode_color, use_maps, use_legacy_eyes):
    grid = np.arange(resolution, dtype=np.float32) / resolution
    u, v = np.meshgrid(grid, grid)
    tau = math.tau
    twist = .20 * np.sin(tau * (4 * u + 3 * v)) + .13 * np.cos(tau * (7 * v - 2 * u))
    marbling = (.47 * np.sin(tau * (6 * u + 3 * v + twist))
                + .34 * np.cos(tau * (9 * u - 4 * v + 1.3 * twist))
                + .19 * np.sin(tau * (17 * u + 7 * v - 1.2 * twist)))
    fibres = (.61 * np.sin(tau * (68 * u + 3 * v + 2.7 * twist + .32 * marbling))
              + .39 * np.cos(tau * (109 * u - 4 * v + 1.9 * twist + .19 * marbling)))
    grains = (.55 * np.cos(tau * (83 * u - 31 * v + 1.8 * twist))
              + .45 * np.sin(tau * (113 * u + 73 * v + 1.3 * twist)))
    score = np.abs(np.sin(tau * (31 * v - 7 * u + 1.1 * twist)))
    striations = np.maximum(0, .70 - score) ** 3 * np.maximum(0, .7 + marbling)
    pores = np.maximum(0, grains * .67 + fibres * .33) ** 6
    coverings = {
        "spider": ((.083, .014, .014), (.29, .063, .041), .76),
        "spider-light": ((.136, .027, .026), (.34, .088, .054), .72),
        "dark-red": ((.042, .006, .009), (.158, .028, .023), .83),
        "bone": ((.37, .151, .093), (.71, .442, .280), .61),
    }
    for name, material in materials.items():
        if name == "glow":
            use_legacy_eyes({name: material})
            continue
        base, surface, roughness = coverings[name]
        wear = np.clip(.31 + .26 * marbling + .10 * fibres - .42 * striations - .28 * pores, .02, .94)
        base, surface = np.array(base), np.array(surface)
        pigment = base + wear[..., None] * (surface - base)
        height = .016 * marbling + .010 * fibres + .013 * grains - .051 * striations - .044 * pores
        dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 9
        dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 9
        normal = np.stack((-dx, -dy, np.ones_like(dx)), axis=-1)
        normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
        sheen = np.clip(roughness + .093 * marbling + .042 * grains - .08 * fibres + .083 * striations, .48, .94)
        channels = np.stack((np.ones_like(u), sheen, np.zeros_like(u)), axis=-1)
        use_maps(material, encode_color(pigment), normal * .5 + .5, channels, None)


def spider_leg(spider, label, side, index):
    # 前足剪影向前伸并抬高，足尖从外侧弯回。后足保持可落地的四对同名骨链。
    shape = (
        ((.45, -.49, .87), (.75, -.81, 1.78), (1.37, -1.25, 1.45), (1.75, -1.55, .24)),
        ((.54, -.28, .89), (.95, -.57, 1.77), (1.57, -.83, 1.21), (1.76, -1.04, .062)),
        ((.56, .06, .99), (.95, .20, 1.53), (1.39, .38, .96), (1.63, .57, .068)),
        ((.50, .28, 1.03), (.80, .64, 1.47), (1.14, 1.01, .87), (1.39, 1.27, .066)),
    )
    points = [Vector((side * x, y, z)) for x, y, z in shape[index - 1]]
    chain = spider.chain(f"Leg{index}.{label}", "Trunk", points)
    for segment, bone in enumerate(chain):
        start = len(spider.points)
        a, b = points[segment:segment + 2]
        thickness = (.174, .138, .125)[segment]
        if index == 1:
            thickness *= 1.1
        section = [(-.09, .64), (.04, 1.07), (.31, .97), (.61, .81), (.90, .57), (1.045, .38)]
        if segment == 2:
            section = [(-.065, .77), (.07, 1), (.34, .88), (.57, .62), (.81, .35), (1, .071)]
        stations = []
        for along, width in section:
            point = a.lerp(b, along)
            if segment == 2:
                point.x += side * (.14 * math.sin(math.pi * max(0, along)) - .10 * along ** 3)
                point.y -= .095 * along ** 2
            stations.append((point, width * thickness, width * thickness * .72))
        spider.sweep(bone, stations, "spider-light" if segment == 0 else "spider")
        if segment:
            spider.shell(bone, a, .196 if segment == 1 else .164, thickness * .94, thickness * .92,
                         "spider-light", axis=(side * .8, -.29, -.15))
        if segment == 2:
            for along, length in ((.15, .15), (.31, .112), (.48, .085)):
                base = a.lerp(b, along) + Vector((side * .08, -.057, 0))
                tip = base + Vector((side * length, -.033, .064))
                spider.loft(bone, base, tip, length * .35, length * .27, "dark-red",
                            ((0, .84), (.26, 1), (.56, .49), (1, .04)))
        if index == 1 and segment == 2:
            spider.mark_armor(f"ForeLeg.{label}", bone, start)


def ground_shape(spider):
    lift = min(point.z for point in spider.points)
    translation = Vector((0, 0, lift))
    spider.points = [point - translation for point in spider.points]
    spider.bones = [(name, parent, Vector(head) - translation, Vector(tail) - translation)
                    for name, parent, head, tail in spider.bones]
    return lift


def use_fog_plume(rig, label, bone, offset, half_extent, phase):
    bpy.ops.mesh.primitive_cube_add(size=2)
    obj = bpy.context.object
    obj.name = f"SpiderAura_{label}"
    obj.parent = rig
    obj.parent_type = "BONE"
    obj.parent_bone = bone
    # 先按骨尾的世界矩阵反算局部平移，雾团随后随所绑关节走。
    pose = rig.pose.bones[bone]
    anchor = rig.matrix_world @ pose.matrix
    anchor.translation = rig.matrix_world @ pose.tail
    rest = rig.data.bones[bone]
    rest_tail = rig.matrix_world @ rest.tail_local
    obj.location = (rig.matrix_world @ rest.matrix_local).to_3x3().inverted() @ Vector(offset)
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = (rig.matrix_world @ rest.matrix_local).to_quaternion().inverted()
    obj.scale = half_extent
    obj["effect_anchor"] = bone
    obj["rest_xyz_m"] = list(rest_tail + Vector(offset))

    material = bpy.data.materials.new(obj.name)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    link = material.node_tree.links.new
    nodes.clear()
    output = nodes.new("ShaderNodeOutputMaterial")
    coordinates = nodes.new("ShaderNodeTexCoord")
    centered = nodes.new("ShaderNodeVectorMath")
    centered.operation = "DISTANCE"
    centered.inputs[1].default_value = (.5, .5, .5)
    link(coordinates.outputs["Generated"], centered.inputs[0])
    falloff = nodes.new("ShaderNodeMapRange")
    falloff.clamp = True
    falloff.interpolation_type = "SMOOTHERSTEP"
    falloff.inputs["From Min"].default_value = .12
    falloff.inputs["From Max"].default_value = .49
    falloff.inputs["To Min"].default_value = 1
    falloff.inputs["To Max"].default_value = 0
    link(centered.outputs["Value"], falloff.inputs["Value"])
    streak = nodes.new("ShaderNodeVectorMath")
    streak.operation = "MULTIPLY"
    streak.inputs[1].default_value = (3.8, 3.1, .82)
    link(coordinates.outputs["Generated"], streak.inputs[0])
    noise = nodes.new("ShaderNodeTexNoise")
    noise.noise_dimensions = "4D"
    noise.inputs["Scale"].default_value = 3.4
    noise.inputs["Detail"].default_value = 3.3
    noise.inputs["Roughness"].default_value = .62
    noise.inputs["Distortion"].default_value = .74
    noise.inputs["W"].default_value = phase
    noise.inputs["W"].keyframe_insert("default_value", frame=1)
    noise.inputs["W"].default_value = phase + .85
    noise.inputs["W"].keyframe_insert("default_value", frame=25)
    link(streak.outputs["Vector"], noise.inputs["Vector"])
    ridges = nodes.new("ShaderNodeMapRange")
    ridges.clamp = True
    ridges.inputs["From Min"].default_value = .34
    ridges.inputs["From Max"].default_value = .78
    link(noise.outputs["Fac"], ridges.inputs["Value"])
    strength = nodes.new("ShaderNodeMath")
    strength.operation = "MULTIPLY"
    link(ridges.outputs["Result"], strength.inputs[0])
    link(falloff.outputs["Result"], strength.inputs[1])
    volume = nodes.new("ShaderNodeVolumePrincipled")
    volume.inputs["Color"].default_value = (.28, .019, .013, 1)
    volume.inputs["Emission Color"].default_value = (1, .014, .004, 1)
    for target, gain in (("Density", .46), ("Emission Strength", 3.35)):
        scale = nodes.new("ShaderNodeMath")
        scale.operation = "MULTIPLY"
        scale.inputs[1].default_value = gain
        link(strength.outputs["Value"], scale.inputs[0])
        link(scale.outputs["Value"], volume.inputs[target])
    link(volume.outputs["Volume"], output.inputs["Volume"])
    obj.data.materials.append(material)
    bpy.context.view_layer.update()
    expected = anchor.translation + anchor.to_3x3() @ obj.location
    if (obj.matrix_world.translation - expected).length > 1e-5:
        raise ValueError(f"赤蛛雾焰未正确挂到 {bone}")
    return obj


def spider_aura_specs():
    specs = [
        ("Chest", "Trunk", (0, .03, -.03), (.67, .49, .71)),
        ("Belly", "Abdomen", (0, -.23, -.32), (.63, .77, .58)),
        ("Face", "Face", (0, -.16, .21), (.48, .41, .59)),
    ]
    for side, sign in (("L", -1), ("R", 1)):
        specs.extend([
            (f"Shoulder_{side}", f"Leg1.{side}.00", (0, .01, .00), (.46, .45, .66)),
            (f"ForeClaw_{side}", f"Leg1.{side}.02", (0, .02, .44), (.27, .34, .63)),
            (f"Flank_{side}", f"Leg2.{side}.01", (-sign * .21, .08, -.19), (.42, .39, .59)),
        ])
    return specs


def add_spider_aura(rig):
    return [use_fog_plume(rig, label, bone, offset, size, index * .63 + math.pi / 8)
            for index, (label, bone, offset, size) in enumerate(spider_aura_specs())]


def unity_aura_contract(bones, model_sha256):
    anchors = []
    for name, bone, offset, extent in spider_aura_specs():
        x, y, z = Vector(bones[bone]["tail"]) + Vector(offset)
        anchors.append({
            "name": name, "bone": bone,
            "restUnity": {"x": -x, "y": z, "z": -y},
            "halfExtentUnity": {"x": extent[0], "y": extent[2], "z": extent[1]},
            "emissionRgb": {"x": 1, "y": .068, "z": .018}, "density": .46,
        })
    return {"schema": 1, "model_sha256": model_sha256, "space": "Unity 导入模型休止根坐标，单位米",
            "anchors": anchors}
