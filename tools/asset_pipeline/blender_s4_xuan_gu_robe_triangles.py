"""对齐玄骨外袍和内返的三角划分，修复外袍图集的孤立暗块。"""

import argparse
import json
import math
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, object_mesh_report
from blender_s4_qu_hun_material import save_image
from blender_s4_xuan_gu_appearance import smooth
from blender_s4_xuan_gu_robe import CENTER_Y, ROWS, SECTORS, UV_INNER, WELD


SOURCE_SHA = "cba9b8cea1b016034ecdcbd8a0d934efce127318bfaeb21e012eb85f12f7b7ad"
LAYER_TRIANGLES = 2 * (ROWS - 1) * SECTORS


def section(vertex):
    angle = math.atan2(vertex.co.y - CENTER_Y, vertex.co.x)
    return round(vertex.co.z, 5), round(angle * SECTORS / math.tau) % SECTORS


def match_panels(robe):
    original = robe.data
    coordinates = [vertex.co.copy() for vertex in original.vertices]
    sections = [section(vertex) for vertex in original.vertices]
    if len(coordinates) != 2 * ROWS * SECTORS or len(set(sections)) * 2 != len(coordinates):
        raise ValueError("玄骨袍片内外轮廓无法逐点配对")
    hips = robe.vertex_groups["Hips"]
    if any(len(vertex.groups) != 1 or vertex.groups[0].group != hips.index or vertex.groups[0].weight != 1.
           for vertex in original.vertices):
        raise ValueError("玄骨袍片未完整使用腰骨蒙皮")

    original.calc_loop_triangles()
    original_uv = original.uv_layers.active
    triangles = [[] for _ in original.polygons]
    for tri in original.loop_triangles:
        triangles[tri.polygon_index].append(tuple(tri.loops))

    def section_at(loop):
        return sections[original.loops[loop].vertex_index]

    def corner_key(loops):
        return frozenset(section_at(loop) for loop in loops)

    def layer(polygon):
        levels = [original_uv.data[loop].uv.y for loop in polygon.loop_indices]
        if min(levels) > .93:
            return "lining"
        if max(levels) <= UV_INNER + 1e-5:
            return "outer"
        return "edge"

    diagonals = {}
    before = {"outer": set(), "lining": set()}
    for polygon in original.polygons:
        part = layer(polygon)
        if part == "edge":
            continue
        first, second = triangles[polygon.index]
        before[part].update((corner_key(first), corner_key(second)))
        if part == "outer":
            diagonals[corner_key(polygon.loop_indices)] = corner_key(set(first) & set(second))

    faces, uvs = [], []
    after = {"outer": set(), "lining": set()}
    for polygon in original.polygons:
        part = layer(polygon)
        loops = list(polygon.loop_indices)
        pieces = triangles[polygon.index]
        if part == "lining":
            # 与外袍沿同一条对角线分三角，避免弯折时两层用不同的平面插值。
            a, b, c, d = loops
            diagonal = diagonals[corner_key(loops)]
            if diagonal == corner_key((a, c)):
                pieces = ((a, b, c), (a, c, d))
            elif diagonal == corner_key((b, d)):
                pieces = ((a, b, d), (b, c, d))
            else:
                raise ValueError("玄骨内返缺少可对应的外袍对角线")
        if part != "edge":
            after[part].update(map(corner_key, pieces))
        for triple in pieces:
            faces.append(tuple(original.loops[loop].vertex_index for loop in triple))
            uvs.extend(original_uv.data[loop].uv.copy() for loop in triple)

    if after["outer"] != after["lining"] or len(after["outer"]) != LAYER_TRIANGLES:
        raise ValueError("玄骨外袍和内返的三角配对不完整")
    mesh_name = original.name
    mesh = bpy.data.meshes.new(mesh_name)
    mesh.from_pydata(coordinates, (), faces)
    mesh.update()
    for material in original.materials:
        mesh.materials.append(material)
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    uv = mesh.uv_layers.new(name=original_uv.name)
    for loop, coordinate in zip(uv.data, uvs, strict=True):
        loop.uv = coordinate
    robe.data = mesh
    robe.vertex_groups.new(name="Hips").add(list(range(len(coordinates))), 1., "REPLACE")
    bpy.data.meshes.remove(original)
    mesh.name = mesh_name
    return {
        "outer_triangles": len(after["outer"]),
        "matched_before": len(before["outer"] & before["lining"]),
        "matched_after": len(after["outer"] & after["lining"]),
    }


def repair_robe_texture(robe, output):
    material, = robe.data.materials
    shader = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    image_node, = (link.from_node for link in shader.inputs["Base Color"].links)
    image = image_node.image
    width, height = image.size
    if (width, height) != (768, 640):
        raise ValueError("玄骨外袍图集尺寸与旧版投影不一致")
    pixels = np.empty((height, width, 4), dtype=np.float32)
    image.pixels.foreach_get(pixels.ravel())
    color = pixels[:, :, :3]
    # 由跳跃和倒地的可见点反查到同一个孤立的旧材质暗块，用同一横行的蓝色衣料补齐。
    u = np.linspace(0., 1., width)
    v = np.linspace(0., 1., height)
    outside_dark_patch = ((u >= .808) & (u <= .817)) | ((u >= .876) & (u <= .890))
    reference = np.median(color[:, outside_dark_patch], axis=1)
    window_u = smooth(.812, .821, u) * (1 - smooth(.857, .871, u))
    window_v = smooth(.069, .083, v) * (1 - smooth(.169, .181, v))
    strength = window_u[None, :] * window_v[:, None]
    strength *= 1 - smooth(.50, .90, color[:, :, 2] / np.maximum(.001, reference[:, 2:]))
    count = int(np.count_nonzero(strength > .5))
    if not 900 <= count <= 1650:
        raise ValueError(f"玄骨图集孤立暗块面积超出定位范围，实测 {count} 像素")
    adjusted = color * (1 - strength[:, :, None]) + reference[:, None, :] * strength[:, :, None]
    image_node.image = save_image(output, "xuan-gu-robe-v11-basecolor", adjusted, False)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source, output = args.source.resolve(), args.output.resolve()
    source_sha = file_sha256(source)
    if source_sha != SOURCE_SHA:
        raise ValueError("玄骨下颌修整底稿指纹不一致")
    output.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(source))
    robe = bpy.data.objects["XuanGu_ContinuousRobe"]
    pairing = match_panels(robe)
    geometry = object_mesh_report(robe, WELD)
    if geometry["status"] != "PASS" or geometry["normalized"]["inward_components"]:
        raise ValueError("玄骨袍片重分三角后须保持外向闭壳")
    repaired_texels = repair_robe_texture(robe, output)

    model = output / "XuanGu-robe-v11.glb"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(model.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", export_skins=True,
                              export_animations=False, export_all_influences=True)
    report = {
        "source_sha256": source_sha,
        "asset_sha256": file_sha256(model),
        "triangles": pairing,
        "corrected_albedo_texels": repaired_texels,
        "closed_shell": geometry["normalized"],
        "paid_points": 0,
    }
    (output / "robe-triangles.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
