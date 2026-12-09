"""从已验收的男女 PBR 母型生成可复跑的群演三档变体。"""

import argparse
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path

import bpy
import numpy as np
from mathutils import Quaternion, Vector

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.asset_pipeline.blender_qc import file_sha256, glb_document, load_glb, object_mesh_report, pbr_check
from tools.asset_pipeline.blender_rig import HUMAN_BONES
from tools.asset_pipeline.blender_s4_props import furnace_strut, lathe, prop_material
from tools.asset_pipeline.s4_crowd_catalog import FACTIONS, FACES, HAIR, PROFILES, RECIPES
from tools.asset_pipeline.s4_crowd_mothers import (
    LEVELS, appearance_for_recipe, mother_for_recipe, sample_recipes, source_levels, verify_source_levels,
)


SOURCE_PROFILES = {
    "male": {"height": 1.75, "shoulder": 0.175, "waist": 0.120},
    "female": {"height": 1.64, "shoulder": 0.140, "waist": 0.102},
}

PROTECTED_MALE_REGIONS = {
    "Head", "Neck", "Left_Hand", "Right_Hand", "Left_Foot", "Right_Foot",
    "Left_Toes", "Right_Toes",
}


def _vertex_group_weights(obj, vertex):
    names = {group.index: group.name for group in obj.vertex_groups}
    return {names[item.group]: item.weight for item in vertex.groups if item.group in names}


def audit_male_cloth_regions(mesh):
    """找出可染色衣料面，并排除脸、头发、手、靴和鞋尖权重区域。"""
    if mesh.type != "MESH":
        raise ValueError("男母型衣料分区输入必须为网格")
    names = {group.index: group.name for group in mesh.vertex_groups}
    if not PROTECTED_MALE_REGIONS <= set(names.values()):
        raise ValueError("男母型缺少衣料分区所需的脸部或肢端骨骼权重")

    selected = []
    candidate_count = 0
    excluded_count = 0
    for polygon in mesh.data.polygons:
        center_z = sum(mesh.data.vertices[index].co.z for index in polygon.vertices) / len(polygon.vertices)
        if not 0.94 <= center_z <= 1.43:
            continue
        candidate_count += 1
        protected_weight = max(
            (_vertex_group_weights(mesh, mesh.data.vertices[index]).get(name, 0.0)
             for index in polygon.vertices for name in PROTECTED_MALE_REGIONS),
            default=0.0,
        )
        if protected_weight > 0.015:
            excluded_count += 1
            continue
        selected.append(polygon.index)

    if not selected:
        raise ValueError("男母型无法可靠分出衣料面，拒绝导出染色变体")
    return {
        "faces": selected,
        "clothFaceCount": len(selected),
        "candidateFaceCount": candidate_count,
        "excludedProtectedFaceCount": excluded_count,
        "protectedFaceCount": 0,
    }


def _recolor_image(image, color, label):
    width, height = image.size
    if width <= 0 or height <= 0 or len(image.pixels) != width * height * 4:
        raise ValueError(f"{label} 颜色贴图不可读")

    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    rgba = pixels.reshape(height, width, 4)
    rgb = rgba[:, :, :3]
    luminance = rgb[:, :, 0] * 0.2126 + rgb[:, :, 1] * 0.7152 + rgb[:, :, 2] * 0.0722
    visible = (rgba[:, :, 3] > 0.01) & (luminance > 0.025)
    if not np.any(visible):
        raise ValueError(f"{label} 颜色贴图没有可用纹理像素")

    reference = float(np.percentile(luminance[visible], 72))
    if reference <= 0:
        raise ValueError(f"{label} 颜色贴图缺少有效亮度")
    fabric_detail = np.clip(luminance / reference, 0.28, 1.12)
    target = np.asarray(color, dtype=np.float32)
    result = image.copy()
    result.name = f"{label} Color"
    rgba[:, :, :3] = np.clip(target[None, None, :] * fabric_detail[:, :, None], 0.0, 1.0)
    result.pixels.foreach_set(rgba.reshape(-1))
    result.update()
    result.pack()
    return result


def _recolor_material(material, color, label):
    result = material.copy()
    result.name = label
    color_nodes = []
    for node in result.node_tree.nodes:
        if node.type != "TEX_IMAGE" or node.image is None:
            continue
        name = node.image.name.casefold()
        if any(token in name for token in ("basecolor", "albedo", "color")):
            color_nodes.append(node)

    if not color_nodes:
        raise ValueError(f"{material.name} 缺少可安全换色的底色贴图")
    for node in color_nodes:
        node.image = _recolor_image(node.image, color, f"{label}-{node.image.name}")
    return result


