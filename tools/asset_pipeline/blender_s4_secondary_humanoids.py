"""制作凌玉灵、乐上师的闭合、绑定和三档 GLB，逐档核对已购 4K 底色。"""

import argparse
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bmesh
import bpy
from mathutils.geometry import tessellate_polygon
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_lod import LOD_RATIOS, correct_normals, reduce_mesh, skin_joint_sets
from blender_qc import face_components, file_sha256, object_mesh_report, render_neutral_views
from blender_rig import add_chains, import_asset, mesh_snapshot, new_armature, normalize_asset, select_active
from blender_s4_li_feiyu import measure_rig
from blender_s4_li_feiyu_p2 import boundary_cycles, face_corners, render_closeup
from blender_s4_mulan_support_rig import bind
from blender_s4_nan_gong_wan_collar import read_glb_payload
from blender_s4_nan_gong_wan_p2_rig import exterior_drift
from blender_s4_nan_gong_wan_rig import join_parts, smooth


@dataclass(frozen=True)
class Actor:
    name: str
    folder: str
    fingerprint: str
    trunk: tuple
    arm: tuple
    leg: tuple
    boots: tuple
    hair: tuple
    sleeves: tuple


ACTORS = {
    "ling-yu-ling": Actor(
        "LingYuLing", "s4_batch2_xinghai/character-boards/ling-yu-ling",
        "9600aabc2809efe1dc1d222da59cb648ddb33deb4b751cb713dceec7a75efe47",
        ((0, .012, 1.024), (0, -.020, 1.147), (0, -.060, 1.303),
         (0, -.104, 1.484), (0, -.117, 1.573), (0, -.100, 1.790)),
        ((.070, -.064, 1.425), (.192, -.078, 1.422), (.321, -.092, 1.226),
         (.474, -.090, 1.034), (.537, -.112, .930)),
        ((.117, .012, 1.006), (.141, -.037, .562), (.170, -.043, .107),
         (.180, -.153, .033), (.184, -.232, .021)),
        (5, 6, 12, 13), (1, 10, 11, 26, 31), (3, 4)),
    "le-shang-shi": Actor(
        "LeShangShi", "s4_batch3_mulan/character-boards/le-shang-shi",
        "8a7405843efaf5a318a83e0f0bcda03b135d81f0bba7d45cf7a2073cd050598f",
        ((0, .013, 1.036), (0, .005, 1.143), (0, -.015, 1.306),
         (0, -.041, 1.471), (0, -.052, 1.560), (0, -.051, 1.790)),
        ((.065, -.027, 1.427), (.145, -.025, 1.413), (.276, -.026, 1.192),
         (.401, -.052, 1.028), (.464, -.052, .918)),
        ((.083, .021, 1.026), (.115, -.004, .565), (.141, .008, .114),
         (.150, -.069, .032), (.157, -.137, .019)),
        (7, 8), (2, 25, 26, 27, 28, 31, 32, 33, 34, 35, 36), (3, 4)),
}
WELD = 1e-6
STUDIO = Path("assets/production")
FINISH = "studio-p2-finished-v1"


def color_map(path):
    doc, data = read_glb_payload(path)
    maps = set()
    for material in doc["materials"]:
        color = material["pbrMetallicRoughness"]["baseColorTexture"]
        texture = doc["textures"][color["index"]]
        image = doc["images"][texture["source"]]
        view = doc["bufferViews"][image["bufferView"]]
        offset = view.get("byteOffset", 0)
        maps.add(sha256(data[offset:offset + view["byteLength"]]).hexdigest())
    fingerprint, = maps
    name, = {image.name for image in bpy.data.images if image.packed_file and image.size[0] == 4096}
    image = bpy.data.images[name]
    return {"sha256": fingerprint, "size": list(image.size)}


def role_for(actor, index, points):
    if actor.name == "LingYuLing" and index == 44:
        # Studio 的两片睫毛实边重合。各自闭合后保持为独立网格。
        return "HeadDetail"
    if index in actor.boots:
        return "Boots"
    if index in actor.sleeves:
        return "Arms"
    if index in actor.hair:
        return "Hair"
    if points[:, 2].min() >= 1.45:
        return "Head"
    return "Body"


