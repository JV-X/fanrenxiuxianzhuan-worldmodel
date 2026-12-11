"""修顺南宫婉 P2 的鼻底、唇缘和簪花，保留绑定与 4K 材质。"""

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import face_components, file_sha256, object_mesh_report
from blender_rig import import_asset
from blender_s4_nan_gong_wan_p2_rig import OUT, export, texture_digests
from blender_s4_nan_gong_wan_rig import render_views, smooth
from blender_s4_nan_gong_wan_collar import read_glb_payload
from blender_s4_nan_gong_wan_p2_surface import image_bytes, publish, raster_masks, replace_image


SOURCE = OUT / "surface-study/rigged.glb"
SOURCE_SHA = "121540354ea10386e28b2781c62ef6c1aa91492d2e31540ede14163e47d4cfeb"


def soften_face(obj):
    matrix = obj.matrix_world
    points = np.asarray([tuple(matrix @ vertex.co) for vertex in obj.data.vertices])
    x, y, z = points.T
    front = 1 - smooth(-.149, -.138, y)
    # 保留唇珠，收平上唇断崖并抬出紧贴鼻底的人中。
    center = np.exp(-(x / .021) ** 4)
    lip_ridge = .00155 * np.exp(-((z - 1.4828) / .00265) ** 2)
    lip_fold = -.00190 * np.exp(-((z - 1.4778) / .0025) ** 2)
    philtrum = -.00215 * np.exp(-((z - 1.4875) / .0030) ** 2 - (x / .0095) ** 2)
    nose_tip = .00160 * np.exp(-((z - 1.4946) / .00345) ** 2 - (x / .011) ** 2)
    delta = front * center * (lip_ridge + lip_fold + philtrum + nose_tip)

    inverse = matrix.inverted()
    for vertex, before, move in zip(obj.data.vertices, points, delta, strict=True):
        if abs(move) < 1e-6:
            continue
        vertex.co = inverse @ Vector((before[0], before[1] + move, before[2]))
    obj.data.update()
    return {"affected_vertices": int(np.count_nonzero(abs(delta) >= 1e-6)),
            "maximum_depth_change_m": float(np.max(abs(delta)))}


def narrow_jewels(obj):
    topology = bmesh.new()
    topology.from_mesh(obj.data)
    bmesh.ops.remove_doubles(topology, verts=list(topology.verts), dist=1e-6)
    to_world = obj.matrix_world
    to_local = to_world.inverted()
    moved = {}
    report = []
    for shell in face_components(topology):
        if len(shell) not in {164, 168}:
            continue
        points = [to_world @ vertex.co for vertex in {v for f in shell for v in f.verts}]
        extent = np.asarray([tuple(point) for point in points])
        low, high = extent.min(0), extent.max(0)
        anchor = Vector((low + high) / 2)
        if anchor.y > -.064 or high[2] < 1.625:
            continue
        centered = (anchor.x, anchor.y, anchor.z)
        # 金属簪花贴回原入发点，前径收窄，纵向保留银叶轮廓。
        mount = Vector((0, .0020, -.0018))
        scale = (.67, .59, .73)
        for point in points:
            offset = point - anchor
            target = anchor + mount + Vector(tuple(offset[i] * scale[i] for i in range(3)))
            moved[tuple(round(v, 6) for v in point)] = to_local @ target
        report.append({"faces": len(shell), "attachment_before_m": centered, "scale": scale})
    topology.free()
    if len(report) != 3:
        raise ValueError(f"预计三簇簪花，实读 {len(report)}")
    for vertex in obj.data.vertices:
        key = tuple(round(v, 6) for v in to_world @ vertex.co)
        if key in moved:
            vertex.co = moved[key]
    obj.data.update()
    return report


