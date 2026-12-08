"""从原片和已批准的补全记录生成可拆件、带 PBR 与挂点的静态道具。"""

import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_micro_scene import export_meshes
from blender_qc import file_sha256, glb_document, load_glb, object_mesh_report, pbr_check
from blender_s4_fracture import image_texture


PROPS = {
    "spirit-pouch": ("BeltMount", "PouchGrip", "PouchMouth"),
    "xutian-ice-eruption-ep116": ("CrystalRoot", "BurstOrigin"),
    "outer-sea-transport-dais-ep121": ("ArrivalPoint", "BeamOrigin", "OuterRingPivot", "MiddleRingPivot", "InnerRingPivot"),
    "golden-mother-child-blades-ep011": (
        "SetPlacement", "MotherGrip", *(f"ChildBlade{i:02}" for i in range(1, 9))),
    "huanglong-beam-tower-ep193": ("TowerFoot", "BeamEmitter"),
    "qianyin-array-disc-ep193": ("DiscGrip", "DiscFocus"),
    "blue-flame-ice-lotus-ep116": ("FlameBase", "FlameCore", "FlameCrown"),
    "inscribed-gold-talisman-ep042": ("TalismanGrip", "TalismanVfx"),
    "mist-trace-formation-flag-ep016": ("FlagGrip", "FlagFoot", "FlagVfx"),
    "high-grade-alchemy-furnace-ep029": ("FurnaceBase", "FurnaceMouth", "LidSeat"),
    "ep003-green-vial": ("VialGrip", "VialMouth"),
    "ep016-boxed-ward-disc": ("DiscVfx", "BoxHinge"),
    "bronze-bowl-lamps-ep058": ("LampFlame",),
    "xutian-tripod-ep116": ("TripodGrip", "TripodVfx"),
    "huangling-ding-ep194": ("TripodGrip", "TripodVfx"),
    "wind-thunder-wings-ep132": ("LeftWingPivot", "RightWingPivot", "BackMount", "WingVfx"),
    "bamboo-cloud-swords-ep087": ("SwordGrip", "LightningAnchor", "BladeTip"),
}
LEVELS = (("LOD0", 72), ("LOD1", 40), ("LOD2", 20))
DAGENG_RIG = "dageng-sword-array-ep159"


def talisman_gold_pattern(u, v):
    """按第42集969.250秒的生产参考描出边框、展翼长尾鸟和两端符样。"""
    inset = np.minimum.reduce((u, 1-u, v*3.3, (1-v)*3.3))
    mask = (inset > .030) & (inset < .055)

    def stroke(points, width):
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            dx, dy = x1-x0, (y1-y0)*3.3
            px, py = u-x0, (v-y0)*3.3
            t = np.clip((px*dx + py*dy)/(dx*dx+dy*dy), 0, 1)
            mask[:] |= (px-t*dx)**2 + (py-t*dy)**2 < width*width

    for direction in (-1, 1):
        def wing(points):
            return [(.50+direction*x, y) for x,y in points]
        stroke(wing(((.01,.57),(.13,.60),(.24,.65),(.40,.69),(.28,.63),(.18,.60))), .022)
        for j in range(4):
            d = .055*j
            stroke(wing(((.115+d,.594+.10*d),(.18+d,.615+.12*d),(.25+d,.649+.12*d))), .013)
    stroke(((.48,.55),(.43,.58),(.46,.61),(.54,.62),(.58,.64),(.64,.615),(.58,.61),(.55,.57),(.48,.55)), .025)
    for i in range(5):
        t = np.linspace(0, 1, 28)
        x = .49 + (.04+.024*i)*np.sin(t*math.pi*(1.4+.18*i)+i*.88) + (i-2)*.051*t
        y = .566 - (.175+.035*i)*t
        stroke(tuple(zip(x,y)), .014)
    for element in (
        ((.22,.85),(.49,.959),(.79,.852)), ((.30,.846),(.43,.892),(.63,.894),(.68,.858)),
        ((.34,.839),(.43,.847),(.44,.877),(.58,.87),(.55,.835),(.67,.835)),
        ((.27,.806),(.39,.778),(.63,.778),(.73,.803)), ((.36,.817),(.65,.818)),
        ((.17,.194),(.29,.163),(.48,.150),(.51,.105),(.5,.068)),
        ((.78,.197),(.67,.159),(.55,.144),(.70,.131)), ((.28,.091),(.42,.098),(.44,.144)),
        ((.58,.110),(.69,.093),(.78,.102)),
    ):
        stroke(element, .014)
    return mask


def prop_material(name, color, metallic, roughness, motif):
    axis = np.linspace(0, 1, 384)
    u, v = np.meshgrid(axis, axis)
    grain = (.52 * np.sin(83 * u + 12 * np.sin(29 * v))
             + .27 * np.sin(191 * v + 113 * u) + .21 * np.cos(337 * u - 107 * v))
    if motif == "stone":
        grain = (.43*np.sin(137*u+61*v)*np.cos(183*v-97*u) +
                 .40*np.cos(271*u+247*v)*np.sin(193*v+101*u) + .17*np.sin(9*u+7*v))
        engrave = np.maximum(0, grain-.42)**2
    elif motif == "leather":
        pores = np.sin(311*u+59*v) * np.sin(271*v-77*u) + .62*np.cos(409*u+267*v)
        grain = .42 * grain + .36 * pores + .22 * np.sin(33*u + 15*v)
        engrave = np.maximum(0, pores - .65) ** 2 * .22
    elif motif == "vial":
        knot = np.abs(np.sin(8 * np.pi * u + 1.7 * np.sin(4 * np.pi * v)))
        engrave = np.exp(-16 * knot) * (.68 + .32 * np.cos(12 * np.pi * v))
    elif motif == "disc":
        radius = np.hypot(u - 0.5, v - 0.5)
        angle = np.arctan2(v - 0.5, u - 0.5)
        ring = np.max([np.exp(-((radius - limit) / 0.0045) ** 2) for limit in (.08, .16, .24, .34, .43)], axis=0)
        dividers = np.maximum(0, np.cos(24 * angle)) ** 19
        engrave = np.maximum(ring, dividers * (radius > .16) * (radius < .42) * .6)
    elif motif in {"lamp", "tripod"}:
        knot = np.abs(np.sin(12 * np.pi * u + 2.1 * np.sin(8 * np.pi * v)))
        bead = (np.maximum(0, np.cos(22 * np.pi * v)) ** 12) * (0.45 + 0.55 * np.cos(96 * np.pi * u) ** 2)
        engrave = np.maximum(np.exp(-11 * knot) * .8, bead)
    elif motif == "feather":
        barbs = np.abs(np.sin(56 * np.pi * v - 13 * np.cos(math.tau * u)))
        engrave = np.exp(-12 * barbs) * .55
    elif motif == "ice":
        veins = np.sin(math.tau * (5*u + .6*v) + 1.7*np.sin(11*v + math.tau*u))
        engrave = np.exp(-18 * np.abs(veins))
    else:
        engrave = np.maximum(0, np.sin(133 * v + 2.8 * np.sin(8 * u))) ** 15

    height = .018 * grain - .032 * engrave
    dy, dx = np.gradient(height)
    normals = np.stack((-dx * 34, -dy * 34, np.ones_like(u)), axis=-1)
    normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
    normals = normals * .5 + .5
    shading = .92 + .12 * grain - .31 * engrave
    albedo = np.clip(shading[..., None] * np.asarray(color), 0, 1)
    if motif == "ice":
        albedo = np.clip(albedo + engrave[..., None] * np.array((.02, .16, .22)), 0, 1)
    if motif == "array_seal":
        x, y = u-.5, v-.5
        square = np.maximum(np.abs(x),np.abs(y))
        circ = np.hypot(x,y)
        ink = (np.abs(square-.197) < .011) | (np.abs(square-.124) < .008)
        ink |= ((np.abs(x)<.014) & (np.abs(y)<.061)) | ((np.abs(y)<.011) & (np.abs(x)<.065))
        trim = ((np.abs(circ-.444)<.006) | (np.abs(circ-.405)<.005) |
                ((np.abs(circ-.422)<.011) & (np.cos(28*np.arctan2(y,x))>.45)))
        albedo = np.where((ink | trim)[...,None], shading[...,None]*np.array((.45,.34,.18)), albedo)
    if motif == "mother_blade":
        # 第11集盒内俯视：近柄金色卷纹较密，远端转为数条流线。
        scroll = np.abs(np.sin(28*u + 3*np.sin(9*v+10*u)) + .64*np.cos(16*v-12*u))
        lines = np.abs(np.sin(13*v+7*np.sin(6*u)))
        relief = ((u < .61) & (scroll < .32)) | ((u >= .61) & (lines < .28) & (v > .23))
        albedo = np.where(relief[...,None], shading[...,None]*np.array((.80,.52,.19)), albedo)
        albedo = np.where((v < .090)[...,None],shading[...,None]*np.array((.58,.54,.44)),albedo)
    if motif == "transport_ring":
        # 逐段排列的抽象发光纹，不把画面中不可辨识的小符号当文字转录。
        cell = (u * 24) % 1 - .5
        row = (v * 2) % 1 - .5
        glyph = (np.abs(cell + .09*np.sin(row*8)) < .048) & (np.abs(row)<.31)
        glyph |= (np.abs(row-.39*cell)<.066) & (np.abs(cell)<.27)
        albedo = np.where(glyph[...,None], np.array((.26,.86,.98)), albedo)
    if motif == "transport_floor":
        x, y = u-.5, v-.5
        radius, phase = np.hypot(x,y), np.arctan2(y,x)
        outlines = np.minimum.reduce([np.abs(radius-r) for r in (.103,.121,.253,.268,.436,.466)])
        radial = (np.abs(np.sin(4*phase))<.023) & (radius>.25) & (radius<.44)
        albedo = np.where(((outlines<.005) | radial)[...,None], (.23,.185,.113), albedo)
    if motif == "flag":
        # UV 对应展开的旗面，保持阴阳鱼在实体布幅上的圆形比例。
        x, y = (u - .28) / .19, (v - .50) * (1. - .985 * u) / .30
        radius = x*x + y*y
        fish = x >= 0
        fish = np.where(x*x + (y - .48)**2 < .48**2, True, fish)
        fish = np.where(x*x + (y + .48)**2 < .48**2, False, fish)
        dots = x*x + (np.abs(y) - .48)**2 < .13**2
        ink = np.where(np.logical_xor(fish, dots), .045, .90)
        albedo = np.where((radius <= 1.)[..., None], ink[..., None], albedo)
        albedo = np.where(((radius > 1.) & (radius < 1.10))[..., None], .055, albedo)
    if motif == "talisman":
        ink = talisman_gold_pattern(u, v)
        albedo = np.where(ink[..., None], shading[..., None] * np.array((.82, .60, .22)), albedo)
    masks = np.stack((np.ones_like(u), np.clip(roughness + .08 * grain + .06 * engrave, 0, 1),
                      np.full_like(u, metallic)), axis=-1)

    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1)
    material.use_nodes = True
    nodes = material.node_tree.nodes
    links = material.node_tree.links
    surface = nodes.get("Principled BSDF")

    def texture(label, data, linear):
        node = nodes.new("ShaderNodeTexImage")
        rgba = np.concatenate((data, np.ones((*data.shape[:2], 1))), axis=-1)
        node.image = image_texture(f"{name} {label}", rgba, linear=linear)
        return node.outputs["Color"]

    links.new(texture("Base Color", albedo, False), surface.inputs["Base Color"])
    normal = nodes.new("ShaderNodeNormalMap")
    links.new(texture("Normal", normals, True), normal.inputs["Color"])
    links.new(normal.outputs["Normal"], surface.inputs["Normal"])
    channels = nodes.new("ShaderNodeSeparateColor")
    links.new(texture("Metallic Roughness", masks, True), channels.inputs["Color"])
    links.new(channels.outputs["Green"], surface.inputs["Roughness"])
    links.new(channels.outputs["Blue"], surface.inputs["Metallic"])
    return material