def _adjust_head_and_hair(meshes, appearance, mother):
    source_height = SOURCE_PROFILES[mother]["height"]
    head_factor = appearance["body"]["head"]
    face_factors = {
        "oval": (1.00, 1.00),
        "square": (1.075, 0.985),
        "long": (0.945, 1.055),
    }
    face_width, face_height = face_factors[appearance["face"]]
    head_center = source_height * 0.895

    for mesh in meshes:
        group_indices = {group.name: group.index for group in mesh.vertex_groups}
        head_index = group_indices.get("Head")
        hair_tail_index = group_indices.get("HairTail")
        for vertex in mesh.data.vertices:
            weights = _vertex_group_weights(mesh, vertex)
            head_weight = weights.get("Head", 0.0)
            if head_weight >= 0.45 and vertex.co.z >= source_height * 0.82:
                lower_face = vertex.co.z <= source_height * 0.93
                width = head_factor * (face_width if lower_face else 1.0)
                height = head_factor * face_height
                vertex.co.x *= width
                vertex.co.y *= head_factor
                vertex.co.z = head_center + (vertex.co.z - head_center) * height

            tail_weight = weights.get("HairTail", 0.0)
            if hair_tail_index is not None and tail_weight > 0.20:
                hair_length = {"topknot": 0.78, "crown": 0.88, "pony": 1.14}[appearance["hair"]]
                tail_anchor = source_height * 0.84
                vertex.co.z = tail_anchor + (vertex.co.z - tail_anchor) * hair_length
                vertex.co.y = 0.02 + (vertex.co.y - 0.02) * hair_length
            elif head_index is not None and head_weight > 0.60 and vertex.co.z > source_height * 0.945:
                top_scale = {"topknot": 1.025, "crown": 0.94, "pony": 1.09}[appearance["hair"]]
                top_anchor = source_height * 0.935
                vertex.co.z = top_anchor + (vertex.co.z - top_anchor) * top_scale


def _bind_accessory(obj, armature, bone):
    group = obj.vertex_groups.new(name=bone)
    group.add([vertex.index for vertex in obj.data.vertices], 1.0, "REPLACE")
    obj.parent = armature
    bpy.context.view_layer.update()
    obj.matrix_parent_inverse = armature.matrix_world.inverted()
    modifier = obj.modifiers.new("Armature", "ARMATURE")
    modifier.object = armature


def _make_waist_pendant(base_mesh, x, belt_height, accessory, lod):
    radius = .031 if accessory == "satchel" else .023
    jade = prop_material("Waist Jade Pendant", (.18, .36, .25), .02, .39, "stone")
    cord = prop_material("Waist Pendant Cord", (.14, .093, .045), .0, .82, "flag_cloth")
    vertices = [base_mesh.matrix_world @ vertex.co for vertex in base_mesh.data.vertices]
    belt = [point for point in vertices
            if abs(point.x - x) < .030 and abs(point.z - belt_height) < .028]
    if not belt:
        raise ValueError(f"{base_mesh.name} 没有可定位的腰带挂点")
    y = min(point.y for point in belt)
    center_z = belt_height - radius - .027
    pendant = lathe("Waist Jade Pendant", [
        (radius, -.0018), (radius, .0018), (.93 * radius, .0035),
        (.29 * radius, .0035), (.22 * radius, .0019), (.22 * radius, -.0019),
        (.29 * radius, -.0035), (.93 * radius, -.0035),
    ], (20, 14, 10)[lod], jade, angle_uv=False, annular=True)
    pendant.location = (x, y - .018, center_z)
    pendant.rotation_euler.x = math.pi / 2
    pendant.scale.y = 1.12
    cord_mesh = furnace_strut("Waist Pendant Cord", [
        (x - .006, y + .005, belt_height + .006),
        (x + .002, y - .012, belt_height - .005),
        (x, y - .022, center_z + radius * 1.12),
        (x, y - .023, center_z + radius * .16),
        (x - .005, y - .013, center_z + radius * .15),
        (x - .005, y - .013, center_z + radius * .45),
    ], [.0028] * 6, (8, 6, 5)[lod], cord)
    return pendant, cord_mesh


