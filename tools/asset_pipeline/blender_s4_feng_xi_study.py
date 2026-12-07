"""按第 134 集水墨轮廓验证不对称双翼和五路尾骨。"""
import argparse
import json
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import object_mesh_report
from blender_rig import add_chains, add_deformer, measure_deformation, mesh_snapshot, new_armature
from blender_s4_beasts import Beast, build_materials, verify_export


def body(q):
    q.bones.extend([
        ("Torso", None, (0, 0, 2.35), (0, 0, 3.08)),
        ("Head", "Torso", (0, 0, 3.02), (0, -.08, 3.53)),
    ])
    q.shell("Torso", (0, 0, 2.74), .88, .34, .23, "wing-dark", (0, 0, 1), direction_hint=(1, 0, 0))
    q.shell("Head", (0, -.04, 3.36), .42, .172, .155, "wing-blue", (0, 0, 1), direction_hint=(1, 0, 0))
    q.limb("Head", (0, -.16, 3.39), (0, -.45, 3.255), .091, .085, "iron", tapered=True)
    for i in range(-2, 3):
        at = (i * .065, .044, 3.49)
        q.limb("Head", at, (i * .114, .10, 3.75 - .061 * abs(i)), .064, .042, "wing-blue", tapered=True)
    for sign in (-1, 1):
        side = "L" if sign < 0 else "R"
        arm = [(sign * .27, -.012, 2.98), (sign * .52, -.01, 2.66),
               (sign * .75, -.12, 2.49), (sign * .79, -.17, 2.41)]
        arm_bones = q.chain("Arm." + side, "Torso", arm)
        for index, bone in enumerate(arm_bones):
            q.limb(bone, arm[index], arm[index + 1], (.13, .092, .061)[index],
                   (.108, .077, .061)[index], "wing-dark")
        leg = [(sign * .14, 0, 2.45), (sign * .22, -.10, 2.00),
               (sign * .18, .055, 1.66), (sign * .18, -.025, 1.49)]
        leg_bones = q.chain("Leg." + side, "Torso", leg)
        for index, bone in enumerate(leg_bones):
            q.limb(bone, leg[index], leg[index + 1], (.135, .081, .06)[index],
                   (.122, .062, .060)[index], "wing-blue" if index else "wing-dark")
        for finger in range(-1, 2):
            toe = Vector(leg[-1]) + Vector((finger * .069, -.19, -.102))
            q.limb(leg_bones[-1], leg[-1], toe, .030, .025, "iron", tapered=True)
            claw = Vector(arm[-1]) + Vector((sign * .099, finger * .046, -.095))
            q.limb(arm_bones[-1], arm[-1], claw, .026, .024, "iron", tapered=True)


