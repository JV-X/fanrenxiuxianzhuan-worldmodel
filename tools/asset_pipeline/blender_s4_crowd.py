"""生成 S4 B 级人形换装、三级 GLB、样本质检与展示。"""

import argparse
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, glb_document, load_glb, object_mesh_report, pbr_check
from blender_rig import (
    HUMAN_BONES, MAX_DISTORTED_EDGE_FRACTION, human_poses, measure_deformation, mesh_snapshot,
    reset_pose, rotate_bone,
)
from blender_s4_crowd_geometry import Parts, accessory_pieces, body_pieces, face_pieces, make_rig, robe_pieces
from blender_s4_fracture import image_texture
from s4_crowd_catalog import ACCESSORIES, FACES, FACTIONS, HAIR, PROFILES, RECIPES


def texture_set(kind, seed):
    stamp = f"S4 {kind} {seed}"
    existing = tuple(bpy.data.images.get(f"{stamp} {suffix}") for suffix in ("Color", "Normal", "MetalRough"))
    if all(existing):
        return existing
    coord = np.linspace(0.0, 1.0, 64, endpoint=False)
    x, y = np.meshgrid(coord, coord)
    rng = np.random.default_rng(seed + 6221)
    grain = rng.normal(0, 0.021, x.shape)
    if kind == "cloth":
        thread = 0.03 * np.cos(math.tau * x * 22) + 0.035 * np.cos(math.tau * y * 20)
        patina = 0.035 * np.sin(math.tau * 3 * x) * np.sin(math.tau * 4 * y)
        relief = grain + thread
        albedo = 0.88 + relief + patina
        metallic, roughness = 0.0, 0.79
    elif kind == "skin":
        freckles = ((grain > .034) * .070 + .023 * np.cos(61 * x + 77 * y)) * ((y < .64) & (y > .22))
        relief = grain * .12
        albedo = 0.96 - freckles + grain * .3
        metallic, roughness = 0.0, 0.68
    elif kind == "metal":
        relief = grain * .15
        albedo = .89 + grain + .04 * np.cos(90 * x)
        metallic, roughness = 0.54, 0.49
    else:
        relief = grain * .26 + .018 * np.sin(49 * x)
        albedo = .88 + relief
        metallic, roughness = 0.02, 0.63
    ones = np.ones_like(x)
    albedo = np.dstack((albedo, albedo, albedo, ones))
    dy, dx = np.gradient(relief)
    normal = np.dstack((-dx, -dy, ones))
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    normal = np.dstack((normal * .5 + .5, ones))
    mr = np.dstack((ones, roughness + grain * .30, ones * metallic, ones))
    return tuple(
        image_texture(f"{stamp} {suffix}", texture, linear=linear)
        for suffix, texture, linear in (("Color", albedo, False), ("Normal", normal, True), ("MetalRough", mr, True))
    )


def material(label, rgb, kind, seed=0):
    mat = bpy.data.materials.new(label)
    mat.use_nodes = True
    tree = mat.node_tree
    surface = tree.nodes.get("Principled BSDF")
    mat.diffuse_color = (*rgb, 1)
    color, normal, metal_rough = texture_set(kind, seed)

    def tex(image):
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        return node.outputs["Color"]

    mixed = tree.nodes.new("ShaderNodeMix")
    mixed.data_type = "RGBA"
    mixed.blend_type = "MULTIPLY"
    inputs = {socket.identifier: socket for socket in mixed.inputs}
    inputs["Factor_Float"].default_value = 1
    inputs["B_Color"].default_value = (*rgb, 1)
    tree.links.new(tex(color), inputs["A_Color"])
    tree.links.new(next(socket for socket in mixed.outputs if socket.type == "RGBA"), surface.inputs["Base Color"])
    normal_map = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(tex(normal), normal_map.inputs["Color"])
    tree.links.new(normal_map.outputs["Normal"], surface.inputs["Normal"])
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(tex(metal_rough), separate.inputs["Color"])
    tree.links.new(separate.outputs["Green"], surface.inputs["Roughness"])
    tree.links.new(separate.outputs["Blue"], surface.inputs["Metallic"])
    return mat


def materials_for(recipe, faction, appearance):
    seed = list(FACES).index(recipe.face) + 1
    trim = faction.trim if not recipe.trim else tuple(c * .66 + .11 for c in faction.trim)
    skin = appearance["tone"]
    palette = {
        "inner": ((.157, .134, .094), "cloth", 0),
        "boots": ((.050, .035, .029), "leather", 0),
        "skin": (skin, "skin", seed),
        "lips": ((skin[0] * .66, skin[1] * .46, skin[2] * .54), "skin", seed),
        "eyes": ((.59, .54, .47), "skin", 0),
        "brows": ((.055, .028, .018), "leather", 0),
        "hair": ((.046 + seed * .009, .028 + seed * .004, .021), "leather", 0),
        "robe": (faction.fabric, "cloth", 0),
        "dark": (faction.dark_fabric, "cloth", 0),
        "trim": (trim, "cloth", 1),
        "leather": ((.182, .084, .034), "leather", 0),
        "metal": (faction.trim, "metal", 0),
        "jade": ((.13, .35, .22), "metal", 0),
    }
    return {key: material(f"{recipe.faction}_{key}", value, kind, idx) for key, (value, kind, idx) in palette.items()}


