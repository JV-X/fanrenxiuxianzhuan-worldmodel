"""将极阴 P2 彩版分件绑定到同一套人形骨架，并核对静姿和关键变形。"""

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, load_glb
from blender_rig import (MAX_DISTORTED_EDGE_FRACTION, add_chains, add_deformer, measure_deformation,
                         mesh_snapshot, new_armature, reset_pose, rotate_bone)
from blender_s4_ji_yin_material import linear, srgb
from blender_s4_qu_hun_material import make_material, save_image
from blender_s4_qu_hun_rig import smooth
from blender_s4_zi_ling_rig import rest_drift, rest_geometry


LEG_PANELS = ("JiYin_InnerLeg_Left", "JiYin_InnerLeg_Right")


def make_rig():
    joints = [
        ("Hips", None, (0, -.024, 1.04), (0, -.024, 1.13)),
        ("Spine", "Hips", (0, -.024, 1.13), (0, -.018, 1.31)),
        ("Chest", "Spine", (0, -.018, 1.31), (0, -.012, 1.496)),
        ("Neck", "Chest", (0, -.012, 1.496), (0, -.030, 1.581)),
        ("Head", "Neck", (0, -.030, 1.581), (0, -.030, 1.760)),
    ]
    for side, sign in (("Left", 1), ("Right", -1)):
        def link(parent, names, points):
            for name, start, end in zip(names, points[:-1], points[1:], strict=True):
                bone = f"{side}_{name}"
                joints.append((bone, parent, (sign*start[0], *start[1:]), (sign*end[0], *end[1:])))
                parent = bone

        link("Chest", ("Shoulder", "UpperArm", "LowerArm", "Hand"), (
            (.088, -.009, 1.475), (.190, -.010, 1.444), (.305, -.020, 1.242),
            (.446, -.060, 1.070), (.517, -.097, .964),
        ))
        link("Hips", ("UpperLeg", "LowerLeg", "Foot", "Toes"), (
            (.133, -.012, 1.039), (.177, -.043, .530), (.207, .008, .099),
            (.218, -.132, .033), (.236, -.215, .019),
        ))
    rig = new_armature("JiYin_Rig")
    add_chains(rig, joints)
    return rig


def weights(part, points):
    x, y, z = points.T
    width = np.abs(x)
    left = x.mean() > 0
    side = "Left" if left else "Right"
    solid = np.ones_like(x)
    if part in {10, 11}:
        shin = smooth(.081, .130, z)
        toe = 1-smooth(-.182, -.060, y)
        return {f"{side}_LowerLeg": shin, f"{side}_Foot": (1-shin)*(1-toe), f"{side}_Toes": (1-shin)*toe}
    if part in {12, 13}:
        wrist = .25 * smooth(.415, .48, width) * (1-smooth(1.045, 1.125, z))
        return {f"{side}_LowerArm": 1-wrist, f"{side}_Hand": wrist}
    if part in {14, 15}:
        return {f"{side}_Hand": solid}
    if part == 16:
        return {"Hips": solid}
    if 17 <= part <= 35:
        return {"Chest": solid}
    if part in {36, 37}:
        return {"Head": solid}
    if part == 1:
        # 护肩的鳞片和牙坠主要跟胸，只让袖根混合到上臂。
        sleeve_line = np.interp(z, (1.05, 1.17, 1.26, 1.34, 1.46), (.142, .133, .119, .130, .129))
        sleeve = smooth(sleeve_line, sleeve_line+.110, width) * (1-smooth(1.325, 1.505, z))
        # 袖口内外面都归前臂，避免拉开细薄翻边。
        forearm_height = 1-smooth(1.151, 1.285, z)
        cuff = forearm_height * smooth(.155, .222, width)
        sleeve = np.maximum(sleeve, cuff)
        forearm = smooth(.221, .432, width + .78*(1.243-z))
        forearm += forearm_height * (1-forearm)
        # 面孔、下颌与兜帽上段随头，肩罩上缘缓接到胸。
        face = smooth(.042, .180, -y)
        head = smooth(1.471, 1.617, z - .20*width + .028*face)
        neck = smooth(1.459, 1.555, z)*(1-smooth(.07, .16, width))*(1-head)
        spine = (1-smooth(1.218, 1.345, z))*(1-sleeve)
        hips = spine * (1-smooth(1.177, 1.225, z))
        torso = {"Hips": hips, "Spine": spine-hips, "Head": head*(1-sleeve), "Neck": neck*(1-sleeve)}
        torso["Chest"] = (1-sleeve) - sum(torso.values())
        for label, half in (("Left", x >= 0), ("Right", x < 0)):
            torso[f"{label}_UpperArm"] = sleeve*(1-forearm)*half
            torso[f"{label}_LowerArm"] = sleeve*forearm*half
        return torso
    # 内袍包腿，外侧叠片更缓跟，腰封与夹片上缘保持同一髋骨。
    lower = 1-smooth(.855, 1.077, z)
    thigh_side = smooth(-.193, .193, x)
    leg_follow = lower * (.77 if part == 2 else .29)
    shin_mix = 1-smooth(.235, .575, z)
    result = {"Hips": 1-leg_follow}
    for label, segment in (("Left", thigh_side), ("Right", 1-thigh_side)):
        result[f"{label}_UpperLeg"] = segment*leg_follow*(1-shin_mix)
        result[f"{label}_LowerLeg"] = segment*leg_follow*shin_mix
    return result