def _add_accessory(armature, base_mesh, material, recipe, appearance, lod):
    profile = appearance["body"]
    scale_x = profile["shoulder"] / SOURCE_PROFILES[mother_for_recipe(recipe)]["shoulder"]
    scale_y = profile["waist"] / SOURCE_PROFILES[mother_for_recipe(recipe)]["waist"]
    height = profile["height"]

    if recipe.accessory in {"satchel", "talisman"}:
        x = (.122 if recipe.accessory == "satchel" else -.107) * scale_x
        accessories = _make_waist_pendant(base_mesh, x, .561 * height, recipe.accessory, lod)
        bone = "Hips"
    else:
        accessories = []
        bone = "Chest"
        for index in range(5):
            offset = (index - 2) * 0.024 * scale_x
            bpy.ops.mesh.primitive_uv_sphere_add(segments=(16, 10, 8)[lod], ring_count=(10, 7, 6)[lod],
                radius=1, location=(offset, -0.13 * scale_y, 0.73 * height - abs(index - 2) * 0.012 * height))
            bead = bpy.context.object
            bead.dimensions = (0.018 * scale_x, 0.014 * scale_y, 0.018 * height)
            bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
            bead.data.materials.append(material)
            for polygon in bead.data.polygons:
                polygon.use_smooth = True
            accessories.append(bead)

    for accessory in accessories:
        _bind_accessory(accessory, armature, bone)

    bpy.ops.object.select_all(action="DESELECT")
    base_mesh.select_set(True)
    for accessory in accessories:
        accessory.select_set(True)
    bpy.context.view_layer.objects.active = base_mesh
    bpy.ops.object.join()


def _tint_female_materials(meshes, recipe, appearance):
    faction = FACTIONS[recipe.faction]
    trim_color = tuple(min(1.0, channel * (0.84 if recipe.trim else 1.0)) for channel in faction.trim)
    material_map = {}
    changed = []

    for mesh in meshes:
        for slot in mesh.material_slots:
            material = slot.material
            if material is None:
                raise ValueError(f"{mesh.name} 存在空材质")
            material_role = material.name.casefold().rsplit("_", 1)[-1]
            if material_role == "ochre":
                role, color = "robe", faction.fabric
            elif material_role == "linen":
                role, color = "trim", trim_color
            elif material_role == "sash":
                role, color = "dark", faction.dark_fabric
            else:
                continue

            key = material.as_pointer(), role
            if key not in material_map:
                material_map[key] = _recolor_material(material, color, f"{recipe.key}_{role}")
            slot.material = material_map[key]
            changed.append(role)

    if not changed:
        raise ValueError(f"{recipe.key} 女母型没有可换色的衣料材质")
    return sorted(set(changed))


def _scale_for_profile(armature, appearance, mother):
    profile = appearance["body"]
    source = SOURCE_PROFILES[mother]
    armature.scale = (
        profile["shoulder"] / source["shoulder"],
        profile["waist"] / source["waist"],
        profile["height"] / source["height"],
    )
    bpy.context.view_layer.update()
    return {
        "x": armature.scale.x,
        "y": armature.scale.y,
        "z": armature.scale.z,
    }


def bake_profile_scale(armature, meshes):
    """将身形比例写入绑定骨位置和网格，清除骨架对象的拉伸。"""
    rig_world = armature.matrix_world.copy()
    mesh_worlds = [mesh.matrix_world.copy() for mesh in meshes]
    armature.scale = (1, 1, 1)
    bpy.context.view_layer.update()
    armature.data.transform(armature.matrix_world.inverted() @ rig_world)
    for mesh, previous in zip(meshes, mesh_worlds):
        mesh.data.transform(mesh.matrix_world.inverted() @ previous)
        mesh.data.update()
    bpy.context.view_layer.update()


def enforce_skin_influence_limit(meshes, bone_names, max_influences):
    """保留每个顶点权重最高的骨骼并重新归一化。"""
    if max_influences < 1:
        raise ValueError("每个顶点至少要保留一根骨骼权重")

    for mesh in meshes:
        groups = {group.index: group for group in mesh.vertex_groups
                  if group.name in bone_names}
        for vertex in mesh.data.vertices:
            influences = sorted(
                ((groups[weight.group], weight.weight) for weight in vertex.groups
                 if weight.group in groups and weight.weight > 0.00001),
                key=lambda item: (-item[1], item[0].name),
            )
            retained = influences[:max_influences]
            for group, _ in influences[max_influences:]:
                group.remove([vertex.index])

            total_weight = sum(weight for _, weight in retained)
            if total_weight > 0:
                for group, weight in retained:
                    group.add([vertex.index], weight / total_weight, "REPLACE")


