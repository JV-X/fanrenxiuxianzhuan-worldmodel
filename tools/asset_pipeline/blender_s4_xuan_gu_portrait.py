"""让玄骨正斜近景的脸部补面复用连续底色，保留眼、领与护喉。"""

import argparse
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_s4_xuan_gu_appearance import FACE_BOUNDS, chart_material, color_mix, face_color, line, smooth


SOURCE_SHA = "6bafde2042a05a6c96327ce522b0062f0b0144716e31eee838737eb0a6aec9be"
V9_SHA = "62dbc34f7eb5aba6e58ec7ac7cb3250b32d31964fcfd89473f89b6655efafadc"
PORTRAIT_SOURCES = {SOURCE_SHA: (9, "XuanGu_FaceV7"), V9_SHA: (10, "XuanGu_FaceV9")}


def visible_polygons(body, *, jaw_only):
    result = set()
    to_mesh = body.matrix_world.inverted()
    center = Vector((0, -.135, 0))
    for angle in (-43, -26, 0, 26, 43):
        radians = math.radians(angle)
        front = Vector((math.sin(radians), -math.cos(radians), 0))
        right = Vector((math.cos(radians), math.sin(radians), 0))
        direction = to_mesh.to_3x3() @ -front
        for x in np.linspace(-.076, .076, 94):
            for z in np.linspace(1.565 if jaw_only else 1.573, 1.705, 94 if jaw_only else 86):
                origin = to_mesh @ (center + .45 * front + float(x) * right + Vector((0, 0, z)))
                hit, _, _, index = body.ray_cast(origin, direction)
                if hit:
                    result.add(index)
    return result


def repair_projection(body, face_slot, visible, *, jaw_only):
    data = body.data
    uv = data.uv_layers.active.data
    left, right, lower, upper = FACE_BOUNDS
    heights = (1.573, 1.594, 1.625, 1.65, 1.672, 1.704)
    edge = (.047, .054, .067, .068, .068, .056)
    repaired = []
    for polygon in data.polygons:
        if polygon.material_index == face_slot or polygon.index not in visible:
            continue
        position = body.matrix_world @ polygon.center
        x, y, z = position
        if jaw_only:
            # 左斜下颌只收正面皮肤零散的 UV，颈侧仍走深色领口图集。
            selected = 1.565 < z < 1.583 and y < -.113 and abs(x) < .043
        else:
            selected = y <= -.095 and heights[0] < z < heights[-1] and abs(x) <= np.interp(z, heights, edge)
        if not selected:
            continue
        polygon.material_index = face_slot
        repaired.append({"polygon": polygon.index, "center": list(position), "prior_normal": list(polygon.normal)})
        for index in polygon.loop_indices:
            corner = body.matrix_world @ data.vertices[data.loops[index].vertex_index].co
            uv[index].uv = ((corner.x - left) / (right - left), (corner.z - lower) / (upper - lower))
    return repaired


def portrait_color(x, z):
    color = face_color(x, z)
    cheek = line(np.abs(x) - .054, .019) * smooth(1.587, 1.632, z)
    nose = line(np.abs(x) - .009, .0048) * line(z - 1.633, .019)
    subnasal = line(x, .0155) * line(z - 1.6065, .0052)
    jaw = (1 - smooth(1.579, 1.598, z)) * line(np.abs(x) - .030, .027)
    shadow = np.clip(.18 * cheek + .24 * nose + .19 * subnasal + .29 * jaw, 0., .41)
    color = color_mix(color, (.29, .171, .141), shadow)
    lip = z - (1.5929 + .00155 * (x / .0228) ** 2)
    width = 1 - smooth(.012, .024, abs(x))
    color = color_mix(color, (.358, .165, .146), .32 * line(lip + .0014, .0031) * width)
    color = color_mix(color, (.13, .053, .052), .57 * line(lip, .00075) * width)
    pores = np.sin(10611 * x + 3891 * z) * np.sin(8641 * z - 4948 * x)
    return np.clip(color + .004 * pores[..., None], 0, 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = args.source.resolve()
    output = args.output.resolve()
    source_sha = file_sha256(source)
    if source_sha not in PORTRAIT_SOURCES:
        raise ValueError("玄骨连续下袍底稿指纹不一致")
    revision, material_name = PORTRAIT_SOURCES[source_sha]
    jaw_only = revision == 10
    output.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(source))

    body = bpy.data.objects["XuanGu_00"]
    face_slot, = (index for index, material in enumerate(body.data.materials) if material.name == material_name)
    visible = visible_polygons(body, jaw_only=jaw_only)
    repair = repair_projection(body, face_slot, visible, jaw_only=jaw_only)
    if (jaw_only and not 1 <= len(repair) <= 65) or (not jaw_only and len(repair) != 55):
        raise ValueError(f"玄骨可见补面数量异常，实测 {len(repair)}")
    face = chart_material(output, f"XuanGu_FaceV{revision}", FACE_BOUNDS, portrait_color, .62, 768)
    body.data.materials[face_slot] = face
    model = output / f"XuanGu-portrait-v{revision}.glb"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(model.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", export_skins=True,
                              export_animations=False, export_all_influences=True)
    report = {"source_sha256": source_sha, "asset_sha256": file_sha256(model), "faces": repair, "paid_points": 0}
    (output / "portrait-repair.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
