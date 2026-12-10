"""修闭旧风希白模并输出带动作的三档薄翼候选。"""
import argparse
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, object_mesh_report
from blender_rig import add_chains, add_deformer, import_asset, measure_deformation, mesh_snapshot, new_armature, seam_pairs, select_active
from blender_s4_beasts import color_image, use_beast_maps, verify_export

REPO = Path(__file__).resolve().parents[2]
ASSET = REPO / "assets/production/s4_batch2_xinghai/beasts/feng-xi-avian-form"
SOURCE = ASSET / "whitebox/S4-Feng-Xi-P2-whitebox-v1.fbx"
VIEWS = ASSET / "generation"
SOURCE_HASH = "83495f6806b5a6879b5b8a56dc8bb83e4fcad0b11bbe10566bb445d9d3720c72"
WIDTH = 8.0
HEIGHT = 5.17
ACTIONS = {"hover": "展翼悬停", "wingbeat": "不对称振翼", "bank": "偏身转向"}


def repair(mesh):
    mesh.data.transform(Matrix.Scale(WIDTH, 4) @ mesh.matrix_world)
    mesh.matrix_world = Matrix.Identity(4)
    select_active(mesh)
    shell = mesh.modifiers.new("羽翼双面厚度", "SOLIDIFY")
    shell.thickness = .035
    shell.offset = 0
    bpy.ops.object.modifier_apply(modifier=shell.name)
    mesh.data.remesh_voxel_size = .020
    mesh.data.remesh_voxel_adaptivity = 0
    bpy.ops.object.voxel_remesh()

    topology = bmesh.new()
    topology.from_mesh(mesh.data)
    unseen = set(topology.verts)
    debris = []
    while unseen:
        first = unseen.pop()
        piece = [first]
        for vertex in piece:
            for edge in vertex.link_edges:
                other = edge.other_vert(vertex)
                if other in unseen:
                    unseen.remove(other)
                    piece.append(other)
        if len(piece) < 32:
            debris.extend(piece)
    bmesh.ops.delete(topology, geom=debris, context="VERTS")
    # 原多视图没有膜翼上缘的高尖。将该段平顺地压回上缘，其余翼根保留。
    for vertex in topology.verts:
        x, _, z = vertex.co
        if 1.54 < x < 2.37:
            top = 5.00 - .22 * (x - 1.54)
            if z > top:
                vertex.co.z = top + .032 * math.tanh((z - top) / .18)
    wing = [vertex for vertex in topology.verts if vertex.co.y > -.55 and vertex.co.z > 2.8]
    for _ in range(7):
        bmesh.ops.smooth_vert(topology, verts=wing, factor=.66, use_axis_x=True, use_axis_y=True, use_axis_z=True)
    bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
    topology.to_mesh(mesh.data)
    topology.free()
    mesh.data.update()
    return mesh.data.copy()


def reference_pixels(path):
    image = bpy.data.images.load(str(path), check_existing=True)
    width, height = image.size
    values = np.empty(width*height*4, dtype=np.float32)
    image.pixels.foreach_get(values)
    return values.reshape(height, width, 4)[..., :3]


def material():
    image_paths = (VIEWS/"feng-xi-front-v1.png", VIEWS/"feng-xi-back-v1.png")
    z, horizontal = np.meshgrid(np.linspace(0, 1, 768), np.linspace(0, 1, 1024), indexing="ij")
    colors = []
    grain = .50*np.sin(math.tau*(77*horizontal+54*z)) + .50*np.sin(math.tau*(181*z-149*horizontal))
    outside = np.array((.043, .052, .072))
    for image in image_paths:
        values = reference_pixels(image)
        x = np.rint(17 + (values.shape[1]-35)*horizontal).astype(int)
        y = np.rint(43 + (values.shape[0]-73)*z).astype(int)
        pixels = values[y,x]
        if pixels.max() > .75:
            pixels = np.where(pixels <= .04045, pixels/12.92, ((pixels+.055)/1.055)**2.4)
        luminance = pixels.mean(axis=2)
        mask = 1 - np.clip((luminance-.36)/.16, 0, 1)
        tinted = np.clip(pixels*.80 + np.array((.006,.008,.012)), 0, .30)
        base = .75*tinted + .25*outside
        base = (mask[...,None]*base + (1-mask[...,None])*outside) * (1+.055*grain[...,None])
        colors.append(base)
    base = np.concatenate(colors, axis=1)
    grain = np.concatenate((grain, grain), axis=1)
    relief = .0018*grain
    normal = np.stack((-(np.roll(relief,-1,axis=1)-np.roll(relief,1,axis=1))*20,
                       -(np.roll(relief,-1,axis=0)-np.roll(relief,1,axis=0))*20,
                       np.ones_like(relief)), axis=-1)
    norm = np.linalg.norm(normal, axis=-1, keepdims=True)
    masks = np.stack((np.ones_like(grain), .71+.06*grain, np.full_like(grain,.025)), axis=-1)
    mat = bpy.data.materials.new("风希羽翼与皮膜")
    mat.use_nodes = True
    surface = mat.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Roughness"].default_value = .72
    use_beast_maps(mat, color_image(base), normal/norm*.5+.5, masks, None)
    return mat