def bind(mesh, rig, fields):
    names = tuple(fields)
    values = np.stack([fields[name] for name in names], axis=1)
    if not np.allclose(values.sum(axis=1), 1.) or float(values.min()) < -1e-8:
        raise ValueError(f"{mesh.name} 原始权重未归一")
    chosen = np.argsort(-values, axis=1, kind="stable")[:, :4]
    amount = np.take_along_axis(values, chosen, axis=1)
    amount[amount < 1e-5] = 0
    amount /= amount.sum(axis=1, keepdims=True)
    groups = {index: mesh.vertex_groups.new(name=names[index]) for index in sorted(set(chosen[amount > 0]))}
    for vertex, (slots, row) in enumerate(zip(chosen, amount, strict=True)):
        for bone, fraction in zip(slots, row, strict=True):
            if fraction:
                groups[bone].add([vertex], float(fraction), "REPLACE")
    add_deformer(mesh, rig)


def make_inner_legs(output, rig):
    # P2 的鞋只到脚踝，袍摆掀起时会露出断开处。裤腿从鞋口内接至腰封，
    # 依足、胫、膝、大腿连续混合，保留原鞋与外袍的形状。
    u, v = np.meshgrid(np.linspace(0, 1, 256), np.linspace(0, 1, 256))
    grain = .50*np.sin(371*u + 39*v)*np.cos(711*v) + .50*np.sin(455*v - 363*u)
    stripe = .50 + .50*np.cos(2*np.pi*(4*u + .20*np.sin(11*v)))
    tint = (.21 + .18*stripe + .075*grain)[..., None]
    rgb = linear((21, 27, 38))*(1-tint) + linear((47, 61, 81))*tint
    normal = np.stack((.5+.027*grain, .5+.023*np.roll(grain, 1, axis=0), np.ones_like(grain)), axis=-1)
    packed = np.stack((np.ones_like(grain), .78+.03*grain, np.full_like(grain, .03)), axis=-1)
    material = make_material(save_image(output, "JiYin-inner-legs-basecolor", srgb(rgb), False),
                             save_image(output, "JiYin-inner-legs-normal", normal, True),
                             save_image(output, "JiYin-inner-legs-metallic-roughness", packed, True))
    material.name = "JiYin-inner-legs"
    rings, sectors = 21, 18
    level = np.linspace(.075, 1.104, rings)
    locations = (.075, .14, .28, .53, .68, .89, 1.104)
    axis_x = np.interp(level, locations, (.207, .204, .192, .177, .164, .147, .130))
    axis_y = np.interp(level, locations, (.011, -.001, -.019, -.043, -.032, -.022, -.014))
    radius_x = np.interp(level, locations, (.034, .037, .045, .044, .051, .069, .076))
    radius_y = np.interp(level, locations, (.038, .043, .050, .054, .058, .071, .078))
    angle = np.linspace(0, 2*np.pi, sectors, endpoint=False)
    result = []
    for name, (side, sign) in zip(LEG_PANELS, (("Left", 1), ("Right", -1)), strict=True):
        count = rings*sectors
        fold = 1 + .046*np.cos(5*angle[None, :] + 4*level[:, None])
        x = sign*axis_x[:, None] + radius_x[:, None]*np.cos(angle)*fold
        y = axis_y[:, None] + radius_y[:, None]*np.sin(angle)*fold
        z = np.broadcast_to(level[:, None], x.shape)
        points = np.column_stack((x.ravel(), y.ravel(), z.ravel()))
        points = np.vstack((points, (sign*axis_x[0], axis_y[0], level[0]), (sign*axis_x[-1], axis_y[-1], level[-1])))
        faces = []
        for row in range(rings-1):
            start = row*sectors
            for col in range(sectors):
                right = (col + 1) % sectors
                faces.append((start+col, start+right, start+right+sectors, start+col+sectors))
        last = count-sectors
        for col in range(sectors):
            right = (col + 1) % sectors
            faces.extend(((count, right, col), (count+1, last+col, last+right)))
        data = bpy.data.meshes.new(name)
        data.from_pydata(points.tolist(), [], faces)
        data.update()
        obj = bpy.data.objects.new(name, data)
        bpy.context.collection.objects.link(obj)
        obj.data.materials.append(material)
        uv = data.uv_layers.new(name="UVMap")
        for face in data.polygons:
            face.use_smooth = True
            crosses_seam = any(index % sectors == 0 for index in face.vertices) and any(
                index % sectors == sectors-1 for index in face.vertices)
            for loop in face.loop_indices:
                index = data.loops[loop].vertex_index
                if index >= count:
                    uv.data[loop].uv = (.5, float(index == count+1))
                    continue
                row, col = divmod(index, sectors)
                uv.data[loop].uv = (1. if crosses_seam and col == 0 else col/sectors, row/(rings-1))
        point_z = points[:, 2]
        shin = smooth(.081, .130, point_z)
        knee = smooth(.425, .617, point_z)
        hips = smooth(.958, 1.104, point_z)
        result.append((obj, {f"{side}_Foot": 1-shin, f"{side}_LowerLeg": shin*(1-knee),
                             f"{side}_UpperLeg": shin*knee*(1-hips), "Hips": shin*knee*hips}))
    return result