def finish_mesh(original, materials, name):
    mesh = bpy.data.meshes.new(name)
    for material in materials:
        mesh.materials.append(material)
    original.to_mesh(mesh)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def cap_short_cycles(mesh):
    """小开口由原边界封面。避开狭长的衣缘和多岔边界。"""
    try:
        cycles = list(boundary_cycles(mesh))
    except ValueError:
        return 0
    for _, corners in cycles:
        if len(corners) > 19 or max((corner.co - corners[0].co).length for corner in corners) > .136:
            return 0
    caps = []
    for edges, corners in cycles:
        anchors = {loop.vert: loop for edge in edges for loop in edge.link_faces[0].loops}
        triangles = tessellate_polygon([[corner.co for corner in corners]])
        if len(triangles) != len(corners) - 2:
            triangles = ()
        for triangle in triangles:
            vertices = [corners[index] for index in triangle]
            if (vertices[1].co - vertices[0].co).cross(vertices[2].co - vertices[0].co).length < 1e-11:
                break
            try:
                cap = mesh.faces.new(vertices)
            except ValueError:
                break
            cap.material_index = edges[0].link_faces[0].material_index
            cap.smooth = True
            for loop in cap.loops:
                for layer in mesh.loops.layers.uv.values():
                    loop[layer].uv = anchors[loop.vert][layer].uv
            caps.append(cap)
        else:
            if triangles:
                continue
        # 任一扇区退化时去掉这一批临时封面，整件使用同一种内返方法。
        for cap in caps:
            mesh.faces.remove(cap)
        bmesh.ops.delete(mesh, geom=[edge for edge in mesh.edges if not edge.link_faces], context="EDGES")
        return 0
    return len(cycles)


def repair_panel(mesh, materials, name, part):
    start = len(mesh.faces)
    for edge in list(mesh.edges):
        if not edge.is_valid or len(edge.link_faces) <= 2:
            continue
        # 嘴唇合缝有内外重合面，保留离相机更近的唇缘，避免较大的内口面盖掉嘴线。
        x, y, z = edge.verts[0].co.lerp(edge.verts[1].co, .5)
        if name == "LingYuLing_02" and abs(x) < .024 and y < -.175 and 1.616 < z < 1.625:
            faces = sorted(edge.link_faces, key=lambda face: (face.calc_center_median().y, face.index))
        else:
            faces = sorted(edge.link_faces, key=lambda face: (-face.calc_area(), face.index))
        for face in faces[2:]:
            mesh.faces.remove(face)
    bmesh.ops.delete(mesh, geom=[vertex for vertex in mesh.verts if not vertex.link_faces], context="VERTS")
    bmesh.ops.delete(mesh, geom=[edge for edge in mesh.edges if not edge.link_faces], context="EDGES")
    open_edges = sum(edge.is_boundary for edge in mesh.edges)
    kept = len(mesh.faces)
    layers = list(mesh.loops.layers.uv.values())
    exterior = [face_corners(face, layers) for face in mesh.faces]
    caps = cap_short_cycles(mesh) if open_edges else 0
    bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
    for face in mesh.faces:
        face.smooth = True
    obj = finish_mesh(mesh, materials, name)
    method = "沿边封面" if caps else "原有闭壳"
    if open_edges and not caps:
        select_active(obj)
        modifier = obj.modifiers.new("Inner return", "SOLIDIFY")
        modifier.thickness = .00055 if part in ("Head", "Hair") else .0012
        modifier.offset = -1
        modifier.solidify_mode = "NON_MANIFOLD"
        modifier.nonmanifold_thickness_mode = "FIXED"
        modifier.nonmanifold_merge_threshold = .25 * WELD
        bpy.ops.object.modifier_apply(modifier=modifier.name)
        method = "衣片内返"
    surface = bmesh.new()
    surface.from_mesh(obj.data)
    bmesh.ops.triangulate(surface, faces=list(surface.faces))
    exterior_after = [face_corners(face, list(surface.loops.layers.uv.values())) for face in surface.faces]
    drift = exterior_drift(exterior, exterior_after)
    if drift > .002:
        raise ValueError(f"{name} 原衣片外表漂移 {drift:.6f} 米")
    surface.to_mesh(obj.data)
    surface.free()
    obj.data.update()
    correct_normals(obj, WELD)
    report = object_mesh_report(obj, WELD)
    if report["status"] != "PASS" or report["normalized"]["undetermined_components"]:
        raise ValueError(f"{name} {method}修闭失败 {report['normalized']}")
    return obj, {"name": name, "part": part, "method": method, "source_faces": start,
                 "kept_faces": kept, "removed_faces": start - kept, "open_edges_after_cleanup": open_edges,
                 "max_exterior_drift_m": drift, "closed_shells": report["face_components"],
                 "triangles": report["source_triangles"]}


