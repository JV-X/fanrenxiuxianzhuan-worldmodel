"""在已经验动作的厉飞雨 GLB 上重绘脸和交领。"""

import argparse
import json
import math
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_s4_hanli_contacts import read_glb, write_glb
from blender_s4_li_feiyu import smooth_array as smooth


SOURCE_SHA = "064f5b92de958ff57433d7271dea946639aff52f052a5b2e3adc10d307c36949"
PORTRAIT_SHA = "1cb342135fd5f6d68ca398b7022833401c078377a75053d1e7da6d0dbc491fe8"


def repaint(pixels, portrait):
    height, width = pixels.shape[:2]
    v, u = np.mgrid[0:height, 0:width]
    z = v * (1.80 / (height - 1))
    angle = math.tau * ((u / (width - 1) - .057) / .855 - .5)
    face_x = np.cos(angle) * .088
    front = smooth(.18, .77, -np.sin(angle))
    side = abs(face_x)
    rgb = pixels[:, :, :3]

    def layer(color, mask):
        rgb[:] += (np.asarray(color) - rgb) * mask[..., None]

    # 原设计图中眼、鼻、唇和下巴按白模实测高度对齐，原片留验仅供比对。
    source_x = 416.5 + face_x * 665
    source_y = np.interp(z, [1.535, 1.555, 1.566, 1.586, 1.603, 1.6256, 1.642, 1.689],
                         [204, 191, 181, 163, 155, 142, 131, 108])
    source_y = portrait.shape[0] - 1 - source_y
    left, bottom = source_x.astype(int), source_y.astype(int)
    dx, dy = (source_x - left)[..., None], (source_y - bottom)[..., None]
    low = portrait[bottom, left] * (1 - dx) + portrait[bottom, left + 1] * dx
    high = portrait[bottom + 1, left] * (1 - dx) + portrait[bottom + 1, left + 1] * dx
    sampled = (low * (1 - dy) + high * dy)[:, :, :3]

    face = front * smooth(1.54, 1.557, z) * (1 - smooth(1.675, 1.692, z))
    face *= 1 - smooth(.052, .068, side)
    layer(sampled * np.array((1.06, 1.03, 1.01)), .94 * face)

    # 同一圆柱 UV 上的侧发在旧底色里被连成肤色。用下颌与鬓角分界保留独立发束。
    side_hair = smooth(.046, .057, side) * smooth(1.453, 1.494, z) * (1 - smooth(1.632, 1.672, z))
    side_hair *= 1 - smooth(.074, .086, side)
    temple = smooth(.045, .059, side) * smooth(1.634, 1.663, z) * (1 - smooth(1.689, 1.714, z))
    side_hair = np.maximum(side_hair, temple)
    side_hair *= smooth(.16, .55, -np.sin(angle))
    fibers = (.91 + .15 * np.sin(angle * 390 + z * 14) + .06 * np.sin(angle * 175))[..., None]
    layer(np.array((.055, .043, .045)) * fibers, side_hair)

    # 短领贴住内襟，长领越过胸口，末端同衣身平顺衔接。
    chest = front * smooth(1.17, 1.22, z) * (1 - smooth(1.504, 1.539, z))
    grain = (np.sin(816 * z) * np.sin(276 * angle))[..., None]
    layer(np.array((.087, .129, .207)) * (1 + .04 * grain), chest)
    short_lapel = face_x + .36 * (z - 1.397)
    long_lapel = face_x - .35 * (z - 1.41)
    under = (1 - smooth(.009, .012, abs(short_lapel))) * smooth(1.400, 1.412, z)
    over = (1 - smooth(.009, .014, abs(long_lapel))) * smooth(1.210, 1.258, z)
    neck = (1 - smooth(.013, .018, side - .40 * (z - 1.44))) * smooth(1.447, 1.481, z)
    layer((.61, .431, .348), neck * chest)
    layer(np.array((.141, .145, .159)) * (1 + .09 * grain), under * chest)
    layer(np.array((.221, .230, .252)) * (1 + .08 * grain), over * chest)
    piping = np.exp(-((long_lapel + .0098) / .00115) ** 2) * smooth(1.230, 1.271, z)
    layer((.298, .308, .333), .65 * piping * chest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("portrait", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if file_sha256(args.source) != SOURCE_SHA:
        raise ValueError("厉飞雨绑定件指纹与动作验收不符")
    if file_sha256(args.portrait) != PORTRAIT_SHA:
        raise ValueError("厉飞雨制作正视图指纹不符")
    document, original_views = read_glb(args.source)
    material = next(item for item in document["materials"] if item["name"] == "七玄门深蓝战袍")
    texture = document["textures"][material["pbrMetallicRoughness"]["baseColorTexture"]["index"]]
    image = document["images"][texture["source"]]
    view = image["bufferView"]
    if image["mimeType"] != "image/png" or any(row.get("bufferView") == view for row in document["accessors"]):
        raise ValueError("厉飞雨的底色贴图和蒙皮数据未独立存放")

    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary) / "original.png"
        base.write_bytes(original_views[view])
        bitmap = bpy.data.images.load(str(base))
        width, height = bitmap.size
        if width != height or width < 1024:
            raise ValueError("厉飞雨底色图尺寸与原绑定版不一致")
        pixels = np.empty(width * height * 4, dtype=np.float32)
        bitmap.pixels.foreach_get(pixels)
        reference = bpy.data.images.load(str(args.portrait.resolve()))
        ref_width, ref_height = reference.size
        if (ref_width, ref_height) != (832, 1248):
            raise ValueError("厉飞雨制作图必须为已对齐的 832×1248 正视图")
        reference_pixels = np.empty(ref_width * ref_height * 4, dtype=np.float32)
        reference.pixels.foreach_get(reference_pixels)
        repaint(pixels.reshape(height, width, 4), reference_pixels.reshape(ref_height, ref_width, 4))
        bitmap.pixels.foreach_set(pixels)
        bitmap.save(filepath=str(args.output / "portrait-basecolor.png"))

    views = original_views.copy()
    views[view] = (args.output / "portrait-basecolor.png").read_bytes()
    model = args.output / "LiFeiyu-portrait.glb"
    write_glb(model, document, views)
    checked, checked_views = read_glb(model)
    if checked != document or [index for index, (before, after) in
            enumerate(zip(original_views, checked_views, strict=True)) if before != after] != [view]:
        raise ValueError("除底色贴图外的 GLB 数据发生改变")
    report = {"source_sha256": SOURCE_SHA, "output_sha256": file_sha256(model),
              "portrait_sha256": PORTRAIT_SHA, "unchanged_buffer_views": len(original_views) - 1, "changed_image": image["name"], "paid_points": 0}
    (args.output / "portrait-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