def map_uv(mesh):
    uv = mesh.uv_layers.new(name="正背色区")
    for face in mesh.polygons:
        front = face.normal.y <= 0
        face.use_smooth = True
        for loop, vertex in zip(face.loop_indices, face.vertices, strict=True):
            point = mesh.vertices[vertex].co
            x = np.clip((point.x + 4.01)/8.02, .001, .999)
            z = np.clip(point.z/HEIGHT, .001, .999)
            uv.uv[loop].vector = (float(x*.5 if front else 1-x*.5), float(z))


def skeleton():
    bones = [("Trunk", None, (0,-1.30,3.53), (0,-1.30,4.45)),
             ("Head", "Trunk", (0,-1.33,4.38), (0,-1.58,5.12))]
    for sign, side in ((-1,"Feather"),(1,"Membrane")):
        points = [(sign*.28,-1.02,4.37),(sign*1.45,-.23,4.98),
                  (sign*2.49,.55,4.70),(sign*3.92,1.98,3.08)]
        bones.extend((f"{side}.{i:02}", "Trunk" if i == 0 else f"{side}.{i-1:02}", points[i], points[i+1])
                     for i in range(3))
    for order in range(-2,3):
        name = f"Tail{order+3}"
        root = (order*.085,-1.17,3.26)
        mid = (order*.61, .45 if order == 0 else -1.15, 1.92)
        tip = (order*1.20, 1.25 if order == 0 else -1.52, .13 if abs(order) != 1 else .81)
        bones.extend(((name+".00","Trunk",root,mid),(name+".01",name+".00",mid,tip)))
    return bones


def smoothstep(low, high, value):
    fraction = max(0, min(1, (value-low)/(high-low)))
    return fraction*fraction*(3-2*fraction)


def tail_components(mesh, ceiling):
    points = mesh.vertices
    unseen = {vertex.index for vertex in points if vertex.co.z < ceiling}
    neighbors = {index:[] for index in unseen}
    for edge in mesh.edges:
        a, b = edge.vertices
        if a in unseen and b in unseen:
            neighbors[a].append(b)
            neighbors[b].append(a)
    tails = {}
    while unseen:
        part = [unseen.pop()]
        for index in part:
            for other in neighbors[index]:
                if other in unseen:
                    unseen.remove(other)
                    part.append(other)
        median_x = float(np.median([points[index].co.x for index in part]))
        order = 0
        if abs(median_x) > .5:
            reach = max(abs(points[index].co.x) for index in part)
            order = (2 if reach > 2.25 else 1)*(-1 if median_x < 0 else 1)
        tails.update(dict.fromkeys(part, order + 3))
    return tails


def bind(mesh, rig, names):
    groups = {name:mesh.vertex_groups.new(name=name) for name in names}
    ceiling = 2.67
    tails = tail_components(mesh.data, ceiling)
    for vertex in mesh.data.vertices:
        x, y, z = vertex.co
        distance = abs(x)
        side = "Feather" if x < 0 else "Membrane"
        wing = (smoothstep(.24, 1.17, distance) * smoothstep(-1.30, -.50, y)
                * smoothstep(2.57, 3.10, z + .65*max(y, 0)))
        inner = smoothstep(1.02,1.84,distance)
        outer = smoothstep(2.06,3.01,distance)
        head = (1-wing)*smoothstep(4.42,4.75,z)*(1-smoothstep(.42,.84,distance))
        tail = 1-smoothstep(2.08,ceiling,z) if vertex.index in tails else 0
        weights = {"Trunk":1-wing-head-tail,"Head":head, f"{side}.00":wing*(1-inner),
                   f"{side}.01":wing*(inner-outer),f"{side}.02":wing*outer}
        if tail > 0:
            stem = f"Tail{tails[vertex.index]}"
            tip = 1-smoothstep(1.28,2.29,z)
            weights[stem+".00"] = tail*(1-tip)
            weights[stem+".01"] = tail*tip
        for name, value in weights.items():
            if value > 0:
                groups[name].add([vertex.index], value, "REPLACE")
    add_deformer(mesh, rig)


