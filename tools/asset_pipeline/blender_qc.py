"""从 Blender 后台导入 GLB，记录几何拓扑及需要复核的项目。"""

import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector


def edge_counts(mesh: bmesh.types.BMesh) -> dict:
    return {
        "vertices": len(mesh.verts),
        "faces": len(mesh.faces),
        "boundary_edges": sum(edge.is_boundary for edge in mesh.edges),
        "non_manifold_edges": sum(
            not edge.is_manifold and not edge.is_boundary for edge in mesh.edges
        ),
        "winding_conflicts": sum(
            edge.is_manifold and not edge.is_contiguous for edge in mesh.edges
        ),
        "loose_vertices": sum(not vertex.link_edges for vertex in mesh.verts),
    }


def component_sizes(mesh: bmesh.types.BMesh) -> list[int]:
    # 只在共享整条边时视作相连，避免两个壳体共用一个点就被算成同一块。
    unseen = set(mesh.faces)
    sizes = []
    while unseen:
        queue = [unseen.pop()]
        size = 0
        while queue:
            face = queue.pop()
            size += 1
            for edge in face.edges:
                for neighbor in edge.link_faces:
                    if neighbor in unseen:
                        unseen.remove(neighbor)
                        queue.append(neighbor)
        sizes.append(size)
    return sorted(sizes, reverse=True)


def inspect_mesh(mesh: bmesh.types.BMesh, weld_distance: float) -> dict:
    raw = edge_counts(mesh)
    copy = mesh.copy()
    try:
        # GLB 会在 UV 或法线接缝处分裂顶点。原网格、绑定和贴图留在导入状态。
        if weld_distance > 0:
            bmesh.ops.remove_doubles(copy, verts=list(copy.verts), dist=weld_distance)
        normalized = edge_counts(copy)
        components = component_sizes(copy)
    finally:
        copy.free()

    topology_errors = ("boundary_edges", "non_manifold_edges", "winding_conflicts", "loose_vertices")
    fails = not normalized["faces"] or any(normalized[key] for key in topology_errors)
    return {
        "status": "FAIL" if fails else "PASS",
        "raw": raw,
        "normalized": normalized,
        "face_components": len(components),
        "largest_component_faces": components[:10],
    }


def summarize_asset(mesh_reports: list[dict]) -> str:
    if not mesh_reports or any(mesh["status"] == "FAIL" for mesh in mesh_reports):
        return "FAIL"
    return "NEEDS_VISUAL_REVIEW"


def inspect_asset(source: Path, weld_distance: float) -> dict:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source))
    bpy.context.view_layer.update()
    objects = sorted(bpy.context.scene.objects, key=lambda obj: obj.name)
    mesh_reports = []
    for obj in objects:
        if obj.type != "MESH":
            continue
        mesh = bmesh.new()
        try:
            mesh.from_mesh(obj.data)
            report = inspect_mesh(mesh, weld_distance)
        finally:
            mesh.free()
        world_bounds = [obj.matrix_world @ Vector(point) for point in obj.bound_box]
        report.update(
            name=obj.name,
            world_bounds_xyz={
                "min": [round(min(point[axis] for point in world_bounds), 6) for axis in range(3)],
                "max": [round(max(point[axis] for point in world_bounds), 6) for axis in range(3)],
            },
        )
        mesh_reports.append(report)
    return {
        "asset": source.name,
        "blender_version": bpy.app.version_string,
        "weld_distance_mesh_units": weld_distance,
        "asset_status": summarize_asset(mesh_reports),
        "armatures": [obj.name for obj in objects if obj.type == "ARMATURE"],
        "meshes": mesh_reports,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--weld-distance", type=float, default=1e-6)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
    if not math.isfinite(args.weld_distance) or args.weld_distance < 0:
        parser.error("顶点合并距离须为非负有限值")
    if args.source.suffix.lower() != ".glb" or not args.source.is_file():
        parser.error("请提供已存在的 GLB 文件")
    if args.report.suffix.lower() != ".json":
        parser.error("请提供 JSON 报告路径")
    report = inspect_asset(args.source.resolve(), args.weld_distance)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"几何检查结果：{report['asset_status']}，报告：{args.report}")


if __name__ == "__main__":
    main()
