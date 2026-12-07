"""局部修整韩立已验收 GLB，并按原规则重测静姿和鞋尖。"""

import argparse
import json
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
from mathutils.bvhtree import BVHTree
sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_rig import import_asset, intersection_overlaps, mesh_snapshot, reset_pose, seam_pairs
from blender_s4_hanli_toes import measure_flex


GLB_HEADER = struct.Struct("<4sII")
CHUNK_HEADER = struct.Struct("<I4s")
COMPONENT_DTYPES = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
COMPONENT_COUNTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
# S0 分件图集中的 26 号细条、15 号主发束、17 号发环。这里使用 GLB 的 UV 原点。
STRIP_TILE = ((.75, .203125), (.765625, .21875))
HAIR_TILE = ((.0625, .1875), (.125, .25))
RING_TILE = ((.71875, .21875), (.75, .25))
# 04 号裤片、08 号前裙和 27 号前裙侧层。
TROUSER_TILE = ((.75, .75), (1., 1.))
APRON_TILE = ((.75, .5), (1., .75))
SIDE_LAYER_TILE = ((.875, .25), (1., .375))
WAIST_TUCK_M = np.array((.62, 0., -.78)) * .013


def read_glb(path):
    raw = path.read_bytes()
    magic, version, length = GLB_HEADER.unpack_from(raw)
    json_length, json_tag = CHUNK_HEADER.unpack_from(raw, GLB_HEADER.size)
    json_start = GLB_HEADER.size + CHUNK_HEADER.size
    json_end = json_start + json_length
    bin_length, bin_tag = CHUNK_HEADER.unpack_from(raw, json_end)
    bin_start = json_end + CHUNK_HEADER.size
    if (magic, version, length, json_tag, bin_tag) != (b"glTF", 2, len(raw), b"JSON", b"BIN\0"):
        raise ValueError(f"需要 glTF 2.0 单缓冲 GLB：{path}")
    if bin_start + bin_length != length:
        raise ValueError(f"GLB 二进制段长度不符：{path}")
    document = json.loads(raw[json_start:json_end])
    if len(document["buffers"]) != 1 or document["buffers"][0].get("uri"):
        raise ValueError(f"GLB 缓冲并非单文件内嵌：{path}")
    views = []
    for view in document["bufferViews"]:
        if view["buffer"] != 0 or view.get("byteStride"):
            raise ValueError(f"GLB 缓冲布局与已验收文件不同：{path}")
        offset = view.get("byteOffset", 0)
        views.append(raw[bin_start + offset:bin_start + offset + view["byteLength"]])
    return document, views


