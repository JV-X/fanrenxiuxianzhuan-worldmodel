"""生成用于四态管线的木构摊棚和石柱母型。"""

import math
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector, noise

from blender_micro_scene import export_meshes
from blender_s4_fracture import (
    boolean_fragment, build_cutter, image_texture, mesh_bounds, normalized_volume,
)

SOURCE_EVIDENCE = {
    "shed": {
        "observed": "第 018 集 00:05:55.000 的灯市及第 020 集 00:10:01.171 的街市可见木柱横梁和下悬布幔。",
        "interpretation": "按图做可通行的四柱摊棚。柱距、织料配色、断面和受力属于制作设定。",
        "asset_ids": ["yan-clan-fortress-ep018", "yan-fortress-day-market-ep020"],
    },
    "pillar": {
        "observed": "第 180 集 00:13:41.840 的夜景列柱可见圆柱、扩大柱脚、层叠柱头及柱身回卷纹。",
        "interpretation": "按图做样板柱身和端部。尺度、精确纹样、隐蔽结构和碎裂表现属于制作设定。",
        "asset_ids": ["open-stone-column-hall-ep180"],
    },
}


def patterned_surface(label, kind):
    axis = np.linspace(0, 1, 256, endpoint=False)
    u, v = np.meshgrid(axis, axis)
    noise_map = np.random.default_rng(3654).normal(0, 0.035, u.shape)
    if kind == "wood":
        curl = 3 * np.sin(9 * v + 6 * u) + .9 * np.sin(36 * v + 24 * u)
        fiber = .10 * np.sin(96 * u + curl) + .05 * np.sin(251 * u - curl)
        worn = 1 + fiber + .12 * np.sin(13 * u + 6 * v) + noise_map
        rgb = (0.40, 0.24, 0.13)
        height = fiber + noise_map * .3
    elif kind == "cloth":
        thread = np.cos(2 * np.pi * 58 * u) * np.cos(2 * np.pi * 53 * v)
        hem = np.minimum(v, 1 - v) < .043
        worn = 1 + .065 * thread + .14 * np.sin(29 * u + 2 * v) + noise_map - hem * .35
        rgb = (.43, .50, .51)
        height = .04 * thread + hem * .07
    else:
        motif_u = (u * 4) % 1 - .5
        motif_v = (v * 4) % 1 - .5
        radius = np.hypot(motif_u * .97, motif_v * 1.2)
        angle = np.arctan2(motif_v, motif_u)
        spiral = np.exp(-((radius - .20 - .085 * np.sin(2 * angle + 13 * radius)) / .021) ** 2)
        spiral *= (radius < .35)
        worn = 1 + .36 * spiral + .12 * np.sin(72 * u + 41 * v) + noise_map
        rgb = (.33, .39, .36)
        height = .15 * spiral + noise_map * .3
    albedo = np.stack([np.clip(value * worn, 0, 1) for value in rgb], axis=-1)
    y, x = np.gradient(height)
    normal = np.stack((-x * 2.8, -y * 2.8, np.ones_like(u)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    packed = np.stack((np.ones_like(u), .84 + noise_map, np.zeros_like(u)), axis=-1)
    material = bpy.data.materials.new(label)
    material.use_nodes = True
    tree = material.node_tree
    shader = tree.nodes.get("Principled BSDF")

    def texture(suffix, values, linear):
        image = image_texture(f"{label} {suffix}", np.dstack((values, np.ones_like(u))), linear=linear)
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        return node.outputs["Color"]

    tree.links.new(texture("Color", albedo, False), shader.inputs["Base Color"])
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(texture("Normal", normal * .5 + .5, True), normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs["Normal"], shader.inputs["Normal"])
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(texture("Metal Rough", packed, True), separate.inputs["Color"])
    tree.links.new(separate.outputs["Green"], shader.inputs["Roughness"])
    tree.links.new(separate.outputs["Blue"], shader.inputs["Metallic"])
    return material


def swept_member(name, rings, material):
    ring_size = len(rings[0])
    vertices = [point for ring in rings for point in ring]
    faces = [tuple(reversed(range(ring_size)))]
    for row in range(len(rings) - 1):
        for index in range(ring_size):
            start = row * ring_size
            next_index = (index + 1) % ring_size
            faces.append((start + index, start + next_index, start + ring_size + next_index, start + ring_size + index))
    faces.append(tuple(range(len(vertices) - ring_size, len(vertices))))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.materials.append(material)
    uv = mesh.uv_layers.new(name="UVMap")
    if name == "Canopy":
        for loop in mesh.loops:
            x, y, _ = vertices[loop.vertex_index]
            uv.uv[loop.index].vector = (x / 3.6 + .5, y / 2.6 + .5)
    else:
        for polygon in mesh.polygons:
            indices = [mesh.loops[index].vertex_index for index in polygon.loop_indices]
            crosses_wrap = any(index % ring_size == ring_size - 1 for index in indices)
            for index in polygon.loop_indices:
                row, column = divmod(mesh.loops[index].vertex_index, ring_size)
                uv.uv[index].vector = ((ring_size if crosses_wrap and not column else column) / ring_size,
                                       row / (len(rings) - 1))
    normalized_volume(mesh, 1e-6, rebuild=True)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def wood_ring(rx, ry):
    corners = ((.75, 1), (-.75, 1), (-1, .75), (-1, -.75), (-.75, -1), (.75, -1), (1, -.75), (1, .75))
    return [(rx * x, ry * y) for x, y in corners]


def make_shed():
    wood = patterned_surface("Weathered Timber", "wood")
    cloth = patterned_surface("Market Canvas", "cloth")
    frame = []
    for index, (x, y) in enumerate(((-1.32, -1.04), (1.32, -1.04), (-1.32, 1.04), (1.32, 1.04)), 1):
        rings = []
        for row in range(19):
            z = 2.42 * row / 18
            width = .118 + .006 * math.cos(row * .91 + index)
            rings.append([(x + dx + .015 * math.sin(z + index), y + dy, z)
                          for dx, dy in wood_ring(width, width * .91)])
        frame.append(swept_member(f"Post{index}", rings, wood))
    for index, y in enumerate((-1.04, 1.04), 1):
        rings = [[(x, y + dy, 2.485 + dz) for dy, dz in wood_ring(.09, .078)]
                 for x in np.linspace(-1.73, 1.73, 25)]
        frame.append(swept_member(f"Rail{index}", rings, wood))
    rings = []
    for y in np.linspace(-1.3, 1.3, 19):
        z = 2.72 - .22 * math.cos(y * math.pi / 2.6)
        xs = np.linspace(-1.80, 1.80, 17)
        top = [(x, y, z + .033 * math.sin(19 * x + 1.6 * y) * (.6 + abs(y) * .3)) for x in xs]
        rings.append(top + [(x, py, pz - .083) for x, py, pz in reversed(top)])
    frame.append(swept_member("Canopy", rings, cloth))
    return frame


def make_pillar():
    stone = patterned_surface("Carved Green Grey Stone", "stone")
    profile = ((0, .55), (.05, .57), (.14, .56), (.20, .47), (.27, .45), (.31, .40),
               (.48, .39), (.70, .388), (1.06, .38), (1.36, .37), (1.66, .36), (1.98, .35),
               (2.28, .345), (2.60, .34), (2.88, .34), (3.00, .40), (3.06, .44), (3.20, .44),
               (3.23, .49), (3.33, .49), (3.38, .50))
    rings = []
    for z, radius in profile:
        angles = [2 * math.pi * index / 36 for index in range(36)]
        rings.append([((radius + .005 * math.cos(7 * a + z * 2)) * math.cos(a),
                       (radius + .005 * math.cos(7 * a + z * 2)) * math.sin(a), z) for a in angles])
    return [swept_member("StonePillar", rings, stone)]


def make_module(kind):
    return {"shed": make_shed, "pillar": make_pillar}[kind]()


def save_module_source(kind, path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    export_meshes(make_module(kind), path)


def split_shed(objects, cut_material):
    noise.seed_set(631)
    parts = []
    for member in sorted(objects, key=lambda obj: obj.name):
        if member.name not in {"Post1", "Post2"}:
            parts.append(member.data.copy())
            continue
        source = member.data
        source.materials.append(cut_material)
        bounds = mesh_bounds(source)
        center = (bounds[0] + bounds[1]) * .5
        center.z += .12 if member.name == "Post1" else -.14
        cutter = build_cutter(bounds, center, (.10, -.16, 1), 2.7, len(parts), "pine", cut_material,
                              source.uv_layers.active.name)
        try:
            total = normalized_volume(source, 1e-6)
            pieces = [boolean_fragment(source, cutter, op) for op in ("DIFFERENCE", "INTERSECT")]
            volume = sum(normalized_volume(mesh, 1e-6, rebuild=True) for mesh in pieces)
            if not math.isclose(total, volume, rel_tol=0.001):
                raise ValueError(f"{member.name} 裂面两侧的体积没有合回母型")
            parts.extend(pieces)
        finally:
            cutter_data = cutter.data
            bpy.data.objects.remove(cutter, do_unlink=True)
            bpy.data.meshes.remove(cutter_data)
            source.materials.pop(index=len(source.materials) - 1)
    return parts