def lathe(name, profile, segments, material, *, angle_uv=True, annular=False):
    """旋转截面。实心件封端，环件把内侧截面接回外侧。"""
    vertices = [
        (radius * math.cos(angle * math.tau / segments), radius * math.sin(angle * math.tau / segments), height)
        for radius, height in profile for angle in range(segments)
    ]
    faces = []
    uvs = []
    strips = len(profile) if annular else len(profile)-1
    for ring in range(strips):
        upper = (ring+1) % len(profile)
        for index in range(segments):
            following = (index + 1) % segments
            faces.append((ring * segments + index, ring * segments + following,
                          upper * segments + following, upper * segments + index))
            u, next_u = index / segments, (index + 1) / segments
            v, next_v = ring / strips, (ring+1) / strips
            uvs.append(((u, v), (next_u, v), (next_u, next_v), (u, next_v)))

    caps = [] if annular else [tuple(reversed(range(segments))), tuple(range(len(vertices)-segments,len(vertices)))]
    faces.extend(caps)
    for face in caps:
        uvs.append(tuple((.5 + .49 * math.cos(index * math.tau / segments),
                          .5 + .49 * math.sin(index * math.tau / segments)) for index in face))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material)
    texture = mesh.uv_layers.new(name="UVMap")
    for polygon, mapped in zip(mesh.polygons, uvs, strict=True):
        polygon.use_smooth = len(polygon.vertices) == 4
        if not angle_uv:
            mapped = tuple((.5 + vertices[index][0] / (2 * profile[0][0]),
                            .5 + vertices[index][1] / (2 * profile[0][0])) for index in polygon.vertices)
        for index, location in zip(polygon.loop_indices, mapped, strict=True):
            texture.uv[index].vector = location
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def block(name, center, dimensions, material):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = dimensions
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.data.materials.append(material)
    return obj


def anchor(name, location):
    obj = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    return obj


