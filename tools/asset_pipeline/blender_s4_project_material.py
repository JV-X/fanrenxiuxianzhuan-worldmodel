"""把同一白模的 Studio 材质投回修补后的闭合网格，保留修补版的顶点与面。"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
import sys

import bpy
from mathutils.bvhtree import BVHTree
from mathutils.geometry import barycentric_transform, closest_point_on_tri
from numpy import isfinite, percentile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256
from blender_rig import import_asset, normalize_asset


# 将位置和 UV 一起编码，可跨越仅由硬法线切分的边，仍保留 UV 接缝。
def corner_key(position, uv):
    return tuple(round(value * 1_000_000) for value in (*position, *uv))


class Surface:
    def __init__(self, source):
        mesh = source.data
        mesh.calc_loop_triangles()
        self.points = [source.matrix_world @ vertex.co for vertex in mesh.vertices]
        layer = mesh.uv_layers.active
        # Studio 量化 UV 拆点时可能合并极短边。此类退化面没有可插值的面积。
        triangles = []
        for tri in mesh.loop_triangles:
            a, b, c = (self.points[vertex] for vertex in tri.vertices)
            if (b - a).cross(c - a).length > 1e-10:
                triangles.append(tri)
        self.discarded = len(mesh.loop_triangles) - len(triangles)
        if not triangles:
            raise ValueError("贴图来源没有有效三角面")
        self.triangles = [tuple(tri.vertices) for tri in triangles]
        self.uv = [tuple(layer.data[loop].uv.to_3d() for loop in tri.loops) for tri in triangles]
        links = defaultdict(list)
        for index, triangle in enumerate(self.triangles):
            keys = [corner_key(self.points[vertex], uv)
                    for vertex, uv in zip(triangle, self.uv[index])]
            for start, end in ((0, 1), (1, 2), (2, 0)):
                links[tuple(sorted((keys[start], keys[end])))].append(index)

        self.island = list(range(len(self.triangles)))
        for indices in links.values():
            for other in indices[1:]:
                self.island[self.root(other)] = self.root(indices[0])
        self.island = [self.root(index) for index in range(len(self.triangles))]
        self.tree = BVHTree.FromPolygons(self.points, self.triangles, all_triangles=True)
        self.donor = [mesh.polygons[tri.polygon_index].material_index for tri in triangles]

    def root(self, index):
        while self.island[index] != index:
            self.island[index] = self.island[self.island[index]]
            index = self.island[index]
        return index

    def anchor(self, center, normal):
        nearest = self.tree.find_nearest(center)
        candidates = self.tree.find_nearest_range(center, nearest[3] + 0.001)
        return min(candidates, key=lambda hit: (
            hit[3] + (1 - abs(normal.dot(hit[1]))) * 0.001, hit[2],
        ))[2]

    def project(self, point, anchor):
        nearest = self.tree.find_nearest(point)
        candidates = self.tree.find_nearest_range(point, nearest[3] + 0.003)
        same_chart = (hit for hit in candidates
                      if self.island[hit[2]] == self.island[anchor]
                      and self.donor[hit[2]] == self.donor[anchor])
        chosen = min(same_chart, key=lambda hit: (
            round(hit[3], 6), hit[2] != anchor, hit[2],
        ), default=None)
        if chosen is None:
            # 补边可能落在接缝背面。用该面的锚点取值，避免跨到另一张 UV 岛。
            vertices = [self.points[index] for index in self.triangles[anchor]]
            position = closest_point_on_tri(point, *vertices)
            chosen = (position, None, anchor, (point - position).length)
        position, _, index, distance = chosen
        vertices = [self.points[vertex] for vertex in self.triangles[index]]
        uv = barycentric_transform(position, *vertices, *self.uv[index])
        if not isfinite(uv).all():
            raise ValueError(f"来源三角面的 UV 投影无效：{index}")
        return uv.xy, distance


def apply_surface(target, source, surface):
    mesh = target.data
    points = [target.matrix_world @ vertex.co for vertex in mesh.vertices]
    mesh.materials.clear()
    for material in source.data.materials:
        mesh.materials.append(material)
    layer = mesh.uv_layers.active
    if layer is None:
        layer = mesh.uv_layers.new(name="StudioUV", do_init=False)
    distances = []
    for face in mesh.polygons:
        center = target.matrix_world @ face.center
        normal = (target.matrix_world.to_quaternion() @ face.normal).normalized()
        anchor = surface.anchor(center, normal)
        face.material_index = surface.donor[anchor]
        for corner, vertex in zip(face.loop_indices, face.vertices):
            uv, distance = surface.project(points[vertex], anchor)
            layer.data[corner].uv = uv
            distances.append(distance)
    return distances


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("closed", type=Path, help="已贴地、定向和定高的闭合白模")
    parser.add_argument("textured", type=Path, help="同一个白模在 Studio 上贴图后的导出 GLB")
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-forward", choices=["-y", "+x", "+y", "-x"], default="-y")
    parser.add_argument("--height", type=float, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    args.output.mkdir(parents=True, exist_ok=True)

    targets, armature = import_asset(args.closed.resolve())
    bpy.ops.import_scene.gltf(filepath=str(args.textured.resolve()), disable_bone_shape=True)
    (source,) = [obj for obj in bpy.context.scene.objects if obj.type == "MESH" and obj not in targets]
    if armature or not source.data.uv_layers.active or not source.data.materials:
        raise ValueError("需要无骨架闭合白模和带材质及 UV 的单一来源网格")
    if not targets or args.height <= 0:
        raise ValueError("需要有效的闭合网格和正数目标高度")
    normalize_asset([source], None, args.source_forward, args.height, "han-li")
    surface = Surface(source)
    distances = [d for target in targets for d in apply_surface(target, source, surface)]
    percentiles = dict(zip(("50", "95", "99", "max"),
                           map(float, percentile(distances, (50, 95, 99, 100)))))
    if percentiles["95"] > 0.004 or percentiles["99"] > 0.012:
        raise ValueError(f"投影距离超限，请核对来源几何和朝向，单位米 {percentiles}")

    bpy.data.objects.remove(source, do_unlink=True)
    bpy.ops.object.select_all(action="DESELECT")
    for mesh in targets:
        mesh.select_set(True)
    bpy.ops.file.pack_all()
    out_blend = args.output / "material.blend"
    out_glb = args.output / "material.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend.resolve()))
    bpy.ops.export_scene.gltf(filepath=str(out_glb.resolve()), export_format="GLB",
                              use_selection=True, export_animations=False)
    report = {
        "whitebox_sha256": file_sha256(args.closed),
        "texture_source_sha256": file_sha256(args.textured),
        "blender_sha256": file_sha256(out_blend),
        "export_sha256": file_sha256(out_glb),
        "mesh_count": len(targets),
        "discarded_degenerate_source_triangles": surface.discarded,
        "projected_corners": len(distances),
        "corners_over_12_mm": sum(distance > 0.012 for distance in distances),
        "projection_distance_m": percentiles,
    }
    (args.output / "projection-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(report, flush=True)


if __name__ == "__main__":
    main()
