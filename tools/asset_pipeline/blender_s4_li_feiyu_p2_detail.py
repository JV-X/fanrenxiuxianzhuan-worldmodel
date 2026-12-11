"""局部修整厉飞雨 P2 彩版的尾髻和鼻唇阴影。"""

import argparse
from io import BytesIO
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, object_mesh_report, render_neutral_views
from blender_rig import import_asset, mesh_snapshot
from blender_s4_li_feiyu import output_glb
from blender_s4_li_feiyu_p2 import ACTOR, render_closeup, texture_hashes
from blender_s4_nan_gong_wan_collar import read_glb_payload
from blender_s4_nan_gong_wan_p2_surface import image_bytes, publish, replace_image
from blender_s4_nan_gong_wan_rig import smooth


SOURCE = ACTOR / "rig-p2-studio-v1/rigged.glb"
SOURCE_SHA = "0424c69c83f7e20301ef5a9bbc9b163e78cd2cebc482ce1538eba5e41104a3f8"
OUTPUT = ACTOR / "rig-p2-studio-v3"
ATLAS = 4096


def tuck_knot(robe):
    points = mesh_snapshot(robe).points
    x, y, z = points.T
    inside = np.interp(z, (1.53, 1.55, 1.59, 1.62, 1.688, 1.735), (.092, .078, .068, .059, .049, .045))
    branch = smooth(inside - .003, inside + .009, y)
    branch *= smooth(1.526, 1.553, z) * (1 - smooth(1.672, 1.728, z))
    branch *= 1 - smooth(.026, .042, abs(x))
    tip = 1 - smooth(1.565, 1.724, z)
    # 上髻保留原连接处。收近细尾，再把下端提到露耳的高度。
    shift = np.column_stack((-.09 * branch * x, -.014 * branch, .046 * branch * tip))
    inverse = robe.matrix_world.to_3x3().inverted()
    affected = np.linalg.norm(shift, axis=1) > 1e-6
    for index in np.flatnonzero(affected):
        robe.data.vertices[index].co += inverse @ Vector(shift[index])
    robe.data.update()
    return {"vertices": int(np.count_nonzero(affected)),
            "maximum_shift_m": float(np.max(np.linalg.norm(shift, axis=1)))}


def facial_masks(robe):
    mesh = robe.data
    mesh.calc_loop_triangles()
    points = mesh_snapshot(robe).points
    uvs = np.asarray([entry.uv[:] for entry in mesh.uv_layers.active.data])
    weights = np.zeros((2, ATLAS, ATLAS), dtype=np.float32)
    for triangle in mesh.loop_triangles:
        corners = points[np.asarray(triangle.vertices)]
        x, y, z = corners.T
        if z.min() > 1.62 or z.max() < 1.559 or y.min() > -.116 or x.min() > .034 or x.max() < -.034:
            continue
        uv = uvs[np.asarray(triangle.loops)].copy()
        uv[:, 1] = 1 - uv[:, 1]
        uv = uv * ATLAS - .5
        lower = np.maximum(np.floor(uv.min(axis=0)).astype(int), 0)
        upper = np.minimum(np.ceil(uv.max(axis=0)).astype(int), ATLAS - 1)
        a, b, c = uv
        ab, ac = b - a, c - a
        determinant = ab[0] * ac[1] - ab[1] * ac[0]
        if abs(determinant) < 1e-6 or np.any(upper < lower):
            continue
        yy, xx = np.ogrid[lower[1]:upper[1]+1, lower[0]:upper[0]+1]
        u = ((xx - a[0]) * ac[1] - (yy - a[1]) * ac[0]) / determinant
        v = ((yy - a[1]) * ab[0] - (xx - a[0]) * ab[1]) / determinant
        island = (u >= -.01) & (v >= -.01) & (u + v <= 1.01)
        if not island.any():
            continue
        x, y, z = (corners[0] + u[island, None] * (corners[1] - corners[0]) +
                   v[island, None] * (corners[2] - corners[0])).T
        face = 1 - smooth(-.133, -.113, y)
        nose = np.exp(-((z - 1.602) / .0050) ** 2 - (x / .017) ** 4) * face
        lip = np.exp(-((z - 1.582) / .0056) ** 2 - (x / .023) ** 6) * face
        crop = weights[:, lower[1]:upper[1]+1, lower[0]:upper[0]+1]
        crop[:, island] = np.maximum(crop[:, island], (nose, lip))
    return weights


