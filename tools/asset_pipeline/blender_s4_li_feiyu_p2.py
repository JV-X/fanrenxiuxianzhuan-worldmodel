"""在本地检查厉飞雨 P2 原件、封闭开口并制作 23 骨绑定。"""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector
from mathutils.geometry import tessellate_polygon
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import face_components, file_sha256, object_mesh_report, render_neutral_views
from blender_rig import add_chains, import_asset, mesh_snapshot, new_armature, normalize_asset
from blender_s4_li_feiyu import measure_rig, output_glb
from blender_s4_nan_gong_wan_collar import read_glb_payload, render_stage
from blender_s4_nan_gong_wan_rig import bind, smooth


ACTOR = Path("assets/production/s4_batch1_tiannan/character-boards/li-feiyu")
WHITEBOX = ACTOR / "generated/studio-input-p2-v2/contour-v3/studio-submission/LiFeiyu-P2-Studio-native.fbx"
WHITEBOX_SHA = "5c3def37aefa8d497e69e7418e603427203f30fe0608b312ceb7465b5c7b99dd"
WHITEBOX_OUTPUT = ACTOR / "rig-p2-whitebox-v1"
WELD_DISTANCE = 1e-6
ARM = ((.159, -.008, 1.438), (.254, -.036, 1.191), (.302, -.078, .987), (.319, -.100, .907))
LEG = ((.112, -.052, 1.038), (.144, -.016, .573), (.193, .017, .092),
       (.215, -.096, .035), (.223, -.160, .021))


def texture_hashes(path):
    document, payload = read_glb_payload(path)
    digests = {}
    for item in document["materials"]:
        maps = {}
        for label, texture in (
            ("albedo", item.get("pbrMetallicRoughness", {}).get("baseColorTexture")),
            ("normal", item.get("normalTexture")),
            ("metallicRoughness", item.get("pbrMetallicRoughness", {}).get("metallicRoughnessTexture")),
        ):
            if texture is None:
                raise ValueError(f"{item['name']} 缺少 {label}。")
            source = document["textures"][texture["index"]]["source"]
            view = document["bufferViews"][document["images"][source]["bufferView"]]
            offset = view.get("byteOffset", 0)
            maps[label] = hashlib.sha256(payload[offset:offset + view["byteLength"]]).hexdigest()
        digests[item["name"]] = maps
    return digests


def face_corners(face, layers):
    # 比较每个原面的世界坐标、每层 UV 及角点配对，允许 GLB 导入按 UV 拆点。
    return tuple(sorted((tuple(loop.vert.co), tuple(tuple(loop[layer].uv) for layer in layers))
                        for loop in face.loops))


def boundary_cycles(mesh):
    edges = sorted((edge for edge in mesh.edges if edge.is_boundary),
                   key=lambda edge: tuple(sorted(vertex.index for vertex in edge.verts)))
    incident = {}
    for edge in edges:
        for vertex in edge.verts:
            incident.setdefault(vertex, []).append(edge)
    if any(len(rows) != 2 for rows in incident.values()):
        raise ValueError("边界含岔点，需先单独复核。")
    seen = set()
    for initial in edges:
        if initial in seen:
            continue
        cycle, corners = [], []
        edge, vertex = initial, min(initial.verts, key=lambda value: value.index)
        while edge not in seen:
            seen.add(edge)
            cycle.append(edge)
            corners.append(vertex)
            vertex = edge.other_vert(vertex)
            first, second = incident[vertex]
            edge = second if edge == first else first
        yield cycle, corners


