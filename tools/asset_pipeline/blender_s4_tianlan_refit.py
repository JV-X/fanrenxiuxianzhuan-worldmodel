"""按已备案骨链重建天澜鳞甲三档，保留口部挂点与四条动作。"""
import argparse
import itertools
import json
import math
from pathlib import Path
import sys

import bpy
import bmesh
import numpy as np
from mathutils import Matrix, Vector

REPO = next(p for p in Path(__file__).resolve().parents if (p / ".git").exists())
sys.path.insert(0, str(REPO / "tools/asset_pipeline"))
from blender_qc import file_sha256, glb_document
from blender_rig import (
    add_chains, add_deformer, anchor_dragon_trunk, import_asset, measure_deformation,
    mesh_snapshot, rotate_bone, select_active,
)
from blender_s4_beasts import Beast, color_image, use_beast_maps, verify_export

H = (1, 0, 0)
Z = (0, 0, 1)
S0 = REPO / "assets/production/s0_benchmarks"
SOURCE = S0 / "unity-input/MoJiao.glb"
CONTRACT = S0 / "unity-input/MoJiao.motion.json"
LODS = ((184, 76, 36), (120, 44, 24), (72, 24, 12))
DEFAULT_OUTPUT = REPO / "assets/production/s4_batch3_mulan/beasts/tianlan-avatar/art-refit/candidate"
PALETTE = {
    "crimson-scale": ((.265, .031, .016), .54),
    "cranial-scale": ((.29, .039, .020), .59),
    "red-hide": ((.267, .036, .025), .59),
    "muzzle": ((.061, .025, .020), .61),
    "mucosa": ((.145, .033, .029), .39),
    "ear-inner": ((.218, .069, .047), .62),
    "horn": ((.51, .422, .305), .62),
    "horn-root": ((.108, .074, .055), .53),
    "iris": ((.39, .174, .043), .28),
    "pupil": ((.010, .006, .004), .20),
    "nostril": ((.021, .009, .007), .62),
}
CLIPS = {
    "coil": {"name": "收身盘旋", "curves": ((1, 0), (15, .94), (29, 0)), "events": []},
    "pursuit-bank": {"name": "沿河追索", "curves": ((1, 0), (13, 1), (24, .52), (37, 0)),
                     "events": [{"effect": "azure-aura", "frames": [1, 37]}]},
    "azure-fire": {"name": "吐青色妖火", "curves": ((1, 0), (8, -.28), (14, 1), (24, .9), (36, 0)),
                   "events": [{"effect": "azure-fire", "frames": [14, 24]}]},
    "mist-roar": {"name": "白雾、雾中幻身与禁遁低吼",
                  "curves": ((1, 0), (10, .83), (21, .75), (30, .16), (39, 1), (47, 0)),
                  "events": [{"effect": "white-mist", "frames": [10, 24]},
                             {"effect": "mist-decoy", "frames": [16, 36]},
                             {"effect": "suppress-lightning-dodge-on-target", "frames": [39, 44]}]},
}

def scale_field(u, v, columns, rows):
    row = np.floor(v * rows)
    across = (u * columns + .5 * row) % 1 - .5
    along = (v * rows) % 1 - .5
    # 错排鳞片的接边跨过相邻一行，只有朝向尾尖的边缘显露。
    edge = .51 - .51 * (np.abs(across) * 2) ** 1.63
    margin = along - edge + .0015 * np.sin(math.tau * (83*u + 71*v))
    ridge = np.exp(-(margin / .051) ** 2)
    dome = np.clip(1 - (2.0 * across) ** 2, 0, 1) * ((along + .5) ** .58)
    return ridge, dome


