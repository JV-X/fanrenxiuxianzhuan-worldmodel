"""用八个水平机位比较玄骨动作时裤腿在下袍外的可见范围。"""

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from blender_qc import file_sha256
from blender_rig import reset_pose, rotate_bone
from blender_s4_wang_chan_rig import pose_specs


ROBE = "XuanGu_ContinuousRobe"
TROUSERS = "XuanGu_02"
PARTS = tuple(f"XuanGu_{part}" for part in ("00", "01", "02", "03", "04", "05", "06", "10",
                                               "12", "13", "14", "15", "16")) + (ROBE,)
SAMPLE_GRID = [(x, z) for z in np.linspace(.19, 1.14, 76) for x in np.linspace(-.53, .53, 96)]


def fit_pattern(garment, trousers, rig, pattern):
    hip = rig.pose.bones["Hips"]
    to_rest = hip.bone.matrix_local @ hip.matrix.inverted() @ rig.matrix_world.inverted()
    current = trousers.evaluated_get(bpy.context.evaluated_depsgraph_get())
    pants = np.array([to_rest @ current.matrix_world @ vertex.co for vertex in current.data.vertices])
    current.data.calc_loop_triangles()
    index = np.array([tuple(triangle.vertices) for triangle in current.data.loop_triangles])
    pants = np.concatenate((pants, pants[index].mean(axis=1)))
    center_y = .011
    sectors, levels = 64, 32
    z_min, z_max = .192, 1.08
    angle = np.arctan2(pants[:, 0], center_y - pants[:, 1])
    radius = np.hypot(pants[:, 0], pants[:, 1] - center_y)
    field = np.zeros((levels, sectors))
    rows = (pants[:, 2] - z_min) / (z_max - z_min) * (levels - 1)
    cols = (angle / math.tau * sectors) % sectors
    for level, sector, current_radius in zip(rows, cols, radius, strict=True):
        if not -2 <= level < levels + 1:
            continue
        middle, aim = round(level), round(sector)
        for di in range(-4, 5):
            i = middle + di
            if not 0 <= i < levels:
                continue
            for dj in range(-6, 7):
                reach = current_radius + .039 - .020 * math.hypot(level - i, (sector - aim - dj) * .68)
                j = (aim + dj) % sectors
                field[i, j] = max(field[i, j], reach)
    padded = np.pad(field, ((2, 2), (0, 0)), mode="edge")
    mean = sum(np.roll(padded[offset:offset + levels], col, 1)
               for offset in range(5) for col in range(-2, 3)) / 25
    field = np.maximum(0, .70 * field + .30 * mean)

    z = np.clip((pattern[:, 2] - z_min) / (z_max - z_min) * (levels - 1), 0, levels - 1.00001)
    a = (np.arctan2(pattern[:, 0], center_y - pattern[:, 1]) / math.tau * sectors) % sectors
    row, col = np.floor(z).astype(int), np.floor(a).astype(int)
    dz, da = z - row, a - col
    near = (col + 1) % sectors
    low = (1 - da) * field[row, col] + da * field[row, near]
    high = (1 - da) * field[row + 1, col] + da * field[row + 1, near]
    radius_needed = (1 - dz) * low + dz * high
    radius_rest = np.hypot(pattern[:, 0], pattern[:, 1] - center_y)
    # 制作脚本的网格先写出表层，再写出同轮廓内返。
    outer = len(pattern) // 2
    pressure = np.maximum(0, radius_needed[:outer] - radius_rest[:outer])
    lift_weight = np.clip((pressure - .04) / .19, 0, 1)
    hem_weight = np.clip((.57 - pattern[:outer, 2]) / .33, 0, 1)
    elevation = .075 * lift_weight**2 * (3 - 2 * lift_weight) * hem_weight**2 * (3 - 2 * hem_weight)
    displacement = np.minimum(pressure, .35)
    weight = np.clip((1.12 - pattern[:outer, 2]) / .18, 0, 1)
    displacement *= weight * weight * (3 - 2 * weight)
    movement = np.tile(displacement, 2)
    result = pattern.copy()
    scale = 1 + movement / np.maximum(.035, radius_rest)
    result[:, 2] += np.tile(elevation, 2)
    result[:, 0] *= scale
    result[:, 1] = center_y + (result[:, 1] - center_y) * scale
    for vertex, point in zip(garment.data.vertices, result, strict=True):
        vertex.co = point
    garment.data.update()
    bpy.context.view_layer.update()
    return float(displacement.max())


def angular_views(meshes):
    frame = bpy.context.evaluated_depsgraph_get()
    trees = {}
    for original in meshes:
        obj = original.evaluated_get(frame)
        points = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices]
        faces = [tuple(face.vertices) for face in obj.data.polygons]
        trees[obj.name] = BVHTree.FromPolygons(points, faces)
    views = {}
    for angle in range(0, 360, 45):
        radians = math.radians(angle)
        ahead = Vector((math.sin(radians), -math.cos(radians), 0))
        right = Vector((math.cos(radians), math.sin(radians), 0))
        counts = Counter()
        visible_trousers = 0
        for x, z in SAMPLE_GRID:
            origin = 1.6 * ahead + float(x) * right + Vector((0, 0, z))
            hits = []
            for name, tree in trees.items():
                point, _, _, distance = tree.ray_cast(origin, -ahead)
                if point is not None:
                    hits.append((distance, name))
            if not hits:
                continue
            _, name = min(hits)
            counts[name] += 1
            if name == TROUSERS and z >= .42:
                visible_trousers += 1
        views[angle] = {"front_samples": dict(counts), "trouser_samples_above_0_42_m": visible_trousers}
    return views


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--fit", action="store_true", help="执行连续下摆按裤腿外沿展开验证")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    rig = bpy.data.objects["XuanGu_Rig"]
    meshes = [bpy.data.objects[name] for name in PARTS if name in bpy.data.objects]
    robe = bpy.data.objects.get(ROBE)
    if args.fit and not robe:
        raise ValueError("展开检查需要玄骨连续下摆")
    pattern = np.array([vertex.co.copy() for vertex in robe.data.vertices]) if args.fit else None
    trousers = bpy.data.objects[TROUSERS]
    poses = {"rest": ()} | {name: seq for name, seq in pose_specs().items()
                            if name in {"walking-stride", "running-stride", "high-knee-robe"}}
    results = {}
    for pose, changes in poses.items():
        reset_pose(rig)
        for bone, axis, angle in changes:
            rotate_bone(rig, bone, axis, angle)
        bpy.context.view_layer.update()
        maximum = fit_pattern(robe, trousers, rig, pattern) if args.fit and changes else 0
        views = angular_views(meshes)
        results[pose] = {
            "trouser_samples_above_0_42_m": sum(item["trouser_samples_above_0_42_m"] for item in views.values()),
            "max_robe_expansion_m": maximum,
            "views": views,
        }
    reset_pose(rig)
    receipt = {"source_sha256": file_sha256(Path(bpy.data.filepath)), "clearance_enabled": args.fit, "poses": results}
    args.report.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
