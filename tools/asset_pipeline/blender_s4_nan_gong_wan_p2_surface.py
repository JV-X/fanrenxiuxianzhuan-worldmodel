"""按南宫婉 P2 外表坐标局部修饰底色与粗糙度，保留其余图集像素及原绑定。"""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import struct
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_rig import import_asset
from blender_s4_nan_gong_wan_collar import read_glb_payload
from blender_s4_nan_gong_wan_p2_rig import OUT
from blender_s4_nan_gong_wan_rig import render_views, smooth


SOURCE = OUT / "rigged.glb"
SOURCE_SHA = "3fc557ce7a09ecf317eba594a3ebca261c38fc02728d3739e96dbe74f1dcc1b2"


def weight_at(points):
    x, y, z = points.T
    face = 1 - smooth(-.152, -.136, y)
    # 避开眼部，用两条窄羽化带分别修正鼻翼底部和上唇边缘。
    nose = np.exp(-(((z - 1.493) / .0052) ** 2 + (x / .017) ** 4)) * face
    lip = np.exp(-(((z - 1.481) / .0060) ** 2 + (x / .025) ** 6)) * face
    back_hair = smooth(.030, .105, y) * smooth(.83, .99, z) * (1 - smooth(.052, .116, np.abs(x)))
    return nose, lip, back_hair


def raster_masks(mesh, size):
    data = mesh.data
    data.calc_loop_triangles()
    points = np.array([mesh.matrix_world @ vertex.co for vertex in data.vertices])
    uvs = np.array([entry.uv[:] for entry in data.uv_layers.active.data])
    layers = np.zeros((3, size, size), dtype=np.float32)
    for triangle in data.loop_triangles:
        vertices = points[list(triangle.vertices)]
        x, y, z = vertices.T
        potentially_face = (z.min() <= 1.513 and z.max() >= 1.460 and y.min() < -.137 and
                            x.min() < .040 and x.max() > -.040)
        potentially_hair = z.max() > .821 and y.max() > .035 and x.min() < .124 and x.max() > -.124
        if not potentially_face and not potentially_hair:
            continue
        uv = uvs[list(triangle.loops)].copy()
        uv[:, 1] = 1 - uv[:, 1]
        uv = uv * size - .5
        start = np.maximum(0, np.floor(uv.min(axis=0)).astype(int))
        end = np.minimum(size - 1, np.ceil(uv.max(axis=0)).astype(int))
        a, b, c = uv
        e1, e2 = b - a, c - a
        determinant = e1[0] * e2[1] - e1[1] * e2[0]
        if abs(determinant) < 1e-6 or np.any(end < start):
            continue
        yy, xx = np.ogrid[start[1]:end[1]+1, start[0]:end[0]+1]
        first = ((xx - a[0]) * e2[1] - (yy - a[1]) * e2[0]) / determinant
        second = (e1[0] * (yy - a[1]) - e1[1] * (xx - a[0])) / determinant
        inside = (first >= -.012) & (second >= -.012) & (first + second <= 1.012)
        if not inside.any():
            continue
        world = vertices[0] + first[inside, None] * (vertices[1] - vertices[0]) + second[inside, None] * (
            vertices[2] - vertices[0])
        local = layers[:, start[1]:end[1]+1, start[0]:end[0]+1]
        for index, weights in enumerate(weight_at(world)):
            local[index, inside] = np.maximum(local[index, inside], weights)
    # 沿 UV 岛边补两个像素供缩放过滤使用。
    for _ in range(2):
        extended = layers.copy()
        extended[:, 1:, :] = np.maximum(extended[:, 1:, :], .74 * layers[:, :-1, :])
        extended[:, :-1, :] = np.maximum(extended[:, :-1, :], .74 * layers[:, 1:, :])
        extended[:, :, 1:] = np.maximum(extended[:, :, 1:], .74 * layers[:, :, :-1])
        extended[:, :, :-1] = np.maximum(extended[:, :, :-1], .74 * layers[:, :, 1:])
        layers = extended
    return layers