def material_set():
    materials = {}
    uv = np.linspace(0, 1, 1024, endpoint=False, dtype=np.float32)
    u, v = np.meshgrid(uv, uv)
    lip, dome = scale_field(u, v, 22, 52)
    cranial_lip, cranial_dome = scale_field(u, v, 18, 16)
    saddle = .5 + .5*np.cos(4*math.pi*(u+.02*np.sin(2*math.pi*v)))
    belly = np.maximum(np.cos(math.tau*u), 0)**8
    noise = ((.55*np.sin(math.tau*(69*u+77*v)+1.2*np.sin(math.tau*13*v))) +
             .29*np.cos(math.tau*(173*u+109*v)) + .16*np.sin(math.tau*(223*u-157*v)))
    mottling = (.55*np.sin(math.tau*(3*u+5*v)) + .30*np.sin(math.tau*(13*u-19*v)) + .15*noise)
    for key, (color, roughness) in PALETTE.items():
        material = bpy.data.materials.new(key)
        material.diffuse_color = (*color, 1)
        material.use_nodes = True
        base = material.node_tree.nodes.get("Principled BSDF")
        base.inputs["Base Color"].default_value = (*color, 1)
        base.inputs["Roughness"].default_value = roughness
        if key == "crimson-scale":
            value = .78 + .21*dome + .095*mottling + .025*saddle - .44*lip
            linear = value[..., None]*np.array(color)
            linear += belly[..., None]*np.array((.128, .074, .039))
            height = .055*dome - .018*lip + .002*noise
        elif key == "cranial-scale":
            value = .85 + .14*cranial_dome - .28*cranial_lip + .075*mottling
            linear = value[..., None]*np.array(color)
            height = .032*cranial_dome - .009*cranial_lip + .002*noise
        elif key == "horn":
            grooves = np.sin(math.tau*(10*v + .08*np.sin(math.tau*9*u)))
            root_to_tip = .50 + .50*np.clip(v/.65, 0, 1)**.70
            linear = ((.80+.14*grooves+.08*mottling)*root_to_tip)[..., None]*np.array(color)
            height = .008*grooves + .003*noise
        elif key in {"red-hide", "muzzle", "ear-inner"}:
            linear = (.91+.18*mottling + .05*noise)[..., None]*np.array(color)
            height = .008*cranial_dome - .003*cranial_lip + .004*noise
        else:
            materials[key] = material
            continue
        nx = -(np.roll(height, -1, axis=1)-np.roll(height, 1, axis=1))*8
        ny = -(np.roll(height, -1, axis=0)-np.roll(height, 1, axis=0))*8
        normals = np.stack((nx, ny, np.ones_like(nx)), axis=-1)
        normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
        masks = np.stack((np.ones_like(u), np.clip(roughness + .075*mottling, .19, .85),
                          np.full_like(u, .025)), axis=-1)
        use_beast_maps(material, color_image(linear), normals*.5+.5, masks, None)
        materials[key] = material
    return materials

def body(rings, sectors, joints):
    distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(joints, axis=0), axis=1))]
    targets = np.linspace(0, distance[-1], rings+1)
    centers = np.stack([np.interp(targets, distance, joints[:, i]) for i in range(3)], axis=1)
    s = np.linspace(0, 1, rings+1)
    # 逐步收细的尾端、实腹、上扬的颈部和被牛首遮住的颈端。
    steps = (0, .035, .16, .34, .57, .72, .82, .91, .965, 1)
    width = np.interp(s, steps, (.032, .069, .15, .30, .49, .56, .57, .48, .55, .38))
    thickness = np.interp(s, steps, (.031, .065, .151, .27, .40, .47, .48, .42, .50, .43))
    profile = np.linspace(-math.pi/2, 3*math.pi/2, sectors, endpoint=False)
    # 截面沿长轴顺序排列。沿旧骨链逐节摆截面会在静姿折点内侧把相邻圈挤到几乎重合。
    up = np.repeat([Z], len(centers), axis=0)
    a = np.cos(profile)
    b = np.sin(profile)
    dorsal = np.maximum(b, 0)**18
    ripple = .025*np.maximum(np.sin(math.tau*s*26), 0)*np.sin(math.pi*s)
    # 鳞缘直接落在闭合体表，低档仅降低采样密度。各档骨链与外轮廓共用。
    scale_u = np.linspace(0, 1, sectors, endpoint=False)[None, :]
    scale_v = s[:, None]
    scale_ridge, scale_dome = scale_field(scale_u, scale_v, 22, 52)
    relief = (.012*scale_dome - .003*scale_ridge) * np.sin(math.pi*s[:, None])
    surface_width = width[:, None] + relief
    surface_thickness = thickness[:, None] + relief
    points = (centers[:, None, :] + surface_width[:, :, None] * a[None, :, None] * np.array(H) +
              (surface_thickness*b[None, :] + ripple[:, None]*dorsal[None, :])[:, :, None]*up[:, None, :])
    faces, uvs = [], []
    for j, (v0, v1) in enumerate(itertools.pairwise(s)):
        for i in range(sectors):
            nxt = (i+1) % sectors
            i0, i1 = i/sectors, (i+1)/sectors
            faces.append((j*sectors+i, j*sectors+nxt, (j+1)*sectors+nxt, (j+1)*sectors+i))
            uvs.append(((i0,v0),(i1,v0),(i1,v1),(i0,v1)))
    disk = [(.5 + .42*x, .5 + .42*y) for x, y in zip(a, b, strict=True)]
    faces.extend((tuple(reversed(range(sectors))), tuple(range(rings*sectors, (rings+1)*sectors))))
    uvs.extend((tuple(reversed(disk)), disk))
    return points.reshape(-1, 3), faces, uvs, targets, distance

