"""为毕神师和窟耀的闭合底模烘焙本地 PBR，保留闭壳拓扑。"""

import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_s4_qu_hun_material as atlas
from blender_qc import file_sha256, load_glb
from blender_s4_ji_yin_material import cloud_work, linear, mix, srgb, stroke, triangles

BASELINES = {
    "bi-shen-shi": (
        "local-sculpt-v2/Bi-Shen-Shi-whitebox-v2.glb", "第196集",
        "7ce1275ad59ac263af8ea4f8d18cb607bcb64a1ca97323905537495ee31f24b4",
        (1.535, 1.620, 1.682, 1.739, 1.792),
        (185, 158, 112, 71, 43),
    ),
    "ku-yao": (
        "pauldron-v6-replay/KuYao-pauldron-v6.glb", "第188集",
        "66c866327b833f01dde34404e1d2d5c3f020e4506183cd964a8a29dce46eea57",
        (1.553, 1.663, 1.708, 1.767, 1.813),
        (190, 151, 109, 66, 36),
    ),
}


def refine_shape(obj, role):
    points = np.array([obj.matrix_world @ vertex.co for vertex in obj.data.vertices])
    x, y, z = points.T
    width = np.abs(x)
    smooth = atlas.smooth
    front = 1 - smooth(-.111, -.078, y)
    if role == "bi-shen-shi":
        # 调整颊部过渡和后束下端，保留肩侧、腰和下摆的已核轮廓。
        cheek = np.exp(-((width - .050) / .021)**2 - ((z - 1.650) / .020)**2)
        eye = np.exp(-((width - .033) / .021)**2 - ((z - 1.682) / .006)**2)
        y += .0030 * front * cheek + .0025 * front * eye
        rear_tie = (1 - smooth(.010, .025, width)) * smooth(.052, .084, y)
        rear_tie *= smooth(1.453, 1.511, z) * (1 - smooth(1.527, 1.580, z))
        y += .013 * rear_tie
    else:
        # 轻收肩板交界的突边，只抚平靠近敌视线的最外沿。
        corner = np.exp(-((width - .273) / .022)**2 - ((z - 1.441) / .030)**2)
        y += .007 * corner * front
    inverse = obj.matrix_world.inverted()
    for vertex, point in zip(obj.data.vertices, points, strict=True):
        vertex.co = inverse @ Vector(point)
    obj.data.update()


def face_projection(role, points, normal, image, dye):
    x, y, z = points.T
    _, _, _, heights, rows = BASELINES[role]
    smooth = atlas.smooth
    height, width = image.shape[:2]
    u = np.clip((416 + x * 768) * width / 832, 0, width - 1.001)
    v = np.clip(np.interp(z, heights, rows) * height / 1248, 0, height - 1.001)
    ix, iy = u.astype(int), v.astype(int)
    du, dv = (u - ix)[:, None], (v - iy)[:, None]
    pixel = (1 - dv) * ((1 - du) * image[iy, ix] + du * image[iy, ix + 1])
    pixel += dv * ((1 - du) * image[iy + 1, ix] + du * image[iy + 1, ix + 1])
    skin = mix(linear((124, 89, 66)), linear((173, 133, 99)), dye)
    projected = smooth(.10, .80, -normal[:, 1]) * .90
    projected *= 1 - smooth(.064, .080, abs(x))
    return mix(skin, np.clip(pixel, 0, 1), projected)