def write_glb(path, document, views):
    binary = bytearray()
    for info, data in zip(document["bufferViews"], views, strict=True):
        info["byteOffset"] = len(binary)
        info["byteLength"] = len(data)
        binary.extend(data)
        binary.extend(b"\0" * (-len(data) % 4))
    document["buffers"][0]["byteLength"] = len(binary)
    encoded = json.dumps(document, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    encoded += b" " * (-len(encoded) % 4)
    length = GLB_HEADER.size + 2 * CHUNK_HEADER.size + len(encoded) + len(binary)
    with path.open("wb") as stream:
        stream.write(GLB_HEADER.pack(b"glTF", 2, length))
        stream.write(CHUNK_HEADER.pack(len(encoded), b"JSON"))
        stream.write(encoded)
        stream.write(CHUNK_HEADER.pack(len(binary), b"BIN\0"))
        stream.write(binary)


def packed_accessor(document, views, index):
    info = document["accessors"][index]
    if info.get("byteOffset") or info.get("sparse"):
        raise ValueError("候选网格应使用单独存放的连续访问器")
    raw = views[info["bufferView"]]
    values = np.frombuffer(raw, dtype=COMPONENT_DTYPES[info["componentType"]])
    return values.reshape(info["count"], COMPONENT_COUNTS[info["type"]])


def in_tile(uv, tile):
    low, high = tile
    return ((uv >= low) & (uv < high)).all(axis=-1)


def remove_topknot_strip(source, target, expected_strip_faces):
    document, views = read_glb(source)
    mesh, = document["meshes"]
    primitive, = mesh["primitives"]
    if primitive.get("mode", 4) != 4 or primitive.get("targets"):
        raise ValueError("目标须为已验收的单蒙皮三角网格")
    attributes = primitive["attributes"]
    indices = primitive["indices"]
    values = {role: packed_accessor(document, views, index) for role, index in attributes.items()}
    face_indices = packed_accessor(document, views, indices).reshape(-1, 3)
    vertices_to_cut = in_tile(values["TEXCOORD_0"], STRIP_TILE)
    corners_to_cut = vertices_to_cut[face_indices]
    faces_to_cut = corners_to_cut.all(axis=1)
    if not np.array_equal(corners_to_cut.any(axis=1), faces_to_cut):
        raise ValueError("细条仍与其他部件共享三角面")
    if faces_to_cut.sum() != expected_strip_faces:
        raise ValueError(f"图集区域应识别 {expected_strip_faces} 片细条，实得 {faces_to_cut.sum()}")
    strip_positions = values["POSITION"][vertices_to_cut]
    if not ((strip_positions[:, 1] > 1.67) & (abs(strip_positions[:, 0]) < .02)).all():
        raise ValueError("图集块包含头顶以外的顶点")
    skin, = document["skins"]
    head = next(i for i, node in enumerate(skin["joints"]) if document["nodes"][node]["name"] == "Head")
    for role in values:
        if role.startswith("WEIGHTS_"):
            weights = values[role][vertices_to_cut]
            joints = values[role.replace("WEIGHTS_", "JOINTS_")][vertices_to_cut]
            if np.any((weights > 0) & (joints != head)):
                raise ValueError("误交细条受 Head 以外的关节影响")

    remap = np.cumsum(~vertices_to_cut) - 1
    retained_faces = remap[face_indices[~faces_to_cut]].astype(face_indices.dtype).reshape(-1, 1)
    replacements = {attributes[role]: value[~vertices_to_cut] for role, value in values.items()}
    replacements[indices] = retained_faces
    changed_views = set()
    for index, replacement in replacements.items():
        info = document["accessors"][index]
        view = info["bufferView"]
        if view in changed_views:
            raise ValueError("目标网格不同属性不可复用同一缓冲视图")
        changed_views.add(view)
        views[view] = replacement.tobytes()
        info["count"] = len(replacement)
        if "min" in info:
            info["min"] = replacement.min(axis=0).tolist()
        if "max" in info:
            info["max"] = replacement.max(axis=0).tolist()
    write_glb(target, document, views)

    actual_document, actual_views = read_glb(target)
    if actual_document != document or actual_views != views:
        raise ValueError("重新读取候选时存在缓冲或结构变化")
    return {
        "removed_triangles": int(faces_to_cut.sum()),
        "removed_vertices": int(vertices_to_cut.sum()),
        "retained_triangles": len(retained_faces) // 3,
        "retained_vertex_attributes_and_weights_byte_exact": True,
        "materials_textures_skin_and_animation_data_byte_exact": True,
        "embedded_animations": len(document.get("animations", [])),
    }


def smooth_transition(values, low, high):
    unit = np.clip((values - low) / (high - low), 0., 1.)
    return unit**2 * (3. - 2. * unit), 6. * unit * (1. - unit) / (high - low)


def bounded_window(values, outer_low, inner_low, inner_high, outer_high):
    enter, enter_slope = smooth_transition(values, outer_low, inner_low)
    leave, leave_slope = smooth_transition(values, inner_high, outer_high)
    return enter * (1. - leave), enter_slope * (1. - leave) - enter * leave_slope


def tuck_right_waist(source, target):
    document, views = read_glb(source)
    mesh, = document["meshes"]
    primitive, = mesh["primitives"]
    attributes = primitive["attributes"]
    if primitive.get("mode", 4) != 4 or primitive.get("targets") or "TANGENT" in attributes:
        raise ValueError("腰胯修整需要已验收的单蒙皮三角网格和法线布局")
    position, normal, uv = (
        packed_accessor(document, views, attributes[name]) for name in ("POSITION", "NORMAL", "TEXCOORD_0")
    )
    x, height, forward = position.astype(np.float64).T
    side, d_side = bounded_window(x, -.212, -.158, -.139, -.082)
    vertical, d_vertical = bounded_window(height, .81, .875, .978, 1.024)
    front, d_front = bounded_window(forward, .065, .104, .167, .215)
    blend = side * vertical * front
    local = (blend > 0.) & in_tile(uv, TROUSER_TILE)
    triangles = packed_accessor(document, views, primitive["indices"]).reshape(-1, 3)
    if not local.any() or np.any(local[triangles].any(axis=1) & ~in_tile(uv[triangles], TROUSER_TILE).all(axis=1)):
        raise ValueError("腰胯修整区须完全位于 04 号裤片")
    _, group, counts = np.unique(position, axis=0, return_inverse=True, return_counts=True)
    if np.any(np.bincount(group[local], minlength=len(counts))[group[local]] != counts[group[local]]):
        raise ValueError("同位接缝两侧必须一并移动")

    fixed_position = position.copy()
    fixed_position[local] += blend[local, None] * WAIST_TUCK_M
    # 渐变过渡的变形梯度用于修正法线，材质和 UV 仍使用原文件。
    gradient = np.column_stack((d_side * vertical * front, side * d_vertical * front, side * vertical * d_front))[local]
    old_normal = normal[local].astype(np.float64)
    divisor = 1. + gradient @ WAIST_TUCK_M
    if divisor.min() <= 0.:
        raise ValueError("腰胯过渡可能折叠")
    adjusted_normal = old_normal - gradient * ((old_normal @ WAIST_TUCK_M) / divisor)[:, None]
    fixed_normal = normal.copy()
    fixed_normal[local] = adjusted_normal / np.linalg.norm(adjusted_normal, axis=1, keepdims=True)

    for name, values in (("POSITION", fixed_position), ("NORMAL", fixed_normal)):
        info = document["accessors"][attributes[name]]
        views[info["bufferView"]] = values.tobytes()
        if "min" in info:
            info["min"] = values.min(axis=0).tolist()
        if "max" in info:
            info["max"] = values.max(axis=0).tolist()
    write_glb(target, document, views)
    if read_glb(target) != (document, views):
        raise ValueError("重新读取候选时存在缓冲或结构变化")
    motion = np.linalg.norm(fixed_position[local] - position[local], axis=1)
    return {
        "moved_trouser_vertices": int(local.sum()),
        "max_vertex_shift_m": float(motion.max()),
        "affected_glb_xyz_min_m": position[local].min(axis=0).tolist(),
        "affected_glb_xyz_max_m": position[local].max(axis=0).tolist(),
        "index_uv_weights_and_texture_data_byte_exact": True,
    }


def measure_waist_visibility(rest, trousers, apron_layers):
    tree = BVHTree.FromPolygons(rest.points, rest.triangles.tolist(), all_triangles=True)
    layers = BVHTree.FromPolygons(rest.points, rest.triangles[apron_layers].tolist(), all_triangles=True)
    results = {}
    center = np.array((-.151, -.135, .94))
    offsets = (np.arange(180) + .5) / 180 * .20 - .10
    for degrees in (0, 20, 42, 61, 78):
        angle = np.deg2rad(degrees)
        camera = np.array((-np.sin(angle), -np.cos(angle), .04))
        camera /= np.linalg.norm(camera)
        horizontal = np.cross((0, 0, 1), camera)
        horizontal /= np.linalg.norm(horizontal)
        vertical = np.cross(camera, horizontal)
        total, depth_max = 0, 0.
        for row in center + camera + offsets[:, None] * vertical:
            for origin in row + offsets[:, None] * horizontal:
                hit, _, face, depth = tree.ray_cast(origin, -camera)
                if hit is None or not trousers[face]:
                    continue
                if not (-.195 < hit.x < -.12 and -.18 < hit.y < -.095 and .86 < hit.z < .998):
                    continue
                apron_depth = layers.ray_cast(origin, -camera)[3]
                if apron_depth is None or not 0. < apron_depth - depth < .016:
                    continue
                total += 1
                depth_max = max(depth_max, apron_depth - depth)
        results[str(degrees)] = {"visible_trouser_pixels": total, "max_depth_m": depth_max}
    return results


def waist_contacts(rest, pairs, uvs):
    trousers, front, side = (
        in_tile(uvs, tile).all(axis=1) for tile in (TROUSER_TILE, APRON_TILE, SIDE_LAYER_TILE)
    )
    inside = trousers[pairs].any(axis=1) & (front | side)[pairs].any(axis=1)
    centers = rest.points[rest.triangles[pairs[inside]]].mean(axis=(1, 2))
    x, y, z = centers.T
    near = (x < -.10) & (.84 < z) & (z < 1.0) & (y < -.08)
    return {
        "waist_trouser_apron_contact_pairs": int(near.sum()),
        "views_from_front_to_right_oblique": measure_waist_visibility(rest, trousers, front | side),
    }


def inspect_contacts(path, *, right_waist=False):
    meshes, rig = import_asset(path)
    reset_pose(rig)
    mesh, = meshes
    rest = mesh_snapshot(mesh)
    snapshots = {mesh.name: rest}
    tolerance = max(1e-6, float(np.linalg.norm(np.ptp(rest.points, axis=0))) * 1e-6)
    touching = intersection_overlaps(snapshots, {mesh.name: seam_pairs(rest, tolerance)}, snapshots)
    pairs = np.array(sorted(touching[mesh.name, mesh.name]), dtype=np.int32).reshape(-1, 2)

    uvs = np.empty((len(mesh.data.loops), 2), dtype=np.float32)
    mesh.data.uv_layers.active.data.foreach_get("uv", uvs.ravel())
    uvs[:, 1] = 1 - uvs[:, 1]
    mesh.data.calc_loop_triangles()
    loops = np.empty((len(rest.triangles), 3), dtype=np.int32)
    mesh.data.loop_triangles.foreach_get("loops", loops.ravel())
    corner_uvs = uvs[loops]
    strip, hair, ring = (in_tile(corner_uvs, tile).all(axis=1) for tile in (STRIP_TILE, HAIR_TILE, RING_TILE))
    report = {
        "triangles": len(rest.triangles),
        "strip_triangles": int(strip.sum()),
        "contact_candidates": len(pairs),
        "with_strip": int(strip[pairs].any(axis=1).sum()),
        "strip_main_hair_candidates": int((strip[pairs].any(axis=1) & hair[pairs].any(axis=1)).sum()),
        "band_main_hair_candidates": int((ring[pairs].any(axis=1) & hair[pairs].any(axis=1)).sum()),
        "without_strip": int((~strip[pairs].any(axis=1)).sum()),
        "shoe_flex": measure_flex(meshes, rig),
    }
    if right_waist:
        report.update(waist_contacts(rest, pairs, corner_uvs))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("formal", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--right-waist", action="store_true", help="从已验收的束发候选修整右前裤片")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    formal, output = args.formal.resolve(), args.output.resolve()
    if formal == output or output == formal / "lods":
        raise ValueError("输出不可覆盖韩立的正式 GLB")
    handoff = json.loads((formal / "A-report.json").read_text(encoding="utf-8"))
    audit = json.loads((formal / "static-contact" / "audit.json").read_text(encoding="utf-8"))
    jobs = {
        "HanLi": (formal / "HanLi.glb", handoff["asset_sha256"], 384),
        **{
            level: (formal / "lods" / f"{level}.glb", handoff["lods"][level]["sha256"], count)
            for level, count in {"LOD0": 384, "LOD1": 126, "LOD2": 50}.items()
        },
    }
    formal_sources = {source.resolve(strict=True) for source, _, _ in jobs.values()}
    if args.right_waist:
        topknot = formal / "static-contact" / "topknot-repair"
        handoff = json.loads((topknot / "A-report.json").read_text(encoding="utf-8"))
        previous = json.loads((topknot / "repair-report.json").read_text(encoding="utf-8"))
        if handoff["asset_status"] != "PASS" or any(row["status"] != "PASS" for row in handoff["lods"].values()):
            raise ValueError("需要关卡 A 和三个 LOD 检查均已通过的束发候选")
        jobs = {
            level: (
                topknot / row["candidate"],
                handoff["asset_sha256"] if level == "HanLi" else handoff["lods"][level]["sha256"],
                0,
            ) for level, row in previous.items()
        }
        audit = {
            level: {"touching_triangle_pairs": row["after"]["contact_candidates"]}
            for level, row in previous.items()
        }
    destinations = {
        level: output / (Path(source.name) if level == "HanLi" else Path("lods") / source.name)
        for level, (source, _, _) in jobs.items()
    }
    receipt = output / "repair-report.json"
    sources = formal_sources | {source.resolve(strict=True) for source, _, _ in jobs.values()}
    for destination in (*destinations.values(), receipt):
        resolved = destination.resolve()
        if not resolved.is_relative_to(output) or resolved in sources:
            raise ValueError(f"输出路径可能覆盖正式模型：{destination}")
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix=".hanli-contacts-", dir=output) as tmp:
        staging = Path(tmp)
        for level, (source, source_sha256, strip_faces) in jobs.items():
            if file_sha256(source) != source_sha256:
                raise ValueError(f"{level} 的指纹和关卡 A 交付记录不同")
            target = staging / source.name
            patch = tuck_right_waist(source, target) if args.right_waist else remove_topknot_strip(source, target, strip_faces)
            before, after = (inspect_contacts(path, right_waist=args.right_waist) for path in (source, target))
            if level in audit and before["contact_candidates"] != audit[level]["touching_triangle_pairs"]:
                raise ValueError(f"{level} 基线接触总数与已有回执不同")
            if before["strip_triangles"] != strip_faces or after["strip_triangles"] or after["with_strip"]:
                raise ValueError(f"{level} 重导入后的细条剔除验证失败")
            if args.right_waist:
                key = "views_from_front_to_right_oblique"
                if not all(row["visible_trouser_pixels"] for row in before[key].values()):
                    raise ValueError(f"{level} 基线没有在所有机位复现外露")
                if any(row["visible_trouser_pixels"] for row in after[key].values()):
                    raise ValueError(f"{level} 仍有右前裤片露出前裙")
                key = "waist_trouser_apron_contact_pairs"
                if after[key] >= before[key]:
                    raise ValueError(f"{level} 裙裤接触未得到改善")
            elif not before["strip_main_hair_candidates"] or before["without_strip"] != after["contact_candidates"]:
                raise ValueError(f"{level} 细条之外的接触候选数量发生变化")
            if before["band_main_hair_candidates"] != after["band_main_hair_candidates"]:
                raise ValueError(f"{level} 发带与主发束之间的接触数量发生变化")
            if before["shoe_flex"] != after["shoe_flex"]:
                raise ValueError(f"{level} 重新导入后的鞋尖弯折数据发生变化")
            results[level] = {
                "baseline_sha256": source_sha256, "candidate_sha256": file_sha256(target),
                "candidate": source.name, "patch": patch, "baseline": before, "after": after,
            }
            print(f"{level} 静姿候选 {before['contact_candidates']} → {after['contact_candidates']}", flush=True)
        for level, destination in destinations.items():
            results[level]["candidate"] = str(destination.relative_to(output))
            destination.parent.mkdir(parents=True, exist_ok=True)
        staged_receipt = staging / receipt.name
        staged_receipt.write_text(
            json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        for destination in destinations.values():
            (staging / destination.name).replace(destination)
        staged_receipt.replace(receipt)


if __name__ == "__main__":
    main()
