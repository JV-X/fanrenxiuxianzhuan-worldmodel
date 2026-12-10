"""为紫灵彩版绑定人形骨架，面纱和三个挂点同属头骨。"""

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, load_glb
from blender_rig import add_chains, add_deformer, new_armature
from blender_s4_zi_ling_material import atlas


# 沿披帛中线布置骨点，保留足边弯出的原造型。
STREAMER_POINTS = np.asarray((
    (.228, -.091, 1.133), (.242, -.077, .930), (.267, -.028, .682),
    (.283, .047, .432), (.341, .131, .235), (.422, .217, .078),
    (.493, .478, .058), (.499, .531, .066),
))


RIBBON_POINTS = np.asarray((
    (.226, -.084, 1.133), (.245, -.063, .907), (.240, -.005, .674),
    (.250, .050, .512), (.249, .118, .394), (.260, .193, .281),
    (.260, .293, .173), (.265, .469, .090),
))


def streamer_weights(points, path_points, prefix):
    # 内、外布面共享纵向坐标，弯折时不会在缝边错开。
    path = path_points[:, 1:]
    vectors = np.diff(path, axis=0)
    offset = points[:, None, 1:] - path[None, :-1, :]
    along = np.clip(np.sum(offset * vectors, axis=2) / np.sum(vectors ** 2, axis=1), 0, 1)
    distance = np.sum((offset - along[..., None] * vectors) ** 2, axis=2)
    nearest = distance.argmin(axis=1)
    position = nearest + along[np.arange(len(points)), nearest]
    follow = 1 - atlas.smooth(1.065, 1.133, points[:, 2])
    weights = {"LowerArm": 1 - follow}
    for index in range(len(path_points) - 1):
        weights[f"{prefix}_{index}"] = follow * np.maximum(0, 1 - np.abs(position - index))
    # 超过最后一根骨的布边跟该段一起转。
    weights[f"{prefix}_{len(path_points) - 2}"] += follow * np.maximum(
        0, position - (len(path_points) - 2)
    )
    return weights


def make_rig():
    joints = [
        ("Hips", None, (0, -.10, .93), (0, -.10, 1.01)),
        ("Spine", "Hips", (0, -.10, 1.01), (0, -.115, 1.20)),
        ("Chest", "Spine", (0, -.115, 1.20), (0, -.124, 1.365)),
        ("Neck", "Chest", (0, -.124, 1.365), (0, -.153, 1.455)),
        ("Head", "Neck", (0, -.153, 1.455), (0, -.134, 1.620)),
        ("Rear_Hair", "Head", (0, -.035, 1.51), (0, .035, 1.04)),
    ]
    for side, sign in (("Left", 1), ("Right", -1)):
        def chain(parent, points):
            for (bone, start), (_, end) in zip(points[:-1], points[1:], strict=True):
                name = f"{side}_{bone}"
                joints.append((name, parent, (sign * start[0], *start[1:]), (sign * end[0], *end[1:])))
                parent = name

        chain("Chest", (
            ("Shoulder", (.065, -.114, 1.350)), ("UpperArm", (.144, -.121, 1.328)),
            ("LowerArm", (.225, -.143, 1.146)), ("Hand", (.352, -.170, .946)),
            ("FingerEnd", (.410, -.179, .862)),
        ))
        chain("Hips", (
            ("UpperLeg", (.065, -.118, .923)), ("LowerLeg", (.065, -.143, .488)),
            ("Foot", (.061, -.090, .083)), ("Toes", (.061, -.211, .023)),
            ("ToeEnd", (.061, -.259, .019)),
        ))
        for prefix, points in (("Streamer", STREAMER_POINTS), ("Ribbon", RIBBON_POINTS)):
            tail = points[-1] + np.asarray((.005, .020, .003))
            chain(f"{side}_LowerArm", tuple(
                (f"{prefix}_{index}", point) for index, point in enumerate(points)
            ) + ((f"{prefix}_End", tail),))
        chain("Head", (
            ("Front_Hair", (.063, -.156, 1.495)), ("FrontHairEnd", (.088, -.207, 1.176)),
        ))
    rig = new_armature("ZiLingRig")
    add_chains(rig, joints)
    return rig


