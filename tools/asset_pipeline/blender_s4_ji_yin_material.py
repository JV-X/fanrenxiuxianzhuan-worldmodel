"""用极阴 P2 修闭件绘制本地 PBR 图集并核对 GLB 回读。"""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_s4_qu_hun_material as atlas
from blender_qc import file_sha256, load_glb
from blender_s4_ji_yin_whitebox import FRONT_PAULDRON, beard_relief, gaussian, polygon_feather, smoothstep


SOURCE_SHA = "5afc0f49c0ad25c324e179504f7bf86964f8efe6245238473c177c64069df4d3"


def linear(rgb):
    color = np.asarray(rgb, dtype=np.float32) / 255
    return np.where(color < .04045, color / 12.92, ((color + .055) / 1.055) ** 2.4)


def srgb(color):
    return np.where(color < .0031308, 12.92 * color, 1.055 * color ** (1 / 2.4) - .055)


def mix(first, second, weight):
    weight = np.asarray(weight)[..., None]
    return first * (1 - weight) + second * weight


def stroke(distance, width, fade):
    return 1 - atlas.smooth(width, width + fade, np.abs(distance))


def cloud_work(horizontal, height):
    row = np.floor(height + .5)
    x = (horizontal + .5 * (row % 2) + .5) % 1 - .5
    y = (height + .5) % 1 - .5
    theta = np.arctan2(y, x)
    radius = np.hypot(x, y)
    return stroke(radius - .23 - .070 * np.cos(3 * theta + 1.2 * row), .017, .024)


