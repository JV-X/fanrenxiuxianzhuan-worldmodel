"""把南宫婉 P2.0 的 4K PBR 原件按衣片修闭，再制作可验收的人形绑定。"""

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import face_components, file_sha256, object_mesh_report, render_neutral_views
from blender_rig import import_asset, mesh_snapshot, normalize_asset, select_active
from blender_s4_nan_gong_wan_collar import CHARACTER, material, mesh_part, read_glb_payload
from blender_s4_nan_gong_wan_rig import bind, body_weights, garment_texture_hashes, join_parts, make_rig, smooth


STUDIO_SOURCE = CHARACTER / "texture-p2-studio/S4-NanGongWan-P2-4K-PBR.glb"
STUDIO_SHA256 = "aca69ee1175150964e37fe22c2a8fbfe97d870a4b1167a509beaf099ecaea90f"
OUT = CHARACTER / "rig-p2-studio-v1"
PARTS = {"dress": "NanGongWan_HD35", "head": "NanGongWan_HeadAccessories"}
DEPTH_OFFSET_M = -.062


def panel_group(faces):
    coords = np.array([vertex.co[:] for vertex in {vertex for face in faces for vertex in face.verts}])
    low = coords.min(axis=0)
    high = coords.max(axis=0)
    if high[2] < .155 and low[2] < .020:
        return "boot_left" if coords[:, 0].mean() > 0 else "boot_right"
    if low[2] > 1.43:
        return "head"
    return "dress"


def polygon_signature(mesh, polygon):
    layer = mesh.uv_layers.active.data
    return tuple(sorted((tuple(round(value, 6) for value in mesh.vertices[mesh.loops[index].vertex_index].co),
                         tuple(round(value, 7) for value in layer[index].uv)) for index in polygon.loop_indices))


def exterior_drift(before, after):
    def coordinates(signature):
        corners = sorted(signature, key=lambda corner: (corner[1], corner[0]))
        return tuple(uv for _, uv in corners), tuple(np.asarray(position) for position, _ in corners)

    lookup = defaultdict(list)
    for signature in after:
        uv, positions = coordinates(signature)
        lookup[uv].append(positions)
    worst = 0.0
    for signature in before:
        uv, positions = coordinates(signature)
        if uv not in lookup:
            raise ValueError("修闭后的外表角点 UV 与源图集不一致")
        def deviation(candidate):
            return max(min(float(np.linalg.norm(position - other))
                           for index, other in enumerate(candidate) if uv[index] == uv[corner])
                       for corner, position in enumerate(positions))
        worst = max(worst, min(deviation(candidate) for candidate in lookup[uv]))
    return worst