def tripod_handle(name, mirror, huangling, material, sides):
    if huangling:
        silhouette = ((.104, .126, .015), (.124, .129, .015), (.145, .138, .012),
                      (.151, .156, .010), (.153, .181, .009), (.159, .196, .007))
    else:
        silhouette = ((.106, .111, .018), (.128, .110, .020), (.151, .122, .018),
                      (.161, .141, .015), (.149, .148, .013), (.155, .169, .011),
                      (.170, .191, .003))
    centers = [Vector((mirror * x, 0, z)) for x, z, _ in silhouette]
    vertices = []
    for ring, (center, (_, _, radius)) in enumerate(zip(centers, silhouette, strict=True)):
        tangent = centers[min(ring + 1, len(centers) - 1)] - centers[max(0, ring - 1)]
        across = Vector((0, 1, 0))
        height = tangent.normalized().cross(across)
        for side in range(sides):
            angle = math.tau * side / sides
            vertices.append(center + radius * (across * math.cos(angle) + height * (.8 * math.sin(angle))))
    faces = [
        (ring * sides + side, ring * sides + (side + 1) % sides,
         (ring + 1) * sides + (side + 1) % sides, (ring + 1) * sides + side)
        for ring in range(len(centers) - 1) for side in range(sides)
    ]
    faces.extend((tuple(reversed(range(sides))), tuple(range(len(vertices) - sides, len(vertices)))))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material)
    uv = mesh.uv_layers.new()
    for face in mesh.polygons:
        for corner in face.loop_indices:
            vertex = mesh.loops[corner].vertex_index
            circ = (vertex % sides) / sides
            if vertex % sides == 0 and any(v % sides == sides - 1 for v in face.vertices):
                circ = 1.
            uv.uv[corner].vector = (circ, (vertex // sides) / (len(centers) - 1))
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def make_tripod(segments, *, huangling):
    metallic = prop_material(
        "Patinated Brass" if huangling else "Weathered Blue Bronze",
        (.24, .42, .30) if huangling else (.22, .33, .40), .71, .43, "tripod",
    )
    trim = prop_material("Worked Rim", (.34, .42, .31) if huangling else (.31, .37, .40),
                         .74, .39, "lamp")
    rim = .123 if huangling else .112
    body = [
        (.072, .049), (.082, .060), (.097, .074), (.113, .093), (.120, .110),
        (.124, .128), (.120, .143), (.114, .153), (rim, .164), (rim, .174),
        (rim - .008, .176), (.104, .162), (.106, .136), (.098, .113), (.075, .086), (.058, .079),
    ]
    pieces = [lathe("TripodBowl", body, segments, metallic),
              lathe("TripodCollar", [(rim - .012, .154), (rim + .002, .160), (rim + .003, .171),
                                    (rim - .003, .175), (rim - .010, .171), (rim - .013, .157)], segments, trim)]
    if not huangling:
        lid = [(.090, .163), (.108, .170), (.116, .177), (.112, .187), (.091, .197),
               (.071, .203), (.033, .206), (.021, .211), (.016, .215)]
        pieces.append(lathe("TripodLid", lid, segments, metallic))
    for index in range(3):
        angle = index * math.tau / 3 - math.pi / 2
        leg = lathe(
            f"TripodLeg{index + 1}", [(.016, 0), (.019, .008), (.015, .022), (.015, .041), (.022, .063), (.025, .074)],
            max(12, segments // 2), metallic,
        )
        leg.location.x, leg.location.y = .071 * math.cos(angle), .071 * math.sin(angle)
        pieces.append(leg)
    for side, name in ((-1, "Left"), (1, "Right")):
        pieces.append(tripod_handle(f"TripodHandle{name}", side, huangling, trim, max(6, segments // 6)))
    return [*pieces, anchor("TripodGrip", (0, 0, .052)), anchor("TripodVfx", (0, 0, .22))]


FEATHER_PROFILE = ((0., .27), (.22, .80), (.48, 1.), (.72, .83), (.90, .48), (1., .06))
BLADE_PROFILE = ((0., .82), (.035, .95), (.37, 1.), (.73, .86), (.90, .53), (.98, .2), (1., .025))


def tapered_piece(name, parent, start, end, width, material, sides, *, bend=0., profile=FEATHER_PROFILE):
    start, end = Vector(start), Vector(end)
    tangent = (end - start).normalized()
    lateral = tangent.cross(Vector((0, 1, 0))).normalized()
    normal = tangent.cross(lateral).normalized()
    vertices = []
    for progress, radius in profile:
        center = start.lerp(end, progress) + lateral * (bend * math.sin(math.pi * progress))
        for side in range(sides):
            angle = math.tau * side / sides
            vertices.append(center + radius * width *
                            (lateral * math.cos(angle) + normal * (.17 * math.sin(angle))))
    faces = []
    uvs = []
    for ring in range(len(profile) - 1):
        for side in range(sides):
            next_side = (side + 1) % sides
            faces.append((ring * sides + side, ring * sides + next_side,
                          (ring + 1) * sides + next_side, (ring + 1) * sides + side))
            v0, v1 = profile[ring][0], profile[ring + 1][0]
            u0, u1 = side / sides, (side + 1) / sides
            uvs.append(((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
    faces.extend((tuple(reversed(range(sides))), tuple(range(len(vertices) - sides, len(vertices)))))
    for face in faces[-2:]:
        uvs.append(tuple((.5 + .48 * math.cos(index * math.tau / sides),
                          .5 + .48 * math.sin(index * math.tau / sides)) for index in face))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material)
    uv = mesh.uv_layers.new()
    for face, points in zip(mesh.polygons, uvs, strict=True):
        face.use_smooth = len(face.vertices) == 4
        for corner, point in zip(face.loop_indices, points, strict=True):
            uv.uv[corner].vector = point
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.parent = parent
    return obj


def make_wings(segments):
    bronze = prop_material("Gilded Wing Roots", (.38, .255, .103), .77, .46, "tripod")
    gold = prop_material("Olive Gold Coverts", (.38, .32, .133), .53, .43, "feather")
    teal = prop_material("Blue Green Primaries", (.038, .14, .155), .35, .47, "feather")
    shadow = prop_material("Deep Teal Remiges", (.024, .067, .082), .33, .52, "feather")
    mount = anchor("BackMount", (0, .15, .10))
    effect = anchor("WingVfx", (0, .24, .23))
    result = [mount, effect]
    sides = 12 if segments >= 72 else 8 if segments >= 40 else 6
    primary_count = 17 if sides == 12 else 13 if sides == 8 else 9
    covert_count = 12 if sides == 12 else 8 if sides == 8 else 6
    for sign, prefix in ((-1, "Left"), (1, "Right")):
        root = anchor(f"{prefix}WingPivot", (sign * .125, .22, .10))
        result.append(root)

        def feather(label, start, end, width, material, bend):
            start = (start[0] * sign, start[1], start[2])
            end = (end[0] * sign, end[1], end[2])
            result.append(tapered_piece(prefix + label, root, start, end, width, material, sides,
                                        bend=bend * sign))

        feather("LeadingEdge", (.00, 0, 0), (.76, .10, .31), .106, bronze, -.10)
        feather("Crest", (.20, -.025, .10), (.72, .085, .52), .069, bronze, -.10)
        feather("RootGuard", (-.025, -.02, -.023), (.40, .025, .16), .117, bronze, -.036)
        for index in range(primary_count):
            progress = index / (primary_count - 1)
            z = .04 + .29 * math.sin(progress * 1.24)
            feather(f"Primary{index:02}", (.11 + .85 * progress, .05, z),
                    (.20 + 1.90 * progress, .29 - .12 * progress,
                     -.41 + 1.03 * progress ** 2), .065 + .02 * math.sin(math.pi * progress),
                    shadow if index % 3 == 0 else teal, -.065)
        for row, scale in enumerate((1., .67)):
            for index in range(covert_count):
                progress = index / (covert_count - 1)
                z = .04 + .30 * math.sin(progress * 1.32) + row * .045
                feather(f"Covert{row}{index:02}", (.08 + .86 * progress, -.031 - row * .04, z),
                        (.09 + (.89 + .49 * progress) * progress + .33 * scale, .065,
                         z - (.31 - .12 * progress) * scale), .063 * (1 - .20 * progress),
                        teal if row == 0 and index % 3 == 2 else gold, -.032)
    return result


def make_bamboo_sword(segments):
    jade = prop_material("Teal Bamboo Blade", (.044, .43, .36), .46, .29, "feather")
    gold = prop_material("Warm Blade Inlay", (.57, .37, .092), .77, .37, "lamp")
    hilt = prop_material("Black Green Grip", (.032, .057, .043), .09, .61, "wood")
    guard = lathe("Guard", [(.024, .18), (.061, .192), (.067, .20), (.068, .215), (.058, .224),
                           (.034, .220)], segments, gold)
    grip = lathe("Grip", [(.019, 0), (.025, .012), (.023, .024), (.021, .033), (.021, .164),
                         (.026, .182)], segments, hilt)
    arc = 14 if segments >= 72 else 10 if segments >= 40 else 6
    blade = tapered_piece("Blade", None, (0, 0, .216), (0, 0, 1.21), .065, jade, arc, profile=BLADE_PROFILE)
    inlays = [
        tapered_piece(f"BladeInlay{side}", None, (0, sign * .009, .242), (0, sign * .005, 1.15),
                      .012, gold, max(4, arc // 2))
        for sign, side in ((-1, "Front"), (1, "Back"))
    ]
    for sign, inlay in zip((-1, 1), inlays, strict=True):
        # Mesh profile widens through the middle. The inlay follows the outside of the blade.
        for vertex in inlay.data.vertices:
            progress = min(1, max(0, (vertex.co.z - .216) / .994))
            vertex.co.y += sign * (.007 * math.sin(math.pi * progress))
    return [grip, guard, blade, *inlays, anchor("SwordGrip", (0, 0, .104)),
            anchor("LightningAnchor", (0, -.02, .74)), anchor("BladeTip", (0, 0, 1.21))]


def shaped_panel(name, sections, height_at, point_at, material):
    """按截面生成有厚度的双面板，前后表面分别使用连续 UV。"""
    vertices, faces, uvs = [], [], []
    for i in range(sections + 1):
        u = i / sections
        for depth, v in ((-1, 0), (1, 0), (1, 1), (-1, 1)):
            vertices.append(point_at(u, v, depth, height_at(u)))
    for i in range(sections):
        for j in range(4):
            corners = (4*i+j, 4*i+(j+1)%4, 4*(i+1)+(j+1)%4, 4*(i+1)+j)
            faces.append(corners)
            uvs.append(tuple((v//4/sections, float(v % 4 >= 2)) for v in corners))
    for face in ((3, 2, 1, 0), tuple(range(len(vertices)-4, len(vertices)))):
        faces.append(face)
        uvs.append(((0,0),(1,0),(1,1),(0,1)))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material)
    uv = mesh.uv_layers.new()
    for polygon, points in zip(mesh.polygons, uvs, strict=True):
        for loop, pos in zip(polygon.loop_indices, points, strict=True):
            uv.uv[loop].vector = pos
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def make_talisman(segments):
    paper = prop_material("Ochre Inscribed Slip", (.35, .135, .043), .17, .53, "talisman")
    def point(u, v, depth, h):
        return ((u-.5)*.051, .0008*depth + .0018*math.sin(math.pi*u), v*h)
    slip = shaped_panel("TalismanSlip", segments//4, lambda u: .174, point, paper)
    back = prop_material("Talisman Reverse", (.36, .16, .055), .13, .59, "wood")
    slip.data.materials.append(back)
    for polygon in slip.data.polygons:
        if polygon.normal.y >= -.5:
            polygon.material_index = 1
    return [slip, anchor("TalismanGrip", (0, 0, .022)), anchor("TalismanVfx", (0, 0, .089))]


def make_formation_flag(segments):
    shaft_material = prop_material("Pale Flag Staff", (.40,.39,.31), .38, .52, "wood")
    bronze = prop_material("Bronze Finial", (.40,.27,.095), .64, .47, "lamp")
    silk = prop_material("Ochre Formation Pennant", (.82,.51,.095), .03, .66, "flag")
    staff = lathe("FlagStaff", [(.0009,0),(.005,.024),(.0048,.30),(.005,.347)],
                  max(8, segments//2), shaft_material)
    knob = lathe("FlagFinial", [(.003,.345),(.008,.347),(.010,.353),(.008,.36),(.003,.363)],
                 max(8, segments//2), bronze)
    def point(u, v, depth, h):
        return (.004 + .265*u, depth*.00065 + .007*u*math.sin(math.tau*u + 1.4*v),
                .280 + (v-.5)*h + .008*u)
    cloth = shaped_panel("TriangularFlagCloth", segments//3, lambda u: .124*(1.-.985*u), point, silk)
    return [staff, knob, cloth, anchor("FlagGrip", (0,0,.11)), anchor("FlagFoot",(0,0,0)),
            anchor("FlagVfx", (.076,0,.28))]


def furnace_strut(name, points, radii, sides, material):
    """圆截面沿短曲线连接，把镂空盖、兽耳和顶饰保持为独立闭合件。"""
    vertices = []
    for i, (pos, radius) in enumerate(zip(points, radii, strict=True)):
        tangent = (Vector(points[min(i+1,len(points)-1)])-Vector(points[max(0,i-1)])).normalized()
        across = tangent.orthogonal().normalized()
        # 上一截面的轴投影到切平面，避免曲折处环绕方向跳变。
        if i:
            across = (previous - tangent * previous.dot(tangent)).normalized()
        normal = tangent.cross(across)
        previous = across
        for j in range(sides):
            a = math.tau*j/sides
            vertices.append(Vector(pos)+radius*(across*math.cos(a)+normal*math.sin(a)))
    faces = [(i*sides+j, i*sides+(j+1)%sides,(i+1)*sides+(j+1)%sides,(i+1)*sides+j)
             for i in range(len(points)-1) for j in range(sides)]
    faces.extend((tuple(reversed(range(sides))),tuple(range(len(vertices)-sides,len(vertices)))))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices,[],faces)
    mesh.materials.append(material)
    uv = mesh.uv_layers.new()
    for face in mesh.polygons:
        face.use_smooth = len(face.vertices)==4
        for idx in face.loop_indices:
            v = mesh.loops[idx].vertex_index
            u = (v%sides)/sides
            if v%sides==0 and any(n%sides==sides-1 for n in face.vertices):
                u = 1.
            uv.uv[idx].vector = (u, (v//sides)/(len(points)-1))
    mesh.update()
    obj=bpy.data.objects.new(name,mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def make_alchemy_furnace(segments):
    bronze = prop_material("Dark Furnace Bronze", (.32,.18,.075), .68,.45,"tripod")
    trim = prop_material("Burnished Furnace Edges", (.43,.29,.14), .72,.40,"lamp")
    body = lathe("FurnaceBowl", [(.112,0),(.123,.006),(.125,.017),(.104,.026),(.108,.04),
                 (.136,.061),(.159,.09),(.18,.129),(.188,.167),(.199,.171),(.201,.189),
                 (.188,.193),(.178,.187),(.175,.158),(.15,.10),(.10,.054),(.068,.049)],segments,bronze)
    cap = lathe("LidCrown", [(.073,.267),(.084,.274),(.068,.283),(.047,.289),(.040,.3),
                 (.047,.314),(.074,.328),(.060,.335),(.026,.34),(.041,.353),(.043,.369),
                 (.027,.386),(.012,.389),(.021,.397),(.022,.408),(.015,.421),(.003,.427)],segments,trim)
    pieces = [body,cap]
    sides = max(6,segments//6)
    ribs = 10
    for i in range(ribs):
        a = i*math.tau/ribs
        ring = [(r*math.cos(a+b),r*math.sin(a+b),z)
                for r,b,z in ((.184,0,.188),(.177,.035,.213),(.150,.09,.237),(.111,.17,.258),(.072,.22,.273))]
        pieces.append(furnace_strut(f"LidOpenwork{i:02}",ring,[.010,.008,.009,.009,.008],sides,trim))
    for sign,label in ((-1,"Left"),(1,"Right")):
        def branch(name, coordinates, radii):
            pieces.append(furnace_strut(label+name,[(sign*x,0,z) for x,z in coordinates],radii,sides,trim))
        branch("Handle",[(.184,.178),(.204,.174),(.218,.193),(.237,.200),(.26,.199),(.283,.206)],
               [.018,.018,.021,.024,.019,.010])
        branch("HandleHorn",[(.228,.202),(.234,.218),(.245,.227),(.250,.24)],[.012,.011,.007,.002])
        branch("PendantCord",[(.011,.424),(.025,.413),(.043,.393),(.067,.365),(.085,.349)],
               [.003,.004,.004,.004,.004])
        drop = lathe(label+"Pendant",[(.004,.295),(.012,.30),(.016,.311),(.012,.324),(.008,.33),
                    (.012,.337),(.010,.348),(.004,.354)], max(10,segments//2), trim)
        drop.location.x=sign*.086
        pieces.append(drop)
    seat = anchor("LidSeat", (0, 0, .19))
    # 以炉沿为拆盖挂点；盖冠、镂空和系坠应一次提起。
    for obj in pieces:
        if obj.name.startswith("Lid") or "Pendant" in obj.name:
            obj.parent = seat
            obj.location.z -= seat.location.z
    return [*pieces, anchor("FurnaceBase", (0, 0, 0)),
            anchor("FurnaceMouth", (0, 0, .183)), seat]


def make_ice_flame(segments):
    petal = prop_material("Midnight Ice Petal", (.024,.069,.25), .23,.26,"ice")
    shell = prop_material("Cobalt Flame Shell", (.026,.27,.71), .08,.23,"ice")
    heart = prop_material("Pale Cyan Heart", (.16,.77,.92), .03,.26,"ice")
    for material, opacity, glow in ((petal,.90,.12), (shell,.39,.32), (heart,1.,1.1)):
        surface = material.node_tree.nodes.get("Principled BSDF")
        surface.inputs["Alpha"].default_value = opacity
        surface.inputs["Emission Color"].default_value = material.diffuse_color
        surface.inputs["Emission Strength"].default_value = glow
    base = anchor("FlameBase", (0,0,0))
    core = anchor("FlameCore", (0,0,.225))
    crown = anchor("FlameCrown", (0,0,.985))
    root = lathe("IcePetalRoot", [(.075,0),(.19,.028),(.25,.074),(.19,.13),(.06,.16)],
                 segments, petal)
    root.parent = base
    pieces = [base, core, crown, root]
    sides = max(5, segments//5)
    # 两圈尖瓣沿切线展开，横截面凹向中心，尖端从外圈向上挑起。
    profile = ((.018,0),(.084,.15),(.123,.36),(.110,.57),(.075,.75),(.029,.91),(.002,1.))
    for row, count in enumerate((12,9)):
        for i in range(count):
            angle = math.tau * (i + .32*row) / count
            piece = lathe(f"IcePetal{row}{i:02}", profile, sides, petal)
            for vertex in piece.data.vertices:
                x, y, t = vertex.co
                r = .09 + .028*row + (.51-.16*row)*t + .26*x - .43*abs(y)
                sweep = y + .037*math.sin(math.pi*t + .5*i)*t
                vertex.co = (r*math.cos(angle) - sweep*math.sin(angle),
                             r*math.sin(angle) + sweep*math.cos(angle),
                             .043 + (.24 + .13*row + .03*math.cos(i*2.4))*t*t + .039*t)
            piece.parent = base
            pieces.append(piece)
    # 以偏心波动和逐段收尖表现335秒的侧影，每条壳片中间能透见亮芯。
    for i in range(6):
        central = i == 0
        angle = math.tau*(i-1)/5
        height = .76 if central else .57 + .11*math.cos(angle)
        profile = ((.042,0),(.10,.19),(.125,.38),(.10,.59),(.071,.75),(.032,.91),(.004,1.))
        piece = lathe("FlameHeart" if central else f"FlameShell{i:02}", profile, sides,
                      heart if central else shell)
        for vertex in piece.data.vertices:
            x, y, t = vertex.co
            r = 0 if central else .075 + .055*math.sin(t*math.pi)
            turn = angle + t*1.23
            vertex.co = (x + r*math.cos(turn) + .04*math.sin(5*t)*t,
                         y + r*math.sin(turn) + .033*math.sin(7*t+.8)*t, height*t)
        piece.parent = core
        pieces.append(piece)
        if not central:
            # 短折线贴近朝外的壳面，在离开焰心后逐渐变细。
            points = []
            for j, (section_radius, progress) in enumerate(profile[1:-1]):
                turn = angle + progress*1.23
                outside = .075 + .055*math.sin(progress*math.pi) + section_radius
                wavering = turn + .07*math.sin(j*2.3+i)
                points.append((outside*math.cos(wavering) + .04*math.sin(5*progress)*progress,
                               outside*math.sin(wavering) + .033*math.sin(7*progress+.8)*progress,
                               height*progress))
            vein = furnace_strut(f"FlameVein{i:02}", points, [.002,.004,.003,.0035,.001],
                                 max(4,sides//2), heart)
            vein.parent = core
            pieces.append(vein)
    return pieces


def make_xutian_eruption(segments):
    ice = prop_material("Blue Pit Crystal", (.10, .49, .72), .12, .25, "ice")
    rock = prop_material("Broken Frozen Stone", (.28, .32, .39), .08, .81, "stone")
    streak = prop_material("Ice Burst Glint", (.35, .83, .98), .01, .28, "ice")
    for material, opacity, strength in ((ice, .79, .25), (streak, .82, 1.8)):
        surface = material.node_tree.nodes.get("Principled BSDF")
        surface.inputs["Alpha"].default_value = opacity
        surface.inputs["Emission Color"].default_value = material.diffuse_color
        surface.inputs["Emission Strength"].default_value = strength
    rim = anchor("CrystalRoot", (0, 0, 0))
    burst = anchor("BurstOrigin", (0, 0, .72))
    pieces = [rim, burst]
    sides = max(4, segments // 6)
    # 坑沿的冰簇偏在爆点一侧。每根尖晶保留切面和不同倾向。
    for i in range(11):
        angle = 2.4 * i
        radius = .22 * math.sqrt(i)
        height = 1.48 if i == 0 else .44 + .64 * (.5 + .5 * math.cos(1.7 * i))
        width = .085 + .05 * math.cos(2.8 * i) ** 2
        profile = [(width * r, h) for r, h in ((.77, 0), (1, .19), (.78, .66), (.46, .82), (.015, 1))]
        shard = lathe(f"RimCrystal{i:02}", profile, sides, ice)
        for vertex in shard.data.vertices:
            x, y, h = vertex.co
            vertex.co = (x + math.cos(angle) * .26 * h, y * .73 + math.sin(angle) * .22 * h,
                         height * h)
        shard.location = (1.26 + radius * math.cos(angle), radius * math.sin(angle), 0)
        shard.parent = rim
        pieces.append(shard)
    for i in range(34):
        is_stone = i < 14
        n = i if is_stone else i - 14
        angle = 2.4 * n + (0 if is_stone else .89)
        radius = .24 + .09 * math.sin(1.7 * n)
        if is_stone:
            width = .072 + .042 * math.cos(1.39 * n) ** 2
            profile = [(width * r, width * h) for r, h in ((.54, -.55), (1, -.22), (.82, .31), (.38, .66))]
            bit = lathe(f"StoneChip{n:02}", profile, max(4, segments // 10), rock)
            for vertex in bit.data.vertices:
                x, y, z = vertex.co
                vertex.co = (1.24*x + .31*z, .70*y + .15*x, z + .24*y)
            bit.rotation_euler = (.55 * math.cos(angle), .72 * math.sin(angle), angle)
        else:
            bit = lathe(f"IceStreak{n:02}", [(.002, 0), (.010, .032), (.006, .16), (.001, .24)],
                        max(3, segments // 12), streak)
        bit.location = (radius * math.cos(angle), radius * math.sin(angle), .17 * math.sin(2.8 * n))
        if not is_stone:
            bit.rotation_euler = Vector(bit.location).to_track_quat("Z", "Y").to_euler()
        bit.parent = burst
        pieces.append(bit)
    for part in pieces:
        if part.type == "MESH":
            for face in part.data.polygons:
                face.use_smooth = False
    return pieces


def make_huanglong_tower(segments):
    stone = prop_material("Grey Rampart Stone", (.38,.375,.35), .10,.78,"stone")
    trim = prop_material("Worn Tower Cornice", (.44,.425,.39), .15,.61,"stone")
    inset = prop_material("Shadowed Tower Panels", (.205,.215,.21), .10,.72,"stone")
    # 第192集低台双层方身；第193、194集蓝柱接在塔顶中央。
    pieces = []
    def slab(name, width, bottom, top, material):
        pieces.append(block(name,(0,0,(top+bottom)/2),(width,width,top-bottom),material))
    slab("TowerFooting",3.46,0,.19,stone)
    slab("TowerBaseStep",3.32,.19,.35,trim)
    slab("TowerPlinth",3.11,.35,.66,stone)
    slab("TowerGroundCornice",3.24,.66,.78,trim)
    slab("LowerGallery",2.70,.78,2.44,stone)
    slab("TowerWaist",2.94,2.44,2.56,trim)
    slab("GalleryLedge",3.10,2.56,2.72,stone)
    slab("UpperGallery",1.89,2.72,4.18,inset)
    slab("UpperCornice",2.13,4.18,4.30,trim)
    slab("TowerCap",2.31,4.30,4.41,stone)
    for i in range(4):
        a=i*math.pi/2
        def facade(name, offset, distance, height, size, material, pitch=0.):
            obj=block(f"{name}{i}",(offset*math.cos(a)-distance*math.sin(a),
                                     offset*math.sin(a)+distance*math.cos(a),height),size,material)
            obj.rotation_euler=(0,pitch,a)
            pieces.append(obj)
        facade("RoofCorner",.83,.83,4.51,(.24,.24,.20),stone)
        for j,offset in enumerate((-.99,.99)):
            facade(f"LowerPilaster{j}",offset,1.36,1.61,(.20,.17,1.66),trim)
        for j,offset in enumerate((-.71,.71)):
            facade(f"UpperPilaster{j}",offset,.97,3.45,(.13,.15,1.46),trim)
        for j,sign in enumerate((-1,1)):
            facade(f"PointedRecess{j}",sign*.25,.962,3.93,(.58,.08,.09),stone,sign*.47)
        medallion=lathe(f"LowerRelief{i}",[(.29,0),(.31,.02),(.31,.04),(.27,.052),(.25,.045)],
                        segments,trim,angle_uv=False)
        medallion.location=(-1.35*math.sin(a),1.35*math.cos(a),1.65)
        medallion.rotation_euler=(-math.pi/2,0,a)
        pieces.append(medallion)
    return [*pieces,anchor("TowerFoot",(0,0,0)),anchor("BeamEmitter",(0,0,4.41))]


def make_qianyin_disc(segments):
    copper=prop_material("Aged Copper Disc",(.32,.205,.128),.58,.52,"tripod")
    edge=prop_material("Burnished Concentric Rims",(.44,.325,.198),.69,.43,"lamp")
    face=prop_material("Dark Square Seal Face",(.125,.139,.123),.48,.54,"array_seal")
    # 571秒正面可见三层同心边，最内层为方心。背面在镜头中受遮挡。
    body=lathe("CoreDiscBody",[(.108,0),(.12,.003),(.122,.007),(.12,.011),(.112,.014),(.078,.015)],
               segments,copper)
    pieces=[body]
    for name,r,h in (("Outer",.119,.012),("Inner",.073,.016)):
        pieces.append(lathe(name+"DiscRim",[(r-.006,h-.003),(r,h-.002),(r+.001,h),
                               (r-.002,h+.002),(r-.007,h+.002),(r-.009,h)],segments,edge))
    pieces.append(lathe("SquareSealFace",[(.065,.014),(.067,.016),(.064,.019)],segments,face,angle_uv=False))
    return [*pieces,anchor("DiscGrip",(0,0,.003)),anchor("DiscFocus",(0,0,.019))]


def make_golden_blade_set(segments):
    bronze = prop_material("Dark Gilded Blade", (.31,.242,.14), .62,.38,"mother_blade")
    copper = prop_material("Worked Golden Fittings", (.62,.40,.15), .58,.42,"tripod")
    grip = prop_material("Russet Mother Grip", (.22,.073,.043), .12,.58,"wood")
    pearl = prop_material("Pale Pommel Stone", (.54,.68,.50), .21,.29,"vial")
    leaf = prop_material("Bright Child Facets", (.66,.56,.40), .64,.36,"feather")
    handle = anchor("MotherGrip",(-.275,0,.022))
    pieces=[handle,anchor("SetPlacement",(0,0,0))]
    def shaft(name,profile,material):
        obj=lathe(name,profile,max(8,segments//2),material)
        for vertex in obj.data.vertices:
            x,y,t=vertex.co
            bend=.045*math.sin(t*math.pi*.85)-.034
            vertex.co=(t*.36-.20, y+bend, -x*.76)
        obj.parent=handle
        pieces.append(obj)
    shaft("MotherHandle",[(.009,0),(.021,.036),(.024,.11),(.015,.17),(.016,.31),
                          (.016,.58),(.017,.81),(.020,.92),(.017,1.)],grip)
    for j,t in enumerate((.12,.43,.85,.98)):
        shaft(f"MotherCollar{j}",[(.016,t-.03),(.023,t-.017),(.023,t+.01),(.017,t+.029)],copper)
    stone=lathe("MotherPommelJewel",[(.011,0),(.017,.007),(.015,.014),(.002,.018)],segments//2,pearl)
    stone.parent=handle
    stone.location=(-.183,-.029,.006)
    pieces.append(stone)
    samples=[(0,.051),(.05,.067),(.21,.060),(.42,.048),(.63,.055),(.80,.048),(.91,.036),(1.,.002)]
    def mother_point(u,v,depth,h):
        return (.153+.572*u, .034*u-.049*math.sin(math.pi*u)+.039*u**6 + (1-2*v)*h/2,
                .004*depth)
    blade=shaped_panel("MotherBlade",segments,lambda u: float(np.interp(u,*zip(*samples))),
                       mother_point,bronze)
    blade.parent=handle
    pieces.append(blade)
    # 子刃按展示盒的三上五下布置。每件保持独立局部原点，分合时无需改网格。
    positions=[(-.093,.054,121),(-.056,.058,113),(-.020,.065,108),
               (.001,-.048,-142),(.048,-.054,-125),(.089,-.056,-116),
               (.138,-.060,-110),(.207,-.065,-101)]
    for i,(x,y,angle) in enumerate(positions,1):
        socket=anchor(f"ChildBlade{i:02}",Vector((x,y,.009))-handle.location)
        socket.parent=handle
        pieces.append(socket)
        curve=furnace_strut(f"ChildStem{i:02}",[(0,0,0),(.012,-.004,0),(.024,-.004,0),(.040,.001,0)],
                            [.002,.0023,.0023,.0033],max(5,segments//8),copper)
        def child_point(u,v,depth,h):
            return (.031+.049*u,.002+.004*math.sin(math.pi*u)+(1-2*v)*h/2,.0022*depth)
        small=shaped_panel(f"ChildLeaf{i:02}",max(5,segments//4),
                           lambda u: float(np.interp(u,[0,.12,.34,.72,1.],[.008,.016,.020,.013,.001])),
                           child_point,leaf)
        stud=lathe(f"ChildStud{i:02}",[(.003,0),(.004,.002),(.002,.004)],
                   max(6,segments//4),copper)
        radians=math.radians(angle)
        stud.location=(.038*math.cos(radians),.038*math.sin(radians),.002)
        for part in (curve,small,stud):
            part.parent=socket
            part.rotation_euler.z=radians
            pieces.append(part)
    # 小柄尾下方保留落地接触，父挂点在全部细节档一致。
    heel=lathe("MotherPommelSeat",[(.009,0),(.015,.004),(.012,.011)],max(8,segments//2),copper)
    heel.parent=handle
    heel.location=(-.183,-.029,-.022)
    return [*pieces,heel]


def make_outer_sea_dais(segments):
    stone = prop_material("Pale Transport Dais",(.61,.64,.67),.26,.47,"transport_floor")
    alloy = prop_material("Storm Blue Dais Bands",(.20,.29,.36),.66,.38,"stone")
    ring = prop_material("Azure Ring Marks",(.22,.32,.39),.57,.35,"transport_ring")
    jade = prop_material("Green Dais Inlays",(.08,.70,.35),.21,.35,"vial")
    glow = prop_material("Transport Axis Glow",(.16,.71,.97),.02,.23,"ice")
    for m, strength, opacity in ((jade,.40,1.), (glow,2.4,.20)):
        shader=m.node_tree.nodes.get("Principled BSDF")
        shader.inputs["Emission Color"].default_value=m.diffuse_color
        shader.inputs["Emission Strength"].default_value=strength
        shader.inputs["Alpha"].default_value=opacity
    base=lathe("TransportDrum",[(2.03,0),(2.17,.075),(2.19,.13),(2.11,.16),
              (2.11,.34),(2.19,.38),(2.20,.42),(2.11,.46)],segments,alloy)
    surface=lathe("SegmentedPlatform",[(2.10,.43),(2.15,.45),(2.12,.48)],segments,stone,angle_uv=False)
    origin=anchor("BeamOrigin",(0,0,.487))
    pieces=[base,surface,origin,anchor("ArrivalPoint",(0,0,.48))]
    for i in range(4):
        a=math.tau*i/4
        sub=lathe(f"RimStation{i}",[(.24,.38),(.29,.405),(.30,.45),(.28,.47),(.26,.486)],
                  max(10,segments//2),stone,angle_uv=False)
        sub.location=(2.02*math.cos(a),2.02*math.sin(a),0)
        pieces.append(sub)
    for i in range(8):
        a=math.tau*i/8
        radius=1.13 if i%2==0 else 1.87
        gem=lathe(f"JadeInlay{i}",[(.089,.471),(.115,.484),(.086,.52),(.036,.538)],4,jade)
        gem.location=(radius*math.cos(a),radius*math.sin(a),0)
        gem.rotation_euler.z=a
        pieces.append(gem)
    pivot_height=2.63
    for name,radius,tilt,bearing in (("Outer",1.48,.39,.24),("Middle",1.22,1.07,-.55),
                                      ("Inner",.91,1.46,.72)):
        pivot=anchor(name+"RingPivot",(0,0,pivot_height))
        band=lathe(name+"RuneBand",[(radius,-.064),(radius+.027,-.044),(radius+.027,.044),
                   (radius,.064),(radius-.146,.064),(radius-.169,.039),(radius-.169,-.039),
                   (radius-.146,-.064)],segments,ring,annular=True)
        band.rotation_euler=(tilt,bearing*.3,bearing)
        band.parent=pivot
        pieces.extend((pivot,band))
    core=lathe("TransportLightCore",[(.11,0),(.20,.09),(.10,.22),(.084,1.9),(.02,2.15)],
               max(8,segments//3),glow)
    halo=lathe("TransportLightMantle",[(.24,0),(.32,.08),(.23,.28),(.18,1.95),(.05,2.15)],
               max(8,segments//3),glow)
    core.parent=halo.parent=origin
    return [*pieces,core,halo]


def make_spirit_pouch(segments):
    leather = prop_material("Weathered dark leather", (.17, .108, .066), .02, .68, "leather")
    lining = prop_material("Folded leather facing", (.25, .153, .084), .02, .65, "leather")
    cord_material = prop_material("Flax drawstring", (.47, .32, .16), .0, .82, "flag_cloth")
    brass = prop_material("Worn brass cord ends", (.41, .29, .135), .58, .49, "lamp")
    profile = [
        (.024, 0), (.045, .007), (.064, .030), (.074, .054), (.078, .077), (.077, .102),
        (.070, .124), (.058, .147), (.043, .162), (.034, .172), (.035, .182),
        (.042, .191), (.044, .198), (.039, .202), (.035, .198), (.032, .191),
        (.027, .179), (.029, .165), (.043, .146), (.061, .116), (.063, .085),
        (.056, .052), (.044, .025), (.020, .010),
    ]
    shell = lathe("PouchShell", profile, segments, leather)
    shell.data.materials.append(lining)
    for vertex in shell.data.vertices:
        x, y, height = vertex.co
        angle = math.atan2(y, x)
        fold = .052 * math.sin(5 * angle + 21 * height) + .031 * math.cos(7 * angle - 33 * height)
        gathered = max(0.0, min(1.0, (height - .105) / .07))
        pleat = gathered * .062 * math.cos(10 * angle + 26 * height)
        vertex.co.x = x * (1 + fold + pleat) + .007 * height / .202
        vertex.co.y = y * (.69 + fold + pleat)
    for face in shell.data.polygons[11*segments:18*segments]:
        face.material_index = 1
    shell.data.update()

    sides = max(6, segments // 5)
    cinch = lathe("GatheredCinch", [(.034, .166), (.039, .170), (.039, .176),
                                   (.033, .178), (.031, .174), (.031, .169)], segments, cord_material, annular=True)
    cinch.scale.y = .72
    cinch.location.x = .006
    hang = furnace_strut("BeltLoop", [(-.020, .024, .123), (-.023, .034, .156),
                        (-.011, .043, .191), (.010, .044, .195),
                        (.022, .037, .173), (.019, .027, .144)], [.006] * 6, sides, lining)
    objects = [shell, cinch, hang]
    for label, points in (
        ("Left", [(.010, -.026, .174), (-.018, -.038, .157), (-.033, -.052, .127), (-.027, -.058, .103)]),
        ("Right", [(.011, -.026, .174), (.026, -.040, .153), (.050, -.048, .126), (.043, -.054, .080)]),
    ):
        objects.append(furnace_strut(label + "Drawstring", points, [.0034, .0033, .0028, .0025], sides, cord_material))
        tip = lathe(label + "CordTip", [(.002, 0), (.0032, .002), (.0033, .009), (.002, .011)],
                    sides, brass)
        tip.location = points[-1]
        tip.rotation_euler = (Vector(points[-2]) - Vector(points[-1])).to_track_quat("Z", "Y").to_euler()
        objects.append(tip)
    return [*objects, anchor("BeltMount", (0, .040, .182)), anchor("PouchGrip", (0, 0, .110)),
            anchor("PouchMouth", (.007, 0, .202))]


def make_prop(asset_id, segments):
    if asset_id == "spirit-pouch":
        return make_spirit_pouch(segments)
    if asset_id == "xutian-ice-eruption-ep116":
        return make_xutian_eruption(segments)
    if asset_id == "outer-sea-transport-dais-ep121":
        return make_outer_sea_dais(segments)
    if asset_id == "golden-mother-child-blades-ep011":
        return make_golden_blade_set(segments)
    if asset_id == "huanglong-beam-tower-ep193":
        return make_huanglong_tower(segments)
    if asset_id == "qianyin-array-disc-ep193":
        return make_qianyin_disc(segments)
    if asset_id == "blue-flame-ice-lotus-ep116":
        return make_ice_flame(segments)
    if asset_id == "inscribed-gold-talisman-ep042":
        return make_talisman(segments)
    if asset_id == "mist-trace-formation-flag-ep016":
        return make_formation_flag(segments)
    if asset_id == "high-grade-alchemy-furnace-ep029":
        return make_alchemy_furnace(segments)
    if asset_id == "ep003-green-vial":
        jade = prop_material("Green Jade", (.055, .52, .20), .18, .28, "vial")
        body = [
            (.021, 0), (.024, .005), (.022, .014), (.030, .018), (.038, .025), (.041, .039),
            (.039, .052), (.032, .067), (.024, .078), (.018, .089), (.016, .104), (.019, .109),
            (.020, .115), (.016, .119), (.012, .115), (.012, .103),
        ]
        cap = [(.012, .112), (.014, .116), (.018, .117), (.020, .121), (.019, .128), (.014, .134), (.008, .135)]
        return [
            lathe("VialBody", body, segments, jade), lathe("VialCap", cap, segments, jade),
            anchor("VialGrip", (0, 0, .081)), anchor("VialMouth", (0, 0, .120)),
        ]
    if asset_id == "ep016-boxed-ward-disc":
        bronze = prop_material("Etched Bronze", (.43, .255, .11), .72, .38, "disc")
        wood = prop_material("Dark Wood", (.19, .095, .045), 0.04, .69, "wood")
        profile = [(.135, 0), (.140, .003), (.142, .007), (.141, .016), (.135, .019), (.132, .021)]
        disc = lathe("WardDisc", profile, segments, bronze, angle_uv=False)
        disc.location.z = .019
        box = [
            block("BoxBase", (0, 0, .009), (.342, .342, .018), wood),
            block("BoxBack", (0, .162, .040), (.342, .019, .060), wood),
            block("BoxFront", (0, -.162, .040), (.342, .019, .060), wood),
            block("BoxSideL", (-.162, 0, .040), (.019, .305, .060), wood),
            block("BoxSideR", (.162, 0, .040), (.019, .305, .060), wood),
            block("BoxLid", (0, .185, .227), (.342, .020, .319), wood),
        ]
        box[-1].rotation_euler.x = -.13
        return [disc, *box, anchor("DiscVfx", (0, 0, .22)), anchor("BoxHinge", (0, .171, .068))]
    if asset_id == "bronze-bowl-lamps-ep058":
        brass = prop_material("Engraved Brass", (.58, .318, .09), .7, .37, "lamp")
        profile = [
            (.062, 0), (.069, .004), (.068, .012), (.057, .019), (.046, .025), (.039, .029),
            (.032, .033), (.023, .046), (.016, .068), (.017, .078), (.023, .085), (.026, .095),
            (.021, .103), (.028, .111), (.039, .120), (.047, .129), (.055, .143), (.062, .158),
            (.072, .171), (.078, .178), (.076, .184), (.070, .185), (.066, .174), (.058, .160),
            (.050, .145), (.042, .135), (.031, .130),
        ]
        return [lathe("LampBowl", profile, segments, brass), anchor("LampFlame", (0, 0, .177))]
    if asset_id in {"xutian-tripod-ep116", "huangling-ding-ep194"}:
        return make_tripod(segments, huangling=asset_id == "huangling-ding-ep194")
    if asset_id == "wind-thunder-wings-ep132":
        return make_wings(segments)
    if asset_id == "bamboo-cloud-swords-ep087":
        return make_bamboo_sword(segments)
    raise ValueError(f"缺少道具造型规格 {asset_id}")


def export_level(asset_id, segments, target):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = make_prop(asset_id, segments)
    export_meshes(objects, target)


def export_dageng_rig(record, destination):
    """原片仅提供布阵图解。以无网格层级交付游戏中心和剑光聚焦点。"""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    origin = anchor("DagengFormationCenter", (0, 0, 0))
    focus = anchor("SwordLightFocus", (0, 0, 2.30))
    focus.parent = origin
    path = destination / "formation-anchors.glb"
    export_meshes([origin, focus], path)
    gltf = glb_document(path)
    if gltf.get("meshes") or gltf.get("skins"):
        raise ValueError("大庚阵心挂点不应导出实体外观")
    load_glb(path)
    center = bpy.data.objects.get("DagengFormationCenter")
    light = bpy.data.objects.get("SwordLightFocus")
    if center is None or light is None or light.parent != center:
        raise ValueError("大庚阵心和剑光挂点导回层级错误")
    center.location = (3., -2., 1.)
    center.rotation_mode = "XYZ"
    center.rotation_euler.y = math.pi / 2
    bpy.context.view_layer.update()
    expected = Vector((5.30, -2., 1.))
    if (light.matrix_world.translation - expected).length > 1e-5:
        raise ValueError("剑光聚焦点未随阵心平移、转向")
    report = {
        "asset_id": record["asset_id"], "source_video": record["source_video"],
        "references": record["evidence_layers"]["原片实证"]["frames"],
        "holdout_for_validation_only": record.get("holdout", {}).get("frames", []),
        "scope": "游戏布阵坐标补全。159集只证实阵诀和剑光规则，阵眼实体造型未证实。",
        "file": path.name, "sha256": file_sha256(path), "meshes": 0,
        "anchors_gltf_m": {"DagengFormationCenter": [0,0,0], "SwordLightFocus": [0,2.30,0]},
        "placement": "阵心用作整组飞剑的局部原点。剑光聚焦点高2.30米，取两层飞剑默认高度中点。",
    }
    (destination / "asset_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify_export(asset_id, path):
    gltf = glb_document(path)
    load_glb(path)
    report = pbr_check(path, gltf, "production")
    if report["status"] != "PASS":
        raise ValueError(f"{path.name} 未导出 PBR 三张贴图")
    summaries = [
        object_mesh_report(obj, 1e-6)
        for obj in bpy.context.scene.objects if obj.type == "MESH"
    ]
    if not summaries or any(entry["status"] != "PASS" for entry in summaries):
        raise ValueError(f"{path.name} 导出后存在开口或未连接网格")
    bounds = [entry["world_bounds_xyz"] for entry in summaries]
    ground = min(row["min"][2] for row in bounds)
    if abs(ground) > 1e-5 and asset_id != "wind-thunder-wings-ep132":
        raise ValueError(f"{path.name} 原点未落在底面")
    anchors = {
        node["name"]: node.get("translation", [0, 0, 0])
        for node in gltf["nodes"] if node.get("name") in PROPS[asset_id] and "mesh" not in node
    }
    if set(anchors) != set(PROPS[asset_id]):
        raise ValueError(f"{path.name} 缺少挂点")
    if asset_id == "xutian-ice-eruption-ep116":
        rim = bpy.data.objects["CrystalRoot"]
        burst = bpy.data.objects["BurstOrigin"]
        if {obj.name for obj in rim.children} != {f"RimCrystal{i:02}" for i in range(11)} or (
            {obj.name for obj in burst.children} !=
            {*(f"StoneChip{i:02}" for i in range(14)), *(f"IceStreak{i:02}" for i in range(20))}
        ):
            raise ValueError(f"{path.name} 坑边高晶与爆点飞石未分别挂接")
    if asset_id == "outer-sea-transport-dais-ep121":
        glow = next(material for material in gltf["materials"] if material["name"] == "Transport Axis Glow")
        if glow.get("alphaMode") != "BLEND" or not any(glow.get("emissiveFactor", [])):
            raise ValueError(f"{path.name} 阵台光柱的透明或发光材质导出错误")
        for prefix in ("Outer", "Middle", "Inner"):
            band = bpy.data.objects[prefix + "RuneBand"]
            if band.parent != bpy.data.objects[prefix + "RingPivot"]:
                raise ValueError(f"{path.name} 悬环未归到自己的转轴：{prefix}")
        if {obj.name for obj in bpy.data.objects["BeamOrigin"].children} != {"TransportLightCore", "TransportLightMantle"}:
            raise ValueError(f"{path.name} 竖光的光芯与外层挂接错误")
    if asset_id == "golden-mother-child-blades-ep011":
        mother = bpy.data.objects["MotherGrip"]
        for name in PROPS[asset_id]:
            obj=bpy.data.objects[name]
            if name.startswith("ChildBlade") and (obj.parent != mother or len(obj.children)!=3 or
                                          any(child.type!="MESH" for child in obj.children)):
                raise ValueError(f"{path.name} 子刃部件挂接错误：{name}")
            pos=obj.matrix_world.translation
            anchors[name]=[pos.x,pos.z,-pos.y]
    if asset_id == "blue-flame-ice-lotus-ep116":
        materials = {material["name"]: material for material in gltf["materials"]}
        if (materials["Cobalt Flame Shell"].get("alphaMode") != "BLEND" or
                not any(materials["Pale Cyan Heart"].get("emissiveFactor", []))):
            raise ValueError(f"{path.name} 乾蓝冰焰未保留半透明外壳和自发光内芯")
        for name, prefix in (("FlameBase", "IcePetal"), ("FlameCore", "Flame")):
            node = next(node for node in gltf["nodes"] if node["name"] == name)
            children = [gltf["nodes"][i] for i in node.get("children", [])]
            if not children or any("mesh" not in child or not child["name"].startswith(prefix)
                                   for child in children):
                raise ValueError(f"{path.name} 冰焰部件未正确归到 {name}")
    if asset_id == "wind-thunder-wings-ep132":
        for side in ("Left", "Right"):
            pivot = next(node for node in gltf["nodes"] if node.get("name") == f"{side}WingPivot")
            children = [gltf["nodes"][index] for index in pivot.get("children", [])]
            if not children or any("mesh" not in node or not node["name"].startswith(side) for node in children):
                raise ValueError(f"{path.name} 翼片未独立归到 {side}WingPivot")
    return {
        "file": path.name, "sha256": file_sha256(path), "anchors_gltf_m": anchors,
        "triangles": sum(entry["source_triangles"] for entry in summaries),
        "closed_meshes": len(summaries), "bounds": bounds,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--only", choices=(*PROPS, DAGENG_RIG), action="append", help="仅导出这些道具或剑阵挂点")
    parser.add_argument("--catalog", type=Path, action="append", required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    records = {
        row["asset_id"]: row for catalog in args.catalog
        for row in json.loads(catalog.read_text(encoding="utf-8"))["assets"]
    }
    args.output.mkdir(parents=True, exist_ok=True)
    selected = args.only or [key for key in (*PROPS, DAGENG_RIG) if key in records]
    if not selected:
        parser.error("所给目录没有对应的道具或剑阵挂点")
    for asset_id in selected:
        record = records[asset_id]
        if asset_id == "spirit-pouch" and record.get("shape_provenance") != ["小说补全", "自由视角补全"]:
            raise ValueError("灵兽袋袋体必须标明小说及自由视角来源")
        destination = args.output / asset_id
        destination.mkdir(parents=True, exist_ok=True)
        if asset_id == DAGENG_RIG:
            export_dageng_rig(record, destination)
            continue
        levels = []
        for level, segments in LEVELS:
            path = destination / f"{level}.glb"
            export_level(asset_id, segments, path)
            levels.append(verify_export(asset_id, path))
        counts = [level["triangles"] for level in levels]
        if not counts[0] > counts[1] > counts[2] or any(
            level["anchors_gltf_m"] != levels[0]["anchors_gltf_m"] for level in levels[1:]
        ):
            raise ValueError(f"{asset_id} LOD 面数或挂点位置错误")
        result = {
            "asset_id": asset_id, "episode": record["episode"], "source_video": record["source_video"],
            "references": record["evidence_layers"]["原片实证"]["frames"],
            "scope": "原片造型开发件，观感与引擎挂接待验收",
            "visible_limits": record["review"]["limits"], "lods": levels,
        }
        if record.get("holdout", {}).get("frames"):
            result["holdout_for_validation_only"] = record["holdout"]["frames"]
        if asset_id == "xutian-ice-eruption-ep116":
            result["parent_asset_id"] = "blue-flame-ice-lotus-ep116"
            result["scope"] = "虚天殿冰坑边的高晶簇与前段冰焰爆散时的飞石和冰光。晶簇位置与爆点可分别挂接。"
        if asset_id == "outer-sea-transport-dais-ep121":
            result["parent_asset_id"] = "outer-sea-transport-hall-ep121"
            result["scope"] = "第121集传送厅中央阵台、悬环与启阵光柱。环数、尺寸、启停时长按游戏制作。"
        if asset_id == "blue-flame-ice-lotus-ep116":
            result["scope"] = "乾蓝冰焰静态定位模型。三处挂点标出底部、焰心和焰顶；动态火焰与飞石待制作。"
        if asset_id == "spirit-pouch":
            result["scope"] = "原片提供用法依据。鼓胀皮袋与放出灵兽采用小说补全，皱褶、挂环、束口和配色为自由视角补全。"
            result["shape_provenance"] = record["shape_provenance"]
            result["novel_source"] = record["novel_source"]
        (destination / "asset_report.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        print(f"{asset_id} {counts} {levels[0]['anchors_gltf_m']}", flush=True)


if __name__ == "__main__":
    main()