def close_source(source, actor):
    original = bmesh.new()
    original.from_mesh(source.data)
    for vert in original.verts:
        vert.co = source.matrix_world @ vert.co
    bmesh.ops.remove_doubles(original, verts=list(original.verts), dist=WELD)
    bmesh.ops.dissolve_degenerate(original, edges=list(original.edges), dist=2 * WELD)
    original.faces.index_update()
    marker = original.faces.layers.int.new("SourcePanel")
    components = sorted(face_components(original), key=lambda faces: (-len(faces), min(face.index for face in faces)))
    for number, faces in enumerate(components):
        for face in faces:
            face[marker] = number
    panels = []
    for number, faces in enumerate(components):
        points = np.array([vertex.co[:] for vertex in {vertex for face in faces for vertex in face.verts}])
        part = role_for(actor, number, points)
        mesh = original.copy()
        copied_marker = mesh.faces.layers.int[marker.name]
        bmesh.ops.delete(mesh, geom=[face for face in mesh.faces if face[copied_marker] != number], context="FACES")
        mesh.faces.layers.int.remove(copied_marker)
        obj, report = repair_panel(mesh, source.data.materials, f"{actor.name}_{number:02d}", part)
        mesh.free()
        panels.append((obj, report))
    original.free()
    bpy.data.objects.remove(source, do_unlink=True)
    return panels


def make_rig(actor):
    labels = ("Hips", "Spine", "Chest", "Neck", "Head")
    bones = [(label, labels[index - 1] if index else None, actor.trunk[index], actor.trunk[index + 1])
             for index, label in enumerate(labels)]
    bones.extend((
        ("HairTail", "Head", (0, actor.trunk[4][1] + .065, 1.62), (0, .10, 1.20)),
        ("RobeBack", "Hips", (0, .055, 1.03), (0, .135, .32)),
    ))
    for side, sign in (("Left", 1), ("Right", -1)):
        for parent, names, chain in (
            ("Chest", ("Shoulder", "UpperArm", "LowerArm", "Hand"), actor.arm),
            ("Hips", ("UpperLeg", "LowerLeg", "Foot", "Toes"), actor.leg),
        ):
            points = tuple((sign * x, y, z) for x, y, z in chain)
            for bone, start, end in zip(names, points[:-1], points[1:], strict=True):
                name = f"{side}_{bone}"
                bones.append((name, parent, start, end))
                parent = name
    rig = new_armature(actor.name + "_Rig")
    add_chains(rig, bones)
    return rig