def channels(part, points, refine):
    x, y, z = points.T
    side = np.abs(x)
    around = np.arctan2(x, -y + .012)
    smooth = atlas.smooth
    fiber = .55 * np.sin(370 * x + 399 * y) * np.cos(462 * z) + .45 * np.sin(582 * z + 201 * y)
    dye = .50 + .18 * np.sin(67 * x + 71 * y + 23 * z) + .17 * np.cos(39 * x - 38 * z + 55 * y)
    cloth = mix(linear((25, 37, 57)), linear((39, 61, 93)), dye + .07 * fiber)
    gold = mix(linear((100, 79, 45)), linear((163, 133, 72)), dye + .12 * fiber)
    color = cloth.copy()
    roughness = .73 + .023 * fiber
    metallic = np.full_like(x, .025)
    relief = .00055 * fiber

    if part == 1:
        # 从披肩的经向轮廓恢复连续叠鳞，各行错开半个鳞片。
        shoulder_low = 1.36 + .23 * np.maximum(side - .12, 0)
        shoulder = smooth(shoulder_low, shoulder_low + .031, z) * (1 - smooth(1.53, 1.57, z))
        shoulder *= np.maximum(smooth(.073, .125, side), smooth(.041, .081, y))
        scale_height = 29 * (z - .27 * side - .25 * y)
        row = np.floor(scale_height)
        cell = (18.5 * (x + .17 * y) + .5 * (row % 2)) % 1 - .5
        arch = (scale_height % 1) - .12 - .73 * cell * cell
        border = stroke(arch, .025, .049)
        brushed = .5 + .5 * np.cos(95 * cell + 22 * arch)
        scale_tint = np.clip(.30 + .35 * (scale_height % 1) + .17 * border + .095 * brushed, 0, 1)
        scales = mix(linear((16, 29, 49)), linear((46, 77, 123)), scale_tint)
        color = mix(color, scales, shoulder)
        roughness -= shoulder * (.21 + .07 * border)
        metallic += shoulder * (.26 + .09 * border)
        relief += shoulder * (.0049 * border + .0013 * brushed)

        collar_center = .123 - .32 * np.maximum(1.54 - z, 0)
        collar = stroke(side - collar_center, .013, .018) * smooth(1.36, 1.44, z) * (1 - smooth(1.554, 1.585, z))
        collar *= 1 - smooth(.046, .105, y)
        rib = .5 + .5 * np.sin(345 * z + 31 * around)
        collar_braid = stroke(side - collar_center - .018, .003, .005)
        collar_color = mix(linear((26, 31, 33)), gold, .09 + .24 * rib + .43 * collar_braid)
        color = mix(color, collar_color, collar)
        metallic += .42 * collar
        relief += .004 * collar * rib

        chest = (1 - smooth(.064, .104, side)) * (1 - smooth(-.081, -.045, y))
        chest *= smooth(1.20, 1.26, z) * (1 - smooth(1.47, 1.505, z))
        stitch = stroke((35 * (z - .55 * side)) % 1 - .27, .046, .06)
        color = mix(color, linear((30, 35, 46)), chest)
        color = mix(color, gold, chest * stitch * (1 - smooth(.020, .034, side)) * .61)
        metallic += .31 * chest * stitch

        cuff = smooth(.30, .40, side) * (1 - smooth(1.13, 1.21, z))
        cuff_motif = cloud_work(55 * (side + .22 * y), 22 * z)
        thread = cuff * np.maximum(cuff_motif * .75, .60 * stroke(z + 1.15 * side - 1.62, .003, .004))
        color = mix(color, gold, thread)
        relief += thread * .0016

        hood = smooth(1.51, 1.57, z)
        # 帽侧各一条卷纹，靠帽背中线留下深色布面。
        hood_angle = np.arctan2(side, -y - .023)
        u = (hood_angle - 1.59) / .86
        v = (z - 1.683) / .071
        theta = np.arctan2(v, u)
        loop = stroke(np.hypot(u, v) - .60 - .19 * np.cos(3 * theta + .38), .026, .035)
        hood_mark = hood * loop * smooth(1.59, 1.625, z) * smooth(.035, .051, side)
        color = mix(color, gold, hood_mark * .86)
        metallic += .37 * hood_mark
        relief += .0031 * hood_mark

        # 白模脸面和帽沿连在一个部件。根据帽口的宽度和深度划定肤色。
        face_width = np.interp(z, (1.535, 1.575, 1.625, 1.68, 1.733), (.042, .054, .057, .055, .029))
        face = (1 - smooth(face_width - .006, face_width + .006, side)) * smooth(1.527, 1.551, z)
        face *= (1 - smooth(1.714, 1.740, z)) * (1 - smooth(-.073, -.047, y))
        skin = mix(linear((96, 76, 65)), linear((157, 125, 103)), .44 + .34 * dye + .05 * fiber)
        eye_axis = 1.682 + .23 * (side - .028)
        brow = stroke(z - eye_axis - .007, .0019, .0025) * smooth(.013, .020, side) * (1 - smooth(.043, .051, side))
        age = stroke(z - (1.694 + .013 * np.cos(75 * x)), .0007, .0014)
        nasolabial = stroke(side - (.015 + .46 * (1.63 - z)), .0010, .0023)
        nasolabial *= smooth(1.594, 1.608, z) * (1 - smooth(1.625, 1.638, z))
        lip = stroke(z - (1.605 + .0013 * np.cos(112 * x)), .0018, .0019) * (1 - smooth(.024, .031, side))
        eye_line = 1.669 + .19 * (side - .028)
        eyelid = stroke(z - eye_line - .003, .00065, .0011)
        eyelid *= smooth(.012, .020, side) * (1 - smooth(.039, .052, side))
        crease = .70 * eyelid if refine else 0
        skin = mix(skin, linear((55, 42, 37)),
                   np.clip(.78 * brow + .38 * lip + .21 * age + .36 * nasolabial + crease, 0, 1))
        color = mix(color, skin, face)
        metallic *= 1 - face
        roughness = roughness * (1 - face) + .61 * face
        relief = relief * (1 - face) + face * (.0002 * fiber + .0017 * brow + .0007 * age)

        beard_width = np.interp(z, (1.528, 1.558, 1.584, 1.602), (.003, .021, .020, .011))
        beard = (1 - smooth(beard_width - .004, beard_width + .003, side)) * smooth(1.526, 1.542, z)
        beard *= (1 - smooth(1.591, 1.604, z)) * (1 - smooth(-.125, -.092, y))
        strands = .5 + .5 * np.cos(1620 * (x + .16 * (1.58 - z)) + .61 * np.sin(203 * z) + 32 * y)
        locks = .5 + .5 * np.cos(410 * (x + .16 * (1.58 - z)))
        silver_hair = mix(linear((55, 54, 53)), linear((144, 143, 134)), .13 + .43 * strands + .33 * locks)
        if refine:
            path = 550 * (x + .17 * (1.58 - z)) + .42 * np.sin(119 * z)
            seams = smooth(.70, .97, np.cos(path))
            silver_hair = mix(silver_hair, linear((69, 64, 59)), .84 * seams)
            beard *= smooth(1.535, 1.551, z + .006 * np.cos(path))
        color = mix(color, silver_hair, beard)
        relief += (.00045 * strands + .00038 * locks) * beard
    elif part in {12, 13}:
        thread = cloud_work(44 * (side + .30 * y), 25 * z)
        color = mix(linear((28, 38, 53)), gold, .75 * thread)
        relief += .0017 * thread
        metallic += .37 * thread
    elif part in {14, 15}:
        color = mix(linear((127, 89, 73)), linear((184, 141, 118)), dye + .08 * fiber)
        roughness[:] = .68
    elif part in {36, 37}:
        iris_radius = np.hypot((side - .027) * .94, z - 1.670)
        iris = 1 - smooth(.0041, .0054, iris_radius)
        pupil = 1 - smooth(.0020, .0027, iris_radius)
        sclera = (112, 105, 94) if refine else (173, 168, 155)
        color = mix(linear(sclera), linear((81, 64, 46)), iris)
        color = mix(color, linear((23, 19, 17)), pupil)
        roughness[:] = .34
    elif 17 <= part <= 35:
        color = mix(linear((123, 108, 76)), linear((218, 198, 139)), .16 + .52 * dye)
        roughness[:] = .42
        metallic[:] = .46
    elif part in {5, 16}:
        lattice = cloud_work(45 * x, 27 * z)
        belt = smooth(1.064, 1.085, z)
        braid = stroke((36 * z) % 1 - .26, .043, .057)
        thread = np.maximum(.70 * lattice, .73 * braid * belt)
        color = mix(cloth, linear((54, 38, 40)), .61 * belt)
        color = mix(color, gold, thread)
        metallic += .41 * thread
        roughness -= .13 * thread
        relief += .0038 * thread
    elif part in {10, 11}:
        sole = (1 - smooth(.013, .032, z))
        toe = (1 - smooth(-.156, -.092, y)) * (1 - smooth(.034, .075, z))
        color = mix(linear((23, 28, 37)), gold, .66 * np.maximum(sole, toe))
        roughness -= .095 * toe
        metallic += .32 * toe
    else:
        embroidery = cloud_work(7.7 * around, 13 * z)
        long_panel = part in {6, 7, 8, 9}
        accent = linear((62, 103, 128)) if long_panel else linear((45, 70, 99))
        color = mix(cloth, accent, embroidery * (.67 if long_panel else .26))
        relief += .0018 * embroidery
        if part == 2:
            color = mix(color, linear((22, 25, 33)), .65)

    return np.clip(color, 0, .98), np.clip(roughness, .24, .93), np.clip(metallic, 0, .9), relief