def seal(source):
    mesh = bmesh.new()
    mesh.from_mesh(source.data)
    for vertex in mesh.verts:
        vertex.co = source.matrix_world @ vertex.co
    layers = list(mesh.loops.layers.uv.values())
    exterior = Counter(face_corners(face, layers) for face in mesh.faces)
    # 源 FBX 的三个开口分别封口。彩版 UV 拆点先按拓扑焊回，保留每个面的角点 UV。
    bmesh.ops.remove_doubles(mesh, verts=list(mesh.verts), dist=WELD_DISTANCE)
    if any(not edge.is_manifold and not edge.is_boundary for edge in mesh.edges):
        raise ValueError("焊接重合点后仍存在非流形边。")
    mesh.verts.index_update()
    mesh.faces.index_update()
    marker = mesh.faces.layers.int.new("LiFeiyuShell")
    components = sorted(face_components(mesh), key=lambda faces: (
        min(vertex.co.z for face in faces for vertex in face.verts), min(face.index for face in faces)))
    if len(components) != 2:
        raise ValueError(f"预期独立裤靴和上衣外袍，回读 {len(components)} 片。")
    for shell, faces in enumerate(components, start=1):
        for face in faces:
            face[marker] = shell
    caps = []
    for cycle, corners in list(boundary_cycles(mesh)):
        neighbor = cycle[0].link_faces[0]
        neighbors = sorted({edge.link_faces[0] for edge in cycle}, key=lambda face: face.index)
        anchors = {loop.vert: loop for face in neighbors for loop in face.loops}
        triangles = tessellate_polygon([[corner.co for corner in corners]])
        if len(triangles) != len(corners) - 2:
            raise ValueError(f"无法封闭 {len(cycle)} 边的开口。")
        for indices in triangles:
            cap = mesh.faces.new([corners[index] for index in indices])
            cap.material_index = neighbor.material_index
            cap[marker] = neighbor[marker]
            for loop in cap.loops:
                for layer in layers:
                    loop[layer].uv = anchors[loop.vert][layer].uv
        height = sum(vertex.co.z for vertex in corners) / len(corners)
        caps.append({"edges": len(cycle), "shell": neighbor[marker], "height_m": round(height, 6)})
    bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
    if exterior - Counter(face_corners(face, layers) for face in mesh.faces):
        raise ValueError("封口改变了原表面坐标或角点 UV。")
    parts = {}
    names = {1: "LiFeiyu_TrousersBoots", 2: "LiFeiyu_RobeBody"}
    for shell, name in names.items():
        part = mesh.copy()
        copy_marker = part.faces.layers.int[marker.name]
        bmesh.ops.delete(part, geom=[face for face in part.faces if face[copy_marker] != shell], context="FACES")
        part.faces.layers.int.remove(copy_marker)
        data = bpy.data.meshes.new(name)
        for mat in source.data.materials:
            data.materials.append(mat)
        part.to_mesh(data)
        part.free()
        data.update()
        parts[shell] = bpy.data.objects.new(name, data)
        bpy.context.collection.objects.link(parts[shell])
    mesh.free()
    return parts, caps, exterior, len(layers)


def make_rig():
    hips, spine, chest, neck, head = ((0, y, z) for y, z in (
        (-.052, 1.038), (-.041, 1.159), (-.026, 1.299), (-.008, 1.473), (-.011, 1.552)))
    bones = [
        ("Hips", None, hips, spine), ("Spine", "Hips", spine, chest),
        ("Chest", "Spine", chest, neck), ("Neck", "Chest", neck, head),
        ("Head", "Neck", head, (0, .005, 1.759)),
        ("HairTail", "Head", (0, .065, 1.639), (0, .097, 1.185)),
        ("RobeBack", "Hips", (0, .045, 1.047), (0, .125, .340)),
    ]
    for side, sign in (("Left", 1), ("Right", -1)):
        shoulder = tuple((sign * x, y, z) for x, y, z in ARM)
        leg = tuple((sign * x, y, z) for x, y, z in LEG)
        bones.append((side + "_Shoulder", "Chest", (sign * .055, -.014, 1.439), shoulder[0]))
        arms = ("Shoulder", "UpperArm", "LowerArm", "Hand")
        bones.extend((side + "_" + bone, side + "_" + parent, start, end)
                     for bone, parent, start, end in zip(arms[1:], arms[:-1], shoulder[:-1], shoulder[1:], strict=True))
        legs = tuple(side + "_" + suffix for suffix in ("UpperLeg", "LowerLeg", "Foot", "Toes"))
        bones.extend((bone, parent, start, end) for bone, parent, start, end
                     in zip(legs, ("Hips", *legs[:-1]), leg[:-1], leg[1:], strict=True))
    rig = new_armature("LiFeiyuP2_Rig")
    add_chains(rig, bones)
    return rig


