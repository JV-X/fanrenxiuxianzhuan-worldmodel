"""为 Unity 原动作逐帧解算王蝉外袍，并输出可回放的衣袍位移。"""
import argparse
import json
import struct
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import numpy as np
from mathutils.bvhtree import BVHTree

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "tests" / "s4_wang_chan")]
from blender_motion_audit import PARTS, read_frames, read_int, read_points, vertex_map
from blender_qc import file_sha256
from blender_rig import MAX_DISTORTED_EDGE_FRACTION, import_asset, mesh_snapshot
from blender_s4_wang_chan_clearance import PanelClearance
from blender_s4_wang_chan_panels import partition, ROBE
from blender_s4_wang_chan_rig import RobePoseCorrection

SAMPLES = np.array(((1/3, 1/3, 1/3), (.5, .5, 0), (0, .5, .5), (.5, 0, .5),
                    (.74, .13, .13), (.13, .74, .13), (.13, .13, .74)))
ACTIONS = ("walk", "run", "jump", "sword-swing")
FRAME_COUNTS = (33, 17, 66, 63)
COLLIDER_REGIONS = {
    "01": ("Skirt", "FrontFlap", "Torso"),
    "06": ("LeftSleeve", "Torso"),
    "07": ("RightSleeve", "Torso"),
}