def head(resolution, p):
    q = Beast(resolution)
    def local(x, y, z):
        return p + Vector((x,y,z))

    def sweep(bone, stations, mat):
        if mat != "cranial-scale":
            q.sweep(bone, [(local(*center), width, depth) for center, width, depth in stations], mat)
            return
        values = np.array([[*center, width, depth] for center, width, depth in stations])
        steps = np.linspace(0, len(stations)-1, max(17, resolution+1))
        samples = np.stack([np.interp(steps, np.arange(len(stations)), values[:, i]) for i in range(5)], axis=1)
        first = len(q.points)
        q.sweep(bone, [(local(*row[:3]), float(row[3]), float(row[4])) for row in samples], mat)
        u = np.arange(resolution, dtype=float)[None, :] / resolution
        v = np.linspace(0, 1, len(samples))[:, None]
        ridge, dome = scale_field(u, v, 18, 16)
        relief = (.009*dome - .002*ridge) * np.sin(math.pi*v)
        for row, sample in enumerate(samples):
            center = local(*sample[:3])
            for col in range(resolution):
                index = first + row*resolution + col
                direction = (q.points[index]-center).normalized()
                q.points[index] += direction * float(relief[row,col])

    # 牛颅和钝吻一起走一个封闭轴面，最大宽度位于颧骨与吻侧。
    sweep("Spine_24", [
        ((0,.68,.15), .35,.39), ((0,.51,.16), .58,.59), ((0,.24,.13), .73,.68),
        ((0,-.02,.09), .77,.64), ((0,-.26,.01), .64,.50), ((0,-.55,-.11), .53,.37),
        ((0,-.80,-.20), .52,.26), ((0,-.99,-.23), .42,.20), ((0,-1.08,-.22), .24,.12),
    ], "cranial-scale")
    sweep("Spine_24", [
        ((0,-.62,-.20), .48,.20), ((0,-.76,-.23), .565,.245), ((0,-.94,-.245), .557,.216),
        ((0,-1.095,-.240), .405,.156), ((0,-1.145,-.225), .25,.105),
        ((0,-1.166,-.218), .105,.052), ((0,-1.172,-.216), .038,.026),
    ], "muzzle")
    sweep("Jaw", [
        ((0,.15,-.36), .42,.087), ((0,-.17,-.43), .53,.15), ((0,-.47,-.485), .49,.13),
        ((0,-.88,-.47), .43,.10), ((0,-1.055,-.421), .27,.064),
    ], "muzzle")
    q.shell("Jaw",local(0,-.65,-.37),.67,.035,.29,"mucosa")
    for side in (-1, 1):
        def s(x, y, z):
            return local(side*x,y,z)

        q.sweep("Spine_24",[
            (s(.53,.273,.47),.214,.215), (s(.66,.326,.572),.257,.261),
            (s(.75,.36,.621),.241,.248), (s(.88,.42,.70),.214,.223),
            (s(1.17,.53,.78),.166,.174), (s(1.44,.55,.98),.125,.137),
            (s(1.66,.50,1.22),.085,.092), (s(1.76,.40,1.43),.047,.052),
            (s(1.80,.30,1.53),.011,.014),
        ], "horn", lateral=(0,1,0))
        q.sweep("Spine_24",[
            (s(.56,.30,.04),.19,.12), (s(.85,.38,.06),.22,.098),
            (s(1.15,.48,.115),.167,.074), (s(1.29,.54,.175),.051,.034),
        ], "red-hide", lateral=(0,0,1))
        q.sweep("Spine_24",[
            (s(.76,.29,.07),.115,.048), (s(.98,.345,.105),.114,.048),
            (s(1.18,.433,.145),.042,.024),
        ], "ear-inner", lateral=(0,0,1))
        # 眼睛靠外，略朝前。将压低的弯眉和眼球分开。
        q.shell("Spine_24",s(.656,-.28,.129),.28,.15,.14,"horn-root",axis=(side,.22,0))
        q.shell("Spine_24",s(.738,-.32,.128),.108,.072,.078,"iris",axis=(side,-.38,.07))
        q.shell("Spine_24",s(.777,-.344,.127),.068,.051,.041,"pupil",axis=(side,-.41,.05))
        q.sweep("Spine_24",[
            (s(.54,-.50,.164), .035,.031), (s(.697,-.334,.249), .087,.064),
            (s(.72,-.20,.273), .098,.066), (s(.65,-.02,.215), .04,.035),
        ], "red-hide", lateral=(0,0,1))
        q.shell("Spine_24",s(.318,-1.064,-.119),.07,.042,.101,"nostril",axis=(side*.31,-1,.30))
        q.shell("Spine_24",s(.426,-.831,-.436),.24,.036,.071,"mucosa",axis=(side*.2,-1,.09))
    return q