def triangles(objects):
    result = {}
    for obj in objects:
        obj.data.calc_loop_triangles()
        points = [tuple(obj.matrix_world @ vertex.co) for vertex in obj.data.vertices]
        faces = sorted(tuple(sorted(points[index] for index in face.vertices)) for face in obj.data.loop_triangles)
        digest = hashlib.sha256()
        for face in faces:
            digest.update(struct.pack("<9f", *(coordinate for point in face for coordinate in point)))
        result[obj.name] = (len(faces), digest.hexdigest())
    return result


def make_atlas(out, objects, size, name, refine):
    atlas.SIZE = size
    atlas.smart_uv(objects)
    position, normal, indices = atlas.raster_atlas(objects)
    base = np.zeros_like(position)
    packed = np.zeros_like(position)
    relief = np.zeros(indices.shape, dtype=np.float32)
    coverage = {}
    for index, obj in enumerate(objects, 1):
        mask = indices == index
        part = int(obj.name.rsplit("_", 1)[1])
        color, roughness, metallic, height = channels(part, position[mask], refine)
        base[mask] = color
        packed[mask] = np.stack((np.ones_like(roughness), roughness, metallic), axis=1)
        relief[mask] = height
        coverage[obj.name] = int(mask.sum())
    if min(coverage.values()) < 4:
        raise ValueError(f"图集分件覆盖不足 {coverage}")
    del position, normal
    mask = indices > 0
    base = atlas.bleed(mask, base)
    packed = atlas.bleed(mask, packed)
    relief = atlas.bleed(mask, relief)
    dy, dx = np.gradient(relief)
    normal = np.stack((-180 * dx, -180 * dy, np.ones_like(dx)), axis=2)
    normal = .5 + .5 * normal / np.linalg.norm(normal, axis=2)[..., None]
    material = atlas.make_material(
        atlas.save_image(out, name + "-basecolor", srgb(base), False),
        atlas.save_image(out, name + "-normal", normal, True),
        atlas.save_image(out, name + "-metallic-roughness", packed, True),
    )
    material.name = name
    for obj in objects:
        obj.data.materials.clear()
        obj.data.materials.append(material)
    return coverage



