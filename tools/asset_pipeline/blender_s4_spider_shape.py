"""洞穴赤蛛制作参考中的近地头胸、弯钩前足和红色雾焰。"""

import math

import bpy
from mathutils import Vector


def carapace(spider):
    spider.sweep("Abdomen", (
        ((0, -.02, 1.03), .27, .32), ((0, .21, 1.13), .43, .45),
        ((0, .48, 1.19), .54, .49), ((0, .79, 1.17), .50, .47),
        ((0, 1.03, 1.082), .38, .35), ((0, 1.23, .997), .097, .115),
    ), "spider")
    start = len(spider.points)
    spider.sweep("Trunk", (
        ((0, -.64, .95), .23, .26), ((0, -.43, .99), .49, .36), ((0, -.19, 1.06), .61, .43),
        ((0, .09, 1.13), .57, .40), ((0, .32, 1.13), .41, .30), ((0, .49, 1.08), .19, .16),
    ), "spider")
    for side in (-1, 1):
        spider.sweep("Trunk", (
            ((side * .32, -.50, .66), .095, .083), ((side * .49, -.35, .75), .119, .136),
            ((side * .57, -.10, .92), .120, .129), ((side * .52, .13, 1.05), .101, .110),
            ((side * .39, .32, 1.22), .055, .065),
        ), "dark-red", lateral=(1, 0, 0))
    spider.mark_armor("Thorax", "Trunk", start)

    start = len(spider.points)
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


def fang(spider, label, side):
    bone = f"Fang.{label}"
    spider.bones.append((bone, "Face", (side * .237, -.68, .864), (side * .15, -.96, .44)))
    start = len(spider.points)
    spider.sweep(bone, [((side * x, y, z), w, d) for x, y, z, w, d in (
        (.24, -.67, .873, .083, .101), (.25, -.76, .790, .100, .096),
        (.29, -.864, .680, .076, .070), (.296, -.932, .574, .052, .049),
        (.258, -.967, .495, .035, .031), (.157, -.954, .438, .012, .012),
    )], "bone")
    spider.mark_armor(bone, bone, start)
    spider.sweep("Face", [((side * x, y, z), w, d) for x, y, z, w, d in (
        (.327, -.573, .906, .064, .065), (.364, -.656, .786, .068, .064),
        (.374, -.738, .620, .055, .055), (.348, -.816, .493, .040, .047),
        (.320, -.841, .398, .012, .014),
    )], "spider-light")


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
