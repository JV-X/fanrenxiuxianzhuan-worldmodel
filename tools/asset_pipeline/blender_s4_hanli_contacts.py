"""移除韩立已验收 GLB 的束发误交细条，并按原规则重测静姿和鞋尖。"""

import argparse
import json
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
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


def inspect_contacts(path):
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
    strip, hair, ring = (in_tile(uvs[loops], tile).all(axis=1) for tile in (STRIP_TILE, HAIR_TILE, RING_TILE))
    return {
        "triangles": len(rest.triangles),
        "strip_triangles": int(strip.sum()),
        "contact_candidates": len(pairs),
        "with_strip": int(strip[pairs].any(axis=1).sum()),
        "strip_main_hair_candidates": int((strip[pairs].any(axis=1) & hair[pairs].any(axis=1)).sum()),
        "band_main_hair_candidates": int((ring[pairs].any(axis=1) & hair[pairs].any(axis=1)).sum()),
        "without_strip": int((~strip[pairs].any(axis=1)).sum()),
        "shoe_flex": measure_flex(meshes, rig),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("formal", type=Path)
    parser.add_argument("output", type=Path)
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
    destinations = {
        level: output / (Path(source.name) if level == "HanLi" else Path("lods") / source.name)
        for level, (source, _, _) in jobs.items()
    }
    receipt = output / "repair-report.json"
    sources = {source.resolve(strict=True) for source, _, _ in jobs.values()}
    for destination in (*destinations.values(), receipt):
        resolved = destination.resolve()
        if not resolved.is_relative_to(output) or resolved in sources:
            raise ValueError(f"输出路径可能覆盖正式模型：{destination}")
    output.mkdir(parents=True, exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(prefix=".topknot-", dir=output) as tmp:
        staging = Path(tmp)
        for level, (source, source_sha256, strip_faces) in jobs.items():
            if file_sha256(source) != source_sha256:
                raise ValueError(f"{level} 的指纹和关卡 A 交付记录不同")
            target = staging / source.name
            patch = remove_topknot_strip(source, target, strip_faces)
            before, after = inspect_contacts(source), inspect_contacts(target)
            if level in audit and before["contact_candidates"] != audit[level]["touching_triangle_pairs"]:
                raise ValueError(f"{level} 基线接触总数与已有回执不同")
            if before["strip_triangles"] != strip_faces or after["strip_triangles"] or after["with_strip"]:
                raise ValueError(f"{level} 重导入后的细条剔除验证失败")
            if not before["strip_main_hair_candidates"] or before["without_strip"] != after["contact_candidates"]:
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
