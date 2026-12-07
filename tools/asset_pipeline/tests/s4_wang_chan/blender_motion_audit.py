"""按 Unity 烘焙的实际动画逐帧核对王蝉衣袍。"""

import argparse
import json
import struct
import sys
from pathlib import Path

import numpy as np
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from blender_rig import MAX_DISTORTED_EDGE_FRACTION, import_asset, mesh_snapshot
from blender_s4_wang_chan_panels import partition
from blender_s4_wang_chan_rig import RobePoseCorrection

PARTS = ("00", "01", "06", "07")
CONTACT_SAMPLES = np.array(((1/3, 1/3, 1/3), (.6, .4, 0), (0, .6, .4), (.4, 0, .6),
                            (.74, .13, .13), (.13, .74, .13), (.13, .13, .74)))


def read_int(stream):
    return struct.unpack("<i", stream.read(4))[0]


def read_points(stream):
    return np.frombuffer(stream.read(read_int(stream) * 12), dtype="<f4").reshape(-1, 3)


def vertex_map(source, baked):
    tree = KDTree(len(baked))
    for index, point in enumerate(baked):
        tree.insert(point, index)
    tree.balance()
    handles = [tree.find(point) for point in source]
    distance = max(handle[2] for handle in handles)
    if distance > .00002:
        raise ValueError(f"Unity 绑定姿态与 Blender 不一致，最大相差 {distance:.6f} 米")
    return np.array([handle[1] for handle in handles])


def read_frames(stream, rest):
    if read_int(stream) != 1:
        raise ValueError("王蝉 Unity 烘焙数据版本不符")
    remap = {}
    for part in PARTS:
        stream.seek(read_int(stream) * 4, 1)
        remap[part] = vertex_map(rest[part].points, read_points(stream))
    while size := stream.read(1):
        # 当前动作名为短 ASCII，对应 .NET BinaryWriter 的单字节长度。
        name = stream.read(size[0]).decode("ascii")
        seconds = struct.unpack("<f", stream.read(4))[0]
        yield name, seconds, {part: read_points(stream)[remap[part]] for part in PARTS}


def contact_layers(pose, outer_faces, full_contact, panels, robe_snapshot):
    """诊断表层交叠及内向投影深度。保持原本完整双层的验收结果。"""
    trees = {part: BVHTree.FromPolygons(pose[part], triangles, all_triangles=True)
             for part, triangles in outer_faces.items()}
    robe = trees.pop("00")
    measurements = {}
    for part, body in trees.items():
        contacts = robe.overlap(body)
        robe_faces = {cloth_face for cloth_face, _ in contacts}
        counts_by_panel = {}
        for face, _ in contacts:
            name, _ = panels[face]
            counts_by_panel[name] = counts_by_panel.get(name, 0) + 1
        panel_evidence = {name: {"pairs": count, "deepest_sample": None}
                          for name, count in sorted(counts_by_panel.items())}
        deepest = 0.
        deep_faces = 0
        for face in sorted(robe_faces):
            vertices = outer_faces["00"][face]
            points = CONTACT_SAMPLES @ pose["00"][vertices]
            projections = []
            for point in points:
                closest, normal, _, _ = body.find_nearest(point)
                projections.append(float((np.asarray(closest) - point) @ np.asarray(normal)))
            sample = int(np.argmax(projections))
            depth = projections[sample]
            deepest = max(depth, deepest)
            deep_faces += depth > .002
            panel, triangle = panels[face]
            previous = panel_evidence[panel]["deepest_sample"]
            if depth > 0 and (previous is None or depth > previous["depth_m"]):
                panel_evidence[panel]["deepest_sample"] = {
                    "depth_m": depth,
                    "robe_triangle": int(triangle),
                    "rest_point_m": (CONTACT_SAMPLES[sample] @ robe_snapshot.points[vertices]).round(5).tolist(),
                }
        measurements[part] = {
            "outer_intersection_pairs": len(contacts),
            "pairs_including_lining_or_rim": full_contact[part] - len(contacts),
            "outer_triangles_sampled_deeper_than_2mm": deep_faces,
            "max_inward_normal_projection_mm": round(deepest * 1000, 3),
            "outer_panels": panel_evidence,
        }
    return measurements


def audit(output, layer_evidence=False):
    meshes, _ = import_asset(output / "WangChan-rigged-whitebox.blend")
    objects = {mesh.name[-2:]: mesh for mesh in meshes if mesh.name[-2:] in PARTS}
    reference = {part: mesh_snapshot(mesh) for part, mesh in objects.items()}
    robe = reference["00"]
    shell = RobePoseCorrection(robe, reference["01"])
    indices = {part: reference[part].triangles.tolist() for part in PARTS}
    if layer_evidence:
        garment = objects["00"]
        owners, _, _, _ = partition(garment)
        garment.data.calc_loop_triangles()
        outer_indices = np.flatnonzero(np.all(robe.triangles < shell.outer_count, axis=1))
        panels = [(owners[garment.data.loop_triangles[face].polygon_index], face) for face in outer_indices]
        outer_faces = {
            part: snap.triangles[np.all(snap.triangles < len(snap.points) // 2, axis=1)].tolist()
            for part, snap in reference.items()
        }
    first, second = robe.edges.T
    lengths = np.linalg.norm(robe.points[first] - robe.points[second], axis=1)
    good = lengths > .000001
    frames = {}
    with (output / "unity-motion-geometry.bin").open("rb") as stream:
        for action, seconds, posed in read_frames(stream, reference):
            skin = posed["00"]
            ratios = np.linalg.norm(skin[first] - skin[second], axis=1)[good] / lengths[good]
            stretched = int(np.count_nonzero(ratios > 1.5))
            compressed = int(np.count_nonzero(ratios < .5))
            trees = {part: BVHTree.FromPolygons(posed[part], indices[part], all_triangles=True) for part in PARTS}
            robe_tree = trees.pop("00")
            contacts = {part: len(robe_tree.overlap(tree)) for part, tree in trees.items()}
            self_contact = len(shell.self_intersections(skin, hem_only=False))
            row = {
                "time_s": seconds, "stretch_edges": stretched, "compression_edges": compressed,
                "edge_gate": max(stretched, compressed) <= len(ratios) * MAX_DISTORTED_EDGE_FRACTION,
                "robe_contacts": contacts, "robe_self_contacts": self_contact,
                "contact_gate": not any(contacts.values()) and self_contact == 0,
            }
            if layer_evidence:
                row["robe_contact_layers"] = contact_layers(posed, outer_faces, contacts, panels, robe)
            frames.setdefault(action, []).append(row)
    summary = {action: {
        "frames": len(sampled),
        "edge_failure_frames": sum(not row["edge_gate"] for row in sampled),
        "contact_failure_frames": sum(not row["contact_gate"] for row in sampled),
    } for action, sampled in frames.items()}
    result = {"robe_edges": int(np.count_nonzero(good)), "summary": summary, "actions": frames}
    (output / "unity-motion-contact-audit.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False))
    return bool(summary) and all(row["edge_failure_frames"] == row["contact_failure_frames"] == 0
                                 for row in summary.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rig_output", type=Path)
    parser.add_argument("--strict", action="store_true", help="任一真实动画采样帧超阈时返回失败")
    parser.add_argument("--layer-evidence", action="store_true", help="附加衣袍内外层的接触与内向投影诊断")
    arguments = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    passed = audit(arguments.rig_output.resolve(), layer_evidence=arguments.layer_evidence)
    if arguments.strict and not passed:
        raise RuntimeError("王蝉实际动画仍有变形或穿撞超阈")