def correct_maps(path, masks, image_module):
    document, raw = read_glb_payload(path)
    payload = bytearray(raw)
    material, = document["materials"]
    nose, lip = masks
    mask = np.maximum(nose, lip)
    active = mask > .008
    result = {}
    for label, slot in (("albedo", material["pbrMetallicRoughness"]["baseColorTexture"]),
                        ("normal", material["normalTexture"])):
        record, data = image_bytes(document, raw, slot)
        with image_module.open(BytesIO(data)) as image:
            atlas = np.asarray(image.convert("RGBA")).copy()
        if atlas.shape != (ATLAS, ATLAS, 4):
            raise ValueError("厉飞雨彩版不是预期的 4K 图集。")
        original = atlas[active, :3]
        rgb = original.astype(np.float32)
        if label == "albedo":
            brightness = rgb @ np.array((.23, .64, .13))
            dark = 1 - smooth(42, 118, brightness)
            nose_weight = .53 * nose[active] * dark
            lip_weight = .51 * lip[active] * dark
            rgb += nose_weight[:, None] * (np.array((154, 107, 91)) - rgb)
            rgb += lip_weight[:, None] * (np.array((146, 90, 77)) - rgb)
        else:
            directions = rgb / 127.5 - 1
            directions[:, :2] *= 1 - np.maximum(.54 * nose[active], .69 * lip[active])[:, None]
            directions[:, 2] = np.sqrt(np.maximum(0, 1 - (directions[:, :2] ** 2).sum(axis=1)))
            rgb = (directions + 1) * 127.5
        replacement = np.rint(np.clip(rgb, 0, 255)).astype(np.uint8)
        atlas[active, :3] = replacement
        result[label] = int(np.count_nonzero(np.any(replacement != original, axis=1)))
        buffer = BytesIO()
        image_module.fromarray(atlas).save(buffer, format="PNG")
        replace_image(document, payload, record, buffer.getvalue())
    if not all(result.values()):
        raise ValueError("厉飞雨鼻唇修整未覆盖底色或法线。")
    publish(path, document, payload)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pillow-site", required=True, type=Path)
    parser.add_argument("--output", default=OUTPUT, type=Path)
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    sys.path.append(str(args.pillow_site))
    from PIL import Image

    if file_sha256(SOURCE) != SOURCE_SHA:
        raise ValueError("厉飞雨 Studio 彩版绑定件指纹不符。")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    meshes, rig = import_asset(SOURCE)
    robe = next(mesh for mesh in meshes if mesh.name == "LiFeiyu_RobeBody")
    original = {mesh.name: object_mesh_report(mesh, 1e-6)["source_triangles"] for mesh in meshes}
    weights = facial_masks(robe)
    knot = tuck_knot(robe)
    path = output / "rigged.glb"
    output_glb(path, [*meshes, rig])
    original_maps = texture_hashes(SOURCE)
    if texture_hashes(path) != original_maps:
        raise ValueError("尾髻几何修整改变了图集。")
    texels = correct_maps(path, weights, Image)
    corrected = texture_hashes(path)
    if corrected.keys() != original_maps.keys() or any(
            corrected[name]["metallicRoughness"] != value["metallicRoughness"]
            for name, value in original_maps.items()):
        raise ValueError("厉飞雨局部修整改变了金属粗糙度。")
    meshes, rig = import_asset(path)
    if not rig or len(rig.data.bones) != 23:
        raise ValueError("厉飞雨修整版骨架回读不完整。")
    for mesh in meshes:
        report = object_mesh_report(mesh, 1e-6)
        if report["status"] != "PASS" or report["source_triangles"] != original[mesh.name]:
            raise ValueError((mesh.name, report))
        for vertex in mesh.data.vertices:
            influences = [entry.weight for entry in vertex.groups if entry.weight > 0]
            if not 1 <= len(influences) <= 4 or abs(sum(influences) - 1) > 1e-5:
                raise ValueError("回读存在无绑定或未归一的顶点。")
    receipt = {"source_sha256": SOURCE_SHA, "output_sha256": file_sha256(path),
               "modified_knot": knot, "changed_texels": texels, "pbr_sha256": corrected,
               "triangles": original, "bones": len(rig.data.bones)}
    (output / "rig-report.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    if not args.no_render:
        render_neutral_views(path, output / "neutral", "-Y", resolution=800)
        render_closeup(path, output)


if __name__ == "__main__":
    main()