def weights(actor, part, points):
    x, y, z = points.T
    width = abs(x)
    if part in ("Head", "HeadDetail"):
        return {"Head": np.ones_like(z)}
    if part == "Hair":
        head = smooth(1.373, 1.569, z)
        swing = (1 - head) * smooth(1.125, 1.392, z)
        return {"Head": head, "HairTail": swing, "Chest": 1 - head - swing}
    shoulder_z, elbow_z, wrist_z = (actor.arm[i][2] for i in (1, 2, 3))
    if part == "Arms":
        arm = 1 - smooth(shoulder_z - .075, shoulder_z + .05, z)
    elif part == "Body":
        # 凌玉灵的大袖尖低于腕骨，按外缘辨认后仍跟前臂，以免袖尖贴在下袍上。
        crossing = np.interp(z, (.75, .98, 1.18, 1.39), (.346, .322, .240, .186))
        sleeve = smooth(crossing - .042, crossing + .069, width)
        arm = sleeve * smooth(.71, .87, z) * (1 - smooth(1.294, 1.466, z))
        if actor.name == "LeShangShi":
            arm *= .55
    else:
        arm = np.zeros_like(z)
    head = (1 - arm) * smooth(1.493, 1.597, z) * (1 - smooth(.091, .147, width))
    neck = (1 - arm - head) * smooth(1.422, 1.538, z) * (1 - smooth(.088, .144, width))
    available = 1 - arm - head - neck
    pelvis = 1 - smooth(1.016, 1.159, z)
    chest = smooth(1.139, 1.364, z)
    inner = available * pelvis
    if part == "Boots":
        leg = np.ones_like(z)
    else:
        # 裙面以髋骨为主，临近裙脚逐步交给腿；背片另留面向倒地的骨骼。
        if actor.name == "LingYuLing":
            # 开合两条腿时，完整前襟与后摆跨过中线，只有近左右靴的袍脚随对应腿动。
            ankle_area = smooth(.063, .171, width) * (1 - smooth(.128, .220, abs(y + .026)))
            leg = inner * (.095 + .315 * ankle_area * (1 - smooth(.127, .559, z)))
        else:
            leg = inner * (.20 + .51 * (1 - smooth(.180, .820, z)))
    robe = np.zeros_like(z) if part == "Boots" else (inner - leg) * .45 * smooth(.06, .23, y)
    fields = {
        "Head": head,
        "Neck": neck,
        "Chest": (available - inner) * chest,
        "Spine": (available - inner) * (1 - chest),
        "Hips": inner - leg - robe,
        "RobeBack": robe,
    } if part != "Boots" else {}
    wrist = 1 - smooth(wrist_z - .038, wrist_z + .045, z)
    if part == "Body":
        wrist = np.zeros_like(z)
    bend = 1 - smooth(elbow_z - .124, elbow_z + .129, z)
    knee_z = actor.leg[1][2]
    knee = 1 - smooth(knee_z - .125, knee_z + .108, z)
    foot = 1 - smooth(.072, .204, z)
    toe_y = actor.leg[3][1]
    toe = 1 - smooth(toe_y - .033, toe_y + .052, y)
    left = smooth(-.105, .105, x)
    for side, side_arm, side_leg in (("Left", x >= 0, left), ("Right", x < 0, 1 - left)):
        sleeve = arm * side_arm
        shin = leg * side_leg * knee
        fields.update({
            f"{side}_UpperArm": sleeve * (1 - wrist) * (1 - bend),
            f"{side}_LowerArm": sleeve * (1 - wrist) * bend,
            f"{side}_Hand": sleeve * wrist,
            f"{side}_UpperLeg": leg * side_leg * (1 - knee),
            f"{side}_LowerLeg": shin * (1 - foot),
            f"{side}_Foot": shin * foot * (1 - toe),
            f"{side}_Toes": shin * foot * toe,
        })
    return fields


def save(path, parts, rig):
    select_active(rig or parts[0])
    for part in parts:
        part.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True,
                              export_animations=False, export_all_influences=False, export_apply=False)


def has_coincident_faces(mesh):
    # 减面会让内返布片的内外两面压在同一组三个坐标上。GLB 导出会去掉其中一片。
    points = [tuple(round(value, 7) for value in vertex.co) for vertex in mesh.vertices]
    corners = {tuple(sorted(points[index] for index in face.vertices)) for face in mesh.polygons}
    return len(corners) != len(mesh.polygons)


def export_lod(path, actor, panels, ratio):
    groups = defaultdict(list)
    for obj, report in panels:
        clone = obj.copy()
        clone.data = obj.data.copy()
        bpy.context.collection.objects.link(clone)
        groups[report["part"]].append(clone)
        if ratio >= 1 or report["triangles"] < 50:
            continue
        reduced = False
        if actor.name == "LingYuLing":
            targets = (ratio, .3, .4, .5, .6, .7, .8, .9, .95) if ratio < .5 else (ratio, .6, .7, .8, .9, .95)
        else:
            targets = (ratio, min(.9, ratio + .15), min(.95, ratio + .35))
        for target in targets:
            data = clone.data
            clone.data = obj.data.copy()
            bpy.data.meshes.remove(data)
            select_active(clone)
            reduce_mesh(clone, max(8 / report["triangles"], target), WELD)
            correct_normals(clone, WELD)
            check = object_mesh_report(clone, WELD)
            if (check["status"] == "PASS" and check["face_components"] == report["closed_shells"]
                    and not has_coincident_faces(clone.data)):
                reduced = True
                break
        if not reduced:
            data = clone.data
            clone.data = obj.data.copy()
            bpy.data.meshes.remove(data)
    rig = make_rig(actor)
    meshes = []
    for part, objects in sorted(groups.items()):
        mesh = join_parts(f"{actor.name}_{part}", objects)
        layout = mesh_snapshot(mesh)
        bind(mesh, rig, weights(actor, part, layout.points))
        meshes.append(mesh)
    save(path, meshes, rig)
    for body in meshes:
        data = body.data
        bpy.data.objects.remove(body, do_unlink=True)
        if actor.name == "LingYuLing":
            bpy.data.meshes.remove(data)
    bpy.data.objects.remove(rig, do_unlink=True)


