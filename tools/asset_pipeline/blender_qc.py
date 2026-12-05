"""在 Blender 后台核验 GLB，通过后可导出 LOD0、LOD1 和 LOD2。"""

import argparse
import base64
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector


MAP_NAMES = ("albedo", "normal", "roughness", "metallic")
FRONT_VECTORS = {"-Y": (0, -1, 0), "+Y": (0, 1, 0), "-X": (-1, 0, 0), "+X": (1, 0, 0)}
NEUTRAL_TEMPERATURE_K = 6500
TOPOLOGY_ERRORS = (
    "boundary_edges", "non_manifold_edges", "winding_conflicts", "loose_vertices", "degenerate_faces",
)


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
        "degenerate_faces": sum(face.calc_area() <= 0 for face in mesh.faces),
    }


def face_components(mesh: bmesh.types.BMesh):
    # 只在共享整条边时视作相连，避免两个壳体共用一个点就被算成同一块。
    unseen = set(mesh.faces)
    while unseen:
        queue = [unseen.pop()]
        component = []
        while queue:
            face = queue.pop()
            component.append(face)
            for edge in face.edges:
                for neighbor in edge.link_faces:
                    if neighbor in unseen:
                        unseen.remove(neighbor)
                        queue.append(neighbor)
        yield component


def shell_metrics(faces, world, closed):
    reference = faces[0].verts[0].co
    signed_volume = area = 0.0
    for face in faces:
        corners = [vertex.co for vertex in face.verts]
        anchor = corners[0]
        anchor_relative = anchor - reference
        for first, second in zip(corners[1:], corners[2:]):
            edge1, edge2 = first - anchor, second - anchor
            if closed:
                signed_volume += anchor_relative.dot(edge1.cross(edge2)) / 6
            if world is not None:
                edge1, edge2 = world @ edge1, world @ edge2
            area += edge1.cross(edge2).length / 2
    return {
        "faces": len(faces),
        "area_m2": area,
        "winding": ("inward" if signed_volume < 0 else "outward") if signed_volume else "undetermined",
    }


def inspect_mesh(mesh: bmesh.types.BMesh, weld_distance: float, *, world=None, reverse_faces=None) -> dict:
    raw = edge_counts(mesh)
    copy = mesh.copy()
    try:
        source_polygon = None
        if reverse_faces is not None:
            source_polygon = copy.faces.layers.int.new("source_polygon")
            for index, face in enumerate(copy.faces):
                face[source_polygon] = index
        # GLB 会在 UV 或法线接缝处分裂顶点。这里只合并诊断副本。
        if weld_distance > 0:
            bmesh.ops.remove_doubles(copy, verts=list(copy.verts), dist=weld_distance)
        normalized = edge_counts(copy)
        has_topology_errors = not normalized["faces"] or any(normalized[key] for key in TOPOLOGY_ERRORS)
        components = []
        for faces in face_components(copy):
            shell = shell_metrics(faces, world, not has_topology_errors)
            components.append(shell)
            if source_polygon is not None and shell["winding"] == "inward":
                reverse_faces.extend(face[source_polygon] for face in faces)
        components.sort(key=lambda shell: shell["faces"], reverse=True)
        normalized["inward_components"] = sum(shell["winding"] == "inward" for shell in components)
        normalized["undetermined_components"] = sum(
            shell["winding"] == "undetermined" for shell in components
        )
    finally:
        copy.free()

    return {
        "status": "FAIL" if has_topology_errors else "PASS",
        "source_triangles": sum(len(face.verts) - 2 for face in mesh.faces),
        "raw": raw,
        "normalized": normalized,
        "face_components": len(components),
        "largest_component_faces": [shell["faces"] for shell in components[:10]],
        "components": components,
    }


def summarize_asset(mesh_reports: list[dict]) -> str:
    if not mesh_reports or any(mesh["status"] == "FAIL" for mesh in mesh_reports):
        return "FAIL"
    return "NEEDS_VISUAL_REVIEW"


def glb_document(path: Path) -> dict:
    with path.open("rb") as stream:
        header = stream.read(20)
        if len(header) != 20:
            raise ValueError(f"GLB 文件头不完整：{path}")
        magic, version, _, json_length, chunk_type = struct.unpack("<4sIII4s", header)
        if magic != b"glTF" or version != 2 or chunk_type != b"JSON":
            raise ValueError(f"输入须为 glTF 2.0 的 GLB 文件：{path}")
        return json.loads(stream.read(json_length))


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_glb(path: Path) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
    bpy.context.view_layer.update()