def inspect_poses(meshes, rig, rest):
    poses = {
        "转头": [("Head", (0, 0, 1), 36)],
        "抬臂": [("Left_UpperArm", (0, 1, 0), -42), ("Right_UpperArm", (0, 1, 0), 42),
                 ("Right_LowerArm", (-1, 0, 0), 23), ("Left_LowerArm", (-1, 0, 0), 23)],
        "跑步": [("Left_UpperLeg", (-1, 0, 0), 34), ("Left_LowerLeg", (1, 0, 0), 51),
                 ("Right_UpperLeg", (1, 0, 0), 22), ("Right_LowerLeg", (1, 0, 0), 26)],
        "轻跳": [("Left_UpperLeg", (-1, 0, 0), 33), ("Right_UpperLeg", (-1, 0, 0), 29),
                 ("Left_LowerLeg", (1, 0, 0), 53), ("Right_LowerLeg", (1, 0, 0), 43)],
        "鞋尖": [("Left_Toes", (1, 0, 0), 24), ("Right_Toes", (1, 0, 0), 24)],
    }
    report = {}
    for pose, joints in poses.items():
        reset_pose(rig)
        for bone, axis, degrees in joints:
            rotate_bone(rig, bone, axis, degrees)
        measurements = {mesh.name: measure_deformation(rest[mesh.name], mesh_snapshot(mesh)) for mesh in meshes}
        failures = [name for name, row in measurements.items()
                    if row["split_seam_vertices"] or max(row["edge_stretch_over_1_5"], row["edge_compression_under_0_5"])
                    > row["measured_edges"]*MAX_DISTORTED_EDGE_FRACTION]
        report[pose] = {"passed": not failures, "failed_parts": failures, "meshes": measurements}
    reset_pose(rig)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("material", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = (args.material / "JiYin-P2-local-pbr.glb").resolve()
    material_report = json.loads((args.material / "bake-report.json").read_text())
    source_sha = file_sha256(source)
    if source_sha != material_report["output_sha256"] or source.parent == args.output.resolve():
        raise ValueError("极阴 P2 彩版烘焙指纹不符或候选输出覆盖了源目录")
    load_glb(source)
    meshes = sorted((obj for obj in bpy.context.scene.objects if obj.type == "MESH"), key=lambda obj: obj.name)
    if [obj.name for obj in meshes] != [f"JiYinP2_{part:02}" for part in range(38)]:
        raise ValueError("极阴 P2 彩版需要完整 38 件")
    before = rest_geometry(meshes)
    original = {obj.name: mesh_snapshot(obj) for obj in meshes}
    rig = make_rig()
    for mesh in meshes:
        part = int(mesh.name.rsplit("_", 1)[1])
        bind(mesh, rig, weights(part, original[mesh.name].points))
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    inner_legs = make_inner_legs(output, rig)
    for obj, fields in inner_legs:
        meshes.append(obj)
        original[obj.name] = mesh_snapshot(obj)
        bind(obj, rig, fields)
    bpy.context.view_layer.update()
    poses = inspect_poses(meshes, rig, original)
    rest = rest_geometry(meshes)
    base_drift = rest_drift(before, {name: rest[name] for name in before})
    if base_drift > 1e-5:
        raise ValueError(f"极阴绑骨修改了 P2 原件静姿 {base_drift:.8f} 米")
    target = output / "JiYin-rigged.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(target.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(target), export_format="GLB", export_animations=False,
                              export_all_influences=False, export_apply=False)
    load_glb(target)
    rebound = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    drift = rest_drift(rest, rest_geometry(rebound))
    if drift > 1e-5:
        raise ValueError(f"极阴绑骨 GLB 静姿回读偏移 {drift:.8f} 米")
    report = {
        "source_sha256": source_sha, "output_sha256": file_sha256(target),
        "meshes": len(rebound), "bones": len(next(obj for obj in bpy.context.scene.objects
                                                 if obj.type == "ARMATURE").data.bones),
        "base_triangles": sum(len(faces) for _, faces in before.values()),
        "triangles": sum(len(faces) for _, faces in rest.values()),
        "base_vertex_drift_m": base_drift, "bind_max_vertex_drift_m": drift,
        "max_weights": max(len(vertex.groups) for obj in rebound for vertex in obj.data.vertices),
        "poses": poses,
    }
    (output / "rig-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    for pose, results in poses.items():
        print(pose, results["passed"], results["failed_parts"])


if __name__ == "__main__":
    main()
