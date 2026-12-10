"""给紫灵 P2 修闭身体烘焙本地 PBR，保留独立面纱的尺寸与挂点。"""

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_s4_qu_hun_material as atlas
from blender_qc import file_sha256, load_glb
from blender_s4_ji_yin_material import linear, mix, srgb, stroke, triangles


BODY_SHA = "fad6c2d7cfed0a40e1bf181fec172c0f7aa2b801212f9e2f057e5fa8a0c7893a"
VEIL_SHA = "e84daeb95cf43d6a06cf4e56c9888a8344ebdf98db46963752d5eca316661a73"
HAIR_PARTS = {17, 18}
GOLD_PARTS = {14, 20, 21, 22, 23, 24, 27, 29, 30, 35, 36, 37, 38, 39, 40, 41, 43, 49, 50, 54, 55}
GEM_PARTS = {15, 16, 31, 32, 42, 44, 45, 46, 47, 48, 51, 52}
STREAMERS = {2, 3, 4, 5, 6, 7}
FACE_PARTS = {0, 28, 33, 34, 53, 56, 57}


def photo_sample(reference, u, v):
    u = np.clip(u, 1, reference.shape[1] - 2)
    v = np.clip(v, 1, reference.shape[0] - 2)
    a, b = u.astype(int), v.astype(int)
    dx, dy = (u - a)[:, None], (v - b)[:, None]
    return (1 - dy) * ((1 - dx) * reference[b, a] + dx * reference[b, a + 1]) + dy * (
        (1 - dx) * reference[b + 1, a] + dx * reference[b + 1, a + 1])


def face_projection(reference, x, z):
    u = 650 + (x + .003) * 1125
    v = np.interp(z, (1.432, 1.448, 1.476, 1.504, 1.532, 1.56, 1.599),
                  (275, 271, 231, 205, 175, 151, 124))
    sampled = photo_sample(reference, u, v)
    sampled = np.clip(sampled, np.array((.19, .105, .11)), np.array((.97, .86, .84)))
    return np.where(sampled < .04045, sampled / 12.92, ((sampled + .055) / 1.055) ** 2.4)