def _audit_model(armature, meshes):
    bone_names = {bone.name for bone in armature.data.bones}
    required = set(HUMAN_BONES) | {"Left_Toes", "Right_Toes"}
    if not required <= bone_names:
        raise ValueError(f"母型缺少人形骨骼：{sorted(required - bone_names)}")

    unweighted = max_influences = triangles = 0
    toe_weights = {"Left_Toes": 0, "Right_Toes": 0}
    topology_ok = True
    bounds = []
    for mesh in meshes:
        groups = {group.index: group.name for group in mesh.vertex_groups if group.name in bone_names}
        for vertex in mesh.data.vertices:
            influences = [weight for weight in vertex.groups
                          if weight.group in groups and weight.weight > 0.00001]
            total = sum(weight.weight for weight in influences)
            unweighted += int(not influences or not math.isclose(total, 1.0, abs_tol=0.002))
            max_influences = max(max_influences, len(influences))
            for weight in influences:
                bone = groups[weight.group]
                if bone in toe_weights:
                    toe_weights[bone] += 1

        report = object_mesh_report(mesh, 0.000001)
        topology_ok &= report["status"] == "PASS" and not report["normalized"]["inward_components"]
        triangles += report["source_triangles"]
        bounds.append(report["world_bounds_xyz"])

    if not topology_ok or unweighted or max_influences > 4 or not all(toe_weights.values()):
        raise ValueError(
            f"群演母型网格未通过拓扑、权重或鞋尖检查：topology={topology_ok}, "
            f"unweighted={unweighted}, max={max_influences}, toes={toe_weights}"
        )
    return {
        "topology_ok": topology_ok,
        "unweighted": unweighted,
        "max_influences": max_influences,
        "toe_weights": toe_weights,
        "triangles": triangles,
        "bounds": bounds,
    }


def _verify_export(path, mesh_report):
    doc = glb_document(path)
    nodes = {node.get("name") for node in doc.get("nodes", [])}
    required = set(HUMAN_BONES) | {"Left_Toes", "Right_Toes"}
    if not required <= nodes:
        raise ValueError(f"{path.name} 缺少 GLB 人形骨骼：{sorted(required - nodes)}")
    if len(doc.get("skins", [])) != 1 or len(doc.get("images", [])) < 3:
        raise ValueError(f"{path.name} 缺少单一蒙皮或实际 PBR 贴图")

    triangle_count = 0
    for mesh in doc.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            attributes = primitive.get("attributes", {})
            if not {"JOINTS_0", "WEIGHTS_0", "TEXCOORD_0"} <= attributes.keys():
                raise ValueError(f"{path.name} 的 GLB 网格缺少蒙皮或 UV")
            material = doc["materials"][primitive["material"]]
            pbr = material.get("pbrMetallicRoughness", {})
            if not ("baseColorTexture" in pbr and "metallicRoughnessTexture" in pbr
                    and "normalTexture" in material):
                raise ValueError(f"{path.name} 的 GLB 材质缺少 PBR 贴图通道")
            if "indices" in primitive:
                triangle_count += doc["accessors"][primitive["indices"]]["count"] // 3
            else:
                triangle_count += doc["accessors"][attributes["POSITION"]]["count"] // 3

    if triangle_count != mesh_report["triangles"]:
        raise ValueError(f"{path.name} 导出前后三角面数不符")
    pbr = pbr_check(path, doc, "production")
    if pbr["status"] != "PASS":
        raise ValueError(f"{path.name} 导出回读的 PBR 验收失败")
    return {
        "sha256": file_sha256(path),
        "skin_count": len(doc["skins"]),
        "textures": len(doc["images"]),
        "mesh_count": len(doc["meshes"]),
        "triangles": triangle_count,
        "pbr": pbr,
    }