def assemble(recipe, lod):
    profile, faction, appearance = PROFILES[recipe.profile], FACTIONS[recipe.faction], FACES[recipe.face]
    rig = make_rig(profile)
    materials = materials_for(recipe, faction, appearance)
    modules = (
        ("Base", lambda part: body_pieces(part, profile)),
        ("HeadAndHair", lambda part: face_pieces(part, profile, appearance, recipe.hair)),
        ("SectRobe", lambda part: robe_pieces(part, profile, faction, recipe.trim, recipe.faction)),
        ("Accessories", lambda part: accessory_pieces(part, profile, recipe.accessory)),
    )
    meshes = []
    for suffix, make in modules:
        parts = Parts(rig, materials, lod)
        make(parts)
        meshes.append(parts.finish(f"S4_{suffix}"))
    return rig, meshes


def audit_mesh(rig, meshes):
    toe_weights = {f"{side}_Toes": 0 for side in ("Left", "Right")}
    unweighted = triangles = maximum = 0
    bounds = []
    topology_ok = True
    for mesh in meshes:
        names = {group.index: group.name for group in mesh.vertex_groups if group.name in rig.data.bones}
        for vertex in mesh.data.vertices:
            weights = [weight for weight in vertex.groups if weight.group in names and weight.weight > 0]
            unweighted += int(not weights or not math.isclose(sum(weight.weight for weight in weights), 1, abs_tol=1e-5))
            maximum = max(maximum, len(weights))
            for weight in weights:
                name = names[weight.group]
                if name in toe_weights:
                    toe_weights[name] += 1
        report = object_mesh_report(mesh, 0)
        topology_ok &= report["status"] == "PASS" and not report["normalized"]["inward_components"]
        bounds.append(report["world_bounds_xyz"])
        triangles += report["source_triangles"]
    bottom = min(bound["min"][2] for bound in bounds)
    return {
        "unweighted": unweighted, "max_influences": maximum, "topology_ok": topology_ok, "toe_weights": toe_weights,
        "triangles": triangles, "ground_z": round(bottom, 6),
        "height_m": round(max(bound["max"][2] for bound in bounds) - bottom, 6),
    }


def pose_quality(rig, meshes):
    reference = {mesh.name: mesh_snapshot(mesh) for mesh in meshes}
    report = {}
    for pose, rotations in human_poses(rig, {}, []).items():
        for name, axis, degrees in rotations:
            # S0 针对 A 姿设计的抬手旋量，要扣掉从 T 姿到 A 姿的初始差。
            if pose == "arms-raised" and name.endswith("_UpperArm"):
                degrees -= math.copysign(38, degrees)
            rotate_bone(rig, name, axis, degrees)
        bpy.context.view_layer.update()
        rows = {mesh.name: measure_deformation(reference[mesh.name], mesh_snapshot(mesh)) for mesh in meshes}
        report[pose] = {"rows": rows, "edge_gate": all(
            not row["split_seam_vertices"] and
            max(row["edge_stretch_over_1_5"], row["edge_compression_under_0_5"]) <=
            MAX_DISTORTED_EDGE_FRACTION * row["measured_edges"] for row in rows.values()
        )}
        reset_pose(rig)
    return report


def require_valid(report):
    if not report["topology_ok"] or report["unweighted"] or report["max_influences"] > 4:
        raise ValueError(f"群演网格未通过闭合/权重验证：{report}")
    if not all(report["toe_weights"].values()) or abs(report["ground_z"]) > 0.006:
        raise ValueError(f"群演脚趾权重与鞋底基准不合格：{report}")


def verify_glb(path):
    doc = glb_document(path)
    nodes = {node.get("name") for node in doc["nodes"]}
    required = {*HUMAN_BONES, "Left_Toes", "Right_Toes"}
    if not required <= nodes:
        raise ValueError(f"{path.name} 缺骨骼 {sorted(required - nodes)}")
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            attrs = primitive["attributes"]
            mat = doc["materials"][primitive["material"]]
            pbr = mat["pbrMetallicRoughness"]
            if not {"JOINTS_0", "WEIGHTS_0", "TEXCOORD_0"} <= attrs.keys() or not (
                "baseColorTexture" in pbr and "normalTexture" in mat and "metallicRoughnessTexture" in pbr
            ):
                raise ValueError(f"网格缺蒙皮或三贴图：{path.name} / {mesh['name']}")
    if len(doc.get("skins", [])) != 1 or len(doc.get("images", [])) < 3:
        raise ValueError(f"{path.name} 缺单一蒙皮或实际贴图")
    return {"sha256": file_sha256(path), "skin_count": len(doc["skins"]), "textures": len(doc["images"])}