def make_mesh(rig, names, joints, materials, dimensions):
    rings, sectors, head_resolution = dimensions
    points, faces, uvs, targets, distances = body(rings,sectors,joints)
    body_faces = len(faces)
    first_head = len(points)
    q = head(head_resolution, Vector(joints[-1]))
    all_points = [*points, *q.points]
    faces.extend(tuple(index + first_head for index in face) for face in q.faces)
    uvs.extend(q.uv_faces)
    mesh = bpy.data.meshes.new("Tianlan hide")
    mesh.from_pydata(all_points, [], faces)
    mesh.update(calc_edges=True)
    uv = mesh.uv_layers.new(name="Surface")
    for mat in materials.values():
        mesh.materials.append(mat)
    material_index = {name: index for index, name in enumerate(materials)}
    mats = ["crimson-scale"]*body_faces + q.materials
    for face, face_uv, material in zip(mesh.polygons, uvs, mats, strict=True):
        for index, coordinate in zip(face.loop_indices, face_uv, strict=True):
            uv.uv[index].vector = coordinate
        face.material_index = material_index[material]
        face.use_smooth = len(face.vertices) == 4
    validate = bmesh.new()
    validate.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(validate, faces=list(validate.faces))
    assert all(edge.is_manifold for edge in validate.edges)
    validate.to_mesh(mesh)
    validate.free()
    obj = bpy.data.objects.new("Tianlan_Avatar", mesh)
    bpy.context.collection.objects.link(obj)
    groups = {name: obj.vertex_groups.new(name=name) for name in [*names,"Jaw"]}
    centers = (distances[1:] + distances[:-1])*.5
    for j, target in enumerate(targets):
        support = list(range(j*sectors,(j+1)*sectors))
        position = float(np.interp(target, centers, np.arange(len(centers))))
        origin = math.floor(position)
        fraction = position - origin
        weights = ((1-fraction)**3, 3*fraction**3-6*fraction**2+4,
                   -3*fraction**3+3*fraction**2+3*fraction+1, fraction**3)
        influences = {}
        for offset, value in enumerate(weights, -1):
            index = min(max(origin + offset, 0), len(names)-1)
            influences[index] = influences.get(index, 0) + value / 6
        for index, weight in influences.items():
            if weight > 0:
                groups[names[index]].add(support, weight, "REPLACE")
    for bone, slots in q.weight_spans:
        groups[bone].add([i+first_head for i in slots], 1, "REPLACE")
    add_deformer(obj,rig)
    assert all(math.isclose(sum(g.weight for g in vertex.groups),1,abs_tol=1e-6)
               and 1 <= len(vertex.groups) <= 4 for vertex in mesh.vertices)
    return obj

def rest_pose(rig):
    for bone in rig.pose.bones:
        bone.rotation_mode = "QUATERNION"
        bone.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()

def rotations(contract):
    original = {pose["name"]: [(item["bone"],tuple(item["axis_blender_world"][axis] for axis in "xyz"),item["degrees"])
                              for item in pose["rotations"]] for pose in contract["poses"]}
    return {
        "coil": original["coil"],
        "pursuit-bank": original["head-up-tail-sweep"],
        "azure-fire": [(f"Spine_{i:02}", H, angle) for i, angle in ((20,-5),(21,-5),(22,-3),(23,6))]
                      + [("Jaw",H,27)],
        "mist-roar": [(f"Spine_{i:02}", H, angle) for i, angle in ((20,-3),(21,-4),(22,4),(23,4))]
                     + [("Jaw",H,19)],
    }

