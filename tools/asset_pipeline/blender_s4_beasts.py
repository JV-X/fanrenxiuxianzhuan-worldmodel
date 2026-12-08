"""制作并验收天南四足、双翼飞禽和多足兽的 Blender 关节原型。"""

import argparse
import json
import math
import struct
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, glb_document, inspect_loaded_asset, load_glb, object_mesh_report, profile_values
from blender_rig import add_chains, add_deformer, measure_deformation, mesh_bounds, mesh_snapshot, new_armature, rotate_bone, select_active
from blender_s4_fracture import image_texture
from blender_s4_blood_jade import BLOOD_JADE_SPIDER, JADE_PALETTE, add_jade_shell
from blender_s4_spider_shape import (
    add_spider_aura, carapace, fang, ground_shape, spider_leg, texture_finished_spider, unity_aura_contract,
)
from blender_s4_tiger_armor import tiger_back_armor, tiger_face_armor


X = (1, 0, 0)
Y = (0, 1, 0)
Z = (0, 0, 1)
SIDES = (("L", -1), ("R", 1))
SEGMENTS = (24, 16, 10)
PBR_BEASTS = {"tiger-puppet", "cave-spider"}
TEXTURE_RESOLUTION = 512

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
    BLOOD_JADE_SPIDER: {
        "name": "血玉蜘蛛", "record": "blood-jade-spider-ep112",
        "limits": "第 112 集给出灰白鼓腹、黑眼和外展钩足。中性底色、尺度与遮挡腹面按自由视角补全。",
        "moves": ("交替爬行", "伏地抬足"),
    },
}