def channels(part, points, normals, reference):
    x, y, z = points.T
    side = np.abs(x + .003)
    smooth = atlas.smooth
    around = np.arctan2(x, -y - .125)
    weave = .5 * np.sin(511 * x + 401 * y) * np.cos(466 * z) + .5 * np.sin(532 * z + 239 * y)
    folds = .51 + .19 * np.cos(45 * x + 19 * y + 6 * z) + .13 * np.sin(88 * x - 67 * y + 4 * z)
    silk = mix(linear((59, 38, 111)), linear((110, 75, 170)), folds + .09 * weave)
    gold = mix(linear((155, 111, 58)), linear((206, 166, 100)), folds + .08 * weave)
    pale_gold = mix(linear((171, 130, 77)), linear((229, 198, 145)), folds)
    skin = mix(linear((198, 147, 140)), linear((237, 199, 186)), .58 + .23 * folds)
    lanes = .5 + .5 * np.cos(1260 * x + 363 * y + 1.2 * np.sin(31 * z))
    locks = .5 + .5 * np.cos(135 * x + 67 * y + .95 * np.sin(8 * z))
    hair = mix(linear((17, 13, 25)), linear((51, 40, 61)), .15 + .35 * lanes + .25 * locks)
    roughness = np.full_like(x, .65)
    metallic = np.full_like(x, .04)
    relief = .00024 * weave
    color = silk.copy()

    if part in STREAMERS:
        pinstripe = .5 + .5 * np.cos(78 * x + 16 * y - 11 * z)
        color = mix(linear((73, 47, 130)), linear((140, 101, 190)), .42 + .33 * pinstripe + .10 * weave)
        roughness[:] = .67
    elif part in HAIR_PARTS or part == 19:
        color = hair
        roughness[:] = .47
        relief = .0013 * lanes + .0010 * locks
        if part == 19:
            chain = stroke(x + .003, .0014, .0011)
            bead = stroke((z * 111) % 1 - .5, .15, .12)
            color = mix(color, gold, chain * (.32 + .55 * bead))
            metallic += .6 * chain
    elif part in GOLD_PARTS:
        network = .5 + .5 * np.sin(231 * z + 157 * side + 44 * y)
        color = mix(gold, pale_gold, .52 * network)
        roughness[:] = .43
        metallic[:] = .44
        relief += .0018 * network
    elif part in GEM_PARTS:
        color = mix(linear((43, 24, 105)), linear((142, 100, 230)), np.clip(folds + .14 * weave, 0, 1))
        roughness[:] = .31
        metallic[:] = .28
    elif part in {8, 9}:
        sleeve_end = 1.154 - 1.11 * np.maximum(side - .208, 0)
        sleeve = smooth(sleeve_end - .016, sleeve_end + .011, z)
        cuff = stroke(z - sleeve_end, .006, .004)
        color = mix(skin, silk, sleeve)
        color = mix(color, gold, .74 * cuff)
        metallic += .26 * cuff
        roughness = .59 + .07 * sleeve
    elif part in {12, 13, 25, 26}:
        color = mix(linear((59, 42, 44)), gold, .38 + .29 * folds)
        metallic[:] = .27
        roughness[:] = .52
    elif part in {33, 34}:
        iris_distance = np.hypot((side - .0316) * .72, z - 1.5339)
        iris = 1 - smooth(.0040, .0066, iris_distance)
        pupil = 1 - smooth(.0020, .00325, iris_distance)
        color = mix(linear((178, 157, 162)), linear((66, 36, 116)), iris)
        color = mix(color, linear((23, 14, 29)), pupil)
        roughness[:] = .63
    elif part in {56, 57}:
        color = mix(hair, linear((67, 37, 49)), .31)
        roughness[:] = .59
    elif part in {28, 53}:
        color = mix(linear((148, 79, 87)), linear((194, 109, 112)), folds)
        roughness[:] = .55
    elif part == 0:
        neckline = 1.315 + .34 * side
        exposed = smooth(neckline - .005, neckline + .012, z) * (1 - smooth(.119, .163, side))
        shoulder = smooth(1.256, 1.283, z) * (1 - smooth(1.343, 1.37, z)) * smooth(.121, .139, side)
        exposed = np.maximum(exposed, shoulder) * (1 - smooth(1.605, 1.640, z))
        front = smooth(.18, .72, -normals[:, 1]) * (1 - smooth(-.173, -.143, y))
        face_height = smooth(1.437, 1.459, z) * (1 - smooth(1.574, 1.602, z))
        cheek = 1 - smooth(.040, .059, side)
        portrait = front * face_height * cheek
        skin = mix(skin, face_projection(reference, x, z), portrait * .94)
        face_width = np.interp(z, (1.439, 1.46, 1.488, 1.52, 1.548, 1.572, 1.591, 1.613),
                               (.032, .041, .049, .055, .055, .044, .026, .003))
        face_window = (1 - smooth(face_width - .004, face_width + .004, side))
        face_window *= (1 - smooth(-.154, -.129, y)) * (1 - smooth(1.582, 1.600, z))
        top_hair = smooth(1.422, 1.459, z) * (1 - face_window)
        back_width = np.interp(z, (.93, 1.02, 1.06, 1.13, 1.31, 1.49), (.042, .073, .103, .124, .121, .100))
        hair_back = smooth(.94, 1.035, z) * smooth(-.112, -.067, y) * (1 - smooth(back_width, back_width + .017, side))
        side_hair = smooth(1.198, 1.272, z) * smooth(.042, .057, side) * (1 - smooth(.097, .121, side))
        side_hair *= smooth(-.158, -.123, y) * (1 - smooth(1.442, 1.48, z))
        hair_mask = np.clip(np.maximum.reduce((top_hair, hair_back, side_hair)), 0, 1)
        color = mix(color, skin, exposed)
        color = mix(color, hair, hair_mask)
        roughness = mix(roughness[:, None], np.full_like(x, .69)[:, None], exposed)[:, 0]
        belt = stroke(z - (1.097 + .08 * np.cos(16 * x)), .043, .021)
        leaf_x = (side * 25 + .5) % 1 - .5
        leaf_y = ((z + .27 * side) * 21 + .5) % 1 - .5
        leaf = 1 - smooth(.26, .32, np.abs(leaf_x) + .82 * np.abs(leaf_y))
        thread = belt * leaf * .88 * (1 - exposed) * (1 - hair_mask) * (1 - smooth(-.107,-.015,y))
        long_seam = (stroke((around * 2.4 + .5) % 1 - .5, .012, .023) *
                     smooth(.04, .11, z) * (1 - smooth(1.02, 1.07, z)))
        thread = np.maximum(thread, .36 * long_seam) * (1 - hair_mask)
        color = mix(color, gold, thread)
        metallic += .39 * thread
        relief += .0013 * thread
        roughness = roughness * (1 - hair_mask) + .53 * hair_mask
        metallic *= 1 - exposed
    elif part == 1:
        foot = 1 - smooth(.067, .105, z)
        toe = (1 - smooth(-.205, -.177, y)) * foot
        strap = foot * stroke(y - (-.178 + .27 * (side - .066)), .007, .004)
        strap = np.maximum(strap, .80 * foot * stroke(y + .145 - .34 * (side - .066), .0055, .0035))
        color = mix(color, skin, toe)
        color = mix(color, gold, strap)
        metallic += .37 * strap
    else:
        embroidery = stroke(np.hypot((13 * around + .5) % 1 - .5, (15 * z + .5) % 1 - .5) - .24, .013, .021)
        color = mix(color, gold, .20 * embroidery)
        relief += .0012 * embroidery

    return np.clip(color, 0, .98), np.clip(roughness, .24, .93), np.clip(metallic, 0, .9), relief