def animate(rig):
    scene = bpy.context.scene
    scene.render.fps = 24
    scene.frame_start, scene.frame_end = 1,49
    animation = rig.animation_data_create()
    for name, amount in (("hover",.22),("wingbeat",1.0),("bank",.62)):
        action = bpy.data.actions.new(name)
        animation.action = action
        for frame in range(1,50,4):
            phase = math.tau*(frame-1)/48
            for bone in rig.pose.bones:
                bone.rotation_mode = "XYZ"
                bone.rotation_euler = (0,0,0)
                if bone.name.startswith(("Feather.","Membrane.")):
                    side = -1 if bone.name.startswith("Feather.") else 1
                    index = int(bone.name[-2:])
                    degrees = (17,7,3)[index] * amount
                    bone.rotation_euler[0] = math.radians(degrees*side*math.sin(phase-.18*index+.07*side))
                elif bone.name.startswith("Tail"):
                    bone.rotation_euler.z = math.radians((4.5 if bone.name.endswith("00") else 6.5)*amount*math.sin(phase + .25*int(bone.name[4])))
                elif bone.name == "Trunk" and name == "bank":
                    bone.rotation_euler.y = math.radians(16*math.sin(phase))
                bone.keyframe_insert("rotation_euler",frame=frame,group=bone.name)
        animation.action = None
        track = animation.nla_tracks.new()
        track.name = name
        strip = track.strips.new(name,1,action)
        strip.action_slot = action.slots[0]
    scene.frame_set(1)


def quality(path):
    [mesh], rig = import_asset(path)
    animation = rig.animation_data
    scene = bpy.context.scene
    for track in animation.nla_tracks:
        track.mute = True
    scene.frame_set(1)
    rest = mesh_snapshot(mesh)
    seams = seam_pairs(rest, .000008)
    samples = {}
    for track in animation.nla_tracks:
        strip = track.strips[0]
        animation.action = strip.action
        animation.action_slot = strip.action_slot
        results = []
        for frame in range(1,50):
            scene.frame_set(frame)
            results.append(measure_deformation(rest,mesh_snapshot(mesh),pairs=seams))
        animation.action = None
        samples[track.name] = {"frames":len(results),
                               **{key:max(row[key] for row in results) for key in (
                                   "max_edge_ratio", "edge_stretch_over_1_5", "edge_compression_under_0_5",
                                   "split_seam_pairs", "max_seam_gap_m", "max_vertex_motion_m")}}
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ASSET/"local-candidate")
    output = parser.parse_args(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else []).output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "candidate-report.json"
    report_path.unlink(missing_ok=True)
    if file_sha256(SOURCE) != SOURCE_HASH:
        raise ValueError("风希白模来源指纹不符")
    [mesh], _ = import_asset(SOURCE)
    original = repair(mesh)
    mat = material()
    spec = skeleton()
    names = [row[0] for row in spec]
    rig = new_armature("FengXi")
    add_chains(rig,spec)
    animate(rig)
    bpy.data.objects.remove(mesh, do_unlink=True)
    levels = {}
    for level, ratio in enumerate((.145,.064,.026)):
        mesh = bpy.data.objects.new("FengXi", original.copy())
        bpy.context.collection.objects.link(mesh)
        select_active(mesh)
        decimate = mesh.modifiers.new("三档减面", "DECIMATE")
        decimate.ratio = ratio
        bpy.ops.object.modifier_apply(modifier=decimate.name)
        topology = bmesh.new()
        topology.from_mesh(mesh.data)
        bmesh.ops.triangulate(topology, faces=list(topology.faces))
        bmesh.ops.remove_doubles(topology, verts=list(topology.verts), dist=.000002)
        bmesh.ops.dissolve_degenerate(topology, edges=list(topology.edges), dist=.000002)
        bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
        topology.to_mesh(mesh.data)
        topology.free()
        mesh.data.update()
        mesh.data.materials.clear()
        mesh.data.materials.append(mat)
        map_uv(mesh.data)
        bind(mesh,rig,names)
        geometry = object_mesh_report(mesh,1e-6)
        if geometry["status"] != "PASS" or geometry["normalized"]["inward_components"]:
            raise ValueError(f"风希 LOD{level} 修闭回读失败 {geometry['normalized']}")
        select_active(rig)
        mesh.select_set(True)
        path = output/f"LOD{level}.glb"
        bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True,
                                  export_animations=True, export_animation_mode="NLA_TRACKS")
        bpy.data.objects.remove(mesh,do_unlink=True)
        levels[path.stem] = {"triangles":geometry["source_triangles"], "topology":geometry["normalized"]}
    for level in levels:
        path = output/f"{level}.glb"
        levels[level].update(verify_export(path,set(names),set(ACTIONS)))
        levels[level]["animations"] = quality(path)
        for action, motion in levels[level]["animations"].items():
            if (motion["frames"] != 49 or motion["max_vertex_motion_m"] < .05
                    or any(motion[key] for key in ("edge_stretch_over_1_5", "edge_compression_under_0_5",
                                                   "split_seam_pairs"))):
                raise ValueError(f"{level} {action} 实际文件形变未通过：{motion}")
        print(level, levels[level], flush=True)
    report = {"source_sha256":SOURCE_HASH, "reference_sha256":{side:file_sha256(VIEWS/f"feng-xi-{side}-v1.png")
                 for side in ("front","back")}, "episode":134,"bones":names,"actions":ACTIONS,"levels":levels}
    report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")


if __name__ == "__main__":
    main()