PALETTE = {
    "red": ((.42, .045, .021), .35, .38),
    "dark-red": ((.125, .017, .011), .15, .5),
    "bronze": ((.57, .28, .064), .68, .32),
    "aged-bronze": ((.24, .15, .055), .75, .40),
    "iron": ((.09, .074, .056), .68, .35),
    "bone": ((.78, .63, .38), .1, .34),
    "glow": ((.95, .29, .018), .06, .26),
    "iris": ((.31, .141, .025), .04, .29),
    "wing-dark": ((.043, .064, .083), .13, .51),
    "wing-blue": ((.073, .134, .176), .13, .43),
    "wing-light": ((.16, .25, .29), .09, .47),
    "spider": ((.36, .045, .02), .13, .44),
    "spider-light": ((.56, .107, .031), .14, .52),
    **JADE_PALETTE,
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


def spider_veins(u, v):
    first = np.full_like(u, np.inf)
    second = first.copy()
    rng = np.random.default_rng(37261)
    for y in range(9):
        for x in range(6):
            center_u = (x + rng.uniform(.22, .78)) / 6
            center_v = (y + rng.uniform(.23, .77)) / 9
            dx = (u - center_u + .5) % 1 - .5
            dy = (v - center_v + .5) % 1 - .5
            distance = dx * dx + .50 * dy * dy
            second = np.minimum(second, np.maximum(first, distance))
            first = np.minimum(first, distance)
    gap = np.sqrt(second) - np.sqrt(first)
    return np.exp(-((gap + .0014 * np.sin(math.tau * (11 * u + 17 * v))) / .0042) ** 2)


def color_image(linear):
    values = np.clip(linear, 0, 1)
    return np.where(values <= .0031308, 12.92 * values, 1.055 * values ** (1 / 2.4) - .055)


def texture_beast_materials(materials, kind):
    phase = np.linspace(0, 1, TEXTURE_RESOLUTION, endpoint=False, dtype=np.float32)
    u, v = np.meshgrid(phase, phase)
    angle = math.tau
    grain = (.50 * np.sin(angle * (31 * u + 22 * v) + 1.5 * np.sin(angle * 7 * v))
             + .29 * np.sin(angle * (61 * u - 17 * v)) + .21 * np.cos(angle * (109 * u + 91 * v)))
    mottling = (.48 * np.cos(angle * (3 * u + 5 * v) + 2 * np.sin(angle * 2 * u))
                + .31 * np.sin(angle * (7 * u - 11 * v)) + .21 * grain)
    if kind == "cave-spider":
        relief = spider_veins(u, v)
        wear = np.zeros_like(relief)
    elif kind == BLOOD_JADE_SPIDER:
        relief = np.maximum(0, .61 * grain + .39 * mottling) ** 3
        wear = np.zeros_like(relief)
    else:
        bend = .42 * np.sin(angle * 3 * u) + .26 * np.sin(angle * 6 * u)
        relief = np.exp(-15 * np.abs(np.sin(angle * (v * 2) + bend)))
        nicks = np.maximum(0, np.sin(angle * (27 * u + 4 * v) + 4 * np.sin(angle * 3 * v))) ** 18
        wear = np.clip(.57 * relief + .62 * nicks * np.maximum(0, mottling), 0, 1)

    for name, material in materials.items():
        color, metal, roughness = PALETTE[name]
        emission = None
        if kind == "tiger-puppet":
            color, metal, roughness = TIGER_PBR[name]
            contour = relief if name in {"red", "bronze", "aged-bronze"} else relief * .27
            finish = .91 + .22 * mottling - .25 * contour
            base = finish[..., None] * np.array(color)
            if name in {"red", "dark-red", "bronze", "aged-bronze"}:
                edge = wear * .37
                base = base * (1 - edge[..., None]) + edge[..., None] * np.array((.29, .162, .056))
            height = .007 * grain + .023 * contour
            if name == "glow":
                emission = (.62 + .26 * mottling)[..., None] * np.array((.47, .19, .018))
        elif kind == BLOOD_JADE_SPIDER:
            contour = relief if name != "jade-eye" else np.zeros_like(relief)
            finish = .93 + .17 * mottling + .08 * contour
            base = finish[..., None] * np.array(color)
            height = .004 * grain + .012 * contour if name != "jade-eye" else .0005 * grain
        else:
            contour = relief if name in {"spider", "spider-light", "dark-red"} else relief * .15
            finish = .88 + .27 * mottling
            base = finish[..., None] * np.array(SPIDER_PBR[name])
            base += contour[..., None] * np.array((.30, .050, .018))
            height = .011 * grain + .021 * contour
            metal = .03
            roughness = .48 if name != "glow" else .31
            emission = contour[..., None] ** 2 * np.array((.59, .075, .014))
            if name == "glow":
                emission = (.78 + .22 * mottling)[..., None] * np.array((.91, .27, .025))

        dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * 10
        dy = (np.roll(height, -1, axis=0) - np.roll(height, 1, axis=0)) * 10
        normals = np.stack((-dx, -dy, np.ones_like(dx)), axis=-1)
        normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
        masks = np.stack((np.ones_like(u), np.clip(roughness + .093 * mottling - .12 * contour, .14, .92),
                          np.clip(metal + wear * (1 - metal) * .49, 0, 1)), axis=-1)
        use_beast_maps(material, color_image(base), normals * .5 + .5, masks, emission)


TIGER_PBR = {
    "red": ((.21, .020, .011), .31, .39),
    "dark-red": ((.075, .012, .009), .17, .54),
    "bronze": ((.47, .257, .074), .76, .38),
    "aged-bronze": ((.24, .15, .055), .75, .40),
    "iron": ((.032, .033, .030), .57, .46),
    "bone": ((.59, .44, .24), .04, .48),
    "glow": ((.47, .24, .035), .08, .33),
    "iris": ((.31, .141, .025), .04, .29),
}
SPIDER_PBR = {
    "spider": (.17, .028, .024), "spider-light": (.27, .055, .039),
    "dark-red": (.083, .011, .014), "bone": (.25, .041, .025), "glow": (.68, .18, .028),
}


def use_beast_maps(material, base, normal, masks, emission):
    tree = material.node_tree
    surface = tree.nodes.get("Principled BSDF")

    def texture(label, pixels, *, linear=False):
        node = tree.nodes.new("ShaderNodeTexImage")
        node.label = label
        pixels_rgba = np.concatenate((pixels, np.ones((*pixels.shape[:2], 1))), axis=-1)
        node.image = image_texture(f"{material.name} {label}", pixels_rgba, linear=linear)
        return node.outputs["Color"]

    links = tree.links
    links.new(texture("Base Color", base), surface.inputs["Base Color"])
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    links.new(texture("Normal", normal, linear=True), normal_map.inputs["Color"])
    links.new(normal_map.outputs["Normal"], surface.inputs["Normal"])
    channels = tree.nodes.new("ShaderNodeSeparateColor")
    links.new(texture("Metallic Roughness", masks, linear=True), channels.inputs["Color"])
    links.new(channels.outputs["Green"], surface.inputs["Roughness"])
    links.new(channels.outputs["Blue"], surface.inputs["Metallic"])
    if emission is not None:
        links.new(texture("Emission", color_image(emission)), surface.inputs["Emission Color"])
        surface.inputs["Emission Strength"].default_value = .82


class Beast:
    def __init__(self, resolution):
        self.resolution = resolution
        self.bones = []
        self.points = []
        self.faces = []
        self.materials = []
        self.weight_spans = []
        self.uv_faces = []
        self.armor_spans = {}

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
        alongs = [(pos - profile[0][0]) / (profile[-1][0] - profile[0][0]) for pos, _ in profile]
        self.close_rings(bone, material, first, n, alongs)

    def close_rings(self, bone, material, first, n, alongs):
        quads = [
            (first + j * n + i, first + j * n + (i + 1) % n,
             first + (j + 1) * n + (i + 1) % n, first + (j + 1) * n + i)
            for j in range(len(alongs) - 1) for i in range(n)
        ]
        self.faces.extend(quads)
        self.faces.append(tuple(reversed(range(first, first + n))))
        self.faces.append(tuple(range(len(self.points) - n, len(self.points))))
        self.materials.extend([material] * (len(quads) + 2))
        self.weight_spans.append((bone, range(first, len(self.points))))
        self.uv_faces.extend([[(i / n, a), ((i + 1) / n, a), ((i + 1) / n, b), (i / n, b)]
                              for a, b in zip(alongs, alongs[1:]) for i in range(n)])
        disk = [(.5 + .38 * math.cos(math.tau * i / n), .5 + .38 * math.sin(math.tau * i / n)) for i in range(n)]
        self.uv_faces.append([(1 - u, v) for u, v in reversed(disk)])
        self.uv_faces.append(disk)

    def sweep(self, bone, stations, material, *, lateral=X):
        points = [Vector(point) for point, _, _ in stations]
        n, first = self.resolution, len(self.points)
        guide = Vector(lateral)
        for index, (center, width, depth) in enumerate(stations):
            tangent = (points[min(index + 1, len(points) - 1)] - points[max(0, index - 1)]).normalized()
            across = (guide - tangent * tangent.dot(guide)).normalized()
            thickness = tangent.cross(across)
            for j in range(n):
                angle = j * math.tau / n
                self.points.append(Vector(center) + width * math.cos(angle) * across
                                   + depth * math.sin(angle) * thickness)
        alongs = [index / (len(points) - 1) for index in range(len(points))]
        self.close_rings(bone, material, first, n, alongs)

    def plate(self, bone, outline, thickness, material):
        points = [Vector(point) for point in outline]
        center = sum(points, Vector()) / len(points)
        first = len(self.points)
        for depth, profile in ((0, .88), (.17, 1), (.81, .98), (1, .84)):
            offset = Vector((0, depth * thickness, 0))
            self.points.extend(center + profile * (point - center) + offset for point in points)
        self.close_rings(bone, material, first, len(points), (0, .17, .81, 1))

    def mark_armor(self, name, bone, first):
        self.armor_spans[name] = {"bone": bone, "vertices": [first, len(self.points)]}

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


def tiger(resolution, *, armored=False):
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
    if armored:
        tiger_face_armor(q)
        tiger_back_armor(q)
    else:
        q.shell("Head", (0, -.96, 1.61), .68, .35, .34, "red")
        q.shell("Head", (0, -1.262, 1.48), .34, .174, .251, "red")
        q.shell("Head", (0, -1.40, 1.54), .105, .098, .18, "iron")
        q.shell("Jaw", (0, -1.157, 1.327), .58, .13, .26, "dark-red")
    for side, sign in SIDES:
        x = sign
        if not armored:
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


def spider(resolution, *, reshaped=False, finished=False):
    q = Beast(resolution)
    q.bones.extend([
        ("Trunk", None, (0, .36, .93), (0, -.21, .95)),
        ("Abdomen", "Trunk", (0, .19, .99), (0, .85, 1.07)),
        ("Face", "Trunk", (0, -.21, .95), (0, -.67, .88)),
    ])
    if reshaped:
        carapace(q, finished=finished)
        for label, side in SIDES:
            fang(q, label, side, finished=finished)
            for index in range(1, 5):
                spider_leg(q, label, side, index)
        q.ground_offset_m = ground_shape(q)
        return q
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


def blood_jade_spider(resolution):
    design = Beast(resolution)
    add_jade_shell(design, SIDES)
    ground_shape(design)
    return design


BUILDERS = {"tiger-puppet": tiger, "mountain-crow": crow, "cave-spider": spider,
            BLOOD_JADE_SPIDER: blood_jade_spider}


def build_beast(kind, lod, *, textured=False, tiger_armor=False, spider_shape=False, spider_finish=False):
    resolution = SEGMENTS[lod]
    if tiger_armor:
        design = tiger(resolution, armored=True)
    elif spider_shape:
        design = spider(resolution, reshaped=True, finished=spider_finish)
    else:
        design = BUILDERS[kind](resolution)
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
    if textured:
        if spider_finish:
            texture_finished_spider(materials, resolution=TEXTURE_RESOLUTION, encode_color=color_image,
                                    use_maps=use_beast_maps,
                                    use_legacy_eyes=lambda eyes: texture_beast_materials(eyes, kind))
        else:
            texture_beast_materials(materials, kind)
        uv = mesh.uv_layers.new(name="Surface")
        for face, vertices, coordinates in zip(mesh.polygons, design.faces, design.uv_faces, strict=True):
            mapping = dict(zip(vertices, coordinates, strict=True))
            for loop, vertex in zip(face.loop_indices, face.vertices, strict=True):
                uv.uv[loop].vector = mapping[vertex]
    for mat in materials.values():
        mesh.materials.append(mat)
    indices = {name: index for index, name in enumerate(materials)}
    for polygon, material in zip(mesh.polygons, design.materials, strict=True):
        polygon.material_index = indices[material]
        polygon.use_smooth = len(polygon.vertices) == 4
    obj = bpy.data.objects.new(kind, mesh)
    if tiger_armor or spider_shape:
        obj["armor_spans"] = design.armor_spans
    if spider_shape:
        obj["ground_offset_m"] = design.ground_offset_m
    bpy.context.collection.objects.link(obj)
    rig = new_armature(f"{kind}-rig")
    add_chains(rig, design.bones)
    groups = {name: obj.vertex_groups.new(name=name) for name, *_ in design.bones}
    for bone, span in design.weight_spans:
        groups[bone].add(list(span), 1, "REPLACE")
    add_deformer(obj, rig)
    rig["beast_kind"] = kind
    if spider_shape:
        rig["spider_shape"] = True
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
    rotations = pose_rotations(kind, pose)
    if rig.get("spider_shape"):
        rotations = [*rotations, ("Face", X, 7 if pose == "伏地抬足" else -4)]
    for name, axis, degrees in rotations:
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


def render_poses(rig, mesh, kind, output, *, neutral=False, tiger_armor=False, spider_shape=False):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 16 if neutral else 6
    scene.cycles.use_denoising = True
    scene.render.resolution_percentage = 100
    scene.render.resolution_x = 692
    scene.render.resolution_y = 492
    scene.render.image_settings.file_format = "PNG"
    world = bpy.data.worlds.new("S4 Neutral World")
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (.45, .45, .45, 1) if neutral else (.32, .37, .46, 1)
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
    stage_floor = bpy.context.object
    stage_floor.data.materials.append(floor)
    for label, position, energy, size, color in (
        ("Key", (-3.6, -4.2, 6.3), 970, 4.1, (1, .84, .70)),
        ("Fill", (4.8, -1.2, 3.5), 750, 4.6, (.63, .8, 1)),
        ("Rim", (.4, 4.1, 5.1), 1350, 3.1, (.78, .86, 1)),
    ):
        light = bpy.data.lights.new(label, "AREA")
        light.energy = energy
        light.shape = "DISK"
        light.size = size
        light.color = (1, 1, 1) if neutral else color
        obj = bpy.data.objects.new(label, light)
        bpy.context.collection.objects.link(obj)
        obj.location = Vector(position)
        camera_look(obj, center)
    views = []
    for i, (label, pose) in enumerate(zip(("rest", "motion-1", "motion-2"), (None, *ARCHETYPES[kind]["moves"]), strict=True)):
        load_pose(rig, pose)
        low, high = mesh_bounds([mesh])
        center = (high + low) * .5
        camera.data.ortho_scale = max(max(high - low), span) * (1.53 if tiger_armor else 1.30)
        angle = (3.8, -7.6, 3.8) if kind != "mountain-crow" else (3.3, -7.5, 4.9)
        if i == 2:
            angle = (-3.5, -7.2, 3.65)
        camera.location = center + Vector(angle)
        camera_look(camera, center)
        target = output / f"{label}.png"
        scene.render.filepath = str(target.resolve())
        bpy.ops.render.render(write_still=True)
        views.append({"file": target.name, "pose": pose or "休止"})
    if tiger_armor:
        load_pose(rig)
        for label, target, direction, scale in (
            ("face-front", (0, -1.18, 1.666), (.2, -8, .18), 1.34),
            ("body-side", (0, .02, 1.46), (8, -.2, .62), 4.66),
        ):
            camera.location = Vector(target) + Vector(direction)
            camera_look(camera, target)
            camera.data.ortho_scale = scale
            scene.render.filepath = str((output / f"{label}.png").resolve())
            bpy.ops.render.render(write_still=True)
            views.append({"file": f"{label}.png", "pose": "休止"})
    if spider_shape:
        scene.camera.location = (0.10, -8.6, 1.02)
        camera_look(scene.camera, (0, -.38, .92))
        scene.camera.data.ortho_scale = 4.2
        load_pose(rig, "伏地抬足", .74)
        scene.render.filepath = str((output / "face-front.png").resolve())
        bpy.ops.render.render(write_still=True)
        views.append({"file": "face-front.png", "pose": "伏地抬足"})
        aura = render_spider_effect(rig, mesh, scene, stage_floor, output)
        views.append({"file": "red-aura.png", "pose": "伏地抬足", "aura_preview": aura})
    return views


def render_spider_effect(rig, mesh, scene, floor, output):
    scene.render.fps = 24
    scene.world.node_tree.nodes["Background"].inputs["Color"].default_value = (.064, .093, .13, 1)
    floor.location.z = mesh_bounds([mesh])[0].z - .009
    surface = floor.data.materials[0].node_tree.nodes["Principled BSDF"]
    surface.inputs["Base Color"].default_value = (.021, .023, .025, 1)
    surface.inputs["Roughness"].default_value = .31
    for name, energy, color in (("Key", 72, (.60, .70, 1)), ("Rim", 160, (.38, .58, 1)),
                                ("Fill", 82, (1, .065, .021))):
        bpy.data.lights[name].energy = energy
        bpy.data.lights[name].color = color
    light = bpy.data.lights.new("AuraBounce", "POINT")
    light.color, light.energy, light.shadow_soft_size = (1, .027, .007), 42, .54
    lamp = bpy.data.objects.new(light.name, light)
    bpy.context.collection.objects.link(lamp)
    lamp.location = (0, -.48, .44)
    plumes = add_spider_aura(rig)
    scene.frame_set(12)
    scene.cycles.samples = 24
    scene.cycles.volume_step_rate = .55
    scene.camera.location = (.25, -8.6, 1.47)
    camera_look(scene.camera, (0, -.48, .96))
    scene.camera.data.ortho_scale = 4.12
    scene.render.filepath = str((output / "red-aura.png").resolve())
    scene.render.image_settings.file_format = "PNG"
    bpy.ops.render.render(write_still=True)
    scene.render.filepath = "//red-aura.png"
    bpy.ops.wm.save_as_mainfile(filepath=str((output / "spider-aura.blend").resolve()))
    return {"file": "spider-aura.blend", "sha256": file_sha256(output / "spider-aura.blend"),
            "export": "单独的 Blender 可编辑体积效果，GLB 为网格、蒙皮、PBR 及网纹自发光",
            "anchors": [{"name": item.name, "bone": item["effect_anchor"],
                         "rest_blender_xyz_m": list(item["rest_xyz_m"])} for item in plumes]}


def rig_data(path):
    doc = glb_document(path)
    with path.open("rb") as stream:
        stream.seek(12)
        size = struct.unpack("<I", stream.read(4))[0]
        stream.seek(20 + size)
        size, tag = struct.unpack("<I4s", stream.read(8))
        if tag != b"BIN\0":
            raise ValueError(f"缺少 GLB 网格数据：{path}")
        body = stream.read(size)

    def read(index):
        acc = doc["accessors"][index]
        view = doc["bufferViews"][acc["bufferView"]]
        dtype = np.dtype({5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[acc["componentType"]])
        columns = {"SCALAR": 1, "VEC3": 3, "VEC4": 4, "MAT4": 16}[acc["type"]]
        offset = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return np.ndarray((acc["count"], columns), dtype, buffer=body, offset=offset,
                          strides=(view.get("byteStride", columns * dtype.itemsize), dtype.itemsize))

    def skin_node(i):
        node = doc["nodes"][i]
        values = {key: node[key] for key in ("translation", "rotation", "scale", "matrix") if key in node}
        values["children"] = [doc["nodes"][child]["name"] for child in node.get("children", [])]
        return node["name"], values

    skin = doc["skins"][0]
    skeleton = dict(map(skin_node, skin["joints"]))
    matrices = {f"bone/{doc['nodes'][joint]['name']}": matrix
                for joint, matrix in zip(skin["joints"], read(skin["inverseBindMatrices"]), strict=True)}
    arrays = dict(matrices)
    for i, entry in enumerate(doc["meshes"]):
        for primitive in entry["primitives"]:
            material = doc["materials"][primitive["material"]]["name"]
            attributes = primitive["attributes"]
            indices = read(primitive["indices"]).ravel()
            attrs = []
            for channel in ("POSITION", "NORMAL", "JOINTS_0", "WEIGHTS_0"):
                data = read(attributes[channel])[indices]
                if channel == "JOINTS_0":
                    names = sorted(skeleton)
                    global_order = [names.index(doc["nodes"][joint]["name"]) for joint in skin["joints"]]
                    data = np.asarray(global_order)[data]
                attrs.append(data)
            corners = np.concatenate(attrs, axis=1)
            # UV 会复制顶点，但每个三角形应保留原来的坐标、法线和蒙皮值。
            arrays[f"mesh/{i}/{material}"] = corners
    for animation in doc["animations"]:
        for channel in animation["channels"]:
            target = channel["target"]
            sampler = animation["samplers"][channel["sampler"]]
            key = f"motion/{animation['name']}/{doc['nodes'][target['node']]['name']}/{target['path']}"
            arrays[f"{key}/time"] = read(sampler["input"])
            arrays[f"{key}/value"] = read(sampler["output"])
    return skeleton, arrays


def verify_material_upgrade(source, candidate, *, armor_replacement=False):
    old_skeleton, old_data = rig_data(source)
    new_skeleton, new_data = rig_data(candidate)
    if armor_replacement:
        old_data = {key: value for key, value in old_data.items() if not key.startswith("mesh/")}
        new_data = {key: value for key, value in new_data.items() if not key.startswith("mesh/")}
    if old_skeleton != new_skeleton or old_data.keys() != new_data.keys():
        raise ValueError(f"{candidate.name} 纹理版更改骨链或模型通道")
    for key, values in old_data.items():
        if not np.array_equal(values, new_data[key]):
            raise ValueError(f"{candidate.name} 纹理版更改 {key}")


def verify_spider_revision(source, candidate):
    previous, previous_data = rig_data(source)
    updated, updated_data = rig_data(candidate)
    if {key: node["children"] for key, node in previous.items()} != {key: node["children"] for key, node in updated.items()}:
        raise ValueError("赤蛛的 29 节骨链名称或层级发生改变")
    previous_times = {key: values for key, values in previous_data.items() if key.startswith("motion/") and key.endswith("/time")}
    for key, values in previous_times.items():
        # 静止脸骨变为转动后会多采样，原动作的首末时间仍应一致。
        samples = slice(None) if "/Face/rotation/" not in key else [0, -1]
        if key not in updated_data or not np.array_equal(values[samples], updated_data[key][samples]):
            raise ValueError(f"赤蛛的既有动画时间轴发生改变：{key}")


def produce(kind, output, record, render, *, baseline=None, tiger_armor=False, spider_shape=False,
            spider_finish=False):
    archetype = ARCHETYPES[kind]
    is_blood_jade = kind == BLOOD_JADE_SPIDER
    textured = baseline is not None or is_blood_jade
    result = {"kind": kind, "display_name": archetype["name"], "quality_scope": "关节活动开发件，未经正式盲测和 Unity 验收",
              "source_record": archetype["record"], "limits": archetype["limits"], "levels": {}}
    if archetype["record"]:
        result["official_reference"] = record["evidence_layers"]["原片实证"]["frames"]
        result["episode"] = record["episode"]
    if baseline is not None:
        if kind not in PBR_BEASTS:
            raise ValueError(f"没有可用于制作 {kind} 材质的已核原片证据")
        source_report = json.loads((baseline / "rig_prototype_report.json").read_text(encoding="utf-8"))
        if source_report["kind"] != kind or source_report["source_record"] != archetype["record"]:
            raise ValueError(f"既有原型报告与材质制作工单不符：{baseline}")
        result["quality_scope"] = "中性 PBR 材质候选，静态外形仍为原型，待原片留验与 Unity 实机复核"
        if tiger_armor:
            result["quality_scope"] = "虎形傀儡外形复核候选，已重做头甲和背板，待独立留验与 Unity 实机复核"
            result["limits"] = "仅使用第 017 集制作用参考帧。腿腹与尾部沿用游戏原型，背板安装和不可见剖面为游戏补全。"
        if spider_shape:
            result["quality_scope"] = "赤蛛外形复核候选，重做头胸、弯钩前足与独立红色雾焰，待独立留验与实机复核"
            result["limits"] = "中性底色、不可见腹背、可动比例与雾焰密度按游戏需求补全。GLB 自发光与 Blender 雾焰分别交付。"
        if spider_finish:
            result["quality_scope"] = "第 026 集赤蛛成品美术候选，头胸与腹甲增加弧状壳缘，重塑内钩牙与外侧口须，既有八足和雾焰规格沿用"
    if is_blood_jade:
        result["quality_scope"] = "第 112 集造型与可动候选，待独立留验与 Unity 实机复核"
    if textured:
        result["texture_resolution_px"] = TEXTURE_RESOLUTION
        result["holdout_reference"] = record["holdout"]["frames"]
        repo = Path(__file__).resolve().parents[2]
        for frame in (*result["official_reference"], *result["holdout_reference"]):
            if file_sha256(repo / frame["file"]) != frame["sha256"]:
                raise ValueError(f"材质取证帧与备档指纹不一致：{frame['file']}")
    previous = None
    for lod in range(len(SEGMENTS)):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, mesh = build_beast(kind, lod, textured=textured, tiger_armor=tiger_armor,
                                spider_shape=spider_shape, spider_finish=spider_finish)
        check = validate_rig(kind, rig, mesh)
        if tiger_armor:
            result["armor_attachment_bones"] = {key: entry["bone"] for key, entry in mesh["armor_spans"].items()}
        if spider_shape:
            result.setdefault("surface_attachment_bones", {key: entry["bone"] for key, entry in mesh["armor_spans"].items()})
            check["common_ground_offset_m"] = mesh["ground_offset_m"]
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
        if textured:
            measure = {}
            baseline_floor = None
            if is_blood_jade:
                profile = profile_values({
                    "max_components": check["topology"]["face_components"],
                    "dimensions_min_m": [4.4, 2.8, 1.65], "dimensions_max_m": [5.1, 3.5, 2.12],
                })
            else:
                measure, profile, baseline_floor = inspect_prototype_change(
                    kind, baseline, source_report, path, row, check, tiger_armor, spider_shape, spider_finish)
            gate_a = inspect_loaded_asset(path, 1e-6, profile, None, "production")
            gate_a.pop("meshes")
            row["gate_a"] = gate_a
            failures = {key for key, value in gate_a["checks"].items() if value["status"] == "FAIL"}
            floor = gate_a["checks"]["ground"]["blender_min_z_m"]
            if baseline_floor is not None and "ground" in failures and math.isclose(floor, baseline_floor, abs_tol=1e-5):
                failures.remove("ground")
                measure["ground_failure_preserved_from_baseline_m"] = baseline_floor
            if baseline is not None:
                row["baseline"] = measure
            if failures:
                raise ValueError(f"{path} 未通过关卡 A：{sorted(failures)}")
            model = next(obj for obj in bpy.context.scene.objects if obj.type == "MESH")
            skeleton = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
            skeleton.animation_data_clear()
            skeleton["beast_kind"] = kind
            if spider_shape:
                skeleton["spider_shape"] = True
            row["roundtrip_deformation"] = validate_rig(kind, skeleton, model)["poses"]
        if previous is not None and row["triangles"] >= previous:
            raise ValueError(f"{kind} 面数未逐档下降")
        previous = row["triangles"]
        result["levels"][path.stem] = {**row, "qc": check}
        if spider_finish:
            result["levels"][path.stem]["bones_blender_xyz_m"] = bones
        if lod == 0:
            result["bones_blender_xyz_m"] = bones
            result["animations"] = dict(zip(sorted(names_in_export), archetype["moves"], strict=True))
        if spider_finish and lod > 0:
            contract = output / f"spider-aura-lod{lod}.unity.json"
            data = unity_aura_contract(bones, row["sha256"])
            contract.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if render:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, mesh = build_beast(kind, 0, textured=textured, tiger_armor=tiger_armor,
                                spider_shape=spider_shape, spider_finish=spider_finish)
        result["previews"] = render_poses(rig, mesh, kind, output, neutral=textured,
                                         tiger_armor=tiger_armor, spider_shape=spider_shape)
    if spider_shape:
        contract = output / "spider-aura.unity.json"
        data = unity_aura_contract(result["bones_blender_xyz_m"], result["levels"]["LOD0"]["sha256"])
        contract.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["unity_aura_contract"] = {"file": contract.name, "sha256": file_sha256(contract)}
    return result


def inspect_prototype_change(kind, baseline, source_report, path, row, check, tiger_armor, spider_shape,
                             spider_finish=False):
    source_level = source_report["levels"][path.stem]
    source = baseline / source_level["file"]
    if file_sha256(source) != source_level["sha256"]:
        raise ValueError(f"原型模型指纹与档案不符：{source}")
    if not (tiger_armor or spider_shape) and row["triangles"] != source_level["triangles"]:
        raise ValueError(f"{kind} 纹理版面数与原型档案不符：{source}")
    if spider_finish:
        verify_material_upgrade(source, path, armor_replacement=True)
    elif spider_shape:
        verify_spider_revision(source, path)
    else:
        verify_material_upgrade(source, path, armor_replacement=tiger_armor)
    measure = {"input_sha256": source_level["sha256"]}
    if tiger_armor:
        measure["same_rig_and_animation"] = True
        profile = profile_values({
            "max_components": check["topology"]["face_components"],
            "dimensions_min_m": [1.35, 3.15, 2.60], "dimensions_max_m": [1.65, 3.45, 3.10],
        })
    elif spider_shape:
        measure["same_bone_names_and_parents"] = True
        if spider_finish:
            measure["same_bind_pose_and_animation_samples"] = True
        profile = profile_values({
            "max_components": check["topology"]["face_components"],
            "dimensions_min_m": [3.0, 2.5, 1.60], "dimensions_max_m": [3.8, 3.4, 1.94],
        })
    else:
        measure["same_triangles_skin_and_animation"] = True
        profile = profile_values({"max_components": source_level["qc"]["topology"]["face_components"]})
    return measure, profile, source_level["qc"]["topology"]["world_bounds_xyz"]["min"][2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path, action="append", required=True)
    parser.add_argument("--kind", choices=ARCHETYPES, action="append")
    parser.add_argument("--render", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--textured", action="store_true", help="为已制虎形傀儡和赤蛛导出 PBR 候选，保留原型")
    mode.add_argument("--tiger-armor", action="store_true", help="导出红金虎形傀儡外形复核候选，保留原型与材质候选")
    mode.add_argument("--spider-shape", action="store_true", help="导出洞穴赤蛛外形候选及独立雾焰预览")
    mode.add_argument("--spider-finish", action="store_true", help="导出洞穴赤蛛独立成品美术候选")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    spider_shape = args.spider_shape or args.spider_finish
    records = {row["asset_id"]: row for path in args.catalog
               for row in json.loads(path.read_text(encoding="utf-8"))["assets"]}
    if args.tiger_armor and args.kind and args.kind != ["tiger-puppet"]:
        parser.error("--tiger-armor 仅支持 tiger-puppet")
    if spider_shape and args.kind and args.kind != ["cave-spider"]:
        parser.error("--spider-shape 和 --spider-finish 仅支持 cave-spider")
    if args.kind and BLOOD_JADE_SPIDER in args.kind and (
        args.textured or args.tiger_armor or spider_shape
    ):
        parser.error("血玉蜘蛛使用 --kind blood-jade-spider 直接输出 PBR 模型")
    kinds = ("tiger-puppet",) if args.tiger_armor else (
        args.kind or [kind for kind in ARCHETYPES if kind != BLOOD_JADE_SPIDER and
                      (not args.textured or kind in PBR_BEASTS)]
    )
    if spider_shape:
        kinds = ("cave-spider",)
    for kind in kinds:
        use_baseline = args.textured or args.tiger_armor or spider_shape
        baseline = args.output / kind if use_baseline else None
        output = args.output / kind
        if args.textured or args.tiger_armor:
            output = args.output / ("armor-candidates" if args.tiger_armor else "material-candidates") / kind
        if args.spider_shape:
            output = args.output / "shape-candidates" / kind
        if args.spider_finish:
            baseline = args.output / "shape-candidates" / kind
            output = args.output / "finish-candidates" / kind
        output.mkdir(parents=True, exist_ok=True)
        report = produce(kind, output, records.get(ARCHETYPES[kind]["record"]), args.render,
                         baseline=baseline, tiger_armor=args.tiger_armor, spider_shape=spider_shape,
                         spider_finish=args.spider_finish)
        (output / "rig_prototype_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{kind}: {len(report['bones_blender_xyz_m'])} 节骨骼 / "
              f"{[level['triangles'] for level in report['levels'].values()]} 三角面数", flush=True)


if __name__ == "__main__":
    main()