def bake_atlas(output, objects, size, name, reference):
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
        color, roughness, metallic, height = channels(part, position[mask], normal[mask], reference)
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
    normal = np.stack((-42 * dx, -42 * dy, np.ones_like(dx)), axis=2)
    normal = .5 + .5 * normal / np.linalg.norm(normal, axis=2)[..., None]
    material = atlas.make_material(
        atlas.save_image(output, name + "-basecolor", srgb(base), False),
        atlas.save_image(output, name + "-normal", normal, True),
        atlas.save_image(output, name + "-metallic-roughness", packed, True),
    )
    material.name = name
    for obj in objects:
        obj.data.materials.clear()
        obj.data.materials.append(material)
    return coverage


def enrich_veil(output):
    silk = bpy.data.materials["ZiLing_Violet_Silk"]
    source = next(node for node in silk.node_tree.nodes if node.type == "TEX_IMAGE" and
                  node.image.colorspace_settings.name == "sRGB")
    image = source.image
    width, height = image.size
    pixels = np.empty(width * height * 4, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    pixels = pixels.reshape(height, width, 4)
    v, u = np.mgrid[0:height, 0:width].astype(np.float32)
    u /= width - 1
    v = 1 - v / (height - 1)
    edge = np.minimum(u, 1 - u)
    band = .050 + .088 * v
    scroll = .011 * np.sin(94 * v) + .003 * np.sin(189 * v)
    hem = stroke(edge - band - scroll, .0032, .0022)
    inner = .62 * stroke(edge - band - .026 + .75 * scroll, .0023, .0022)
    terminal = .67 * stroke(np.hypot((u - .5) * 1.15, v - .913) - .038, .0040, .0023)
    thread = np.maximum.reduce((hem, inner, terminal))
    thread *= atlas.smooth(.39, .72, v)
    pixels[:, :, :3] = mix(pixels[:, :, :3], np.array((.73, .49, .21), dtype=np.float32), .69 * thread)
    pixels[:, :, 3] = np.maximum(pixels[:, :, 3], .63 * thread)
    updated = bpy.data.images.new("ZiLing-Veil-embroidered-basecolor", width, height, alpha=True)
    updated.pixels.foreach_set(pixels.reshape(-1))
    updated.filepath_raw = str(output / "ZiLing-Veil-embroidered-basecolor.png")
    updated.file_format = "PNG"
    updated.save()
    updated.pack()
    source.image = updated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("character", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--size", type=int, choices=(1024, 2048), default=2048)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    character, output = args.character.resolve(), args.output.resolve()
    body = character / "whitebox-p2-separate-veil/ZiLing-P2-return-shells.glb"
    veil = character / "veil-candidate/static-fit-v3/ZiLing-veil-static-fit.glb"
    if file_sha256(body) != BODY_SHA or file_sha256(veil) != VEIL_SHA:
        raise ValueError("紫灵 P2 修闭体或面纱指纹不符")
    references = {side: character / f"generated/p2-separate-veil-input/ZiLing-P2-Apose-{side}.png"
                  for side in ("front", "back")}
    output.mkdir(parents=True, exist_ok=True)
    load_glb(body)
    meshes = sorted((obj for obj in bpy.context.scene.objects if obj.type == "MESH"), key=lambda obj: obj.name)
    before = triangles(meshes)
    if len(meshes) != 58:
        raise ValueError(f"紫灵 P2 修闭体需要 58 个分件，实际 {len(meshes)}")
    pixels = atlas.read_reference(references["front"])
    parts = {
        "ZiLing-portrait-and-ornaments": [obj for i, obj in enumerate(meshes) if
                                         i in FACE_PARTS | HAIR_PARTS | GOLD_PARTS | GEM_PARTS | {19}],
        "ZiLing-silk-and-sandals": [obj for i, obj in enumerate(meshes) if
                                   i not in FACE_PARTS | HAIR_PARTS | GOLD_PARTS | GEM_PARTS | {19}],
    }
    coverage = {name: bake_atlas(output, group, args.size, name, pixels) for name, group in parts.items()}
    exported = output / "ZiLing-P2-local-pbr.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(exported.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(exported), export_format="GLB", export_animations=False)
    load_glb(exported)
    material_meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    after = triangles(material_meshes)
    if before != after:
        raise ValueError("本地 PBR 回读后，修闭体的三角形几何出现差异")
    body_objects = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(veil), disable_bone_shape=True)
    veil_objects = list(set(bpy.context.scene.objects) - body_objects)
    veil_meshes = [obj for obj in veil_objects if obj.type == "MESH"]
    anchors = [obj.name for obj in bpy.context.scene.objects if obj.name.startswith("VeilMount_")]
    if len(veil_meshes) != 6 or len(anchors) != 3:
        raise ValueError("面纱需要六件网格及三个挂点")
    before_veil = triangles(veil_meshes)
    enrich_veil(output)
    independent = output / "ZiLing-P2-veil-embroidered.glb"
    bpy.ops.object.select_all(action="DESELECT")
    for obj in veil_objects:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(independent), export_format="GLB", use_selection=True,
                              export_animations=False)
    assembled = output / "ZiLing-P2-local-pbr-with-veil.glb"
    bpy.ops.export_scene.gltf(filepath=str(assembled), export_format="GLB", export_animations=False)
    load_glb(assembled)
    combined = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    combined_geometry = triangles(combined)
    if combined_geometry != before | before_veil:
        raise ValueError("戴纱合体回读出现坐标或三角形变更")
    load_glb(independent)
    standalone_geometry = triangles([obj for obj in bpy.context.scene.objects if obj.type == "MESH"])
    standalone_anchors = sorted(obj.name for obj in bpy.context.scene.objects if obj.name.startswith("VeilMount_"))
    if standalone_geometry != before_veil or standalone_anchors != sorted(anchors):
        raise ValueError("独立面纱回读出现坐标、三角形或挂点变更")
    report = {
        "source_sha256": BODY_SHA,
        "veil_source_sha256": VEIL_SHA,
        "veil_sha256": file_sha256(independent),
        "veil_geometry_status": "EXACT_TRIANGLE_MATCH",
        "reference_sha256": {side: file_sha256(path) for side, path in references.items()},
        "output_sha256": file_sha256(exported),
        "assembled_sha256": file_sha256(assembled),
        "atlas_size": args.size,
        "body_geometry_status": "EXACT_TRIANGLE_MATCH",
        "body_parts": len(meshes),
        "body_triangles": sum(value[0] for value in after.values()),
        "veil_parts": len(veil_meshes),
        "veil_anchors": sorted(anchors),
        "covered_texels_per_mesh": coverage,
        "maps_sha256": {path.name: file_sha256(path) for path in sorted(output.glob("*.png"))},
        "paid_points": 0,
    }
    (output / "bake-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"彩版回读 {len(meshes)} 个分件与 {report['body_triangles']} 个三角面逐点一致", flush=True)


if __name__ == "__main__":
    main()
