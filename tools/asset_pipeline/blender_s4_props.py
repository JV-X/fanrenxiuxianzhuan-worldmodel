"""从原片造型记录生成可拆件、带 PBR 与挂点的静态道具。"""

import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_micro_scene import export_meshes
from blender_qc import file_sha256, glb_document, load_glb, object_mesh_report, pbr_check
from blender_s4_fracture import image_texture


PROPS = {
    "ep003-green-vial": ("VialGrip", "VialMouth"),
    "ep016-boxed-ward-disc": ("DiscVfx", "BoxHinge"),
    "bronze-bowl-lamps-ep058": ("LampFlame",),
}
LEVELS = (("LOD0", 72), ("LOD1", 40), ("LOD2", 20))


def prop_material(name, color, metallic, roughness, motif):
    axis = np.linspace(0, 1, 384)
    u, v = np.meshgrid(axis, axis)
    grain = (.52 * np.sin(83 * u + 12 * np.sin(29 * v))
             + .27 * np.sin(191 * v + 113 * u) + .21 * np.cos(337 * u - 107 * v))
    if motif == "vial":
        knot = np.abs(np.sin(8 * np.pi * u + 1.7 * np.sin(4 * np.pi * v)))
        engrave = np.exp(-16 * knot) * (.68 + .32 * np.cos(12 * np.pi * v))
    elif motif == "disc":
        radius = np.hypot(u - 0.5, v - 0.5)
        angle = np.arctan2(v - 0.5, u - 0.5)
        ring = np.max([np.exp(-((radius - limit) / 0.0045) ** 2) for limit in (.08, .16, .24, .34, .43)], axis=0)
        dividers = np.maximum(0, np.cos(24 * angle)) ** 19
        engrave = np.maximum(ring, dividers * (radius > .16) * (radius < .42) * .6)
    elif motif == "lamp":
        knot = np.abs(np.sin(12 * np.pi * u + 2.1 * np.sin(8 * np.pi * v)))
        bead = (np.maximum(0, np.cos(22 * np.pi * v)) ** 12) * (0.45 + 0.55 * np.cos(96 * np.pi * u) ** 2)
        engrave = np.maximum(np.exp(-11 * knot) * .8, bead)
    else:
        engrave = np.maximum(0, np.sin(133 * v + 2.8 * np.sin(8 * u))) ** 15

    height = .018 * grain - .032 * engrave
    dy, dx = np.gradient(height)
    normals = np.stack((-dx * 34, -dy * 34, np.ones_like(u)), axis=-1)
    normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
    normals = normals * .5 + .5
    shading = .92 + .12 * grain - .31 * engrave
    albedo = np.clip(shading[..., None] * np.asarray(color), 0, 1)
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


def lathe(name, profile, segments, material, *, angle_uv=True):
    """从底部沿外壁到顶部或内壁底面。首尾以圆盘闭合。"""
    vertices = [
        (radius * math.cos(angle * math.tau / segments), radius * math.sin(angle * math.tau / segments), height)
        for radius, height in profile for angle in range(segments)
    ]
    faces = []
    uvs = []
    for ring in range(len(profile) - 1):
        for index in range(segments):
            following = (index + 1) % segments
            faces.append((ring * segments + index, ring * segments + following,
                          (ring + 1) * segments + following, (ring + 1) * segments + index))
            u, next_u = index / segments, (index + 1) / segments
            v, next_v = ring / (len(profile) - 1), (ring + 1) / (len(profile) - 1)
            uvs.append(((u, v), (next_u, v), (next_u, next_v), (u, next_v)))

    faces.extend((tuple(reversed(range(segments))), tuple(range(len(vertices) - segments, len(vertices)))))
    for face in faces[-2:]:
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


def make_prop(asset_id, segments):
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
    raise ValueError(f"缺少道具造型规格 {asset_id}")


def export_level(asset_id, segments, target):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = make_prop(asset_id, segments)
    export_meshes(objects, target)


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
    if abs(ground) > 1e-5:
        raise ValueError(f"{path.name} 原点未落在底面")
    anchors = {
        node["name"]: node.get("translation", [0, 0, 0])
        for node in gltf["nodes"] if node.get("name") in PROPS[asset_id] and "mesh" not in node
    }
    if set(anchors) != set(PROPS[asset_id]):
        raise ValueError(f"{path.name} 缺少挂点")
    return {
        "file": path.name, "sha256": file_sha256(path), "anchors_gltf_m": anchors,
        "triangles": sum(entry["source_triangles"] for entry in summaries),
        "closed_meshes": len(summaries), "bounds": bounds,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path, action="append", required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    records = {
        row["asset_id"]: row for catalog in args.catalog
        for row in json.loads(catalog.read_text(encoding="utf-8"))["assets"]
    }
    args.output.mkdir(parents=True, exist_ok=True)
    for asset_id in PROPS:
        record = records[asset_id]
        destination = args.output / asset_id
        destination.mkdir(parents=True, exist_ok=True)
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
        (destination / "asset_report.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        print(f"{asset_id} {counts} {levels[0]['anchors_gltf_m']}", flush=True)


if __name__ == "__main__":
    main()