def build_variant(recipe, crowd_root, output_root):
    """从对应母型生成指定配方的 LOD0、LOD1、LOD2。"""
    if recipe not in RECIPES:
        raise ValueError(f"未知群演配方：{getattr(recipe, 'key', None)}")
    crowd_root = Path(crowd_root).resolve(strict=True)
    output_root = Path(output_root).resolve()
    if output_root == crowd_root or not output_root.is_relative_to(crowd_root):
        raise ValueError("群演母型变体必须输出到资产目录下的独立暂存目录")
    if output_root == crowd_root / "variants" or output_root.is_relative_to(crowd_root / "variants"):
        raise ValueError("母型暂存输出不能覆盖现有群演正式目录")

    mother = mother_for_recipe(recipe)
    appearance = appearance_for_recipe(recipe)
    source_report = verify_source_levels(crowd_root)
    source_rows = source_report["mothers"][mother]["levels"]
    sources = source_levels(crowd_root, mother)
    destination = output_root / "variants" / recipe.key
    destination.mkdir(parents=True, exist_ok=True)
    levels = []
    material_audit = {"clothFaceCount": 0, "protectedFaceCount": 0}
    material_roles = []

    for lod, source in enumerate(sources):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        load_glb(source)
        armatures = [obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE"]
        meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
        if len(armatures) != 1 or not meshes:
            raise ValueError(f"{recipe.key} {LEVELS[lod]} 母型须有一个骨架和至少一个网格")
        armature = armatures[0]
        base_mesh = next((mesh for mesh in meshes if mesh.name == "S4_Base"), None)
        if base_mesh is None:
            raise ValueError(f"{recipe.key} {LEVELS[lod]} 缺少 S4_Base 主网格")

        _adjust_head_and_hair(meshes, appearance, mother)
        body_scale = _scale_for_profile(armature, appearance, mother)
        faction = FACTIONS[recipe.faction]
        if mother == "male":
            audit = audit_male_cloth_regions(base_mesh)
            original = base_mesh.material_slots[0].material
            cloth_material = _recolor_material(original, faction.fabric, f"{recipe.key}_fabric")
            trim_color = tuple(min(1.0, channel * (0.84 if recipe.trim else 1.0))
                               for channel in faction.trim)
            accessory_material = _recolor_material(original, trim_color, f"{recipe.key}_trim")
            base_mesh.data.materials.append(cloth_material)
            base_mesh.data.materials.append(accessory_material)
            for face_index in audit["faces"]:
                base_mesh.data.polygons[face_index].material_index = len(base_mesh.data.materials) - 2
            material_audit = {key: value for key, value in audit.items() if key != "faces"}
            material_roles = ["fabric", "trim"]
        else:
            material_roles = _tint_female_materials(meshes, recipe, appearance)
            accessory_material = next(
                (slot.material for mesh in meshes for slot in mesh.material_slots
                 if slot.material and recipe.key in slot.material.name and "trim" in slot.material.name),
                None,
            )
            if accessory_material is None:
                accessory_material = next(
                    slot.material for mesh in meshes for slot in mesh.material_slots if slot.material
                )

        _add_accessory(armature, base_mesh, accessory_material, recipe, appearance, lod)
        meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
        bake_profile_scale(armature, meshes)
        bone_names = {bone.name for bone in armature.data.bones}
        enforce_skin_influence_limit(meshes, bone_names, 4)
        mesh_report = _audit_model(armature, meshes)
        output = destination / f"{LEVELS[lod]}.glb"
        bpy.ops.export_scene.gltf(
            filepath=str(output), export_format="GLB", export_animations=False, export_yup=True,
        )
        exported = _verify_export(output, mesh_report)
        levels.append({
            **mesh_report,
            **exported,
            "file": f"variants/{recipe.key}/{LEVELS[lod]}.glb",
            "sourceSha256": source_rows[lod]["sha256"],
        })

    if not levels[0]["triangles"] > levels[1]["triangles"] > levels[2]["triangles"]:
        raise ValueError(f"{recipe.key} 三档面数没有递减")
    return {
        "recipe": asdict(recipe),
        "mother": mother,
        "appearance": appearance,
        "body_scale": body_scale,
        "material_roles": material_roles,
        "material_audit": material_audit,
        "levels": levels,
    }


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _make_render_material(name, color):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1.0)
    material.use_nodes = True
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*color, 1.0)
    shader.inputs["Roughness"].default_value = 0.84
    return material


