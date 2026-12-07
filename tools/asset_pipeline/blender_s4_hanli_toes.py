"""在 S0 的韩立蒙皮上增加可弯曲的左右鞋尖骨骼，保留静态造型和贴图。"""

import argparse
import json
import math
import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, glb_document, pbr_check
from blender_rig import add_chains, constrain_skin_for_export, import_asset, mesh_snapshot, select_active


SIDES = ("Left", "Right")


def foot_weights(mesh, name):
    group = mesh.vertex_groups.get(name)
    if group is not None:
        for vertex in mesh.data.vertices:
            weight = next((entry.weight for entry in vertex.groups if entry.group == group.index), 0)
            if weight > 1e-5:
                yield vertex, weight


def fit_toe(meshes, rig, foot):
    ankle = rig.matrix_world @ foot.head_local
    direction = rig.matrix_world.to_3x3() @ (foot.tail_local - foot.head_local)
    direction.z = 0
    direction.normalize()
    shoe = []
    for mesh in meshes:
        for vertex, weight in foot_weights(mesh, foot.name):
            point = mesh.matrix_world @ vertex.co
            if weight >= .5 and 0 <= ankle.z - point.z <= .18:
                shoe.append(point)
    ground = min(point.z for point in shoe)
    sole = [point for point in shoe if point.z < ground + .032]
    if len(sole) < 30:
        raise ValueError(f"{foot.name} 缺少可定位的鞋底顶点")
    centers = []
    sole.sort(key=lambda point: point.dot(direction))
    sample_count = max(8, len(sole) // 8)
    for section in (sole[:sample_count], sole[-sample_count:]):
        centers.append(sum(section, Vector()) / len(section))
    heel, tip = centers
    forward = tip - heel
    forward.z = 0
    length = forward.length
    if length < .12 or forward.dot(direction) <= 0:
        raise ValueError(f"{foot.name} 未找到从鞋跟到鞋尖的有效方向")
    pivot = heel + forward * .65
    pivot.z = ground + .035
    tail = heel + forward
    tail.z = pivot.z
    return pivot, tail, forward / length, length, ankle.z


def add_toes(meshes, rig):
    segments = {}
    for side in SIDES:
        foot_name = f"{side}_Foot"
        toe_name = f"{side}_Toes"
        foot = rig.data.bones.get(foot_name)
        if foot is None or rig.data.bones.get(toe_name):
            raise ValueError(f"需要 {foot_name} 且当前模型没有 {toe_name}")
        pivot, tip, forward, length, ankle_height = fit_toe(meshes, rig, foot)
        segments[toe_name] = (foot_name, pivot, tip, forward, length, ankle_height)
    add_chains(rig, [
        (toe, foot, pivot, tip) for toe, (foot, pivot, tip, *_) in segments.items()
    ])
    for toe, (foot, pivot, _, forward, length, ankle_height) in segments.items():
        for mesh in meshes:
            for vertex, weight in foot_weights(mesh, foot):
                point = mesh.matrix_world @ vertex.co
                longitudinal = .5 + (point - pivot).dot(forward) / (.27 * length)
                height_mask = min(1, max(0, (ankle_height - point.z) / .03))
                blend = min(1, max(0, longitudinal))
                fraction = blend * blend * (3 - 2 * blend) * height_mask
                if fraction <= 1e-5:
                    continue
                group = mesh.vertex_groups.get(toe) or mesh.vertex_groups.new(name=toe)
                foot_group = mesh.vertex_groups[foot]
                group.add([vertex.index], weight * fraction, "REPLACE")
                if fraction >= 1:
                    foot_group.remove([vertex.index])
                else:
                    foot_group.add([vertex.index], weight * (1 - fraction), "REPLACE")
    skin = constrain_skin_for_export(meshes, rig)
    if any(row["unweighted_vertices"] or not row["armature_modifier"] for row in skin.values()):
        raise ValueError("鞋尖蒙皮调整后有顶点失去骨骼")


def measure_flex(meshes, rig):
    measurements = {}
    rest = {mesh.name: mesh_snapshot(mesh).points for mesh in meshes}
    for side in SIDES:
        name = f"{side}_Toes"
        bone = rig.pose.bones[name]
        if bone.parent.name != f"{side}_Foot":
            raise ValueError(f"{name} 父骨不符")
        bone.rotation_mode = "XYZ"
        bone.rotation_euler.x = math.radians(28)
        bpy.context.view_layer.update()
        weighted = 0
        motion = 0.
        leaked = 0.
        for mesh in meshes:
            moved = np.linalg.norm(mesh_snapshot(mesh).points - rest[mesh.name], axis=1)
            affected = np.zeros(len(moved), dtype=bool)
            for vertex, _ in foot_weights(mesh, name):
                affected[vertex.index] = True
            weighted += int(affected.sum())
            motion = max(motion, float(moved[affected].max(initial=0)))
            leaked = max(leaked, float(moved[~affected].max(initial=0)))
        bone.rotation_euler.x = 0
        bpy.context.view_layer.update()
        if weighted < 50 or not .015 <= motion <= .10 or leaked > 1e-4:
            raise ValueError(f"{name} 弯曲实测失败：{weighted} 顶点，{motion:.5f} 米，非鞋尖 {leaked:.5f} 米")
        measurements[name] = {
            "weighted_vertices": weighted, "measured_flex_degrees": 28,
            "max_displacement_m": motion, "max_displacement_without_toe_weight_m": leaked,
        }
    return measurements


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source, output = args.source.resolve(strict=True), args.output.resolve()
    model_name = "HanLi.glb"
    if source == (output / model_name).resolve():
        raise ValueError("输出不可覆盖已验收母型")
    source_document = glb_document(source)
    meshes, rig = import_asset(source)
    if not rig:
        raise ValueError("韩立母型缺少蒙皮骨架")
    baseline = {mesh.name: mesh_snapshot(mesh).points for mesh in meshes}
    add_toes(meshes, rig)
    rest_error = max(float(np.linalg.norm(mesh_snapshot(mesh).points - baseline[mesh.name], axis=1).max())
                     for mesh in meshes)
    if rest_error > 1e-5:
        raise ValueError(f"静止网格改变了 {rest_error:.6f} 米")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".han-li-", dir=output) as staging:
        path = Path(staging) / model_name
        select_active(rig)
        for mesh in meshes:
            mesh.select_set(True)
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_yup=True,
                                  export_animations=False, export_all_influences=False)
        upgraded = glb_document(path)
        imported, imported_rig = import_asset(path)
        pbr = pbr_check(path, upgraded, "production")
        if pbr["status"] != "PASS" or len(upgraded["materials"]) != len(source_document["materials"]):
            raise ValueError("重导入后 PBR 贴图或材质数量与原模型不符")
        report = {
            "status": "PASS", "source": str(source), "source_sha256": file_sha256(source),
            "output_sha256": file_sha256(path), "static_max_error_m": rest_error,
            "measured_on_reimport": measure_flex(imported, imported_rig), "pbr": pbr,
        }
        report_file = Path(staging) / "toe-check.json"
        report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        path.replace(output / model_name)
        report_file.replace(output / report_file.name)
    print(report["measured_on_reimport"])


if __name__ == "__main__":
    main()
