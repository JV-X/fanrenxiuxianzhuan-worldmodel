"""将第 098 集啼魂小体俯冲动作加入已验收的外观三档。"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import load_glb
from blender_rig import measure_deformation, mesh_snapshot, rotate_bone, seam_pairs, select_active
from blender_s4_crying_soul import build_soul_beast

CLIP = "air-dive-land"
FPS = 24
LAST_FRAME = 61
SOURCE_RECORD = "crying-soul-beast-combat-ep098"
PHASES = {1: "休止", 10: "起势屈膝", 15: "离地", 28: "转身", 35: "俯冲", 45: "着地", 48: "屈膝缓冲", 58: "回稳"}
POSES = {
    1: {},
    5: {"Head": (-4, 1, 9), "Tail.05": (2, 6, 3)},
    10: {"Hips": (10, 0, -5), "Chest": (-6, 1, 3), "Head": (-4, 0, 8),
         "Arm.L": (-21, 4, 6), "Arm.R": (-27, -6, -2), "Forearm.L": (-24, 0, 0),
         "Forearm.R": (-29, 0, 0), "Thigh.L": (-26, 2, 0), "Thigh.R": (-31, -2, 0),
         "Shin.L": (43, 0, 0), "Shin.R": (46, 0, 0), "Toe.L": (-23, 0, 0), "Toe.R": (-22, 0, 0),
         "Tail.00": (12, 0, 8), "Tail.02": (-5, 0, 5)},
    14: {"Hips": (-6, 2, 12), "Chest": (-5, -6, -4), "Head": (-8, -4, -3),
         "Arm.L": (-31, 18, 5), "Arm.R": (-39, -29, -5), "Forearm.R": (-25, 0, 0),
         "Thigh.L": (-13, 2, 0), "Thigh.R": (0, -4, 0), "Shin.L": (17, 0, 0), "Shin.R": (10, 0, 0),
         "Tail.00": (16, 0, -10), "Tail.04": (4, 8, -6)},
    21: {"Hips": (-7, -17, 63), "Chest": (9, -3, -13), "Head": (5, 5, -17),
         "Arm.L": (-10, 39, 5), "Arm.R": (-34, -41, -4), "Forearm.L": (-16, 0, 0), "Forearm.R": (-35, 0, 0),
         "Thigh.L": (-26, 3, -3), "Thigh.R": (7, -7, 3), "Shin.L": (34, 0, 0), "Shin.R": (27, 0, 0),
         "Toe.L": (-16, 0, 0), "Toe.R": (-10, 0, 0), "Tail.00": (11, -5, -27),
         "Tail.01": (3, 4, -11), "Tail.03": (0, 8, -13), "TailTuft": (0, 10, 4)},
    28: {"Hips": (22, 22, 55), "Chest": (-5, 3, -15), "Head": (-10, -4, -17), "Jaw": (9, 0, 0),
         "Arm.L": (-14, 61, -3), "Arm.R": (-42, -45, -6), "Forearm.L": (-15, 0, 0), "Forearm.R": (-25, 0, 0),
         "Hand.L": (-6, 2, 0), "Hand.R": (4, -9, 0), "Thigh.L": (-22, 4, -5), "Thigh.R": (12, -4, 2),
         "Shin.L": (29, 0, 0), "Shin.R": (30, 0, 0), "Toe.L": (-8, 0, 0), "Toe.R": (-15, 0, 0),
         "Tail.00": (18, 7, -23), "Tail.01": (5, 4, -13), "Tail.03": (9, -5, -10), "TailTuft": (-5, 7, 7)},
    35: {"Hips": (49, -9, 4), "Chest": (4, -3, -4), "Head": (-14, 4, 7), "Jaw": (12, 0, 0),
         "Arm.L": (-28, 44, 6), "Arm.R": (-50, -51, -8), "Forearm.L": (-17, 0, 0), "Forearm.R": (-29, 0, 0),
         "Hand.L": (8, -6, 2), "Hand.R": (-8, 5, -4), "Thigh.L": (8, 3, -3), "Thigh.R": (1, -4, 3),
         "Shin.L": (22, 0, 0), "Shin.R": (35, 0, 0), "Toe.L": (-14, 0, 0), "Toe.R": (-15, 0, 0),
         "Tail.00": (20, 0, 7), "Tail.01": (13, 0, 14), "Tail.03": (7, -4, 9), "TailTuft": (6, 3, 8)},
    41: {"Hips": (20, -7, -5), "Chest": (8, 2, 8), "Head": (-10, 2, 1), "Jaw": (5, 0, 0),
         "Arm.L": (-33, 22, 8), "Arm.R": (-47, -20, -6), "Forearm.L": (-24, 0, 0), "Forearm.R": (-29, 0, 0),
         "Thigh.L": (-16, 1, 0), "Thigh.R": (-21, -2, 0), "Shin.L": (25, 0, 0), "Shin.R": (28, 0, 0),
         "Toe.L": (-20, 0, 0), "Toe.R": (-19, 0, 0), "Tail.00": (10, -3, 19), "Tail.04": (9, -2, 10)},
    45: {"Hips": (12, 0, -3), "Chest": (10, 2, 4), "Head": (-12, 3, 6),
         "Arm.L": (-35, 13, 4), "Arm.R": (-41, -18, -5), "Forearm.L": (-28, 0, 0), "Forearm.R": (-33, 0, 0),
         "Thigh.L": (-22, 2, 0), "Thigh.R": (-24, -2, 0), "Shin.L": (28, 0, 0), "Shin.R": (31, 0, 0),
         "Toe.L": (-18, 0, 0), "Toe.R": (-19, 0, 0), "Tail.00": (-8, 6, 14), "Tail.03": (4, 8, 11)},
    48: {"Hips": (19, 0, -3), "Chest": (5, 1, 4), "Head": (-15, 0, 6),
         "Arm.L": (-32, 7, 1), "Arm.R": (-37, -15, -4), "Forearm.L": (-24, 0, 0), "Forearm.R": (-29, 0, 0),
         "Thigh.L": (-30, 1, 0), "Thigh.R": (-31, -1, 0), "Shin.L": (43, 0, 0), "Shin.R": (43, 0, 0),
         "Toe.L": (-28, 0, 0), "Toe.R": (-28, 0, 0), "Tail.00": (-14, 2, 9), "Tail.04": (-7, 7, 13)},
    54: {"Hips": (3, 1, 0), "Chest": (1, 1, -2), "Head": (1, 0, 9), "Arm.L": (-8, 1, 2),
         "Arm.R": (-12, -5, -1), "Forearm.R": (-9, 0, 0), "Thigh.L": (-7, 0, 0), "Thigh.R": (-7, 0, 0),
         "Shin.L": (9, 0, 0), "Shin.R": (9, 0, 0), "Toe.L": (-4, 0, 0), "Toe.R": (-4, 0, 0),
         "Tail.00": (3, -2, -9), "Tail.04": (0, -3, -6)},
    58: {},
    LAST_FRAME: {},
}
# 每个采样的位置和最低顶点高度，单位为米。
PATH = (
    (1, 0, 0, 0), (12, 0, 0, 0), (15, .012, -.022, .033), (20, .051, -.116, .26),
    (25, .092, -.23, .48), (30, .112, -.365, .49), (35, .092, -.50, .34),
    (41, .042, -.626, .12), (45, .022, -.705, 0), (49, .022, -.705, 0), (LAST_FRAME, .022, -.705, 0),
)
AXES = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


def ease(value):
    return value * value * (3 - 2 * value)


def sample_path(frame):
    # 保持相邻节点的方向和速度连续，避免越过接触面的高度。
    for i, (first, second) in enumerate(zip(PATH, PATH[1:])):
        if frame > second[0]:
            continue
        t = (frame - first[0]) / (second[0] - first[0])
        a, b = np.array(first[1:]), np.array(second[1:])
        previous = PATH[max(i - 1, 0)]
        following = PATH[min(i + 2, len(PATH) - 1)]
        start_slopes = (b - np.array(previous[1:])) / (second[0] - previous[0])
        end_slopes = (np.array(following[1:]) - a) / (following[0] - first[0])
        duration = second[0] - first[0]
        t2, t3 = t * t, t * t * t
        curve = ((2 * t3 - 3 * t2 + 1) * a + (t3 - 2 * t2 + t) * start_slopes * duration
                 + (-2 * t3 + 3 * t2) * b + (t3 - t2) * end_slopes * duration)
        return np.clip(curve, np.minimum(a, b), np.maximum(a, b))
    raise ValueError(f"路径超出动作范围：{frame}")


def pose_rotations(frame, rig):
    for first, last in zip(POSES, list(POSES)[1:]):
        if frame > last:
            continue
        a, b = POSES[first], POSES[last]
        fraction = ease((frame - first) / (last - first))
        for bone in rig.pose.bones:
            bone.rotation_quaternion = (1, 0, 0, 0)
            start = a.get(bone.name, (0, 0, 0))
            end = b.get(bone.name, (0, 0, 0))
            for axis, low, high in zip(AXES, start, end, strict=True):
                angle = low + (high - low) * fraction
                if angle:
                    rotate_bone(rig, bone.name, axis, angle)
        return
    raise ValueError(f"姿态超出动作范围：{frame}")


def animate_combat(rig, mesh):
    scene = bpy.context.scene
    scene.render.fps = FPS
    scene.frame_start, scene.frame_end = 1, LAST_FRAME
    hips = rig.pose.bones["Hips"]
    world_to_hips = (rig.matrix_world @ hips.bone.matrix_local).to_3x3().inverted()
    for bone in rig.pose.bones:
        bone.rotation_mode = "QUATERNION"
    bpy.context.view_layer.update()
    toe_center = lambda: (rig.pose.bones["Toe.L"].head + rig.pose.bones["Toe.R"].head) / 2
    rest_toes = toe_center()
    animation = rig.animation_data_create()
    action = bpy.data.actions.new(CLIP)
    animation.action = action
    for frame in range(1, LAST_FRAME + 1):
        pose_rotations(frame, rig)
        hips.location = (0, 0, 0)
        bpy.context.view_layer.update()
        x, y, clearance = sample_path(frame)
        rest_delta = rest_toes - toe_center()
        ground_contact = max(1 - ease(min(1, max(0, (frame - 12) / 7))),
                             ease(min(1, max(0, (frame - 39) / 6))))
        model_floor = float(mesh_snapshot(mesh).points[:, 2].min())
        hips.location = world_to_hips @ Vector((x + rest_delta.x * ground_contact,
                                                 y + rest_delta.y * ground_contact,
                                                 clearance - model_floor))
        hips.keyframe_insert("location", frame=frame, group="Hips")
        for bone in rig.pose.bones:
            bone.keyframe_insert("rotation_quaternion", frame=frame, group=bone.name)
    slot = animation.action_slot
    animation.action = None
    track = animation.nla_tracks.new()
    track.name = CLIP
    track.strips.new(CLIP, 1, action).action_slot = slot
    scene.frame_set(1)


def read_glb(path):
    data = path.read_bytes()
    magic, version, total, length, chunk = struct.unpack_from("<4sIII4s", data)
    if (magic, version, total, chunk) != (b"glTF", 2, len(data), b"JSON"):
        raise ValueError(f"无效 GLB：{path}")
    document = json.loads(data[20:20 + length])
    binary_length, kind = struct.unpack_from("<I4s", data, 20 + length)
    binary = data[28 + length:]
    if kind != b"BIN\0" or len(binary) != binary_length or len(document["buffers"]) != 1:
        raise ValueError(f"GLB 二进制资源不符合预期：{path}")
    return document, binary


def write_glb(path, document, binary):
    raw = json.dumps(document, separators=(",", ":")).encode()
    raw += b" " * (-len(raw) % 4)
    binary = bytes(binary) + b"\0" * (-len(binary) % 4)
    header = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(raw) + len(binary), len(raw), b"JSON")
    path.write_bytes(header + raw + struct.pack("<I4s", len(binary), b"BIN\0") + binary)


def append_clip(baseline, donor, destination):
    document, baseline_binary = read_glb(baseline)
    authored, motion_binary = read_glb(donor)
    binary = bytearray(baseline_binary)
    action = next(clip for clip in authored["animations"] if clip["name"] == CLIP)
    if any(clip["name"] == CLIP for clip in document["animations"]):
        raise ValueError(f"原模型已经有动作 {CLIP}：{baseline}")
    actor_nodes = {node["name"]: index for index, node in enumerate(document["nodes"])}
    for channel in action["channels"]:
        target = channel["target"]
        authored_node = authored["nodes"][target["node"]]
        index = actor_nodes[authored_node["name"]]
        if authored_node != document["nodes"][index]:
            raise ValueError(f"动作骨骼的静姿不一致：{authored_node['name']}")
        target["node"] = index
    accessors = {}
    views = {}
    for sampler in action["samplers"]:
        for name in ("input", "output"):
            index = sampler[name]
            if index not in accessors:
                spec = authored["accessors"][index].copy()
                view_index = spec["bufferView"]
                if view_index not in views:
                    view = authored["bufferViews"][view_index].copy()
                    start = view.get("byteOffset", 0)
                    binary.extend(b"\0" * (-len(binary) % 4))
                    view["byteOffset"] = len(binary)
                    binary.extend(motion_binary[start:start + view["byteLength"]])
                    views[view_index] = len(document["bufferViews"])
                    document["bufferViews"].append(view)
                spec["bufferView"] = views[view_index]
                accessors[index] = len(document["accessors"])
                document["accessors"].append(spec)
            sampler[name] = accessors[index]
    document["buffers"][0]["byteLength"] = len(binary)
    document["animations"].append(action)
    write_glb(destination, document, binary)
    return hashlib.sha256(destination.read_bytes()).hexdigest()


def verify_original_payload(baseline_path, candidate_path):
    baseline, original_binary = read_glb(baseline_path)
    candidate, candidate_binary = read_glb(candidate_path)
    for field in baseline.keys() - {"buffers", "bufferViews", "accessors", "animations"}:
        if candidate[field] != baseline[field]:
            raise ValueError(f"旧 GLB 的 {field} 已发生变化：{candidate_path.name}")
    for field in ("bufferViews", "accessors", "animations"):
        if candidate[field][:len(baseline[field])] != baseline[field]:
            raise ValueError(f"旧 GLB 的 {field} 索引或内容已发生变化：{candidate_path.name}")
    new_animations = candidate["animations"][len(baseline["animations"]):]
    if [item["name"] for item in new_animations] != [CLIP] or not candidate_binary.startswith(original_binary):
        raise ValueError(f"旧 GLB 的原始资源或新增动作不符合预期：{candidate_path.name}")


def verify_clip(path):
    load_glb(path)
    scene = bpy.context.scene
    mesh = next(obj for obj in scene.objects if obj.type == "MESH")
    rig = next(obj for obj in scene.objects if obj.type == "ARMATURE")
    rig.animation_data.action = None
    tracks = rig.animation_data.nla_tracks
    for track in tracks:
        track.mute = track.name != CLIP
    strip = tracks[CLIP].strips[0]
    start = round(strip.frame_start)
    if not math.isclose(strip.frame_end - strip.frame_start, LAST_FRAME - 1, abs_tol=.01):
        raise ValueError(f"动作时长与 2.5 秒设定不同：{path.name}")
    scene.frame_set(start)
    rest = mesh_snapshot(mesh)
    pairs = seam_pairs(rest, 1e-6)
    hips, chest = (rig.pose.bones[name] for name in ("Hips", "Chest"))
    initial_rotation = hips.matrix.to_quaternion()
    initial_chest = (chest.head - hips.head).normalized()
    feet = {}
    for side in ("L", "R"):
        group = mesh.vertex_groups[f"Toe.{side}"].index
        feet[side] = [vertex.index for vertex in mesh.data.vertices if any(weight.group == group for weight in vertex.groups)]
    rows = []
    for sample in range(2 * (LAST_FRAME - 1) + 1):
        frame = 1 + sample / 2
        scene.frame_set(start + sample // 2, subframe=(sample % 2) / 2)
        pose = mesh_snapshot(mesh)
        row = measure_deformation(rest, pose, pairs)
        row.update(frame=frame, phase=PHASES.get(frame), floor_m=float(pose.points[:, 2].min()),
                   foot_floor_m={side: float(pose.points[indices, 2].min()) for side, indices in feet.items()},
                   hip=list(hips.head), orientation_deg=math.degrees(initial_rotation.rotation_difference(
                       hips.matrix.to_quaternion()).angle),
                   torso_lean_deg=math.degrees(initial_chest.angle(chest.head - hips.head)))
        rows.append(row)
    if any(row["floor_m"] < -.002 or row["split_seam_vertices"] or row["edge_stretch_over_1_5"]
           or row["edge_compression_under_0_5"] for row in rows):
        raise ValueError(f"动作有穿地、开缝或超限边：{path.name}")
    phases = {row["frame"]: row for row in rows if row["phase"]}
    summary = {
        "peak_clearance_m": max(row["floor_m"] for row in rows),
        "forward_travel_m": rows[0]["hip"][1] - rows[-1]["hip"][1],
        "turn_deg": phases[28]["orientation_deg"],
        "dive_lean_deg": phases[35]["torso_lean_deg"],
        "landing_floor_m": phases[45]["floor_m"],
        "landing_foot_floor_m": phases[45]["foot_floor_m"],
        "settled_floor_m": rows[-1]["floor_m"],
        "settled_drift_m": math.dist(phases[58]["hip"], rows[-1]["hip"]),
    }
    if (summary["peak_clearance_m"] < .40 or summary["forward_travel_m"] < .60
            or summary["turn_deg"] < 45 or summary["dive_lean_deg"] < 35
            or abs(summary["landing_floor_m"]) > .002 or abs(summary["settled_floor_m"]) > .002
            or max(map(abs, summary["landing_foot_floor_m"].values())) > .035
            or summary["settled_drift_m"] > .001):
        raise ValueError(f"腾空、转身、俯冲、落地或回稳不足：{path.name} {summary}")
    return summary, rows


def load_source_evidence(catalog):
    repo = Path(__file__).resolve().parents[2]
    records = json.loads(catalog.read_text(encoding="utf-8"))["assets"]
    record = next(entry for entry in records if entry["asset_id"] == SOURCE_RECORD)
    production = record["evidence_layers"]["原片实证"]["frames"]
    holdout = record["holdout"]["frames"]
    if len(production) != 3 or len(holdout) != 2 or len({entry["sha256"] for entry in (*production, *holdout)}) != 5:
        raise ValueError("第 098 集制作与留验帧缺失或重叠")
    for entry in (*production, *holdout):
        if hashlib.sha256((repo / entry["file"]).read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"第 098 集原片证据指纹不符：{entry['file']}")
    return {"record": SOURCE_RECORD, "episode": record["episode"], "production": production, "holdout": holdout}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path, default=Path(__file__).resolve().parents[2] /
                        "assets" / "catalog" / "ep001_202" / "whitelist_reviewed.json")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if args.source.resolve() == args.output.resolve():
        parser.error("候选必须输出到另一目录")
    source = json.loads((args.source / "beast-report.json").read_text(encoding="utf-8"))
    if source.get("appearance_revision") != 2:
        parser.error("输入须为啼魂小体外观第二版")
    evidence = load_source_evidence(args.catalog)
    combat = {"clip": CLIP, "duration_s": (LAST_FRAME - 1) / FPS, "fps": FPS, "phases": PHASES}
    report = {"combat": combat, "source": evidence, "levels": {}}
    handoff = {"combat": combat, "name": "啼魂兽", "levels": {}}
    with TemporaryDirectory() as temporary:
        work = Path(temporary)
        donor = work / "donor.glb"
        for lod in range(3):
            name = f"LOD{lod}"
            baseline = args.source / f"{name}.glb"
            original = source["levels"][name]
            if hashlib.sha256(baseline.read_bytes()).hexdigest() != original["sha256"]:
                raise ValueError(f"外观第二版与原验收指纹不一致：{baseline}")
            bpy.ops.wm.read_factory_settings(use_empty=True)
            rig, mesh = build_soul_beast(lod, textured=True, refined=True)
            animate_combat(rig, mesh)
            select_active(rig)
            mesh.select_set(True)
            bpy.ops.export_scene.gltf(filepath=str(donor), export_format="GLB", use_selection=True,
                                      export_animation_mode="NLA_TRACKS", export_anim_slide_to_zero=True)
            target = work / f"{name}.glb"
            token = append_clip(baseline, donor, target)
            verify_original_payload(baseline, target)
            summary, rows = verify_clip(target)
            report["levels"][name] = {"sha256": token, "baseline_sha256": original["sha256"],
                                      "baseline_payload_identical": True, "summary": summary, "samples": rows}
            handoff["levels"][name] = {"sha256": token, "triangles": original["triangles"],
                                       "bones_blender_xyz_m": original["bones_blender_xyz_m"]}
            print(name, f"{len(rows)} 次回读，最高离地 {summary['peak_clearance_m']:.3f} 米，落地和回稳通过", flush=True)
        args.output.mkdir(parents=True, exist_ok=True)
        for lod in range(3):
            filename = f"LOD{lod}.glb"
            (args.output / filename).write_bytes((work / filename).read_bytes())
    for filename, content in (("combat-report.json", report), ("beast-report.json", handoff)):
        (args.output / filename).write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
