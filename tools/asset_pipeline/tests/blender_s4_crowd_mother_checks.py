"""Blender 内检查写实群演母型及其三档变体。"""

import argparse
import json
from pathlib import Path
import sys

import bpy


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from tools.asset_pipeline.blender_qc import glb_document, load_glb
from tools.asset_pipeline.blender_s4_crowd_mothers import (
    audit_male_cloth_regions,
    bake_profile_scale,
    enforce_skin_influence_limit,
    _tint_female_materials,
)
from tools.asset_pipeline.blender_rig import HUMAN_BONES
from tools.asset_pipeline.s4_crowd_catalog import FACTIONS, PROFILES, RECIPES
from tools.asset_pipeline.s4_crowd_mothers import (
    LEVELS,
    appearance_for_recipe,
    sample_recipes,
    source_levels,
    verify_source_levels,
)


CROWD_ROOT = ROOT / "assets/production/s4_common_kit/crowd"
REQUIRED_BONES = set(HUMAN_BONES) | {"Left_Toes", "Right_Toes"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_recipe_contract():
    samples = sample_recipes()
    require(len(RECIPES) == 120 and len({recipe.key for recipe in RECIPES}) == 120,
            "120 个既有群演配方键发生变化")
    require(len(samples) == 10 and len({recipe.key for recipe in samples}) == 10,
            "样本必须覆盖十个男女门派配方")
    require({recipe.faction for recipe in samples} == set(FACTIONS),
            "样本没有覆盖五个门派")
    require({recipe.profile for recipe in samples} == set(PROFILES),
            "样本没有覆盖四种身形")
    require({recipe.profile.startswith("man-") for recipe in samples} == {True, False},
            "样本没有覆盖男女母型")


def check_source_contract():
    handoff = verify_source_levels(CROWD_ROOT)
    require(handoff["count"] == 6 and set(handoff["mothers"]) == {"male", "female"},
            "男女母型源文件回执必须覆盖六个档位")
    male_source = handoff["mothers"]["male"]["levels"][0]
    load_glb(CROWD_ROOT / male_source["file"])
    mesh = next(obj for obj in bpy.context.scene.objects if obj.type == "MESH")
    audit = audit_male_cloth_regions(mesh)
    require(audit["clothFaceCount"] > 0, "男母型没有可安全染色的衣料面")
    require(audit["protectedFaceCount"] == 0,
            "男母型衣料区域触及脸、头发、手、靴或鞋尖")


def check_skin_influence_budget():
    source = source_levels(CROWD_ROOT, "male")[1]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    load_glb(source)
    armature = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    bone_names = {bone.name for bone in armature.data.bones}
    enforce_skin_influence_limit(meshes, bone_names, 4)

    for mesh in meshes:
        groups = {group.index: group.name for group in mesh.vertex_groups
                  if group.name in bone_names}
        for vertex in mesh.data.vertices:
            weights = [weight.weight for weight in vertex.groups
                       if weight.group in groups and weight.weight > 0.00001]
            require(len(weights) <= 4, f"{source.name} 顶点保留超过四根骨骼权重")
            require(not weights or abs(sum(weights) - 1.0) <= 0.002,
                    f"{source.name} 限制权重后没有重新归一化")


def check_female_material_protection():
    recipe = next(recipe for recipe in sample_recipes()
                  if not recipe.profile.startswith("man-"))
    source = source_levels(CROWD_ROOT, "female")[0]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    load_glb(source)
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    protected_suffixes = ("_skin", "_head", "_eye", "_iris", "_hair", "_boots", "_pants")
    protected_slots = {
        (mesh.name, index): slot.material.as_pointer()
        for mesh in meshes
        for index, slot in enumerate(mesh.material_slots)
        if slot.material and slot.material.name.casefold().endswith(protected_suffixes)
    }
    require(protected_slots, "女性母型没有找到需要保护的肤色、五官、头发或靴裤材质")

    _tint_female_materials(meshes, recipe, appearance_for_recipe(recipe))

    mesh_by_name = {mesh.name: mesh for mesh in meshes}
    for (mesh_name, index), material_pointer in protected_slots.items():
        material = mesh_by_name[mesh_name].material_slots[index].material
        require(material and material.as_pointer() == material_pointer,
                f"{mesh_name} 的受保护材质区域被门派布色改写")


def check_profile_bake():
    for mother in ("male", "female"):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        load_glb(source_levels(CROWD_ROOT, mother)[0])
        armature = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
        meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
        armature.scale = (1.20, 1.31, 1.06)
        bpy.context.view_layer.update()
        points = {mesh.name: [mesh.matrix_world @ v.co for v in mesh.data.vertices] for mesh in meshes}
        joints = {bone.name: armature.matrix_world @ bone.head_local for bone in armature.data.bones}

        bake_profile_scale(armature, meshes)

        require(tuple(armature.scale) == (1, 1, 1), f"{mother} 骨架仍带运行时缩放")
        for bone in armature.data.bones:
            require((armature.matrix_world @ bone.head_local - joints[bone.name]).length < .00001,
                    f"{mother} {bone.name} 烘焙后偏离原关节位置")
        for mesh in meshes:
            require(all((mesh.matrix_world @ v.co - original).length < .00001
                        for v, original in zip(mesh.data.vertices, points[mesh.name])),
                    f"{mother} {mesh.name} 的静态体形在烘焙后发生变化")


def check_glb(path, level, variant):
    doc = glb_document(path)
    require(len(doc.get("skins", [])) == 1, f"{path.name} 必须保留一套蒙皮")
    require(len(doc.get("images", [])) >= 3, f"{path.name} 缺少 PBR 贴图")
    nodes = {node.get("name") for node in doc.get("nodes", [])}
    require(REQUIRED_BONES <= nodes, f"{path.name} 缺少人形骨骼：{sorted(REQUIRED_BONES - nodes)}")

    material_slots = set()
    for mesh in doc.get("meshes", []):
        for primitive in mesh.get("primitives", []):
            attributes = primitive.get("attributes", {})
            require({"JOINTS_0", "WEIGHTS_0", "TEXCOORD_0"} <= attributes.keys(),
                    f"{path.name} 的网格缺蒙皮或 UV")
            material_index = primitive.get("material")
            require(type(material_index) is int, f"{path.name} 缺少材质")
            material_slots.add(material_index)
            material = doc["materials"][material_index]
            pbr = material.get("pbrMetallicRoughness", {})
            require("baseColorTexture" in pbr and "metallicRoughnessTexture" in pbr
                    and "normalTexture" in material, f"{path.name} 缺少完整 PBR 通道")
    require(material_slots, f"{path.name} 没有可渲染网格")
    if variant["recipe"]["accessory"] in {"satchel", "talisman"}:
        material_names = {doc["materials"][index]["name"] for index in material_slots}
        require({"Waist Jade Pendant", "Waist Pendant Cord"} <= material_names,
                f"{path.name} 的旧方盒未换成带系绳的玉佩")

    level_index = int(level[-1])
    row = variant["levels"][level_index]
    require(row["skin_count"] == 1 and row["textures"] >= 3 and row["topology_ok"]
            and row["unweighted"] == 0 and row["max_influences"] <= 4,
            f"{path.name} 的 Blender 机检未通过")
    require(all(row["toe_weights"].get(bone, 0) > 0 for bone in ("Left_Toes", "Right_Toes")),
            f"{path.name} 缺少左右鞋尖权重")
    require(row["triangles"] > 0, f"{path.name} 没有三角面")


def check_output(output, expected_count):
    report_path = output / "crowd-report.json"
    require(report_path.is_file(), "缺少 Blender 群演交接报告")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    mother_inputs = verify_source_levels(CROWD_ROOT)
    require(report.get("mother_inputs") == mother_inputs, "群演交接与当前男女母型输入不符")
    variants = report.get("variants", [])
    require(report.get("count") == expected_count == len(variants),
            f"报告应含 {expected_count} 套配方")
    require(report.get("cost_points") == 0, "本地母型变体不能记录 Tripo 点数")

    recipes = sample_recipes() if expected_count == 10 else RECIPES
    expected_keys = {recipe.key for recipe in recipes}
    by_key = {variant["recipe"]["key"]: variant for variant in variants}
    require(len(by_key) == len(variants) and by_key.keys() == expected_keys,
            "样本或全库配方键缺漏、重复或越界")

    all_hashes = set()
    for recipe in recipes:
        variant = by_key[recipe.key]
        require(variant["mother"] == ("male" if recipe.profile.startswith("man-") else "female"),
                f"{recipe.key} 映射到了错误母型")
        require(variant["appearance"]["hair"] == recipe.hair
                and variant["appearance"]["accessory"] == recipe.accessory,
                f"{recipe.key} 的发式或饰物参数丢失")
        if variant["mother"] == "male":
            audit = variant["material_audit"]
            require(audit["clothFaceCount"] > 0 and audit["protectedFaceCount"] == 0,
                    f"{recipe.key} 的男母型衣料材质区域不安全")
        levels = variant.get("levels", [])
        require(len(levels) == 3, f"{recipe.key} 缺少三档")
        triangles = []
        sources = mother_inputs["mothers"][variant["mother"]]["levels"]
        for lod, row, source in zip(LEVELS, levels, sources):
            require(row["file"] == f"variants/{recipe.key}/{lod}.glb",
                    f"{recipe.key} 的档位路径不规范")
            require(row.get("sourceSha256") == source["sha256"],
                    f"{recipe.key} {lod} 未使用当前母型")
            path = output / row["file"]
            require(path.is_file(), f"{recipe.key} 缺少 {lod} 模型")
            require(row["sha256"] == __import__("hashlib").sha256(path.read_bytes()).hexdigest(),
                    f"{recipe.key} {lod} 的报告哈希不匹配")
            all_hashes.add(row["sha256"])
            triangles.append(row["triangles"])
            check_glb(path, lod, variant)
        require(triangles[0] > triangles[1] > triangles[2],
                f"{recipe.key} 三档没有递减：{triangles}")
    require(len(all_hashes) == expected_count * 3, "存在重复三档模型或未生成独立变体")
    if expected_count == 10:
        require((output / "crowd-preview.png").is_file(), "缺少男女十样本预览图")


def main():
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--samples", type=Path)
    group.add_argument("--full", type=Path)
    args = parser.parse_args(arguments)

    if args.samples:
        check_output(args.samples.resolve(), 10)
        print("写实群演十样本 Blender 检查通过")
        return
    if args.full:
        check_output(args.full.resolve(), 120)
        print("写实群演全库 Blender 检查通过")
        return

    check_recipe_contract()
    check_source_contract()
    check_skin_influence_budget()
    check_female_material_protection()
    check_profile_bake()
    print("写实群演配方和母型输入合同检查通过")


if __name__ == "__main__":
    main()