def channels(role, points, normal, image):
    x, y, z = points.T
    width = abs(x)
    smooth = atlas.smooth
    fiber = .6 * np.sin(487 * z + 91 * x) * np.cos(421 * x + 282 * y) + .4 * np.sin(223 * y + 99 * z)
    dye = .53 + .12 * np.sin(46 * x - 47 * y + 36 * z) + .10 * np.cos(71 * z + 96 * y)
    embroidery = cloud_work(17 * (x + .41 * y), 16 * z)
    boot = 1 - smooth(.103, .226, z)
    leather = mix(linear((29, 23, 20)), linear((66, 47, 35)), dye + .14 * fiber)
    hands = smooth(.255, .312, width) * smooth(.754, .826, z) * (1 - smooth(.922, .972, z))
    rough = np.full_like(z, .74) + .025 * fiber
    metal = np.full_like(z, .02)
    relief = .00072 * fiber

    if role == "bi-shen-shi":
        red = mix(linear((105, 32, 36)), linear((160, 49, 55)), dye + .07 * fiber)
        red += embroidery[:, None] * linear((68, 37, 32))
        champagne = mix(linear((99, 82, 44)), linear((165, 131, 66)), dye + .075 * fiber)
        champagne += embroidery[:, None] * linear((46, 51, 31))
        cross = x - (.44 * (z - 1.12) + .038)
        red_mask = np.maximum(smooth(-.012, .027, cross), smooth(.013, .083, y))
        color = mix(champagne, red, red_mask)
        trim = stroke(cross, .017, .012) * smooth(.86, .94, z) * (1 - smooth(1.49, 1.55, z))
        cuff = stroke(z - .932 + .07 * (width - .25), .024, .024) * smooth(.255, .31, width)
        belt = stroke(z - 1.125, .035, .017) * (1 - smooth(.18, .225, width))
        center = (1 - smooth(.043, .061, np.hypot(x, z - 1.124))) * (1 - smooth(-.10, -.044, y))
        shoulder = (1 - smooth(-.173, -.129, x)) * smooth(1.341, 1.418, z) * (1 - smooth(1.676, 1.733, z))
        ornaments = np.maximum.reduce((trim * .78, cuff * .7, center, shoulder))
        bronze = mix(linear((106, 65, 23)), linear((222, 168, 61)), dye + .13 * np.cos(108 * y + 63 * z))
        color = mix(color, leather, belt)
        color = mix(color, bronze, ornaments)
        metal += ornaments * .60
        relief += .0010 * (trim + cuff) + .0017 * shoulder * embroidery
        neck_line = z - (1.403 + 1.95 * x * x)
        necklace = stroke(neck_line, .007, .009) * (1 - smooth(.130, .150, width))
        necklace *= (1 - smooth(-.044, .024, y)) * smooth(.33, .82, .5 + .5 * np.cos(228 * x))
        ear = (1 - smooth(1., 1.28, np.hypot((width - .076) / .019, (z - 1.603) / .024)))
        center_jade = np.exp(-((x + .206) / .023)**2 - ((z - 1.540) / .026)**2)
        jade = np.maximum(necklace, center_jade * shoulder * (1 - smooth(-.126, -.078, y)))
        hair = smooth(1.751, 1.782, z) * (1 - smooth(.028, .055, width))
        hair = np.maximum(hair, (1 - smooth(.016, .029, width)) * smooth(.059, .092, y) *
                          smooth(1.450, 1.485, z) * (1 - smooth(1.771, 1.793, z)))
        beard = stroke(x - .002, .025, .012) * stroke(z - 1.569, .013, .012) * (1 - smooth(-.092, -.062, y))
        head = smooth(1.501, 1.562, z) * (1 - smooth(.083, .111, width))
    else:
        ash = mix(linear((59, 69, 67)), linear((111, 126, 119)), dye + .09 * fiber)
        undersuit = mix(linear((28, 25, 23)), linear((70, 57, 46)), dye + .09 * fiber)
        garment = np.maximum(smooth(.115, .193, width), smooth(.015, .100, y))
        color = mix(undersuit, ash, garment)
        crest_base = smooth(1.308, 1.383, z) * (1 - smooth(1.557, 1.616, z))
        outer_feather = crest_base * smooth(.237, .296, width)
        plate = crest_base * smooth(.117, .161, width) * (1 - smooth(.235, .278, width))
        plate *= 1 - smooth(-.051, .102, y)
        bronze = mix(linear((87, 82, 62)), linear((158, 153, 120)), dye + .09 * fiber)
        coal = mix(linear((21, 30, 35)), linear((54, 67, 73)), dye)
        color = mix(color, bronze, plate)
        color = mix(color, coal, outer_feather)
        mantle = crest_base * smooth(.037, .113, y) * (1 - smooth(.249, .321, width))
        color = mix(color, coal, mantle * .58)
        tip_line = stroke((z - .34 * width) - 1.34, .011, .018) * outer_feather
        arm = smooth(.220, .285, width) * smooth(.854, .914, z) * (1 - smooth(1.105, 1.192, z))
        cuff = arm * smooth(.56, .90, .5 + .5 * np.cos(173 * z + 49 * width))
        color = mix(color, bronze, cuff)
        metal += .50 * plate + .53 * cuff
        relief += .00125 * (plate * embroidery + tip_line + cuff)
        ear = stroke(np.hypot((width - .076) / .017, (z - 1.616) / .030), .64, .1)
        jade = np.zeros_like(z)
        hair = smooth(1.794, 1.814, z) * (1 - smooth(.025, .049, width))
        beard = smooth(1.510, 1.542, z) * (1 - smooth(1.624, 1.650, z))
        beard *= (1 - smooth(.055, .078, width)) * (1 - smooth(-.092, -.060, y))
        head = smooth(1.533, 1.591, z) * (1 - smooth(.083, .109, width))

    color = mix(color, leather, boot)
    rough = (1 - boot) * rough + boot * .62
    skin = face_projection(role, points, normal, image, dye)
    color = mix(color, skin, np.maximum(head, hands))
    metal *= 1 - np.maximum(head, hands)
    color = mix(color, mix(linear((16, 18, 18)), linear((48, 36, 29)), dye + .10 * fiber), np.maximum(hair, beard))
    color = mix(color, bronze, ear * .88)
    color = mix(color, mix(linear((23, 83, 59)), linear((64, 153, 93)), dye), jade)
    rough = np.clip(rough - .22 * np.maximum(ear, jade) - .18 * metal, .25, .94)
    metal = np.clip(metal + ear * .47, 0, .78)
    return np.clip(color, 0, .95), rough, metal, relief


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=BASELINES)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source_path, episode, expected_sha, _, _ = BASELINES[args.role]
    source = args.folder / "whitebox" / source_path
    source_sha = file_sha256(source)
    if source_sha != expected_sha:
        raise ValueError("已闭合底模指纹变化，需重核局部改形坐标")
    reference = args.folder / "generated" / f"{args.role}-front-v1.png"
    load_glb(source.resolve())
    objects = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if len(objects) != 1:
        raise ValueError("本轮配色需要单个已修闭底模")
    obj, = objects
    obj.name = "".join(word.title() for word in args.role.split("-"))
    refine_shape(obj, args.role)
    sculpted = triangles(objects)[obj.name]
    atlas.SIZE = 1536
    atlas.smart_uv(objects)
    position, normals, ids = atlas.raster_atlas(objects)
    mask = ids != 0
    base = np.zeros_like(position)
    packed = np.zeros_like(position)
    relief = np.zeros_like(ids, dtype=np.float32)
    colors, rough, metal, relief[mask] = channels(args.role, position[mask], normals[mask], atlas.read_reference(reference))
    base[mask] = srgb(colors)
    packed[mask] = np.stack((np.ones_like(rough), rough, metal), axis=1)
    dy, dx = np.gradient(atlas.bleed(mask, relief))
    direction = np.stack((-180 * dx, -180 * dy, np.ones_like(dx)), axis=2)
    normal = .5 + .5 * direction / np.linalg.norm(direction, axis=2)[..., None]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    material = atlas.make_material(
        atlas.save_image(output, "basecolor", atlas.bleed(mask, base), False),
        atlas.save_image(output, "normal", normal, True),
        atlas.save_image(output, "metallic-roughness", atlas.bleed(mask, packed), True),
    )
    material.name = obj.name + "_LocalPBR"
    obj.data.materials.clear()
    obj.data.materials.append(material)
    for face in obj.data.polygons:
        face.material_index = 0

    model = output / (obj.name + "-local-pbr.glb")
    bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", export_animations=False)
    load_glb(model)
    reimported = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if len(reimported) != 1 or next(iter(triangles(reimported).values())) != sculpted:
        raise ValueError("烘焙导出后三角面或顶点坐标变化")
    report = {
        "source": str(source), "source_sha256": source_sha,
        "reference": str(reference), "reference_sha256": file_sha256(reference),
        "episode": episode, "output_sha256": file_sha256(model),
        "triangles": sculpted[0], "sculpted_triangles_sha256": sculpted[1], "covered_texels": int(mask.sum()),
        "added_tripo_credits": 0, "independent_holdout": "原片留验只在烘焙后看图",
    }
    (output / "bake-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