def make_animations(rig, names, moves):
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 47
    scene.render.fps = 24
    rig.animation_data_clear()
    rest_pose(rig)
    anchor = rig.pose.bones[names[len(names)//2]].matrix.copy()
    animation = rig.animation_data_create()
    for name, spec in CLIPS.items():
        action = bpy.data.actions.new(name)
        animation.action = action
        for frame, amplitude in spec["curves"]:
            rest_pose(rig)
            for bone, axis, angle in moves[name]:
                rotate_bone(rig, bone, axis, angle*amplitude)
            bpy.context.view_layer.update()
            anchor_dragon_trunk(rig, names, anchor)
            for bone in rig.pose.bones:
                bone.keyframe_insert("rotation_quaternion",frame=frame,group=bone.name)
            rig.pose.bones[names[0]].keyframe_insert("location",frame=frame,group=names[0])
        animation.action = None
        track = animation.nla_tracks.new()
        track.name = name
        strip = track.strips.new(name,1,action)
        strip.action_slot = action.slots[0]
        track.mute = True
    for track in animation.nla_tracks:
        track.mute = False
    scene.frame_set(1)
    return anchor

def audit_model(rig, obj, names):
    scene = bpy.context.scene
    tracks = rig.animation_data.nla_tracks
    for track in tracks:
        track.mute = True
    scene.frame_set(1)
    rest_pose(rig)
    reference = mesh_snapshot(obj)
    neutral_span = np.ptp(reference.points, axis=0)
    rows = {}
    for name, spec in CLIPS.items():
        tracks.get(name).mute = False
        arguments = [(int(frame), value) for frame,value in spec["curves"]]
        first = rig.pose.bones[names[0]].head.copy()
        head0 = rig.pose.bones[names[-1]].head.copy()
        checked = []
        jaw_degrees, tail_motion, head_motion = [], [], []
        for frame in range(arguments[0][0],arguments[-1][0]+1,2):
            scene.frame_set(frame)
            pose = mesh_snapshot(obj)
            metrics = measure_deformation(reference,pose,pairs=np.empty((0,2),dtype=np.int32))
            checked.append(metrics)
            jaw_degrees.append(math.degrees(rig.pose.bones["Jaw"].matrix_basis.to_quaternion().angle))
            tail_motion.append((rig.pose.bones[names[0]].head-first).length)
            head_motion.append((rig.pose.bones[names[-1]].head-head0).length)
        tracks.get(name).mute = True
        scene.frame_set(1)
        rest_pose(rig)
        rows[name] = {
            "samples":len(checked),
            "maximum_edge_ratio":max(row["max_edge_ratio"] for row in checked),
            "max_stretched_edges":max(row["edge_stretch_over_1_5"] for row in checked),
            "max_compressed_edges":max(row["edge_compression_under_0_5"] for row in checked),
            "tail_travel_m":max(tail_motion),
            "head_travel_m":max(head_motion),
            "open_jaw_degrees":max(jaw_degrees),
        }
        if rows[name]["max_stretched_edges"] or rows[name]["max_compressed_edges"]:
            worst = max(checked, key=lambda item:item["max_edge_ratio"])
            edges = worst["worst_stretched_edges"]
            print("AUDIT", name, rows[name], [(row["ratio"],
                  np.round(reference.points[row["vertex_indices"]],3).tolist(),
                  row["vertex_indices"]) for row in edges], flush=True)
        assert rows[name]["max_stretched_edges"] == rows[name]["max_compressed_edges"] == 0, (name, rows[name])
    for track in tracks:
        track.mute = False
    scene.frame_set(1)
    return {"dimension_xyz_m":neutral_span.tolist(), "motions":rows}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    arguments = parser.parse_args(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else [])
    contract = json.loads(CONTRACT.read_text())
    source_hash = file_sha256(SOURCE)
    official = json.loads((S0 / "unity-s0-final/inputs.json").read_text())
    checked = {item["slot"]:item["sha256"] for item in official["sources"]}
    assert source_hash == contract["model_sha256"] == checked["MoJiao"]
    assert file_sha256(CONTRACT) == checked["MoJiao/motion"]
    meshes, rig = import_asset(SOURCE)
    names = contract["chain_bones"]
    assert len(names) == 24 and all(rig.data.bones[b].parent.name == a for a,b in itertools.pairwise(names))
    for mesh in meshes:
        bpy.data.objects.remove(mesh,do_unlink=True)
    rig.name = "Tianlan_Avatar_Rig"
    pre_scale = {bone.name:bone.matrix_local.to_quaternion() for bone in rig.data.bones}
    scale = 1.18
    rig.data.transform(Matrix.Scale(scale,4))
    assert all(pre_scale[name].rotation_difference(rig.data.bones[name].matrix_local.to_quaternion()).angle < 1e-4
               for name in names)
    joints = np.asarray([rig.data.bones[name].head_local for name in names] +
                       [rig.data.bones[names[-1]].tail_local],dtype=np.float64)
    p = Vector(joints[-1])
    jaw = p + Vector((0,.145,-.34))
    add_chains(rig,[("Jaw",names[-1],jaw,jaw+Vector((0,-.80,-.09)))])
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    materials = material_set()
    output = arguments.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    checks = {}
    presets = rotations(contract)
    for i, dims in enumerate(LODS):
        obj = make_mesh(rig,names,joints,materials,dims)
        make_animations(rig,names,presets)
        bpy.context.view_layer.update()
        audit = audit_model(rig,obj,names)
        obj["source_label"] = "小说补做"
        obj["mouth_socket_neutral_xyz_m"] = list(p + Vector((0,-1.19,-.40)))
        select_active(rig)
        obj.select_set(True)
        if i == 0:
            bpy.ops.file.pack_all()
            bpy.context.preferences.filepaths.save_version = 0
            bpy.ops.wm.save_as_mainfile(filepath=str(output / "Tianlan-avatar.blend"))
        model = output / f"LOD{i}.glb"
        bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", use_selection=True,
                                  export_animations=True, export_animation_mode="NLA_TRACKS", export_extras=True)
        checks[f"LOD{i}"] = audit
        bpy.data.objects.remove(obj,do_unlink=True)
        rig.animation_data_clear()
        for action in list(bpy.data.actions):
            bpy.data.actions.remove(action)
    for level, row in checks.items():
        path = output / f"{level}.glb"
        doc = glb_document(path)
        skin = doc["skins"][0]
        nodes = doc["nodes"]
        joints_by_name = {nodes[j]["name"]:j for j in skin["joints"]}
        assert all(joints_by_name[b] in nodes[joints_by_name[a]].get("children",[]) for a,b in itertools.pairwise(names))
        assert joints_by_name["Jaw"] in nodes[joints_by_name[names[-1]]]["children"]
        scale_mat = next(mat for mat in doc["materials"] if mat["name"] == "crimson-scale")
        assert all(name in scale_mat["pbrMetallicRoughness"] for name in ("baseColorTexture","metallicRoughnessTexture"))
        assert "normalTexture" in scale_mat
        row.update(verify_export(path,{*names,"Jaw"},set(CLIPS)))
    counts = [item["triangles"] for item in checks.values()]
    assert counts[0] > counts[1] > counts[2] > 0
    socket_world = p + Vector((0,-1.19,-.40))
    report = {
        "source_label":"小说补做",
        "art_refit":"新版鳞甲，头颈小鳞、身鳞闭体起伏及独立腹部色区为自由视角补全。",
        "reference_sha256":{name:file_sha256(DEFAULT_OUTPUT.parent/name) for name in ("tianlan-front.png","tianlan-left.png")},
        "episode_holdout":[],
        "chain_source":str(SOURCE.relative_to(REPO)),
        "chain_source_sha256":source_hash,
        "source_motion_sha256":file_sha256(CONTRACT),
        "uniform_scale":scale,
        "chain_bones":names,
        "anchor":contract["anchor_bone"],
        "additional_bones":["Jaw"],
        "socket": {"parent":names[-1],"rest_world_blender_xyz_m":list(socket_world)},
        "reference_fps":24,
        "clips":CLIPS,
        "levels":checks,
    }
    (output/"candidate-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({level:row["triangles"] for level,row in checks.items()},ensure_ascii=False))

if __name__ == "__main__":
    main()