def trouser_weights(points):
    x, y, z = points.T
    foot = 1 - smooth(.076, .157, z)
    knee = smooth(.493, .645, z)
    hips = smooth(.819, 1.042, z)
    toe = 1 - smooth(-.153, -.097, y)
    left = smooth(-.055, .055, x)
    weights = {"Hips": hips}
    for side, share in (("Left", left), ("Right", 1 - left)):
        share = share * (1 - hips)
        weights[side + "_Toes"] = share * foot * toe
        weights[side + "_Foot"] = share * foot * (1 - toe)
        weights[side + "_LowerLeg"] = share * (1 - foot) * (1 - knee)
        weights[side + "_UpperLeg"] = share * (1 - foot) * knee
    return weights


def robe_weights(points):
    x, y, z = points.T
    width = abs(x)
    # 扣除衣摆高度区域以区分横向位置相近的手和侧下摆。
    arms = smooth(.135, .224, width) * smooth(.813, .898, z)
    arms *= 1 - smooth(1.410, 1.508, z)
    hand = 1 - smooth(.957, 1.020, z)
    forearm = 1 - smooth(1.126, 1.249, z)
    head = smooth(1.460, 1.557, z)
    hair = smooth(.070, .114, y) * (1 - smooth(1.553, 1.668, z)) * smooth(1.174, 1.245, z)
    torso = (1 - arms) * (1 - hair) * (1 - head)
    spine = smooth(1.044, 1.215, z)
    chest = smooth(1.176, 1.366, z)
    drape = 1 - smooth(.719, 1.026, z)
    weights = {
        "RobeBack": torso * (1 - spine) * drape,
        "Hips": torso * (1 - spine) * (1 - drape),
        "Spine": torso * spine * (1 - chest),
        "Chest": torso * spine * chest,
        "Head": (1 - arms) * (1 - hair) * head,
        "HairTail": (1 - arms) * hair,
    }
    for side, mask in (("Left", x > 0), ("Right", x <= 0)):
        share = arms * mask
        weights[side + "_Hand"] = share * hand
        weights[side + "_LowerArm"] = share * (1 - hand) * forearm
        weights[side + "_UpperArm"] = share * (1 - hand) * (1 - forearm)
    return weights


def verify_exported_uv(exterior, exported_faces):
    vertices_by_uv = defaultdict(list)

    def register(face):
        corners = sorted((uv, point) for point, uv in face)
        return tuple(uv for uv, _ in corners), np.asarray([point for _, point in corners])

    for face in exported_faces:
        uv, positions = register(face)
        vertices_by_uv[uv].append(positions)
    for face, count in exterior.items():
        uv, positions = register(face)
        candidates = vertices_by_uv[uv]
        for _ in range(count):
            # GLB 骨架静置变换可产生浮点舍入。位置给 1 µm 公差，UV 本身逐值核对。
            index = next((i for i, candidate in enumerate(candidates)
                          if np.all(np.linalg.norm(positions - candidate, axis=1) <= WELD_DISTANCE)), None)
            if index is None:
                raise ValueError("GLB 回读未能匹配原面的坐标及角点 UV。")
            candidates.pop(index)


def check_readback(path, color, exterior, uv_layers):
    meshes, rig = import_asset(path)
    if len(meshes) != 2 or ((rig is not None) != (path.stem == "rigged")):
        raise ValueError("导出回读的网格数或绑定状态发生变化。")
    faces = []
    stats = {}
    for obj in meshes:
        report = object_mesh_report(obj, WELD_DISTANCE)
        if (report["status"] != "PASS" or report["face_components"] != 1
                or report["components"][0]["winding"] != "outward"):
            raise ValueError((obj.name, report))
        if rig:
            for vertex in obj.data.vertices:
                weights = [group.weight for group in vertex.groups if group.weight > 0]
                if not 1 <= len(weights) <= 4 or abs(sum(weights) - 1) > 1e-5:
                    raise ValueError(f"{obj.name} 含无绑定或未归一顶点。")
        if color:
            mesh = bmesh.new()
            mesh.from_mesh(obj.data)
            for vertex in mesh.verts:
                vertex.co = obj.matrix_world @ vertex.co
            layers = list(mesh.loops.layers.uv.values())
            if len(layers) != uv_layers:
                raise ValueError("回读 UV 图层数发生变化。")
            faces.extend(face_corners(face, layers) for face in mesh.faces)
            mesh.free()
        stats[obj.name] = report
    if color:
        verify_exported_uv(exterior, faces)
    checks = measure_rig(rig, meshes) if rig else None
    if checks and checks["bones"] != 23:
        raise ValueError("回读骨骼数量与预期 23 根不符。")
    return stats, checks