def close_original(source):
    original = bmesh.new()
    original.from_mesh(source.data)
    for vertex in original.verts:
        vertex.co = source.matrix_world @ vertex.co
    bmesh.ops.remove_doubles(original, verts=list(original.verts), dist=1e-6)
    bmesh.ops.dissolve_degenerate(original, edges=list(original.edges), dist=2e-6)
    original.normal_update()
    original.faces.index_update()
    marker = original.faces.layers.int.new("NgwPanel")
    components = sorted(face_components(original), key=lambda faces: (
        -sum(face.calc_area() for face in faces), min(face.index for face in faces)))
    for index, faces in enumerate(components):
        for face in faces:
            face[marker] = index

    parts = defaultdict(list)
    stats = []
    for index, faces in enumerate(components):
        group = panel_group(faces)
        part = original.copy()
        copy_marker = part.faces.layers.int["NgwPanel"]
        bmesh.ops.delete(part, geom=[face for face in part.faces if face[copy_marker] != index], context="FACES")
        bmesh.ops.delete(part, geom=[vertex for vertex in part.verts if not vertex.link_faces], context="VERTS")
        before_edges = sum(edge.is_boundary for edge in part.edges)
        removed = 0
        for edge in list(part.edges):
            if len(edge.link_faces) <= 2:
                continue
            ranked = sorted(edge.link_faces, key=lambda face: (face.calc_area(), face.index))
            for face in ranked[:-2]:
                if face.is_valid:
                    part.faces.remove(face)
                    removed += 1
        bmesh.ops.delete(part, geom=[vertex for vertex in part.verts if not vertex.link_faces], context="VERTS")
        bmesh.ops.recalc_face_normals(part, faces=list(part.faces))
        mesh = bpy.data.meshes.new(f"NanGongWanP2_Panel_{index:02}")
        for slot in source.data.materials:
            mesh.materials.append(slot)
        part.to_mesh(mesh)
        part.free()
        mesh.update()
        if not mesh.uv_layers.active:
            raise ValueError("原衣片 UV 丢失")
        exterior = [polygon_signature(mesh, face) for face in mesh.polygons]
        obj = bpy.data.objects.new(mesh.name, mesh)
        bpy.context.collection.objects.link(obj)
        if before_edges or removed:
            select_active(obj)
            modifier = obj.modifiers.new("Inner return", "SOLIDIFY")
            modifier.thickness, modifier.offset = (.00038 if group == "head" else .00072), -1
            modifier.solidify_mode = "NON_MANIFOLD"
            bpy.ops.object.modifier_apply(modifier=modifier.name)
        present = [polygon_signature(obj.data, face) for face in obj.data.polygons]
        drift = exterior_drift(exterior, present)
        if drift > .003:
            raise ValueError(f"{obj.name} 原表面内返偏移 {drift:.6f} 米")
        geometry = object_mesh_report(obj, 1e-6)
        if geometry["status"] != "PASS" or geometry["normalized"]["inward_components"]:
            raise ValueError((obj.name, geometry["normalized"]))
        stats.append({"name": obj.name, "group": group, "original_faces": len(faces),
                      "removed_overlap_faces": removed, "verified_exterior_faces": len(exterior),
                      "max_exterior_drift_m": drift,
                      "original_open_edges": before_edges, "triangles": geometry["source_triangles"]})
        parts[group].append(obj)
    original.free()
    bpy.data.objects.remove(source, do_unlink=True)
    return parts, stats


def boot_leggings():
    fabric = material("BootInner_Indigo", (.012, .028, .052), .68, .06)
    profile = ((.060, .087, -.011, .030, .031), (.150, .087, -.010, .035, .037),
               (.291, .087, -.009, .041, .044), (.423, .091, -.023, .046, .046),
               (.518, .092, -.036, .045, .045), (.619, .090, -.026, .043, .044),
               (.752, .086, -.014, .053, .051), (.851, .082, -.013, .059, .064),
               (.906, .081, -.011, .056, .060))
    count = 24
    result = []
    for side, sign in (("Left", 1), ("Right", -1)):
        points = [(sign * x + width * math.cos(turn), y + DEPTH_OFFSET_M + depth * math.sin(turn), z)
                  for z, x, y, width, depth in profile
                  for turn in np.linspace(0, math.tau, count, endpoint=False)]
        faces = [(row * count + i, row * count + (i + 1) % count,
                  (row + 1) * count + (i + 1) % count, (row + 1) * count + i)
                 for row in range(len(profile) - 1) for i in range(count)]
        faces.extend((tuple(reversed(range(count))), tuple(range(len(points) - count, len(points)))))
        result.append(mesh_part("NanGongWan_Legging_" + side, points, faces, fabric))
    return result


def leg_weights(side, points, boot):
    _, y, z = points.T
    toe = 1 - smooth(-.166, -.116, y)
    if boot:
        return {side + "_Foot": 1 - toe, side + "_Toes": toe}
    foot = 1 - smooth(.064, .153, z)
    thigh = smooth(.404, .565, z)
    waist = smooth(.802, .911, z)
    return {side + "_Foot": foot, side + "_LowerLeg": (1 - foot) * (1 - thigh),
            side + "_UpperLeg": (1 - foot) * thigh * (1 - waist), "Hips": (1 - foot) * thigh * waist}


def rig_p2():
    rig = make_rig()
    select_active(rig)
    bpy.ops.object.mode_set(mode="EDIT")
    for bone in rig.data.edit_bones:
        bone.head.y += DEPTH_OFFSET_M
        bone.tail.y += DEPTH_OFFSET_M
    bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    return rig