def compile_recipe(recipe, output, sample):
    destination = output / "variants" / recipe.key
    destination.mkdir(parents=True, exist_ok=True)
    levels = []
    angles = None
    for lod in range(3):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, meshes = assemble(recipe, lod)
        report = audit_mesh(rig, meshes)
        require_valid(report)
        if sample and lod == 0:
            angles = pose_quality(rig, meshes)
            failed_poses = [name for name, row in angles.items() if not row["edge_gate"]]
            if failed_poses:
                raise ValueError(f"{recipe.key} 蒙皮姿态未通过边长阈值：{', '.join(failed_poses)}")
        path = destination / f"LOD{lod}.glb"
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", export_animations=False, export_yup=True)
        exported = verify_glb(path)
        if sample:
            load_glb(path)
            pbr = pbr_check(path, glb_document(path), "production")
            if pbr["status"] != "PASS":
                raise ValueError(f"{path.name} 的样本贴图回读失败")
        levels.append({**report, **exported, "file": str(path.relative_to(output))})
    counts = [row["triangles"] for row in levels]
    if not counts[0] > counts[1] > counts[2]:
        raise ValueError(f"{recipe.key} 细节层级未减面：{counts}")
    return {"recipe": asdict(recipe), "levels": levels, "pose_check": angles}


def create_preview(sample_recipes, output):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    for index, recipe in enumerate(sample_recipes):
        rig, _ = assemble(recipe, 0)
        reset_pose(rig)
        rotate_bone(rig, "Left_UpperArm", (0, 1, 0), 72)
        rotate_bone(rig, "Right_UpperArm", (0, 1, 0), -72)
        rotate_bone(rig, "Left_LowerArm", (0, 0, 1), -15)
        rotate_bone(rig, "Right_LowerArm", (0, 0, 1), 13)
        rig.location = (index * .85 - (len(sample_recipes) - 1) * .425, 0, 0)
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 20
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 1640
    scene.render.resolution_y = 770
    scene.render.resolution_percentage = 100
    scene.world = bpy.data.worlds.new("Studio")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes.get("Background").inputs[0].default_value = (.21, .24, .28, 1)
    scene.world.node_tree.nodes.get("Background").inputs[1].default_value = .46
    eye = Vector((.08, 0, .93))
    for name, pos, energy, size in (
        ("Key", (-2.2, -4.5, 4.1), 530, 4.4),
        ("Fill", (2.5, -2.2, 3.0), 270, 3.8),
        ("Rim", (0, 2.0, 3.2), 620, 4.1),
    ):
        light = bpy.data.objects.new(name, bpy.data.lights.new(name, "AREA"))
        scene.collection.objects.link(light)
        light.location = pos
        light.data.energy = energy
        light.data.size = size
        light.rotation_euler = (eye - light.location).to_track_quat("-Z", "Y").to_euler()
    camera = bpy.data.objects.new("Crowd Camera", bpy.data.cameras.new("Crowd Camera"))
    scene.collection.objects.link(camera)
    camera.location = (0.8, -7.2, 1.67)
    camera.rotation_euler = (eye - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = max(4.6, len(sample_recipes) * .9)
    scene.camera = camera
    scene.render.filepath = str(output / "crowd-preview.png")
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "crowd-preview.blend"))
    bpy.ops.render.render(write_still=True)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sample_picks():
    profiles = tuple(PROFILES)
    return [next(recipe for recipe in RECIPES if recipe.faction == faction and recipe.profile == profiles[idx % 4]
                 and recipe.face == tuple(FACES)[idx % 3] and recipe.trim == idx % 2)
            for idx, faction in enumerate(FACTIONS)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--samples", action="store_true", help="只跑五个门派质检样本")
    parser.add_argument("--preview", action="store_true", help="生成五门派在同一场景中的 CPU 渲染")
    parser.add_argument("--recipe", choices=[recipe.key for recipe in RECIPES], help="只刷新指定配方")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    samples = sample_picks()
    if args.recipe:
        planned = [recipe for recipe in RECIPES if recipe.key == args.recipe]
    else:
        planned = samples if args.samples else RECIPES
    report = [compile_recipe(recipe, output, args.samples or bool(args.recipe) or recipe in samples) for recipe in planned]
    write_json(output / "recipes.json", {
        "cost_points": 0,
        "bodies": {key: asdict(value) for key, value in PROFILES.items()},
        "factions": {key: asdict(value) for key, value in FACTIONS.items()},
        "faces": FACES, "hairstyles": list(HAIR), "accessories": list(ACCESSORIES),
        "recipes": [asdict(recipe) for recipe in RECIPES],
    })
    suffix = f"-{args.recipe}" if args.recipe else "-samples" if args.samples else ""
    write_json(output / f"crowd-report{suffix}.json", {"count": len(report), "variants": report})
    if args.preview:
        create_preview(samples, output)
    print(json.dumps({"produced": len(report), "lods": 3}, ensure_ascii=False))


if __name__ == "__main__":
    main()