def verify(path, expected_map, include_motion):
    # import_asset 清空当前场景，依赖 Blender 实际回读而非统计未导出的内存对象。
    meshes, rig = import_asset(path)
    if rig is None or not meshes:
        raise ValueError(f"{path} 未回读出骨架与蒙皮")
    material = color_map(path)
    if material != expected_map:
        raise ValueError(f"{path} 改变了原 4K 底色 {material}")
    topology = [object_mesh_report(mesh, WELD) for mesh in meshes]
    if any(row["status"] != "PASS" or row["normalized"]["inward_components"] or
           row["normalized"]["undetermined_components"] for row in topology):
        raise ValueError(f"{path} 回读未保持闭壳朝外 "
                         f"{[(row['name'], row['normalized']) for row in topology if row['status'] != 'PASS']}")
    weight_error = 0.
    for mesh in meshes:
        for vertex in mesh.data.vertices:
            weights_in_use = [entry.weight for entry in vertex.groups if entry.weight > 0]
            if not 1 <= len(weights_in_use) <= 4:
                raise ValueError(f"{mesh.name} 有无有效权重顶点")
            weight_error = max(weight_error, abs(sum(weights_in_use) - 1))
    joints = skin_joint_sets(read_glb_payload(path)[0])
    if not joints or any(joint != joints[0] for joint in joints):
        raise ValueError(f"{path} 各分件的骨架定义不一致")
    bottom = min(item["world_bounds_xyz"]["min"][2] for item in topology)
    height = max(item["world_bounds_xyz"]["max"][2] for item in topology) - bottom
    return {
        "sha256": file_sha256(path), "triangles": sum(row["source_triangles"] for row in topology),
        "meshes": topology, "base_color": material, "mapped_bone_names": joints[0],
        "surface_shells": sum(row["face_components"] for row in topology),
        "height_m": height, "bottom_m": bottom, "maximum_weight_error": weight_error,
        "blender_poses": measure_rig(rig, meshes) if include_motion else None,
    }


def build(character, output, render):
    actor = ACTORS[character]
    source = STUDIO / actor.folder / "studio-p2-4k" / f"{actor.name}-P2-4K.glb"
    if file_sha256(source) != actor.fingerprint:
        raise ValueError("P2 原件指纹不匹配")
    (original,), source_rig = import_asset(source)
    if source_rig or len(original.data.materials) != 1:
        raise ValueError("预期为单底色材质、未绑定的 P2 GLB")
    material = color_map(source)
    normalize_asset([original], None, "-y", 1.8, "han-li")
    source_mesh = object_mesh_report(original, WELD)
    panels = close_source(original, actor)
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".secondary-", dir=output) as staging:
        work = Path(staging)
        levels = {}
        for level, ratio in LOD_RATIOS.items():
            export_lod(work / f"{level}.glb", actor, panels, ratio)
        for level in LOD_RATIOS:
            levels[level] = verify(work / f"{level}.glb", material, level == "LOD0")
        count = [row["triangles"] for row in levels.values()]
        if not count[0] > count[1] > count[2]:
            raise ValueError(f"三档三角面数未递减 {count}")
        if len({tuple(row["mapped_bone_names"]) for row in levels.values()}) != 1:
            raise ValueError("三档骨架不一致")
        if len({row["surface_shells"] for row in levels.values()}) != 1:
            raise ValueError("三档闭壳数不一致")
        repaired = [info for _, info in panels]
        kept = sum(item["kept_faces"] for item in repaired)
        report = {
            "character": character, "source": str(source), "source_sha256": actor.fingerprint,
            "source_forward_blender": "-Y", "source_triangles": source_mesh["source_triangles"],
            "source_geometry": source_mesh["normalized"], "source_base_color": material,
            "studio_pbr_maps_present": False,
            "exterior_faces_kept": kept, "exterior_faces_removed": source_mesh["source_triangles"] - kept,
            "repaired_parts": repaired, "levels": levels,
        }
        (output / "lod").mkdir(exist_ok=True)
        for level in LOD_RATIOS:
            (work / f"{level}.glb").replace(output / "lod" / f"{level}.glb")
        (output / "rig-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    if render:
        for level in LOD_RATIOS:
            render_neutral_views(output / "lod" / f"{level}.glb", output / "preview" / level, "-Y", resolution=800)
        render_closeup(output / "lod" / "LOD0.glb", output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("character", choices=tuple(ACTORS))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    output = args.output or STUDIO / ACTORS[args.character].folder / FINISH
    build(args.character, output.resolve(), not args.no_render)


if __name__ == "__main__":
    main()