def texture_digests(path, material_name):
    document, payload = read_glb_payload(path)
    item = next(mat for mat in document["materials"] if mat["name"] == material_name)
    item["name"] = "NanGongWan_BlueWhiteRobe"
    return garment_texture_hashes(document, payload)


def export(path, meshes, rig=None):
    select_active(rig or meshes[0])
    for mesh in meshes:
        mesh.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_animations=False,
                              export_all_influences=False, export_apply=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=STUDIO_SOURCE)
    parser.add_argument("--output", type=Path, default=OUT)
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source, output = args.source.resolve(), args.output.resolve()
    if file_sha256(source) != STUDIO_SHA256:
        raise ValueError("南宫婉 P2 发行贴图原件指纹不符")
    output.mkdir(parents=True, exist_ok=True)
    (original,), original_rig = import_asset(source)
    if original_rig or len(original.data.materials) != 1:
        raise ValueError("预期已验收的一张共享图集和未绑定网格")
    studio_material = original.data.materials[0]
    original_hash = texture_digests(source, studio_material.name)
    studio_material.name = "NanGongWan_BlueWhiteRobe"
    normalize_asset([original], None, "-y", 1.68, "han-li")
    panels, stats = close_original(original)
    if set(panels) != {"dress", "head", "boot_left", "boot_right"}:
        raise ValueError(f"原分件分类异常 {sorted(panels)}")
    dress = join_parts(PARTS["dress"], panels["dress"])
    head = join_parts(PARTS["head"], panels["head"])
    boots = []
    for side in ("Left", "Right"):
        boot, = panels["boot_" + side.lower()]
        boot.name = boot.data.name = "NanGongWan_Boot_" + side
        boots.append(boot)
    parts = [dress, head, *boots]
    shape = output / "closed-color.glb"
    export(shape, parts)
    if texture_digests(shape, studio_material.name) != original_hash:
        raise ValueError("修闭改变了 4K 纹理")
    leggings = boot_leggings()
    rig = rig_p2()
    layout = mesh_snapshot(dress)
    bind(dress, rig, body_weights(layout.points - (0, DEPTH_OFFSET_M, 0)), layout)
    bind(head, rig, {"Head": np.ones(len(head.data.vertices))})
    for obj in boots + leggings:
        side = obj.name.rsplit("_", 1)[1]
        bind(obj, rig, leg_weights(side, mesh_snapshot(obj).points, boot=obj in boots))
    destination = output / "rigged.glb"
    export(destination, [dress, head, *boots, *leggings], rig)
    if texture_digests(destination, "NanGongWan_BlueWhiteRobe") != original_hash:
        raise ValueError("绑定结果的 4K 贴图发生变化")
    meshes, read_rig = import_asset(destination)
    if read_rig is None or len(read_rig.data.bones) != 23:
        raise ValueError("预期同一套 23 骨人形骨架")
    mesh_report = {}
    for obj in meshes:
        result = object_mesh_report(obj, 1e-6)
        for vertex in obj.data.vertices:
            weights = [group.weight for group in vertex.groups if group.weight > 0]
            if not 1 <= len(weights) <= 4 or abs(sum(weights) - 1) > 1e-5:
                raise ValueError(f"{obj.name} 含无绑定或未归一顶点")
        if result["status"] != "PASS" or result["normalized"]["inward_components"]:
            raise ValueError((obj.name, result["normalized"]))
        mesh_report[obj.name] = {"triangles": result["source_triangles"], "shells": result["face_components"],
                                 "topology": result["normalized"]}
    report = {"studio_sha256": STUDIO_SHA256, "closed_sha256": file_sha256(shape),
              "output_sha256": file_sha256(destination), "pbr_4k_sha256": original_hash,
              "source_panel_audit": stats, "meshes": mesh_report, "bone_count": len(read_rig.data.bones)}
    (output / "rig-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    if not args.no_render:
        render_neutral_views(shape, output / "views", "-Y", resolution=780)
        from blender_s4_nan_gong_wan_rig import render_views

        render_views(CHARACTER / "rig-local-v4/rigged.glb", "hd-reference", output)
        render_views(destination, "p2", output)


if __name__ == "__main__":
    main()