def image_bytes(document, payload, slot):
    texture = document["textures"][slot["index"]]
    image = document["images"][texture["source"]]
    view = document["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    return image, payload[start:start + view["byteLength"]]


def change_color(base, masks):
    nose, lip, _ = masks
    result = base.copy()
    selected = (nose > .004) | (lip > .004)
    original = base[selected, :3].astype(np.float32) / 255
    luma = original @ np.array((.22, .68, .10))
    deep = 1 - smooth(.22, .63, luma)
    nose_weight = .65 * nose[selected] * deep
    lip_weight = .84 * lip[selected] * deep
    colors = original + nose_weight[:, None] * (np.array((.69, .54, .49)) - original)
    colors += lip_weight[:, None] * (np.array((.58, .35, .33)) - colors)
    result[selected, :3] = np.rint(np.clip(colors, 0, 1) * 255).astype(np.uint8)
    return result


def change_roughness(atlas, masks, base):
    _, _, hair = masks
    result = atlas.copy()
    selected = hair > .007
    lightness = base[selected, :3].astype(np.float32).max(axis=1) / 255
    dark_hair = 1 - smooth(.19, .43, lightness)
    weight = hair[selected] * dark_hair
    result[selected, 1] = np.rint(np.maximum(result[selected, 1], 154 * weight)).astype(np.uint8)
    result[selected, 2] = np.rint(result[selected, 2] * (1 - .55 * weight)).astype(np.uint8)
    return result


def replace_image(document, payload, image, content):
    payload += b"\x00" * ((-len(payload)) % 4)
    image["bufferView"] = len(document["bufferViews"])
    image["mimeType"] = "image/png"
    document["bufferViews"].append({"buffer": 0, "byteOffset": len(payload), "byteLength": len(content)})
    payload += content


def publish(path, document, payload):
    payload += b"\x00" * ((-len(payload)) % 4)
    document["buffers"][0]["byteLength"] = len(payload)
    serialized = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()
    serialized += b" " * ((-len(serialized)) % 4)
    path.write_bytes(struct.pack("<4sIIII", b"glTF", 2, 28 + len(serialized) + len(payload),
                                 len(serialized), 0x4E4F534A)
                     + serialized + struct.pack("<II", len(payload), 0x004E4942) + payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUT / "surface-study")
    parser.add_argument("--pillow-site", type=Path, required=True)
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if file_sha256(SOURCE) != SOURCE_SHA:
        raise ValueError("南宫婉 P2 绑定彩版原件指纹不符")
    sys.path.append(str(args.pillow_site))
    from PIL import Image

    meshes, _ = import_asset(SOURCE)
    skin = next(mesh for mesh in meshes if mesh.name == "NanGongWan_HD35")
    masks = raster_masks(skin, 4096)
    document, binary = read_glb_payload(SOURCE)
    payload = bytearray(binary)
    garment = next(mat for mat in document["materials"] if mat["name"] == "NanGongWan_BlueWhiteRobe")
    slots = garment["pbrMetallicRoughness"]
    base_image, base_png = image_bytes(document, binary, slots["baseColorTexture"])
    rm_image, rm_png = image_bytes(document, binary, slots["metallicRoughnessTexture"])
    normal_image, normal_data = image_bytes(document, binary, garment["normalTexture"])
    base = np.asarray(Image.open(BytesIO(base_png)).convert("RGBA"))
    rm = np.asarray(Image.open(BytesIO(rm_png)).convert("RGBA"))
    if base.shape != (4096, 4096, 4) or rm.shape != base.shape:
        raise ValueError("图集实际尺寸不同于 Studio 交付")
    edited = (("baseColor", base_image, base, change_color(base, masks)),
              ("metallicRoughness", rm_image, rm, change_roughness(rm, masks, base)))
    report = {"source_sha256": SOURCE_SHA, "normal_sha256": sha256(normal_data).hexdigest(), "edits": {}}
    for name, image, original, replacement in edited:
        buffer = BytesIO()
        Image.fromarray(replacement).save(buffer, format="PNG")
        count = int(np.count_nonzero(np.any(original != replacement, axis=-1)))
        if count == 0:
            raise ValueError(f"{name} 没有修改任何像素")
        report["edits"][name] = {"changed_texels": count, "edited_sha256": sha256(buffer.getbuffer()).hexdigest()}
        replace_image(document, payload, image, buffer.getvalue())
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    destination = output / "rigged.glb"
    publish(destination, document, payload)
    report["output_sha256"] = file_sha256(destination)
    (output / "surface-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    if not args.no_render:
        render_views(destination, "surface", output)


if __name__ == "__main__":
    main()
