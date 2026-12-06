"""从闭合山石母型导出四态试制 GLB 与碎块挂点。"""

import argparse
import hashlib
import json
import math
import sys
import tempfile
from array import array
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_lod import LOD_RATIOS, export_level
from blender_micro_scene import export_meshes
from blender_qc import file_sha256, glb_document, load_glb, object_mesh_report, pbr_check


DISTANCE = 1e-6
CHAR_FACTOR = (0.18, 0.15, 0.13, 1.0)
STATE_NAMES = ("intact", "burning", "fractured", "burning_fractured")


def rock_cut_anchor(mesh):
    lower = Vector(min(v.co[axis] for v in mesh.vertices) for axis in range(3))
    upper = Vector(max(v.co[axis] for v in mesh.vertices) for axis in range(3))
    point = (lower + upper) / 2
    point.x = lower.x + 0.46 * (upper.x - lower.x)
    return point


def split_mesh(source, point, normal):
    original = bmesh.new()
    outputs = []
    try:
        original.from_mesh(source)
        bmesh.ops.remove_doubles(original, verts=list(original.verts), dist=DISTANCE)
        if not original.faces or any(not edge.is_manifold for edge in original.edges):
            raise ValueError("分裂母型必须闭合")
        bmesh.ops.recalc_face_normals(original, faces=list(original.faces))
        original_volume = original.calc_volume(signed=True)
        volumes = []
        for clear_inner in (False, True):
            clipped = original.copy()
            try:
                bmesh.ops.bisect_plane(
                    clipped, geom=[*clipped.verts, *clipped.edges, *clipped.faces],
                    dist=DISTANCE, plane_co=point, plane_no=normal,
                    clear_inner=clear_inner, clear_outer=not clear_inner,
                )
                boundary = [edge for edge in clipped.edges if edge.is_boundary]
                if not clipped.faces or not boundary:
                    raise ValueError("切面须穿过有体积的母型")
                caps = bmesh.ops.holes_fill(clipped, edges=boundary, sides=0)["faces"]
                bmesh.ops.recalc_face_normals(clipped, faces=list(clipped.faces))
                if not caps or any(not edge.is_manifold or not edge.is_contiguous for edge in clipped.edges):
                    raise ValueError("碎块未能形成闭合外壳")
                volume = clipped.calc_volume(signed=True)
                if volume <= DISTANCE:
                    raise ValueError("碎块体积不足")
                volumes.append(volume)
                # 封口用切面平面投影，保留母型外表原 UV。
                uv = clipped.loops.layers.uv.active
                tangent = normal.orthogonal().normalized()
                bitangent = normal.normalized().cross(tangent)
                if uv:
                    for face in caps:
                        for loop in face.loops:
                            offset = loop.vert.co - point
                            loop[uv].uv = (offset.dot(tangent), offset.dot(bitangent))
                output = source.copy()
                outputs.append(output)
                clipped.to_mesh(output)
                output.update()
            finally:
                clipped.free()
        if not math.isclose(sum(volumes), original_volume, rel_tol=1e-4, abs_tol=1e-6):
            raise ValueError("分块总体积与母型不符")
        return outputs
    except Exception:
        for output in outputs:
            bpy.data.meshes.remove(output)
        raise
    finally:
        original.free()


def charred_material(material):
    copy = material.copy()
    copy.name = f"{material.name}-charred"
    tree = copy.node_tree
    surface = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    base = surface.inputs["Base Color"]
    if base.is_linked:
        source = base.links[0].from_socket
        multiply = tree.nodes.new("ShaderNodeMix")
        multiply.data_type = "RGBA"
        multiply.blend_type = "MULTIPLY"
        inputs = {socket.identifier: socket for socket in multiply.inputs}
        inputs["Factor_Float"].default_value = 1
        inputs["B_Color"].default_value = CHAR_FACTOR
        tree.links.new(source, inputs["A_Color"])
        tree.links.new(next(socket for socket in multiply.outputs if socket.type == "RGBA"), base)
    else:
        base.default_value = tuple(component * factor for component, factor in zip(base.default_value, CHAR_FACTOR))
    return copy


