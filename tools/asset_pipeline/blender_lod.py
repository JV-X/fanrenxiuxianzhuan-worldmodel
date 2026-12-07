"""导出 Blender 验收通过的 GLB，并重读三个层级以检查交付文件。"""

import os
import tempfile
from pathlib import Path

import bmesh
import bpy

from blender_qc import (
    TOPOLOGY_ERRORS, file_sha256, glb_document, load_glb, object_mesh_report, pbr_check,
    placement_checks,
)


LOD_RATIOS = {"LOD0": 1.0, "LOD1": 0.5, "LOD2": 0.2}


class LODExportError(RuntimeError):
    pass


class ReducedMeshError(LODExportError):
    def __init__(self, level, meshes):
        self.meshes = meshes
        details = "，".join(f"{name} {errors}" for name, errors in meshes.items())
        super().__init__(f"{level} 重导入后存在拓扑或法线问题：{details}")


def skin_bindings(obj):
    return [modifier.object for modifier in obj.modifiers if modifier.type == "ARMATURE" and modifier.object]


def check_weights(obj):
    rigs = skin_bindings(obj)
    if not rigs:
        return
    deform_bones = {bone.name for rig in rigs for bone in rig.data.bones if bone.use_deform}
    deform_groups = {group.index for group in obj.vertex_groups if group.name in deform_bones}
    unweighted = sum(
        not any(group.group in deform_groups and group.weight > 0 for group in vertex.groups)
        for vertex in obj.data.vertices
    )
    if unweighted:
        raise LODExportError(f"{obj.name} 有 {unweighted} 个顶点没有有效骨骼权重")


def weld_for_reduction(obj, distance):
    if distance <= 0:
        return
    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        weld = bmesh.ops.find_doubles(mesh, verts=list(mesh.verts), dist=distance)["targetmap"]
        deform = mesh.verts.layers.deform.active
        if deform is not None:
            for vertex, other in weld.items():
                weights = dict(vertex[deform])
                reference = dict(other[deform])
                if any(
                    abs(weights.get(group, 0) - reference.get(group, 0)) > 1e-5
                    for group in weights.keys() | reference.keys()
                ):
                    raise LODExportError(f"{obj.name} 的同位置接缝顶点权重不一致")
        if weld:
            # 共享几何顶点，保留每个面的 UV。硬边两侧的重复点也要一起参与减面。
            bmesh.ops.weld_verts(mesh, targetmap=weld)
            mesh.to_mesh(obj.data)
            obj.data.update()
    finally:
        mesh.free()


def reduce_mesh(obj, ratio, weld_distance):
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    weld_for_reduction(obj, weld_distance)
    bpy.context.view_layer.objects.active = obj
    modifier = obj.modifiers.new("S0 LOD", "DECIMATE")
    modifier.decimate_type = "COLLAPSE"
    modifier.ratio = ratio
    modifier.use_collapse_triangulate = True
    obj.modifiers.move(obj.modifiers.find(modifier.name), 0)
    result = bpy.ops.object.modifier_apply(modifier=modifier.name)
    if "FINISHED" not in result:
        raise LODExportError(f"{obj.name} 无法应用减面修改器")


def correct_normals(obj, weld_distance):
    reverse_faces = []
    object_mesh_report(obj, weld_distance, reverse_faces)
    if not reverse_faces:
        return
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    if len(reverse_faces) == len(obj.data.polygons):
        obj.data.flip_normals()
    else:
        for index in reverse_faces:
            obj.data.polygons[index].flip()
    obj.data.update()


def export_level(source, target, ratio, weld_distance, retain_meshes=()):
    load_glb(source)
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        correct_normals(obj, weld_distance)
        # 形态键在低档沿用同一组顶点，保留已验收的姿态修正。
        if ratio < 1 and obj.name not in retain_meshes and not obj.data.shape_keys:
            reduce_mesh(obj, ratio, weld_distance)
            # 薄壳减面后需按要导出的网格复核连通件朝向。
            correct_normals(obj, weld_distance)
        check_weights(obj)
    options = {
        "filepath": str(target),
        "export_format": "GLB",
        "export_yup": True,
        "export_lights": False,
        "export_cameras": False,
        "export_skins": True,
        "export_animations": True,
        "export_materials": "EXPORT",
    }
    if "export_all_influences" in bpy.ops.export_scene.gltf.get_rna_type().properties:
        options["export_all_influences"] = True
    if "FINISHED" not in bpy.ops.export_scene.gltf(**options) or not target.is_file():
        raise LODExportError(f"Blender 未写出 {target.name}")


def skin_joint_sets(document):
    nodes = document.get("nodes", [])
    return sorted(
        sorted(nodes[joint].get("name", "") for joint in skin["joints"])
        for skin in document.get("skins", [])
    )