def create_preview(sample_variants, output_root):
    """渲染十套已导出模型的正、侧、背三视图。"""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    poses = []
    for index, variant in enumerate(sample_variants):
        before = set(bpy.data.objects)
        path = output_root / variant["levels"][0]["file"]
        bpy.ops.import_scene.gltf(filepath=str(path))
        new_objects = set(bpy.data.objects) - before
        armature = next((obj for obj in new_objects if obj.type == "ARMATURE"), None)
        if armature is None:
            raise ValueError(f"{path.name} 预览导入缺少骨架")
        armature.location.x = (index - 4.5) * 1.30
        armature.rotation_mode = "QUATERNION"
        poses.append((armature, armature.rotation_quaternion.copy()))

    ground_mesh = bpy.data.meshes.new("Crowd Preview Ground")
    ground_mesh.from_pydata([(-9, -4, -0.025), (9, -4, -0.025), (9, 4, -0.025), (-9, 4, -0.025)], [], [(0, 1, 2, 3)])
    ground = bpy.data.objects.new("Ground", ground_mesh)
    scene.collection.objects.link(ground)
    ground.data.materials.append(_make_render_material("Ground Matte", (0.15, 0.19, 0.23)))

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 12
    scene.cycles.use_denoising = True
    scene.render.resolution_x = 2600
    scene.render.resolution_y = 940
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "AgX"

    world = bpy.data.worlds.new("Crowd Mother Preview")
    world.use_nodes = True
    world.node_tree.nodes.get("Background").inputs["Color"].default_value = (0.20, 0.24, 0.28, 1)
    world.node_tree.nodes.get("Background").inputs["Strength"].default_value = 0.55
    scene.world = world

    target = Vector((0, 0, 0.88))
    camera = bpy.data.objects.new("Crowd Preview Camera", bpy.data.cameras.new("Crowd Preview Camera"))
    scene.collection.objects.link(camera)
    camera.location = (0, -11, 3.15)
    camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = 13.3
    scene.camera = camera

    for name, location, energy, size in (
        ("Key", (-3.0, -4.5, 5.0), 1800, 5.0),
        ("Fill", (4.0, -1.5, 3.8), 950, 4.5),
        ("Rim", (0.0, 3.5, 4.5), 1500, 4.0),
    ):
        light_data = bpy.data.lights.new(name, "AREA")
        light = bpy.data.objects.new(name, light_data)
        scene.collection.objects.link(light)
        light.location = location
        light.data.energy = energy
        light.data.shape = "DISK"
        light.data.size = size
        light.rotation_euler = (target - light.location).to_track_quat("-Z", "Y").to_euler()

    for name, angle in (("crowd-preview", 0), ("crowd-preview-side", 90), ("crowd-preview-back", 180)):
        orientation = Quaternion((0, 0, 1), math.radians(angle))
        for armature, rest in poses:
            armature.rotation_quaternion = orientation @ rest
        scene.render.filepath = str((output_root / f"{name}.png").resolve())
        bpy.ops.render.render(write_still=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="独立暂存目录，必须位于 crowd 资产目录下")
    parser.add_argument("--crowd-root", type=Path,
                        default=Path("assets/production/s4_common_kit/crowd"))
    parser.add_argument("--samples", action="store_true", help="只生成覆盖五门派与男女的十套样本")
    parser.add_argument("--preview", action="store_true", help="为十套代表样本渲染三视图")
    parser.add_argument("--recipe", choices=[recipe.key for recipe in RECIPES], help="只生成指定配方")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if args.preview and args.recipe:
        parser.error("--preview 需要十套样本或完整库")

    crowd_root = args.crowd_root.resolve(strict=True)
    output_root = args.output.resolve()
    if output_root == crowd_root or not output_root.is_relative_to(crowd_root):
        parser.error("输出目录必须位于群演资产目录下的独立暂存目录")
    if output_root == crowd_root / "variants" or output_root.is_relative_to(crowd_root / "variants"):
        parser.error("输出目录不能覆盖现有群演正式目录")

    mother_inputs = verify_source_levels(crowd_root)
    output_root.mkdir(parents=True, exist_ok=True)
    samples = sample_recipes()
    if args.recipe:
        recipes = [recipe for recipe in RECIPES if recipe.key == args.recipe]
    elif args.samples:
        recipes = samples
    else:
        recipes = list(RECIPES)

    variants = [build_variant(recipe, crowd_root, output_root) for recipe in recipes]
    report = {
        "count": len(variants),
        "cost_points": 0,
        "mother_inputs": mother_inputs,
        "variants": variants,
    }
    _write_json(output_root / "crowd-report.json", report)
    _write_json(output_root / "recipes.json", {
        "cost_points": 0,
        "bodies": {key: asdict(value) for key, value in PROFILES.items()},
        "factions": {key: asdict(value) for key, value in FACTIONS.items()},
        "faces": FACES,
        "hairstyles": list(HAIR),
        "recipes": [asdict(recipe) for recipe in recipes],
    })
    if args.preview:
        by_key = {variant["recipe"]["key"]: variant for variant in variants}
        create_preview([by_key[recipe.key] for recipe in samples], output_root)
    print(json.dumps({"produced": len(variants), "lods": len(LEVELS), "cost_points": 0}, ensure_ascii=False))


if __name__ == "__main__":
    main()