def render_closeup(path, output):
    import_asset(path)
    scene, camera = render_stage()
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.use_white_balance = True
    scene.view_settings.white_balance_temperature = 6500
    scene.render.resolution_x = scene.render.resolution_y = 768
    for name, target, direction, size in (
        ("front", (0, -.047, 1.545), (0, -1, .03), .62),
        ("oblique", (0, -.03, 1.545), (.84, -.56, .03), .62),
        ("side", (0, -.04, 1.525), (1, -.14, .005), .67),
    ):
        offset = Vector(direction).normalized()
        camera.location = Vector(target) + 3 * offset
        camera.rotation_euler = (-offset).to_track_quat("-Z", "Y").to_euler()
        camera.data.ortho_scale = size
        scene.render.filepath = str(output / f"closeup-{name}.png")
        bpy.ops.render.render(write_still=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=WHITEBOX)
    parser.add_argument("--sha256", default=WHITEBOX_SHA)
    parser.add_argument("--output", type=Path, default=WHITEBOX_OUTPUT)
    parser.add_argument("--source-forward", default="-y", choices=("-y", "+y", "-x", "+x"))
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    source, output = args.source.resolve(), args.output.resolve()
    if file_sha256(source) != args.sha256:
        raise ValueError("厉飞雨 P2 原件指纹不符。")
    color = source.suffix.lower() == ".glb"
    if color and output == WHITEBOX_OUTPUT.resolve():
        raise ValueError("彩版需单独指定输出目录。")
    original_maps = texture_hashes(source) if color else {}
    output.mkdir(parents=True, exist_ok=True)
    (original,), source_rig = import_asset(source)
    if source_rig is not None:
        raise ValueError("需要未绑定的原生厉飞雨 P2。")
    normalize_asset([original], None, args.source_forward, 1.80, "han-li")
    preflight = object_mesh_report(original, WELD_DISTANCE)
    parts, caps, exterior, uv_layers = seal(original)
    if color and not uv_layers:
        raise ValueError("预期彩版源模型含 UV。")
    closed = output / ("closed-color.glb" if color else "closed-whitebox.glb")
    output_glb(closed, list(parts.values()))
    rig = make_rig()
    for shell, obj in parts.items():
        layout = mesh_snapshot(obj)
        weights = trouser_weights(layout.points) if shell == 1 else robe_weights(layout.points)
        bind(obj, rig, weights, layout)
    destination = output / "rigged.glb"
    output_glb(destination, [*parts.values(), rig])
    for path in (closed, destination):
        if color and texture_hashes(path) != original_maps:
            raise ValueError(f"{path.name} 改变了源 PBR 图集字节。")
    check_readback(closed, color, exterior, uv_layers)
    stats, checks = check_readback(destination, color, exterior, uv_layers)
    report = {"source_sha256": args.sha256, "source_forward_blender": args.source_forward,
              "source_preflight": preflight, "caps": sorted(caps, key=lambda row: row["edges"]),
              "exterior_faces_verified": exterior.total(), "uv_layers": uv_layers, "pbr_sha256": original_maps,
              "closed_sha256": file_sha256(closed), "output_sha256": file_sha256(destination),
              "meshes": stats, "rig_check": checks}
    (output / "rig-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    if not args.no_render:
        render_neutral_views(closed, output / "neutral", "-Y", resolution=800)
        if color:
            render_closeup(destination, output)


if __name__ == "__main__":
    main()