def refine_portrait(face, eyes):
    """局部改动闭壳坐标，保留原衣身分件及面连接。"""
    # 眼角的三角阴影来自眼袋处相邻面深度的突变。只放松下眼角深度。
    xyz = np.array([face.matrix_world @ vertex.co for vertex in face.data.vertices])
    side = abs(xyz[:, 0])
    eye_corner = np.maximum(np.exp(-((side - .015) / .0047) ** 2),
                            np.exp(-((side - .042) / .0058) ** 2))
    mask = eye_corner * np.exp(-((xyz[:, 2] - 1.664) / .0052) ** 2)
    mask *= 1 - atlas.smooth(-.129, -.121, xyz[:, 1])
    left, right = np.array([tuple(edge.vertices) for edge in face.data.edges]).T
    count = np.bincount(left, minlength=len(xyz)) + np.bincount(right, minlength=len(xyz))
    depth = xyz[:, 1].copy()
    for _ in range(4):
        totals = np.bincount(left, depth[right], minlength=len(depth))
        totals += np.bincount(right, depth[left], minlength=len(depth))
        depth += .46 * mask * (totals / np.maximum(count, 1) - depth)

    moves = {}
    for obj in (face, *eyes):
        inverse = obj.matrix_world.inverted()
        distances = []
        for vertex in obj.data.vertices:
            point = obj.matrix_world @ vertex.co
            x, y, z = point
            side = abs(x)
            if obj == face:
                front = 1 - smoothstep(-.088, -.058, y)
                point.y = depth[vertex.index]
                point.y -= .48 * front * beard_relief(x, z)
                # 加强肩甲外表的叠压边，袖与领口外的顶点保持原位。
                pauldron = polygon_feather(side, z, FRONT_PAULDRON, .025)
                band_z = 29 * (z - .27 * side - .25 * y)
                scallop = .5 * (int(band_z) % 2)
                cell = (18.5 * (x + .17 * y) + scallop) % 1 - .5
                arch = band_z % 1 - .12 - .73 * cell * cell
                point.y -= .0022 * front * pauldron * gaussian(arch, .18)
            else:
                sign = -1 if x < 0 else 1
                point.x = sign * (.027 + (side - .027) * 1.08)
                point.y -= .0003
            updated = inverse @ point
            distances.append((vertex.co - updated).length)
            vertex.co = updated
        obj.data.update()
        moves[obj.name] = {"changed_vertices": sum(offset > 1e-6 for offset in distances),
                           "max_displacement_m": max(distances)}
    return moves

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--size", type=int, choices=(1024, 2048), default=2048)
    parser.add_argument("--portrait-relief", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = args.source.resolve()
    out = args.output.resolve()
    if file_sha256(source) != SOURCE_SHA:
        raise ValueError("极阴 P2 修闭件指纹不符")
    references = {
        side: file_sha256(args.reference / f"p2-head-replacement-{side}.png")
        for side in ("front", "back")
    }
    out.mkdir(parents=True, exist_ok=True)
    load_glb(source)
    parts = sorted((obj for obj in bpy.context.scene.objects if obj.type == "MESH"), key=lambda obj: obj.name)
    if len(parts) != 38:
        raise ValueError(f"极阴 P2 修闭件应含 38 个分件，实际 {len(parts)}")
    moves = refine_portrait(parts[1], parts[36:38]) if args.portrait_relief else {}
    before = triangles(parts)
    upper = [obj for index, obj in enumerate(parts) if index == 1 or index >= 12]
    groups = {"JiYin-portrait-and-armor": upper, "JiYin-robe": [o for o in parts if o not in upper]}
    coverage = {name: make_atlas(out, group, args.size, name, args.portrait_relief) for name, group in groups.items()}
    exported = out / "JiYin-P2-local-pbr.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(exported.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(exported), export_format="GLB", export_animations=False)
    load_glb(exported)
    after = triangles([obj for obj in bpy.context.scene.objects if obj.type == "MESH"])
    if before != after:
        raise ValueError("上色 GLB 回读出现几何改动")
    report = {
        "source_sha256": SOURCE_SHA,
        "reference_sha256": references,
        "output_sha256": file_sha256(exported),
        "atlas_size": args.size,
        "geometry_status": "EXACT_TRIANGLE_MATCH",
        "portrait_relief": moves,
        "parts": len(parts),
        "triangles": sum(value[0] for value in after.values()),
        "covered_texels_per_mesh": coverage,
        "maps_sha256": {path.name: file_sha256(path) for path in sorted(out.glob("*.png"))},
        "paid_points": 0,
    }
    (out / "bake-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"彩版回读 {len(parts)} 个分件，{report['triangles']} 个三角面逐点一致", flush=True)


if __name__ == "__main__":
    main()