def attenuate_lip_normal(path, masks, image_module):
    document, original_payload = read_glb_payload(path)
    payload = bytearray(original_payload)
    garment = next(mat for mat in document["materials"] if mat["name"] == "NanGongWan_BlueWhiteRobe")
    record, raw = image_bytes(document, original_payload, garment["normalTexture"])
    with image_module.open(BytesIO(raw)) as decoded:
        atlas = np.asarray(decoded.convert("RGBA")).copy()
    if atlas.shape != (4096, 4096, 4):
        raise ValueError("南宫婉的法线贴图尺寸发生变化")
    nose, lips, _ = masks
    weight = np.maximum(.72 * nose, .97 * lips)
    selected = weight > .008
    rgb = atlas[selected, :3].astype(np.float32)
    directions = rgb / 127.5 - 1
    directions[:, :2] *= 1 - weight[selected, None]
    directions[:, 2] = np.sqrt(np.maximum(0, 1 - np.sum(directions[:, :2] ** 2, axis=1)))
    encoded = np.rint(np.clip(directions * 127.5 + 127.5, 0, 255)).astype(np.uint8)
    changed = np.any(atlas[selected, :3] != encoded, axis=1)
    atlas[selected, :3] = encoded
    buffer = BytesIO()
    image_module.fromarray(atlas).save(buffer, format="PNG")
    replace_image(document, payload, record, buffer.getvalue())
    publish(path, document, payload)
    return int(np.count_nonzero(changed))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--no-render", action="store_true")
    parser.add_argument("--pillow-site", type=Path, help="局部缩减鼻唇法线图强度，需 Blender 版本对应的 Pillow")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    if file_sha256(SOURCE) != SOURCE_SHA:
        raise ValueError("南宫婉 P2 校色试件指纹不符")
    default_version = "rig-p2-studio-v3" if args.pillow_site else "rig-p2-studio-v2"
    output = (args.output or OUT.with_name(default_version)).resolve()
    output.mkdir(parents=True, exist_ok=True)
    parts, rig = import_asset(SOURCE)
    body = next(obj for obj in parts if obj.name == "NanGongWan_HD35")
    head = next(obj for obj in parts if obj.name == "NanGongWan_HeadAccessories")
    triangles = {obj.name: object_mesh_report(obj, 1e-6)["source_triangles"] for obj in parts}
    face = soften_face(body)
    jewels = narrow_jewels(head)
    destination = output / "rigged.glb"
    export(destination, parts, rig)
    material = "NanGongWan_BlueWhiteRobe"
    maps = texture_digests(destination, material)
    if maps != texture_digests(SOURCE, material):
        raise ValueError("近景几何修整改变了 4K 贴图字节")
    normal_texels = 0
    if args.pillow_site:
        sys.path.append(str(args.pillow_site))
        from PIL import Image

        normal_texels = attenuate_lip_normal(destination, raster_masks(body, 4096), Image)
        edited = texture_digests(destination, material)
        if (normal_texels == 0 or edited["normal"] == maps["normal"]
                or any(edited[channel] != maps[channel] for channel in ("baseColor", "metallicRoughness"))):
            raise ValueError("局部法线衰减修改了预期之外的图集")
        maps = edited
    result, rig = import_asset(destination)
    if rig is None or len(rig.data.bones) != 23:
        raise ValueError("骨架回读不完整")
    for obj in result:
        qc = object_mesh_report(obj, 1e-6)
        if qc["status"] != "PASS" or qc["source_triangles"] != triangles[obj.name]:
            raise ValueError((obj.name, qc["normalized"]))
    output_sha = file_sha256(destination)
    receipt = {"source_sha256": SOURCE_SHA, "output_sha256": output_sha, "pbr_4k_sha256": maps,
               "face": {**face, "normal_texels_changed": normal_texels}, "ornaments": jewels,
               "triangles": triangles, "bone_count": len(rig.data.bones)}
    (output / "rig-report.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    if not args.no_render:
        render_views(destination, "detail", output)


if __name__ == "__main__":
    main()