def render_neutral_views(source, destination, front_axis, *, resolution=560):
    load_glb(source)
    scene = bpy.context.scene
    points = [
        obj.matrix_world @ vertex.co
        for obj in scene.objects if obj.type == "MESH" for vertex in obj.data.vertices
    ]
    if not points:
        raise ValueError("无网格可供中性光预览")
    lower = Vector(min(point[axis] for point in points) for axis in range(3))
    upper = Vector(max(point[axis] for point in points) for axis in range(3))
    span = max(upper - lower)
    if span <= 1e-6:
        raise ValueError("模型尺寸过小，无法生成中性光预览")
    center = (lower + upper) * 0.5
    destination.mkdir(parents=True, exist_ok=True)
    for obj in scene.objects:
        if obj.type == "LIGHT":
            obj.hide_render = True
    world = bpy.data.worlds.new("QC Neutral World")
    if world.node_tree is None:
        world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.65, 0.65, 0.65, 1)
    background.inputs["Strength"].default_value = 0.48
    scene.world = world
    camera = bpy.data.objects.new("QC Camera", bpy.data.cameras.new("QC Camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = "ORTHO"
    camera.data.ortho_scale = span * 1.45
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.use_white_balance = True
    scene.view_settings.white_balance_temperature = NEUTRAL_TEMPERATURE_K
    scene.view_settings.white_balance_tint = 0
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 12
    scene.cycles.use_denoising = True
    scene.render.resolution_x = scene.render.resolution_y = resolution
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    front = Vector(FRONT_VECTORS[front_axis])
    side = Vector((0, 0, 1)).cross(front)
    paths = {}
    for label, direction, elevation in (("front", front, 0.28), ("back", -front, 0.24), ("side", side, 0.22)):
        angle = direction + Vector((0, 0, elevation))
        camera.location = center + angle.normalized() * span * 2.1
        camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()
        paths[label] = destination / f"{source.stem}-neutral-{label}.png"
        scene.render.filepath = str(paths[label].resolve())
        bpy.ops.render.render(write_still=True)
    return paths


def object_mesh_report(obj, weld_distance, reverse_faces=None):
    mesh = bmesh.new()
    try:
        mesh.from_mesh(obj.data)
        report = inspect_mesh(
            mesh, weld_distance, world=obj.matrix_world.to_3x3(), reverse_faces=reverse_faces,
        )
    finally:
        mesh.free()
    points = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
    bounds = {
        "min": [min(point[axis] for point in points) for axis in range(3)],
        "max": [max(point[axis] for point in points) for axis in range(3)],
    } if points else None
    report.update(
        name=obj.name,
        world_bounds_xyz=bounds,
    )
    return report


def profile_values(profile):
    if profile is not None and not isinstance(profile, dict):
        raise ValueError("验收参数须为 JSON 对象")
    values = {
        "front_axis": "-Y",
        "ground_tolerance_m": 0.03,
        "origin_tolerance_m": 0.03,
        "max_components": 1,
        "min_component_area_fraction": 0.0,
        "dimensions_min_m": None,
        "dimensions_max_m": None,
    }
    if profile:
        if unknown := profile.keys() - values.keys():
            raise ValueError(f"未知验收参数：{', '.join(sorted(unknown))}")
        values.update(profile)

    def finite_number(value):
        return type(value) in {int, float} and math.isfinite(value)

    if not isinstance(values["front_axis"], str) or values["front_axis"] not in FRONT_VECTORS:
        raise ValueError(f"front_axis 须为 {', '.join(FRONT_VECTORS)} 之一")
    for key in ("ground_tolerance_m", "origin_tolerance_m", "min_component_area_fraction"):
        if not finite_number(values[key]) or values[key] < 0:
            raise ValueError(f"{key} 须为非负有限值")
    if values["min_component_area_fraction"] > 1:
        raise ValueError("min_component_area_fraction 须介于 0 和 1 之间")
    if type(values["max_components"]) is not int or values["max_components"] < 1:
        raise ValueError("max_components 须为正整数")
    lower, upper = values["dimensions_min_m"], values["dimensions_max_m"]
    if lower is not None or upper is not None:
        if not all(
            isinstance(bound, (list, tuple)) and len(bound) == 3
            and all(finite_number(value) and value > 0 for value in bound)
            for bound in (lower, upper)
        ) or any(lo > hi for lo, hi in zip(lower, upper)):
            raise ValueError("长宽高上下限须为两组有效 XYZ 正数，下限不得大于上限")
    return values


def result_of(passed, **data):
    return {"status": "PASS" if passed else "FAIL", **data}


def topology_checks(meshes, profile):
    total_area = sum(shell["area_m2"] for mesh in meshes for shell in mesh["components"])
    fragments = []
    for mesh in meshes:
        for shell in mesh["components"]:
            if total_area and shell["area_m2"] / total_area < profile["min_component_area_fraction"]:
                fragments.append({"mesh": mesh["name"], **shell})
    count = sum(mesh["face_components"] for mesh in meshes)
    inward = sum(mesh["normalized"]["inward_components"] for mesh in meshes)
    undetermined = sum(mesh["normalized"]["undetermined_components"] for mesh in meshes)
    return {
        "topology": result_of(
            summarize_asset(meshes) != "FAIL",
            failed_meshes=[mesh["name"] for mesh in meshes if mesh["status"] == "FAIL"],
        ),
        "components": result_of(
            0 < count <= profile["max_components"] and not fragments,
            count=count, max_components=profile["max_components"], tiny_fragments=fragments,
        ),
        "normals": result_of(
            undetermined == 0, inward_components=inward, undetermined_components=undetermined,
            correction="ON_LOD_EXPORT" if inward else "NONE",
        ),
    }


def placement_checks(meshes, roots, profile):
    bounds = [mesh["world_bounds_xyz"] for mesh in meshes if mesh["world_bounds_xyz"] is not None]
    lower = [min(box["min"][axis] for box in bounds) for axis in range(3)] if bounds else None
    upper = [max(box["max"][axis] for box in bounds) for axis in range(3)] if bounds else None
    sizes = [hi - lo for lo, hi in zip(lower, upper)] if lower is not None else None
    floor = lower[2] if lower is not None else None
    tolerance = profile["ground_tolerance_m"]
    min_allowed, max_allowed = profile["dimensions_min_m"], profile["dimensions_max_m"]
    dimensions = {"status": "NEEDS_PROFILE", "measured_m": sizes}
    if min_allowed is not None:
        dimensions = result_of(
            sizes is not None and all(lo <= size <= hi for lo, size, hi in zip(min_allowed, sizes, max_allowed)),
            measured_m=sizes, min_m=min_allowed, max_m=max_allowed,
        )
    origins = {root.name: list(root.matrix_world.translation) for root in roots}
    origin_tolerance = profile["origin_tolerance_m"]
    return {
        "ground": result_of(
            floor is not None and abs(floor) <= tolerance,
            blender_min_z_m=floor, gltf_min_y_m=floor, tolerance_m=tolerance,
        ),
        "dimensions": dimensions,
        "origin": result_of(
            bool(origins) and any(Vector(point).length <= origin_tolerance for point in origins.values()),
            scene_root_positions_m=origins, tolerance_m=origin_tolerance,
        ),
    }


def data_uri_bytes(uri):
    if not uri.startswith("data:"):
        return b""
    _, separator, payload = uri.partition(";base64,")
    try:
        return base64.b64decode(payload) if separator else b""
    except ValueError:
        return b""


def decoded_embedded_images(source, doc):
    available = {}
    for image in bpy.data.images:
        if packed := image.packed_file:
            # 读 size 会触发 Blender 延迟解码，刚导入时 has_data 可能为 False。
            resolution = tuple(image.size)
            if all(resolution) and image.has_data:
                available[hashlib.sha256(packed.data).digest()] = resolution

    dimensions = {}
    encoded_buffers = {}
    with source.open("rb") as stream:
        stream.seek(12)
        json_size, = struct.unpack("<I", stream.read(4))
        stream.seek(20 + json_size)
        chunk_header = stream.read(8)
        binary_size, chunk_type = struct.unpack("<I4s", chunk_header) if len(chunk_header) == 8 else (0, b"")
        binary_start = stream.tell()
        for index, image in enumerate(doc.get("images", [])):
            if "bufferView" not in image:
                payload = data_uri_bytes(image.get("uri", ""))
            else:
                view = doc["bufferViews"][image["bufferView"]]
                buffer_index = view["buffer"]
                uri = doc["buffers"][buffer_index].get("uri", "")
                start, byte_length = view.get("byteOffset", 0), view["byteLength"]
                end = start + byte_length
                payload = b""
                if uri:
                    if buffer_index not in encoded_buffers:
                        encoded_buffers[buffer_index] = data_uri_bytes(uri)
                    payload = encoded_buffers[buffer_index][start:end]
                elif buffer_index == 0 and chunk_type == b"BIN\0" and 0 <= start < end <= binary_size:
                    stream.seek(binary_start + start)
                    payload = stream.read(byte_length)
                if len(payload) != byte_length:
                    continue
            # 用真实嵌入内容匹配 Blender 图片，允许同名图与导入后自动重命名。
            if payload and (resolution := available.get(hashlib.sha256(payload).digest())):
                dimensions[index] = resolution
    return dimensions


def embedded_texture(doc, info, attributes, dimensions):
    if not info:
        return None
    coordinate = info.get("extensions", {}).get("KHR_texture_transform", {}).get("texCoord", info.get("texCoord", 0))
    if f"TEXCOORD_{coordinate}" not in attributes:
        return None
    texture = doc["textures"][info["index"]]
    index = texture.get("source")
    if index is None:
        # 与 Blender 默认导入顺序一致，其他通道用到的备用图不能替代损坏的主图。
        extensions = texture.get("extensions", {})
        index = extensions.get("EXT_texture_webp", {}).get("source")
        if index is None:
            index = extensions.get("KHR_texture_basisu", {}).get("source")
    if index not in dimensions:
        return None
    image = doc["images"][index]
    return {
        "image": image.get("name") or str(index), "image_index": index,
        "texcoord": coordinate, "resolution_px": dimensions[index],
    }


def pbr_check(source, doc, stage):
    dimensions = decoded_embedded_images(source, doc)
    reports = []
    for mesh in doc.get("meshes", []):
        for primitive_index, primitive in enumerate(mesh.get("primitives", [])):
            material_index = primitive.get("material")
            material = doc["materials"][material_index] if material_index is not None else {}
            pbr = material.get("pbrMetallicRoughness", {})
            attributes = primitive.get("attributes", {})
            albedo = embedded_texture(doc, pbr.get("baseColorTexture"), attributes, dimensions)
            normal = embedded_texture(doc, material.get("normalTexture"), attributes, dimensions)
            metal_rough = embedded_texture(doc, pbr.get("metallicRoughnessTexture"), attributes, dimensions)
            maps = dict(zip(MAP_NAMES, (albedo, normal, metal_rough, metal_rough)))
            missing = [name for name, texture in maps.items() if texture is None]
            reports.append({
                "mesh": mesh.get("name", ""),
                "primitive": primitive_index,
                "material": material.get("name", ""),
                "maps": maps,
                "missing": missing,
                "base_color_factor": pbr.get("baseColorFactor", [1, 1, 1, 1]),
                "unlit": "KHR_materials_unlit" in material.get("extensions", {}),
            })
    report = result_of(
        bool(reports) and all(not entry["missing"] and not entry["unlit"] for entry in reports),
        primitives=reports,
        texture_color_spaces={"albedo": "sRGB", "normal": "linear", "roughness": "linear", "metallic": "linear"},
        texture_channels={"roughness": "G", "metallic": "B"},
        neutral_reference_kelvin=NEUTRAL_TEMPERATURE_K,
        color_reference="预览采用固定中性白平衡，导出不包含场景灯光。底色贴图保留原像素。",
    )
    if stage == "whitebox":
        report["status"] = "SKIPPED_WHITEBOX"
    return report


def visual_checks(review, fingerprint, expected_axis):
    visual = {"status": "NEEDS_VISUAL_REVIEW", "reason": "需要当前 GLB 的外形复核记录"}
    matched_review = isinstance(review, dict) and review.get("asset_sha256") == fingerprint
    observed_axis = review.get("front_axis") if matched_review else None
    orientation = {
        "status": "NEEDS_VISUAL_REVIEW", "expected_blender_axis": expected_axis,
        "observed_blender_axis": observed_axis,
    }
    if isinstance(observed_axis, str) and observed_axis in FRONT_VECTORS:
        orientation["status"] = "PASS" if observed_axis == expected_axis else "FAIL"
    if review is not None and not matched_review:
        visual["reason"] = "复核记录缺少当前 GLB 的 SHA-256，或文件内容已经变化"
    elif matched_review:
        verdict = review.get("visual_verdict")
        findings = review.get("findings")
        if verdict in ("PASS", "FAIL") and isinstance(findings, list) and findings:
            visual = {"status": verdict, "findings": findings, "views": review.get("views", [])}
    return {"visual_review": visual, "orientation": orientation}


def inspect_loaded_asset(source, weld_distance, profile, visual_review, stage):
    document = glb_document(source)
    fingerprint = file_sha256(source)
    objects = sorted(bpy.context.scene.objects, key=lambda obj: obj.name)
    meshes = [object_mesh_report(obj, weld_distance) for obj in objects if obj.type == "MESH"]
    roots = set()
    for obj in objects:
        if obj.type in {"MESH", "ARMATURE"}:
            while obj.parent is not None:
                obj = obj.parent
            roots.add(obj)
    checks = topology_checks(meshes, profile)
    checks.update(placement_checks(meshes, sorted(roots, key=lambda obj: obj.name), profile))
    checks["pbr"] = pbr_check(source, document, stage)
    checks.update(visual_checks(visual_review, fingerprint, profile["front_axis"]))
    statuses = {check["status"] for check in checks.values()}
    outcome = "PASS"
    if "FAIL" in statuses:
        outcome = "FAIL"
    elif statuses & {"NEEDS_VISUAL_REVIEW", "NEEDS_PROFILE"}:
        outcome = "NEEDS_VISUAL_REVIEW"
    return {
        "asset": source.name,
        "asset_sha256": fingerprint,
        "blender_version": bpy.app.version_string,
        "stage": stage,
        "weld_distance_mesh_units": weld_distance,
        "asset_status": outcome,
        "profile": profile,
        "checks": checks,
        "armatures": [obj.name for obj in objects if obj.type == "ARMATURE"],
        "meshes": meshes,
    }


def inspect_asset(source: Path, weld_distance: float, *, profile=None, visual_review=None, stage="production") -> dict:
    validated_profile = profile_values(profile)
    load_glb(source)
    return inspect_loaded_asset(source, weld_distance, validated_profile, visual_review, stage)


def run_gate(
    source: Path, weld_distance: float, *, profile=None, visual_review=None, stage="production",
    lod_dir=None,
) -> dict:
    report = inspect_asset(source, weld_distance, profile=profile, visual_review=visual_review, stage=stage)
    if lod_dir is None or report["asset_status"] != "PASS" or stage != "production":
        return report
    from blender_lod import LODExportError, export_lods

    try:
        report["lods"] = export_lods(source, lod_dir, weld_distance, report)
    except (LODExportError, OSError, RuntimeError) as error:
        report["lod_export_error"] = str(error)
        report["asset_status"] = "FAIL"
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--weld-distance", type=float, default=1e-6)
    parser.add_argument("--profile", type=Path, help="按资产类别填写尺寸范围、朝向、离地容差与连通块数量")
    parser.add_argument("--visual-review", type=Path, help="绑定当前 GLB 指纹的外形及正面复核记录")
    parser.add_argument("--stage", choices=("whitebox", "production"), default="production")
    parser.add_argument("--lod-dir", type=Path, help="成品关卡通过才写入三个细节层级")
    parser.add_argument("--neutral-preview-dir", type=Path, help="输出固定中性白平衡的三视角 PBR 预览")
    parser.add_argument("--require-pass", action="store_true", help="报告结果未通过时，用非零状态退出")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
    if not math.isfinite(args.weld_distance) or args.weld_distance < 0:
        parser.error("顶点合并距离须为非负有限值")
    if args.source.suffix.lower() != ".glb" or not args.source.is_file():
        parser.error("请提供已存在的 GLB 文件")
    if args.report.suffix.lower() != ".json":
        parser.error("请提供 JSON 报告路径")
    if args.stage == "whitebox" and args.lod_dir is not None:
        parser.error("白模阶段用于外形验收，LOD 需在成品阶段导出")
    try:
        review = json.loads(args.visual_review.read_text(encoding="utf-8")) if args.visual_review else None
        profile = json.loads(args.profile.read_text(encoding="utf-8")) if args.profile else None
        report = run_gate(
            args.source.resolve(), args.weld_distance, profile=profile, visual_review=review,
            stage=args.stage, lod_dir=args.lod_dir,
        )
        if args.neutral_preview_dir:
            paths = render_neutral_views(
                args.source.resolve(), args.neutral_preview_dir, report["profile"]["front_axis"],
            )
            report["neutral_previews"] = {view: str(path) for view, path in paths.items()}
    except (ValueError, OSError) as error:
        parser.error(str(error))
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"关卡 A 结果：{report['asset_status']}，报告：{args.report}", flush=True)
    if args.require_pass and report["asset_status"] != "PASS":
        raise SystemExit(2)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    # 作为 Blender 脚本运行时，LOD 模块复用此模块中的导入与报告函数。
    sys.modules["blender_qc"] = sys.modules[__name__]
    main()