def wings(q):
    roots = {}
    for side, sign in (("Feather", -1), ("Membrane", 1)):
        joints = [(sign * .30, .23, 3.0), (sign * 1.25, .38, 3.67),
                  (sign * 2.36, .65, 3.71), (sign * 4.03, .77, 2.34)]
        nodes = q.chain(side, "Torso", joints)
        roots[side] = nodes[0]
        for index, bone in enumerate(nodes):
            q.limb(bone, joints[index], joints[index + 1], (.14, .115, .118)[index],
                   (.16, .125, .125)[index], "iron", tapered=index == 2)
        if side == "Feather":
            for index in range(15):
                t = index / 14
                x = .41 + 2.16 * t
                z = 3.04 + 1.02 * t - .43 * t * t
                tip = (-(.64 + 3.56 * t), .41 + .43 * t, 2.61 - .43 * t ** 2)
                q.loft(nodes[min(2, index // 5)], (-x, .30 + .33 * t, z), tip,
                       .23 + .045 * t, .051, "wing-light" if index % 3 == 0 else "wing-dark",
                       ((0, .45), (.16, .9), (.41, 1), (.72, .82), (.92, .49), (1, .025)), direction_hint=(0, 0, 1))
        else:
            for index in range(4):
                start = (1.17 + .28 * index, .48 + .053 * index, 3.71 - .066 * index)
                a = (.89 + .72 * index, .44 + .13 * index, 2.87 - .203 * index)
                b = (1.61 + .72 * index, .56 + .13 * index, 2.67 - .20 * index)
                bone = nodes[min(index // 2, 1)]
                middle = tuple((a[axis] + b[axis]) / 2 for axis in range(3))
                edge = (middle[0], middle[1], middle[2] + .19)
                q.plate(bone, (start, (start[0] + .55, start[1] + .067, start[2] - .13), b, edge, a),
                        .042, "wing-dark")
                q.limb(bone, start, b, .059, .057, "iron", tapered=True)
    return roots


def tails(q):
    names = []
    for index in range(-2, 3):
        a = (index * .045, .21, 2.37)
        b = (index * .27, .49, 1.55)
        c = (index * .63, .82, .61 + (.14 if abs(index) == 1 else 0))
        root, tip = q.chain(f"Tail{index+3}", "Torso", [a, b, c])
        names.append(root)
        q.limb(root, a, b, .027, .035, "wing-dark")
        q.limb(tip, b, c, .044 if index else .027, .044, "wing-blue", tapered=True)
        flare = (.015 if index == 0 else .076 if abs(index) == 1 else .14)
        q.loft(tip, Vector(c).lerp(Vector(b), .32), Vector(c) + Vector((index * .04, .13, -.34)),
               flare, .035, "dark-red" if abs(index) == 2 else "wing-blue",
               ((0, .24), (.21, .8), (.45, 1), (.72, .72), (1, .03)), direction_hint=(1, 0, 0))
    return names


def make(output):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    design = Beast(16)
    body(design)
    wings_by_type = wings(design)
    tail_bones = tails(design)
    mesh = bpy.data.meshes.new("FengXi study")
    mesh.from_pydata(design.points, [], design.faces)
    fix = bmesh.new()
    fix.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(fix, faces=list(fix.faces))
    fix.to_mesh(mesh)
    fix.free()
    materials = build_materials(dict.fromkeys(design.materials))
    for material in materials.values():
        mesh.materials.append(material)
    indices = {name: index for index, name in enumerate(materials)}
    for face, name in zip(mesh.polygons, design.materials, strict=True):
        face.material_index = indices[name]
        face.use_smooth = len(face.vertices) == 4
    obj = bpy.data.objects.new("FengXi-avian-study", mesh)
    bpy.context.collection.objects.link(obj)
    rig = new_armature("FengXi")
    add_chains(rig, design.bones)
    groups = {name: obj.vertex_groups.new(name=name) for name, *_ in design.bones}
    for name, span in design.weight_spans:
        groups[name].add(list(span), 1.0, "REPLACE")
    add_deformer(obj, rig)
    checks = {}
    rest = mesh_snapshot(obj)
    for name in [*wings_by_type.values(),*tail_bones]:
        rig.pose.bones[name].rotation_mode = "XYZ"
        rig.pose.bones[name].rotation_euler[0] = .33
        bpy.context.view_layer.update()
        posed = mesh_snapshot(obj)
        metrics = measure_deformation(rest, posed)
        allowed = {name, *(bone.name for bone in rig.data.bones[name].children_recursive)}
        points = [vertex for bone, span in design.weight_spans if bone not in allowed for vertex in span]
        unrelated = np.linalg.norm(rest.points[points] - posed.points[points], axis=1).max()
        if unrelated > .00001:
            raise RuntimeError(f"{name} 推动了 {unrelated:.6f} 米的无关翼片或尾翎")
        metrics["unrelated_max_motion_m"] = float(unrelated)
        checks[name] = metrics
        rig.pose.bones[name].rotation_euler[0] = 0
        bpy.context.view_layer.update()
    path = output / "FengXi-avian-study.glb"
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", export_animations=False)
    topology = object_mesh_report(obj, 1e-6)
    readback = verify_export(path, {bone.name for bone in rig.data.bones}, set())
    if topology["status"] != "PASS" or any(row["max_vertex_motion_m"] < .1 for row in checks.values()):
        raise RuntimeError("独立分件的网格或单骨试转失败。")
    report = {
        "范围": "自由视角翼骨试算，未过正式外观，未接动画或 Unity",
        "集数": 134,
        "sha256": readback["sha256"],
        "triangles": readback["triangles"],
        "bones": len(design.bones),
        "topology": topology["normalized"],
        "joints": checks,
        "wings": wings_by_type,
        "tails": tail_bones,
    }
    (output / "joint-study.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(f"风希试算有 {len(design.bones)} 根骨骼，{len(checks)} 个独立转动检查通过。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    arguments = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    output = parser.parse_args(arguments).output.resolve()
    assets = (Path(__file__).resolve().parents[2] / "assets").resolve()
    if output == assets or not output.is_relative_to(assets):
        parser.error("生成物须保存在本地 assets 子目录")
    output.mkdir(parents=True, exist_ok=True)
    make(output)