class RobeClearance:
    def __init__(self, robe, colliders, regions, triangle_to_face):
        self.complete = RobePoseCorrection(robe, colliders["01"])
        self.half = self.complete.outer_count
        self.front = self.complete.outer_faces
        self.front_faces = self.front.tolist()
        outer = np.all(robe.triangles < self.half, axis=1)
        self.regions = np.array([regions[face] for face in np.asarray(triangle_to_face)[outer]])
        vertices = defaultdict(set)
        for region, piece in zip(self.regions, self.front, strict=True):
            vertices[region].update(piece)
        self.probes = {
            "01": np.array(sorted(vertices["Skirt"] | vertices["FrontFlap"])),
            "06": np.array(sorted(vertices["LeftSleeve"])),
            "07": np.array(sorted(vertices["RightSleeve"])),
        }
        # 双层网格的内表面反向，最近处命中里层时会把布向体内推。
        self.collider_faces = {
            name: mesh.triangles[np.all(mesh.triangles < len(mesh.points) // 2, axis=1)].tolist()
            for name, mesh in colliders.items()
        }
        self.freedom = np.ones(self.half)
        z = robe.points[:self.half, 2]
        x = abs(robe.points[:self.half, 0])
        self.freedom[(z > 1.434) | ((x < .081) & (z > 1.13))] = .3

    @staticmethod
    def contact_push(hit, point, margin, limit):
        nearest, normal, _, _ = hit
        if nearest is None:
            return None
        axis = np.asarray(normal)
        distance = float(np.dot(point - np.asarray(nearest), axis))
        if distance >= margin:
            return None
        return min(margin - distance, limit) * axis

    def correct_obstacles(self, target, trees, loop_index):
        cloth = BVHTree.FromPolygons(target, self.front_faces, all_triangles=True)
        for name, tree in trees.items():
            margin, limit = (.009, .038) if name == "01" else (.0035, .013)
            if loop_index % 18 == 0:
                for vertex in self.probes[name]:
                    point = target[vertex]
                    push = self.contact_push(tree.find_nearest(point, .060), point, margin, limit)
                    if push is not None:
                        target[vertex] += .59 * push
            for face in sorted({face for face, _ in cloth.overlap(tree)}):
                if self.regions[face] not in COLLIDER_REGIONS[name]:
                    continue
                vertices = self.front[face]
                for sample in SAMPLES:
                    point = sample @ target[vertices]
                    push = self.contact_push(tree.find_nearest(point, .10), point, margin, limit)
                    if push is not None:
                        target[vertices] += .55 * sample[:, None] * push / (sample @ sample)

    def step_edges(self, target):
        first, second = self.complete.edge_start, self.complete.edge_end
        vectors = target[first] - target[second]
        lengths = np.linalg.norm(vectors, axis=1)
        neutral = self.complete.length
        wanted = np.clip(lengths, neutral * .86, neutral * 1.18)
        impulses = (1 - wanted / np.maximum(lengths, 1e-9))[:, None] * vectors
        shares = self.freedom[first] + self.freedom[second]
        impulses /= shares[:, None]
        update = np.column_stack([
            np.bincount(second, impulses[:, axis], minlength=self.half) -
            np.bincount(first, impulses[:, axis], minlength=self.half) for axis in range(3)
        ])
        target += 1.62 * update * self.freedom[:, None] / self.complete.degree

    def correct_self(self, target, rest_pose):
        overlaps = self.complete.self_intersections(target, hem_only=False)
        if not overlaps:
            return
        inherited = rest_pose[self.front].mean(1)
        faces = target[self.front]
        normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
        normals /= np.maximum(np.linalg.norm(normals, axis=1), 1e-9)[:, None]
        movement = np.zeros_like(target)
        degree = np.zeros(self.half)
        for first, second in overlaps:
            first_vertices, second_vertices = self.front[first], self.front[second]
            first_normal, second_normal = normals[first], normals[second]
            direction = (first_normal - second_normal if np.dot(first_normal, second_normal) < 0
                         else first_normal + second_normal)
            direction /= max(np.linalg.norm(direction), 1e-9)
            ordering = np.dot(inherited[first] - inherited[second], direction)
            if abs(ordering) < .0009:
                ordering = np.dot(faces[first].mean(0) - faces[second].mean(0), direction)
            if ordering < 0:
                direction = -direction
            gap = np.min(target[first_vertices] @ direction) - np.max(target[second_vertices] @ direction)
            correction = min(max(.0014 - gap, 0) * .43, .009) * direction
            movement[first_vertices] += correction
            movement[second_vertices] -= correction
            degree[first_vertices] += 1
            degree[second_vertices] += 1
        target += movement / np.maximum(degree, 1)[:, None]

    def solve(self, posed, earlier):
        half = self.half
        points = (earlier[:half] + earlier[half:]) * .5
        initial = points.copy()
        thickness = earlier[half:] - earlier[:half]
        separation = .00031 * thickness / np.maximum(np.linalg.norm(thickness, axis=1), 1e-7)[:, None]
        trees = {
            name: BVHTree.FromPolygons(posed[name], faces, all_triangles=True)
            for name, faces in self.collider_faces.items()
        }
        for step in range(300):
            self.step_edges(points)
            points += .00095 * (initial - points)
            if step % 6 == 0 or step == 299:
                self.correct_self(points, initial)
                self.correct_obstacles(points, trees, step)
        return np.concatenate((points - separation, points + separation))


def references(source):
    meshes, _ = import_asset(source / "WangChan-rigged-whitebox.blend")
    objects = {mesh.name[-2:]: mesh for mesh in meshes if mesh.name[-2:] in PARTS}
    reference = {name: mesh_snapshot(mesh) for name, mesh in objects.items()}
    return objects["00"], reference


def capture_fingerprints(source):
    capture = json.loads((source / "unity-check.json").read_text(encoding="utf-8"))
    if capture.get("robeClipSha256"):
        raise ValueError("王蝉位移包需要使用未加衣袍位移的原始烘焙")
    model = file_sha256(source / "WangChan-rigged-whitebox.glb")
    geometry = file_sha256(source / "unity-motion-geometry.bin")
    if model != capture.get("sourceSha256") or geometry != capture.get("geometrySha256"):
        raise ValueError("王蝉 GLB 或原始烘焙几何与 Unity 回执的指纹不符，请重新烘焙")
    motions = capture.get("motions", [])
    expected_frames = dict(zip(ACTIONS, FRAME_COUNTS, strict=True))
    if len(motions) != len(ACTIONS) or {row["action"]: row["frames"] for row in motions} != expected_frames:
        raise ValueError("王蝉位移包需要包含四段动作的原始 179 帧烘焙")
    fingerprints = {row["action"]: row.get("inputSha256", "") for row in motions}
    if any(len(value) != 64 or len(bytes.fromhex(value)) != 32 for value in fingerprints.values()):
        raise ValueError("Unity 回执缺少原动作 FBX 的指纹，请重新烘焙")
    return {
        "model_sha256": model,
        "source_geometry_sha256": geometry,
        "source_blend_sha256": file_sha256(source / "WangChan-rigged-whitebox.blend"),
        "motion_sha256": fingerprints,
    }


def chunk_fingerprint(fingerprints, action):
    return json.dumps({"action": action, **fingerprints}, sort_keys=True)


def solve(source, output, action, first, stop):
    fingerprints = capture_fingerprints(source)
    garment, reference = references(source)
    colliders = {name: reference[name] for name in PARTS[1:]}
    owners, _, _, _ = partition(garment)
    garment.data.calc_loop_triangles()
    correction = RobeClearance(reference["00"], colliders, owners,
                               [triangle.polygon_index for triangle in garment.data.loop_triangles])
    results = []
    with (source / "unity-motion-geometry.bin").open("rb") as stream:
        matching = ((time, pose) for name, time, pose in read_frames(stream, reference) if name == action)
        for index, (time, pose) in enumerate(matching):
            if index < first:
                continue
            if index >= stop:
                break
            previous = correction.complete.settle(replace(reference["00"], points=pose["00"]),
                                                  replace(reference["01"], points=pose["01"]), action)
            results.append(correction.solve(pose, previous))
            print(f"{action} 第 {index + 1} 帧，{time:.6f} 秒", flush=True)
    if len(results) != stop - first:
        raise ValueError(f"{action} 的 Unity 采样缺帧")
    np.savez(output / f"{action}-{first}-{stop}.npz", first=first, result=results,
             capture=chunk_fingerprint(fingerprints, action))


def pack(source, output, panel_contact=False):
    """将原衣袍索引与 Unity 的 UV 拆点对齐，衣袍的位移可独立绑定原 GLB。"""
    fingerprints = capture_fingerprints(source)
    garment, reference = references(source)
    clearance = None
    if panel_contact:
        owners, _, _, _ = partition(garment)
        garment.data.calc_loop_triangles()
        regions = [owners[triangle.polygon_index] for triangle in garment.data.loop_triangles]
        clearance = PanelClearance(reference["00"], {name: reference[name] for name in PARTS[1:]}, regions)
    original = source / "unity-motion-geometry.bin"
    folds = RobePoseCorrection(reference["00"], reference["01"])
    with original.open("rb") as stream:
        if read_int(stream) != 1:
            raise ValueError("王蝉 Unity 烘焙数据版本不符")
        stream.seek(read_int(stream) * 4, 1)
        renderer_rest = read_points(stream)
        to_blender = vertex_map(renderer_rest, reference["00"].points)
        stream.seek(0)
        frames = defaultdict(list)
        for action, seconds, raw in read_frames(stream, reference):
            frames[action].append((seconds, raw))

    def unity_coordinates(vertices):
        return (-vertices[:, (0, 2, 1)] * np.array((1, -1, 1))).astype("<f4").tobytes()

    cache_path = output / "WangChanRobeClips.bytes"
    staged_path = cache_path.with_suffix(".tmp")
    evidence = {
        "format": "WCR2",
        "panel_contact": panel_contact,
        **fingerprints,
        "gate": {"edge_failure_fraction": MAX_DISTORTED_EDGE_FRACTION, "collision_pairs_allowed": 0},
        "actions": {},
    }
    with staged_path.open("wb") as stream:
        stream.write(struct.pack("<4sii", b"WCR2", len(renderer_rest), len(ACTIONS)))
        stream.write(bytes.fromhex(fingerprints["model_sha256"]))
        stream.write(bytes.fromhex(fingerprints["source_geometry_sha256"]))
        stream.write(unity_coordinates(renderer_rest))
        for action, expected_count in zip(ACTIONS, FRAME_COUNTS, strict=True):
            expected = frames[action]
            parts = []
            fingerprint = chunk_fingerprint(fingerprints, action)
            for file in output.glob(f"{action}-[0-9]*-[0-9]*.npz"):
                with np.load(file) as chunk:
                    if "capture" not in chunk or chunk["capture"].item() != fingerprint:
                        raise ValueError(f"王蝉解算分片的源几何或动作指纹不符：{file.name}")
                    parts.append((int(chunk["first"]), chunk["result"]))
            first = 0
            for start, solved in sorted(parts, key=lambda part: part[0]):
                if start != first or solved.shape[1:] != reference["00"].points.shape:
                    raise ValueError(f"{action} 衣袍解算缺帧、重叠或网格不匹配")
                first += len(solved)
            if first != len(expected) or first != expected_count:
                raise ValueError(f"{action} 应有 {expected_count} 帧，原始 {len(expected)}，解算 {first}")
            posed = np.concatenate([solved for _, solved in sorted(parts, key=lambda part: part[0])])
            half = folds.outer_count
            for points, (_, raw) in zip(posed, expected, strict=True):
                # 局部松开最后仍叠在一起的布褶，双层保持原有厚度。
                separation = points[half:] - points[:half]
                trousers = BVHTree.FromPolygons(raw["01"], folds.body_faces, all_triangles=True)
                folds.relax_folds(points[:half], trousers, hem_only=False, steps=35, strength=.17, spread=1)
                points[half:] = points[:half] + separation
                if clearance is not None:
                    points[:] = clearance.correct(points, raw)
            raw = np.array([points["00"] for _, points in expected])
            offsets = posed - raw
            if not np.isfinite(offsets).all():
                raise ValueError(f"{action} 的衣袍位移存在无效数值")
            key = action.encode("ascii")
            stream.write(bytes((len(key),)) + key)
            stream.write(bytes.fromhex(fingerprints["motion_sha256"][action]))
            stream.write(struct.pack("<i", first))
            for (seconds, _), delta in zip(expected, offsets, strict=True):
                stream.write(struct.pack("<f", seconds))
                stream.write(unity_coordinates(delta[to_blender]))
            evidence["actions"][action] = {
                "frames": first,
                "duration_s": expected[-1][0],
                "max_correction_m": float(np.linalg.norm(offsets, axis=2).max()),
                "max_adjacent_correction_difference_m": float(
                    np.linalg.norm(np.diff(offsets, axis=0), axis=2).max()),
            }
    staged_path.replace(cache_path)
    evidence["cache_sha256"] = file_sha256(cache_path)
    (output / "robe-clip-cache.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
                                                encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--action", choices=ACTIONS)
    parser.add_argument("--first", type=int, default=0)
    parser.add_argument("--stop", type=int)
    parser.add_argument("--panel-contact", action="store_true", help="打包时追加双层衣片接触修正")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    args.output.mkdir(parents=True, exist_ok=True)
    if args.action:
        if args.panel_contact:
            parser.error("--panel-contact 用于打包")
        count = FRAME_COUNTS[ACTIONS.index(args.action)]
        stop = count if args.stop is None else args.stop
        if not 0 <= args.first < stop <= count:
            parser.error(f"{args.action} 的帧区间应介于 0 和 {count} 之间")
        solve(args.source, args.output, args.action, args.first, stop)
    elif args.first or args.stop is not None:
        parser.error("帧区间需要 --action")
    else:
        pack(args.source, args.output, panel_contact=args.panel_contact)


if __name__ == "__main__":
    main()