def weights(part, points):
    x, y, z = points.T
    width = np.abs(x)
    smooth = atlas.smooth
    result = {}
    if part is None:
        return {"Head": np.ones_like(x)}
    if part >= 14 and part not in {17, 18, 19, 20, 21, 22, 23, 29, 30, 31, 32, 35, 36, 37,
                                    38, 39, 40, 49, 50}:
        if part in {25, 26}:
            return {("Left" if x.mean() > 0 else "Right") + "_Foot": np.ones_like(x)}
        return {"Head": np.ones_like(x)}
    if part in {20, 21, 35, 36, 37, 38}:
        side = "Left" if x.mean() > 0 else "Right"
        return {side + "_UpperArm": np.ones_like(x)}
    if part in {22, 23, 39, 40}:
        return {"Chest": np.ones_like(x)}
    if part in {29, 30, 31, 32, 49, 50}:
        return {"Hips": np.ones_like(x)}
    if part in {17, 18, 19}:
        bone = "Rear_Hair" if part == 19 else ("Left" if x.mean() > 0 else "Right") + "_Front_Hair"
        hair = 1 - smooth(1.240, 1.51, z)
        return {"Head": 1 - hair, bone: hair}
    if part in {2, 3, 4, 5, 6, 7}:
        side = "Left" if x.mean() > 0 else "Right"
        path, prefix = (RIBBON_POINTS, "Ribbon") if part in {6, 7} else (STREAMER_POINTS, "Streamer")
        return {f"{side}_{bone}": value for bone, value in streamer_weights(points, path, prefix).items()}
    if part in {8, 9, 10, 11}:
        side = "Left" if x.mean() > 0 else "Right"
        hand = 1 - smooth(.904, .969, z)
        shoulder = smooth(1.106, 1.199, z)
        return {side + "_UpperArm": (1 - hand) * shoulder,
                side + "_LowerArm": (1 - hand) * (1 - shoulder), side + "_Hand": hand}
    if part in {12, 13}:
        side = "Left" if x.mean() > 0 else "Right"
        toe = 1 - smooth(-.220, -.179, y)
        return {side + "_Foot": 1 - toe, side + "_Toes": toe}

    lower_body = 1 - smooth(1.000, 1.116, z)
    feet = (1 - smooth(.062, .119, z)) * (1 - smooth(.092, .118, width)) if part == 1 else np.zeros_like(z)
    hem = lower_body * (1 - feet)
    split = smooth(-.144, .144, x)
    leg_follow = .62 * (1 - smooth(.54, .96, z))
    head = smooth(1.406, 1.465, z)
    rear_hair = (1 - head) * smooth(.96, 1.08, z) * smooth(-.11, -.028, y) * (
        1 - smooth(.093, .130, width))
    spine = smooth(1.030, 1.201, z)
    chest = smooth(1.125, 1.305, z)
    neck = smooth(1.335, 1.422, z)
    torso = np.clip(1 - head - rear_hair - lower_body, 0, 1)
    result["Hips"] = hem * (1 - leg_follow) + torso * (1 - spine)
    result["Spine"] = torso * spine * (1 - chest)
    result["Chest"] = torso * spine * chest * (1 - neck)
    result["Neck"] = torso * spine * chest * neck
    result["Head"] = head
    result["Rear_Hair"] = rear_hair
    for side, sector, sign in (("Left", split, 1), ("Right", 1 - split, -1)):
        result[side + "_UpperLeg"] = hem * leg_follow * sector
        toe = 1 - smooth(-.222, -.178, y)
        foot = feet * (sign * x >= 0)
        result[side + "_Foot"] = foot * (1 - toe)
        result[side + "_Toes"] = foot * toe

    if part == 0:
        upper_arm = smooth(.128, .190, width) * smooth(1.228, 1.305, z) * (
            1 - smooth(1.353, 1.409, z)) * (1 - rear_hair)
        for key in result:
            result[key] *= 1 - upper_arm
        result["Left_UpperArm"] = upper_arm * (x >= 0)
        result["Right_UpperArm"] = upper_arm * (x < 0)
    return result


