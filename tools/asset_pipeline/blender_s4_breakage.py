"""从闭合母型导出四态 GLB、三级 LOD 和闭合碰撞网格。"""

import argparse
import hashlib
import json
import math
import sys
import tempfile
from array import array
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_lod import LOD_RATIOS, export_level
from blender_micro_scene import export_meshes
from blender_s4_fracture import (
    FRACTURE_SEEDS, apply_vertex_colors, collision_mesh, fracture_material, make_fragments, mesh_bounds,
    normalized_volume, use_soot_vertex_color,
)
from blender_s4_breakage_modules import SOURCE_EVIDENCE, save_module_source, split_shed
from blender_qc import file_sha256, glb_document, load_glb, object_mesh_report, pbr_check


DISTANCE = 1e-6
STATE_NAMES = ("intact", "burning", "fractured", "burning_fractured")
LABELS = {"rock": "Rock", "pine": "Pine", "shed": "Shed", "pillar": "Pillar"}


def shard_object(mesh, index, label):
    center = sum((vertex.co for vertex in mesh.vertices), Vector()) / len(mesh.vertices)
    for vertex in mesh.vertices:
        vertex.co -= center
    obj = bpy.data.objects.new(f"{label}Fragment{index:02}", mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = center
    return obj


def verify_export(path, expected_meshes, burning):
    document = glb_document(path)
    load_glb(path)
    pbr = pbr_check(path, document, "production")
    if pbr["status"] != "PASS":
        missing = {(item["material"], tuple(item["missing"])) for item in pbr["primitives"] if item["missing"]}
        raise ValueError(f"{path.name} 未保留 PBR 贴图：{sorted(missing)}")
    objects = sorted((obj for obj in bpy.context.scene.objects if obj.type == "MESH"), key=lambda obj: obj.name)
    meshes = [object_mesh_report(obj, DISTANCE) for obj in objects]
    if len(meshes) != expected_meshes or any(
        mesh["status"] != "PASS" or mesh["face_components"] != 1
        or mesh["normalized"]["inward_components"] or mesh["normalized"]["undetermined_components"]
        for mesh in meshes
    ):
        summary = [(mesh["name"], mesh["status"], mesh["face_components"], mesh["normalized"]) for mesh in meshes]
        raise ValueError(f"{path.name} 重新导入后碎块数、拓扑或法线错误：{summary}")
    attributes = [primitive["attributes"] for entry in document["meshes"] for primitive in entry["primitives"]]
    if any("COLOR_0" not in primitive for primitive in attributes):
        raise ValueError(f"{path.name} 未携带烧灼顶点色")
    soot_min, soot_max, covered, original = color_bounds(objects)
    if burning and (soot_min > 0.42 or soot_max < 0.92 or min(covered, original) < 0.04):
        raise ValueError(f"{path.name} 局部焦色或原色区域缺失 ({soot_min:.3f} / {soot_max:.3f})")
    if not burning and soot_min < 0.99:
        raise ValueError(f"{path.name} 非燃烧态携带焦色")
    nodes = {node["name"]: node.get("translation", [0, 0, 0]) for node in document["nodes"] if "mesh" in node}
    return {
        "file": path.name, "sha256": file_sha256(path), "closed_meshes": len(meshes),
        "triangles": sum(mesh["source_triangles"] for mesh in meshes),
        "fire_nodes": list(nodes) if burning else [], "mesh_origins_gltf_xyz_m": nodes,
        "vertex_brightness_range": [soot_min, soot_max],
        "charred_vertex_fraction": covered, "original_color_fraction": original,
        "geometry_sha256": [geometry_digest(obj.data) for obj in objects],
        "bounds": [mesh["world_bounds_xyz"] for mesh in meshes],
    }


def color_bounds(objects):
    darkest, brightest = 1.0, 0.0
    total = covered = original = 0
    for obj in objects:
        colors = next(iter(obj.data.color_attributes), None)
        if colors is None:
            raise ValueError(f"{obj.name} 的 GLB 顶点颜色未能重导入")
        total += len(colors.data)
        for point in colors.data:
            lightness = sum(point.color[:3]) / 3
            darkest = min(darkest, lightness)
            brightest = max(brightest, lightness)
            covered += lightness < 0.42
            original += lightness > 0.92
    return darkest, brightest, covered / total, original / total


def geometry_digest(mesh):
    digest = hashlib.sha256()
    for table, field, typecode, stride in (
        (mesh.vertices, "co", "f", 3), (mesh.loops, "vertex_index", "i", 1),
        (mesh.polygons, "loop_total", "i", 1),
    ):
        data = array(typecode, [0]) * (len(table) * stride)
        table.foreach_get(field, data)
        digest.update(data.tobytes())
    return digest.hexdigest()


def verify_pairs(states, boundary_tolerance=1e-5):
    for plain_key, scorched_key in (("intact", "burning"), ("fractured", "burning_fractured")):
        plain, scorched = states[plain_key], states[scorched_key]
        if any(plain[field] != scorched[field] for field in ("geometry_sha256", "mesh_origins_gltf_xyz_m", "bounds")):
            raise ValueError(f"{scorched_key} 的变色影响了网格或碎块位置")
    whole = states["intact"]["bounds"]
    halves = states["fractured"]["bounds"]
    for end, limit in (("min", min), ("max", max)):
        for axis in range(3):
            coordinate = limit(piece[end][axis] for piece in whole)
            if not math.isclose(coordinate, limit(piece[end][axis] for piece in halves), abs_tol=boundary_tolerance):
                raise ValueError("碎块合并后的边界与母型不符")


def check_lod_counts(state, counts):
    if len(counts) != 3 or not counts[0] > counts[1] > counts[2] > 0:
        raise ValueError(f"{state} 三级 LOD 面数须逐层减少，实际为 {counts}")


def export_collision(path, intact, parts, label):
    if len(intact) > 1:
        # 单个静态凹面代理保留构件间的空隙。动态碎块仍各用一个凸包。
        vertices, faces = [], []
        for member in intact:
            hull = collision_mesh(member.data)
            offset = len(vertices)
            vertices.extend(vertex.co.copy() for vertex in hull.vertices)
            faces.extend(tuple(index + offset for index in face.vertices) for face in hull.polygons)
            bpy.data.meshes.remove(hull)
        structure = bpy.data.meshes.new("Compound Static Collision")
        structure.from_pydata(vertices, [], faces)
        whole = bpy.data.objects.new(f"{label}Intact", structure)
        bpy.context.collection.objects.link(whole)
        proxies = [whole]
    else:
        proxies = []
        parts = [*intact, *parts]
    for model in parts:
        source_name = model.name
        model.name = f"Visual {source_name}"
        proxy = bpy.data.objects.new(source_name, collision_mesh(model.data))
        bpy.context.collection.objects.link(proxy)
        proxy.matrix_world = model.matrix_world
        proxies.append(proxy)
    export_meshes(proxies, path)


def verify_collision(path, states, label):
    document = glb_document(path)
    load_glb(path)
    proxies = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    visual_origins = {
        f"{label}Intact": [0, 0, 0],
        **states["fractured"]["mesh_origins_gltf_xyz_m"],
    }
    origins = {node["name"]: node.get("translation", [0, 0, 0]) for node in document["nodes"] if "mesh" in node}
    if origins != visual_origins:
        raise ValueError("凸碰撞代理和外观网格的名称或中心位置不一致")
    triangles = {}
    shell_counts = {}
    for proxy in proxies:
        mesh = object_mesh_report(proxy, DISTANCE)
        triangles[proxy.name] = mesh["source_triangles"]
        is_whole = proxy.name == f"{label}Intact"
        expected_shells = states["intact"]["closed_meshes"] if is_whole else 1
        shell_counts[proxy.name] = mesh["face_components"]
        if (mesh["status"] != "PASS" or mesh["face_components"] != expected_shells
                or mesh["normalized"]["inward_components"] or mesh["normalized"]["undetermined_components"]
                or triangles[proxy.name] >= 160 * expected_shells):
            raise ValueError(f"{proxy.name} 的碰撞代理未通过重导入检查")
    return {"file": path.name, "sha256": file_sha256(path), "triangles": triangles, "shell_counts": shell_counts}


def build_breakage(source, destination, lods=False, *, kind="rock", source_evidence=None):
    targets = [destination / f"{name}.glb" for name in (*STATE_NAMES, "collision")]
    if lods:
        targets.extend(destination / level / target.name for level in ("LOD1", "LOD2") for target in targets[:4])
    if source.resolve() in {target.resolve() for target in targets}:
        raise ValueError("四态输出不能覆盖母型")
    load_glb(source)
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    expected_members = 7 if kind == "shed" else 1
    if len(meshes) != expected_members or any(not obj.data.materials for obj in meshes):
        raise ValueError(f"{kind} 的 PBR 母型需要 {expected_members} 个网格")
    label = LABELS[kind]
    if kind != "shed":
        meshes[0].name = f"{label}Intact"
    for obj in meshes:
        obj.data.transform(obj.matrix_world)
        obj.parent = None
        obj.matrix_world = Matrix.Identity(4)
    bounds = [mesh_bounds(obj.data) for obj in meshes]
    origin, upper = [Vector(extent(bound[end][axis] for bound in bounds) for axis in range(3))
                     for end, extent in enumerate((min, max))]
    size = upper - origin
    cut_material = fracture_material("pine" if kind == "shed" else kind)
    split = split_shed(meshes, cut_material) if kind == "shed" else make_fragments(meshes[0], kind, cut_material)
    parts = [shard_object(part, index, label) for index, part in enumerate(split, 1)]
    materials = {material for obj in meshes for material in obj.data.materials}
    for material in materials | {cut_material}:
        use_soot_vertex_color(material)
    bpy.context.view_layer.update()
    volumes = {part.name: normalized_volume(part.data, DISTANCE) for part in parts}
    states = {
        "intact": (meshes, False), "burning": (meshes, True),
        "fractured": (parts, False), "burning_fractured": (parts, True),
    }
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as folder:
        staging = Path(folder)
        for key, (objects, burning) in states.items():
            for obj in objects:
                apply_vertex_colors(obj, origin, size, kind, burning)
            export_meshes(objects, staging / f"{key}.glb")
        collision = staging / "collision.glb"
        export_collision(collision, meshes, parts, label)
        report = {
            "source": source.name, "source_sha256": file_sha256(source), "kind": kind,
            "fracture_seed": FRACTURE_SEEDS[kind], "fragment_volumes_m3": volumes,
            "states": {key: verify_export(staging / f"{key}.glb", len(objects), burning)
                       for key, (objects, burning) in states.items()},
        }
        if source_evidence is not None:
            report["source_evidence"] = source_evidence
        verify_pairs(report["states"])
        report["collision"] = verify_collision(collision, report["states"], label)
        if lods:
            report["lods"] = {}
            for level, ratio in LOD_RATIOS.items():
                if level == "LOD0":
                    continue
                folder_path = staging / level
                folder_path.mkdir()
                reduced = {}
                for key, (_, burning) in states.items():
                    filename = f"{key}.glb"
                    path = folder_path / filename
                    export_level(staging / filename, path, ratio, DISTANCE)
                    reduced[key] = verify_export(path, report["states"][key]["closed_meshes"], burning)
                    reduced[key]["file"] = f"{level}/{filename}"
                verify_pairs(reduced, boundary_tolerance=0.03)
                report["lods"][level] = reduced
            for key, state in report["states"].items():
                check_lod_counts(key, [state["triangles"], *[level[key]["triangles"] for level in report["lods"].values()]])
        for path in staging.rglob("*.glb"):
            output = destination / path.relative_to(staging)
            output.parent.mkdir(parents=True, exist_ok=True)
            path.replace(output)
        staged_report = staging / "breakage_report.json"
        staged_report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        staged_report.replace(destination / staged_report.name)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, nargs="?", help="已有 GLB 母型")
    parser.add_argument("output", type=Path)
    parser.add_argument("--kind", choices=LABELS, default="rock")
    parser.add_argument("--lods", action="store_true", help="加做两档减面并复核四态")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    output = args.output.resolve()
    if args.source is None:
        if args.kind not in SOURCE_EVIDENCE:
            parser.error(f"{args.kind} 需要提供 GLB 母型")
        source = output / "source.glb"
        save_module_source(args.kind, source)
    else:
        source = args.source.resolve()
    evidence = SOURCE_EVIDENCE[args.kind] if args.source is None else None
    report = build_breakage(source, output, args.lods, kind=args.kind, source_evidence=evidence)
    print(json.dumps({key: row["closed_meshes"] for key, row in report["states"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