def shape_targets(document):
    targets = {}
    for node in document.get("nodes", []):
        if "mesh" not in node:
            continue
        mesh = document["meshes"][node["mesh"]]
        names = mesh.get("extras", {}).get("targetNames")
        if names:
            targets[node["name"]] = names
    return targets


def verify_level(source_doc, path, weld_distance, source_report):
    document = glb_document(path)
    load_glb(path)
    pbr = pbr_check(path, document, "production")
    if pbr["status"] != "PASS":
        raise LODExportError(f"{path.name} 缺少有效 PBR 贴图")
    materials = {entry["material"] for entry in pbr["primitives"]}
    source_materials = {entry["material"] for entry in source_report["checks"]["pbr"]["primitives"]}
    if materials != source_materials:
        raise LODExportError(f"{path.name} 的材质与源文件不同")
    joints = skin_joint_sets(document)
    if joints != skin_joint_sets(source_doc):
        raise LODExportError(f"{path.name} 的骨骼与源文件不同")
    shapes = shape_targets(document)
    if shapes != shape_targets(source_doc):
        raise LODExportError(f"{path.name} 的动作修正形态键与源文件不同")

    objects = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    reports = []
    damaged = {}
    source_shells = {mesh["name"]: mesh["face_components"] for mesh in source_report["meshes"]}
    for obj in objects:
        check_weights(obj)
        mesh = object_mesh_report(obj, weld_distance)
        issues = {
            key: mesh["normalized"][key]
            for key in (*TOPOLOGY_ERRORS, "inward_components", "undetermined_components")
            if mesh["normalized"][key]
        }
        if obj.name in source_shells and mesh["face_components"] != source_shells[obj.name]:
            issues["expected_shells"] = source_shells[obj.name]
            issues["actual_shells"] = mesh["face_components"]
        if mesh["status"] != "PASS" or issues:
            damaged[obj.name] = issues
        reports.append(mesh)
    if damaged:
        raise ReducedMeshError(path.name, damaged)
    components = sum(mesh["face_components"] for mesh in reports)
    if components != source_report["checks"]["components"]["count"]:
        raise LODExportError(f"{path.name} 的壳体数量与源文件不同")
    placement = placement_checks(reports, [], source_report["profile"])
    if placement["ground"]["status"] != "PASS" or placement["dimensions"]["status"] != "PASS":
        raise LODExportError(f"{path.name} 的底面或尺寸超出验收范围")
    return {
        "file": path.name,
        "status": "PASS",
        "sha256": file_sha256(path),
        "triangles": sum(mesh["source_triangles"] for mesh in reports),
        "materials": sorted(materials),
        "skins": joints,
        "shape_targets": shapes,
        "face_components": components,
        "dimensions_blender_xyz_m": placement["dimensions"]["measured_m"],
        "blender_min_z_m": placement["ground"]["blender_min_z_m"],
    }


def export_lods(source: Path, destination: Path, weld_distance: float, source_report: dict) -> dict:
    if source_report["asset_status"] != "PASS" or source_report["stage"] != "production":
        raise LODExportError("只有成品质检通过的资产可导出 LOD")
    if file_sha256(source) != source_report["asset_sha256"]:
        raise LODExportError("源 GLB 已变化，请重新质检后导出 LOD")
    source_doc = glb_document(source)
    if destination.resolve() == source.resolve().parent and source.name in {f"{name}.glb" for name in LOD_RATIOS}:
        raise LODExportError("LOD 目录会覆盖源 GLB")
    destination.mkdir(parents=True, exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix=".s0-lod-", dir=destination) as temp_dir:
        staging = Path(temp_dir)
        previous = sum(mesh["source_triangles"] for mesh in source_report["meshes"])
        for level, ratio in LOD_RATIOS.items():
            path = staging / f"{level}.glb"
            export_level(source, path, ratio, weld_distance)
            try:
                report = verify_level(source_doc, path, weld_distance, source_report)
            except ReducedMeshError as error:
                if ratio == 1:
                    raise
                # 仅保留本档减坏的部件，其他部件继续减面。回读时仍用同一门槛。
                export_level(source, path, ratio, weld_distance, error.meshes)
                report = verify_level(source_doc, path, weld_distance, source_report)
                report["unreduced_parts"] = error.meshes
            triangles = report["triangles"]
            if (ratio == 1 and triangles != previous) or (ratio < 1 and triangles >= previous):
                raise LODExportError(f"{level} 的三角面数未达到该层级要求：{triangles}")
            previous = triangles
            results[level] = {"target_ratio": ratio, **report}
        for report in results.values():
            name = report["file"]
            os.replace(staging / name, destination / name)
    return results