def bind(mesh, rig):
    points = np.asarray([tuple(mesh.matrix_world @ vertex.co) for vertex in mesh.data.vertices])
    part = int(mesh.name.rsplit("_", 1)[1]) if mesh.name.startswith("ZiLingP2_") else None
    distribution = weights(part, points)
    names = tuple(distribution)
    influence = np.stack([distribution[name] for name in names], axis=1)
    keep = np.argsort(-influence, axis=1, kind="stable")[:, :4]
    groups = {name: mesh.vertex_groups.new(name=name) for name in names}
    values = np.take_along_axis(influence, keep, axis=1)
    values[values < 1e-5] = 0
    if np.any(values.sum(axis=1) <= 0):
        raise ValueError(f"{mesh.name} 存在未分配的蒙皮点")
    values /= values.sum(axis=1, keepdims=True)
    for vertex, (slots, row) in enumerate(zip(keep, values, strict=True)):
        for bone, amount in zip(slots, row, strict=True):
            if amount > 0:
                groups[names[bone]].add([vertex], float(amount), "REPLACE")
    add_deformer(mesh, rig)


def rest_geometry(meshes):
    data = {}
    for obj in meshes:
        obj.data.calc_loop_triangles()
        data[obj.name] = (
            [obj.matrix_world @ vertex.co for vertex in obj.data.vertices],
            [tuple(triangle.vertices) for triangle in obj.data.loop_triangles],
        )
    return data


def rest_drift(before, after):
    if before.keys() != after.keys():
        raise ValueError("紫灵绑定 GLB 分件名发生变化")
    max_drift = 0.0
    for name, (vertices, faces) in before.items():
        shifted, imported_faces = after[name]
        if len(faces) != len(imported_faces):
            raise ValueError(f"{name} 的绑定位姿三角面数发生变化")
        tree = KDTree(len(vertices))
        for index, point in enumerate(vertices):
            tree.insert(point, index)
        tree.balance()
        matches = [tree.find(point) for point in shifted]
        max_drift = max(max_drift, *(match[2] for match in matches))
        # 同坐标的硬边与 UV 拆点共用一个坐标索引。
        canonical = [tree.find(point)[1] for point in vertices]
        original_keys = sorted(tuple(sorted(canonical[index] for index in face)) for face in faces)
        imported_keys = sorted(tuple(sorted(canonical[matches[index][1]] for index in face))
                               for face in imported_faces)
        if original_keys != imported_keys and max_drift > 1e-6:
            raise ValueError(f"{name} 的绑定位姿面连接发生变化")
    return max_drift


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("material", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = args.material / "ZiLing-P2-local-pbr-with-veil.glb"
    report = json.loads((args.material / "bake-report.json").read_text())
    if file_sha256(source) != report["assembled_sha256"]:
        raise ValueError("已通过材质导入的戴纱版指纹不符")
    args.output.mkdir(parents=True, exist_ok=True)
    load_glb(source.resolve())
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    before = rest_geometry(meshes)
    anchors = [obj for obj in bpy.context.scene.objects if obj.name.startswith("VeilMount_")]
    if len(meshes) != 64 or len(anchors) != 3:
        raise ValueError("紫灵戴纱版部件与挂点数不符")
    rig = make_rig()
    for mesh in meshes:
        bind(mesh, rig)
    anchor_names = sorted(anchor.name for anchor in anchors)
    for anchor in anchors:
        world = anchor.matrix_world.copy()
        anchor.parent = rig
        anchor.parent_type = "BONE"
        anchor.parent_bone = "Head"
        bpy.context.view_layer.update()
        anchor.matrix_world = world
    bpy.context.view_layer.update()
    bound = args.output.resolve() / "ZiLing-P2-rigged.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(bound.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(bound), export_format="GLB", export_animations=False,
                              export_all_influences=False, export_apply=False)
    load_glb(bound)
    rebound = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    drift = rest_drift(before, rest_geometry(rebound))
    if drift > 1e-6:
        raise ValueError(f"紫灵绑定位姿比静态 PBR 偏移 {drift:.8f} 米")
    armature = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
    result = {
        "source_sha256": file_sha256(source),
        "output_sha256": file_sha256(bound),
        "meshes": len(rebound),
        "bones": len(armature.data.bones),
        "anchors": anchor_names,
        "bind_max_vertex_drift_m": drift,
        "triangles": sum(len(faces) for _, faces in before.values()),
    }
    (args.output / "rig-report.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