def shard_object(mesh, index):
    center = sum((vertex.co for vertex in mesh.vertices), Vector()) / len(mesh.vertices)
    for vertex in mesh.vertices:
        vertex.co -= center
    obj = bpy.data.objects.new(f"RockFragment{index:02}", mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = center
    return obj


def verify_export(path, expected_meshes, burning):
    document = glb_document(path)
    pbr = pbr_check(path, document, "production")
    if pbr["status"] != "PASS":
        raise ValueError(f"{path.name} 未保留 PBR 贴图")
    load_glb(path)
    objects = sorted((obj for obj in bpy.context.scene.objects if obj.type == "MESH"), key=lambda obj: obj.name)
    meshes = [object_mesh_report(obj, DISTANCE) for obj in objects]
    if len(meshes) != expected_meshes or any(
        mesh["status"] != "PASS" or mesh["face_components"] != 1
        or mesh["normalized"]["inward_components"] or mesh["normalized"]["undetermined_components"]
        for mesh in meshes
    ):
        raise ValueError(f"{path.name} 重新导入后碎块数、拓扑或法线错误")
    nodes = {node["name"]: node.get("translation", [0, 0, 0]) for node in document["nodes"] if "mesh" in node}
    return {
        "file": path.name, "sha256": file_sha256(path), "closed_meshes": len(meshes),
        "triangles": sum(mesh["source_triangles"] for mesh in meshes),
        "fire_nodes": list(nodes) if burning else [], "mesh_origins_gltf_xyz_m": nodes,
        "base_color_factors": [entry["base_color_factor"] for entry in pbr["primitives"]],
        "geometry_sha256": [geometry_digest(obj.data) for obj in objects],
        "bounds": [mesh["world_bounds_xyz"] for mesh in meshes],
    }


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
        for before, after in zip(plain["base_color_factors"], scorched["base_color_factors"], strict=True):
            if not all(math.isclose(base * tint, color, abs_tol=1e-5)
                       for base, tint, color in zip(before, CHAR_FACTOR, after, strict=True)):
                raise ValueError(f"{scorched_key} 没有保存焦黑底色")
    whole = states["intact"]["bounds"][0]
    halves = states["fractured"]["bounds"]
    for end, limit in (("min", min), ("max", max)):
        for axis, coordinate in enumerate(whole[end]):
            if not math.isclose(coordinate, limit(piece[end][axis] for piece in halves), abs_tol=boundary_tolerance):
                raise ValueError("碎块合并后的边界与整石不符")


def check_lod_counts(state, counts):
    if len(counts) != 3 or not counts[0] > counts[1] > counts[2] > 0:
        raise ValueError(f"{state} 三级 LOD 面数须逐层减少，实际为 {counts}")


def build_rock(source, destination, lods=False):
    targets = [destination / f"{name}.glb" for name in STATE_NAMES]
    if lods:
        targets.extend(destination / level / target.name for level in ("LOD1", "LOD2") for target in targets[:4])
    if source.resolve() in {target.resolve() for target in targets}:
        raise ValueError("四态输出不能覆盖母型")
    load_glb(source)
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if len(meshes) != 1 or not meshes[0].data.materials:
        raise ValueError("首轮山石四态试制需要单网格的 PBR 母型")
    intact = meshes[0]
    intact.name = "RockIntact"
    mesh = intact.data
    mesh.transform(intact.matrix_world)
    intact.parent = None
    intact.matrix_world = Matrix.Identity(4)
    point = rock_cut_anchor(mesh)
    parts = [shard_object(part, index) for index, part in enumerate(split_mesh(mesh, point, Vector((1, 0.21, -0.35))), 1)]
    originals = list(mesh.materials)
    charred = [charred_material(material) for material in originals]
    states = {
        "intact": ([intact], False), "burning": ([intact], True),
        "fractured": (parts, False), "burning_fractured": (parts, True),
    }
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination) as folder:
        staging = Path(folder)
        for key, (objects, burning) in states.items():
            for obj in objects:
                for index, material in enumerate(charred if burning else originals):
                    obj.data.materials[index] = material
            export_meshes(objects, staging / f"{key}.glb")
        report = {
            "source": source.name, "source_sha256": file_sha256(source),
            "states": {key: verify_export(staging / f"{key}.glb", len(objects), burning)
                       for key, (objects, burning) in states.items()},
        }
        verify_pairs(report["states"])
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
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--lods", action="store_true", help="加做两档减面并复核四态")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    source, output = args.source.resolve(), args.output.resolve()
    report = build_rock(source, output, args.lods)
    print(json.dumps({key: row["closed_meshes"] for key, row in report["states"].items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
