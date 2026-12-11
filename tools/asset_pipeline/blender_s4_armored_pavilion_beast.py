"""修闭驮亭角兽 Studio P2，绑定、装亭并导出本地三档。"""

import argparse
from collections import Counter
import hashlib
import json
from math import cos, pi, radians, sin, sqrt, tau
from pathlib import Path
import struct
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import tessellate_polygon
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import face_components, file_sha256, load_glb, object_mesh_report
from blender_rig import add_chains, add_deformer, measure_deformation, mesh_snapshot, new_armature, rotate_bone
from blender_s4_li_feiyu_p2 import boundary_cycles, face_corners

ROOT = Path(__file__).resolve().parents[2]
AREA = ROOT / 'assets/production/s4_batch3_mulan/beasts/armored-pavilion-beast'
SOURCE = AREA / 'studio-p2-4k/ArmoredPavilionBeast-P2-4K.glb'
SOURCE_SHA = '78e05d16c7c3734a39cdb6888000a7b6bc826134386dc5255f654b77eac4c26a'
PAVILION_REFERENCE = AREA / 'generated/pavilion-v1.png'
LEVELS = (1., .52, .23)
MID_X = -.08865
SCALE = 8.
SOCKET = Vector((0, -1.30, 3.43))
WELD = 1e-6
X, Y, Z = (1, 0, 0), (0, 1, 0), (0, 0, 1)
ACTIONS = {'run': 25, 'turn': 37, 'hit': 31}
BODY = 'BeastBody'
MATERIAL = 'Beast_Studio_4K'


def asset_data(path):
    payload = path.read_bytes()
    magic, version, length, size, kind = struct.unpack_from('<4sIII4s', payload)
    if (magic, version, length, kind) != (b'glTF', 2, len(payload), b'JSON'):
        raise ValueError(f'{path} 不是 GLB 2.0 文件。')
    return json.loads(payload[20:20 + size]), payload[28 + size:]


def albedo_bytes(doc, binary, name):
    material = next(mat for mat in doc['materials'] if mat['name'] == name)
    index = material['pbrMetallicRoughness']['baseColorTexture']['index']
    texture = doc['textures'][index]
    image = doc['images'][texture['source']]
    view = doc['bufferViews'][image['bufferView']]
    start = view.get('byteOffset', 0)
    return binary[start:start + view['byteLength']]


def smooth(lo, hi, x):
    unit = min(1., max(0., (x - lo) / (hi - lo)))
    return unit * unit * (3. - 2. * unit)


def xyz(x, y, z):
    return Vector(((x - MID_X) * SCALE, y * SCALE, z * SCALE))


def clear_branches(mesh):
    junctions = {v for e in mesh.edges if len(e.link_faces) > 2 for v in e.verts}
    removed = 0
    for _ in range(8):
        if not junctions:
            return removed
        damaged = {face for v in junctions for face in v.link_faces}
        removed += len(damaged)
        bmesh.ops.delete(mesh, geom=list(damaged), context='FACES')
        border = Counter(v for e in mesh.edges if e.is_boundary for v in e.verts)
        junctions = {v for v, count in border.items() if count != 2}
    raise ValueError('开口岔点超过补面范围。')


def close_holes(mesh):
    mesh.verts.index_update()
    mesh.faces.index_update()
    layers = list(mesh.loops.layers.uv.values())
    rows = []
    for rim, corners in list(boundary_cycles(mesh)):
        neighbors = sorted({edge.link_faces[0] for edge in rim}, key=lambda face: face.index)
        anchors = {loop.vert: loop for face in neighbors for loop in face.loops}
        center = sum((vertex.co for vertex in corners), Vector()) / len(corners)
        vertices = []
        for triangle in tessellate_polygon([[corner.co for corner in corners]]):
            if isinstance(triangle[0], int):
                vertices.append([corners[index] for index in triangle])
            else:
                vertices.append([min(corners, key=lambda vert: (vert.co - value).length_squared) for value in triangle])
        rim_set = set(rim)
        if len(vertices) != len(corners)-2 or any(
                edge is not None and edge not in rim_set
                for verts in vertices for a, b in zip(verts, verts[1:] + verts[:1])
                for edge in [mesh.edges.get((a, b))]):
            center_vert = mesh.verts.new(center)
            vertices = [[edge.verts[0], edge.verts[1], center_vert] for edge in rim]
        for verts in vertices:
            cap = mesh.faces.new(verts)
            cap.material_index = neighbors[0].material_index
            cap.smooth = all(face.smooth for face in neighbors)
            for loop in cap.loops:
                for layer in layers:
                    loop[layer].uv = (anchors[loop.vert][layer].uv if loop.vert in anchors else
                                      sum((anchors[v][layer].uv for v in corners), Vector((0, 0))) / len(corners))
        rows.append({'edges': len(rim), 'new_triangles': len(vertices), 'center_raw': list(center)})
    bmesh.ops.recalc_face_normals(mesh, faces=list(mesh.faces))
    return rows


def discard(mesh, vertices):
    vertex_list = list(vertices)
    bmesh.ops.delete(mesh, geom=vertex_list, context='VERTS')


def cut(mesh, origin, normal, *, keep_above):
    bmesh.ops.bisect_plane(mesh, geom=[*mesh.verts, *mesh.edges, *mesh.faces], dist=1e-7,
                          plane_co=origin, plane_no=normal, clear_inner=keep_above, clear_outer=not keep_above)


def remove_false_tail(mesh):
    # 误生支体从右后髋长出。斜切面保留上缘的原髋部甲片以及另一侧主尾。
    faces = [face for face in mesh.faces if max(v.co.x for v in face.verts) > .037
             and min(v.co.y for v in face.verts) > .031]
    geometry = set(faces) | {edge for face in faces for edge in face.edges} | {v for f in faces for v in f.verts}
    bmesh.ops.bisect_plane(mesh, geom=list(geometry), dist=1e-7,
                          plane_co=(.009, 0, 0), plane_no=(1, 0, -.48))
    before = len(mesh.faces)
    discard(mesh, (v for v in mesh.verts if v.co.y > .031 and v.co.x - .48*v.co.z > .0090003))
    return before - len(mesh.faces), close_holes(mesh)


def restore_hind_leg(mesh):
    # 镜像原件里可入镜的完整后足，连接处藏于上部髋甲内。
    leg = mesh.copy()
    cut(leg, (-.136, 0, 0), X, keep_above=False)
    cut(leg, (0, .027, 0), Y, keep_above=True)
    cut(leg, (0, 0, .217), Z, keep_above=False)
    cut(leg, (0, .260, 0), Y, keep_above=False)
    principal = max(face_components(leg), key=len)
    keep = {v for face in principal for v in face.verts}
    discard(leg, (v for v in leg.verts if v not in keep))
    caps = close_holes(leg)
    uv_layers = list(mesh.loops.layers.uv.values())
    leg_layers = list(leg.loops.layers.uv.values())
    vertices = {v: mesh.verts.new((2*MID_X - v.co.x, v.co.y, v.co.z)) for v in leg.verts}
    for original in leg.faces:
        corners = list(reversed(original.loops))
        face = mesh.faces.new([vertices[loop.vert] for loop in corners])
        face.smooth = original.smooth
        face.material_index = original.material_index
        for old, new in zip(corners, face.loops, strict=True):
            for origin_uv, target_uv in zip(leg_layers, uv_layers, strict=True):
                new[target_uv].uv = old[origin_uv].uv
    triangles = len(leg.faces)
    leg.free()
    return triangles, caps


def seal_body(source):
    material = source.data.materials[0]
    material.name = MATERIAL
    mesh = bmesh.new()
    mesh.from_mesh(source.data)
    layers = list(mesh.loops.layers.uv.values())
    exterior = Counter(face_corners(face, layers) for face in mesh.faces)
    bmesh.ops.remove_doubles(mesh, verts=list(mesh.verts), dist=WELD)
    damaged = clear_branches(mesh)
    caps = close_holes(mesh)
    removed_tail, tail_caps = remove_false_tail(mesh)
    rear_triangles, leg_caps = restore_hind_leg(mesh)
    original_faces = sum(exterior.values())
    retained = sum((exterior & Counter(face_corners(face, layers) for face in mesh.faces)).values())
    bmesh.ops.triangulate(mesh, faces=[f for f in mesh.faces if len(f.verts) > 3])
    for v in mesh.verts:
        v.co = xyz(*v.co)
    data = bpy.data.meshes.new(BODY)
    data.materials.append(material)
    mesh.to_mesh(data)
    mesh.free()
    data.update()
    obj = bpy.data.objects.new(BODY, data)
    bpy.context.collection.objects.link(obj)
    return obj, {'repaired_branch_triangles': damaged, 'native_holes': caps,
                 'removed_false_tail_triangles': removed_tail, 'tail_cut_caps': tail_caps,
                 'mirrored_rear_leg_triangles': rear_triangles, 'mirrored_rear_leg_caps': leg_caps,
                 'unchanged_source_uv_triangles': retained, 'original_triangles': original_faces}


def bone_specs():
    root = xyz(MID_X, -.145, .212)
    neck = xyz(MID_X, -.252, .284)
    head = xyz(MID_X, -.343, .283)
    specs = [('Trunk', None, root, neck), ('Neck', 'Trunk', neck, head),
             ('Head', 'Neck', head, xyz(MID_X, -.477, .233)),
             ('PavilionSocket', 'Trunk', SOCKET, SOCKET + Vector((0, 0, .24)))]
    legs = {}
    for side, sign in (('L', 1), ('R', -1)):
        for limb, guides in (
            ('Front', ((.135, -.198, .229), (.148, -.226, .128), (.147, -.274, .041), (.149, -.326, .013))),
            ('Rear', ((.129, .069, .229), (.100, .168, .110), (.122, .174, .042), (.124, .125, .012))),
        ):
            prefix = f'Leg{limb}.{side}'
            points = [xyz(MID_X + sign*x, y, z) for x, y, z in guides]
            names = [f'{prefix}.{index:02d}' for index in range(3)]
            specs.extend(zip(names, ['Trunk', *names[:2]], points[:3], points[1:]))
            legs[prefix] = (names, points)
    tail = [xyz(*point) for point in ((-.089, .143, .247), (-.102, .232, .244), (-.138, .302, .249),
                                      (-.176, .369, .267), (-.22, .438, .321), (-.284, .5, .415))]
    tail_bones = [f'Tail.{index:02d}' for index in range(5)]
    specs.extend(zip(tail_bones, ['Trunk', *tail_bones[:4]], tail[:5], tail[1:]))
    return specs, legs, tail


def assign_weights(obj, rig, legs, tail):
    groups = {bone.name: obj.vertex_groups.new(name=bone.name) for bone in rig.data.bones}
    tail_y = [(point.y + next_point.y) / (2*SCALE) for point, next_point in zip(tail, tail[1:])]
    for v in obj.data.vertices:
        x, y, z = v.co / SCALE
        side = 'L' if x > 0 else 'R'
        weights = {'Trunk': 1.}
        if y > .128 and z > .176:
            # 只把臀部背后的细长尾段交给尾骨，臀甲和后腿留给各自骨骼。
            strength = smooth(.145, .245, y) * max(smooth(.178, .217, z), smooth(.224, .276, y))
            i = min(3, sum(y > mark for mark in tail_y[1:]))
            blend = smooth(tail_y[i], tail_y[i + 1], y)
            weights = {'Trunk': 1 - strength, f'Tail.{i:02d}': strength*(1-blend),
                       f'Tail.{i+1:02d}': strength*blend}
        if y < -.247:
            neck = smooth(-.247, -.325, y)
            head = smooth(-.297, -.383, y)
            weights = {'Trunk': 1 - neck, 'Neck': neck * (1-head), 'Head': neck*head}
        if z < .289:
            is_front = y < -.114
            near_leg = (smooth(-.146, -.197, y) if is_front else smooth(-.043, .084, y))
            # 低部少量孤立褶边避免绑成足趾，足掌整段采用刚性权重。
            close_to_ground = smooth(.125, .050, z) * smooth(.021, .052, abs(x))
            lateral = smooth(.014, .102, abs(x))
            strength = smooth(.289, .110, z) * max(near_leg * lateral, close_to_ground)
            if is_front:
                # 面颊延伸到前腿上方。高处的面颊得跟随头部，低处的脚掌仍跟前腿。
                strength *= max(smooth(.127, .071, z), smooth(-.385, -.292, y))
            if strength > 0:
                names, _ = legs[f'Leg{"Front" if is_front else "Rear"}.{side}']
                ankle = smooth(.115, .034, z)
                knee = smooth(.174, .079, z) if is_front else smooth(.196, .058, z)
                weights = {name: value*(1-strength) for name, value in weights.items()}
                weights.update({names[0]: strength*(1-knee), names[1]: strength*knee*(1-ankle),
                                names[2]: strength*knee*ankle})
        best = sorted(((name, amount) for name, amount in weights.items() if amount > .00001),
                      key=lambda row: -row[1])[:4]
        total = sum(weight for _, weight in best)
        for name, weight in best:
            groups[name].add([v.index], weight/total, 'REPLACE')
    add_deformer(obj, rig)


def put_world_rotation(bone, rotation):
    world = Matrix.Translation(bone.head) @ rotation.to_matrix().to_4x4()
    bone.matrix = world
    bpy.context.view_layer.update()


def aim_segment(bone, target):
    actual = (bone.tail - bone.head).normalized()
    desired = (target - bone.head).normalized()
    put_world_rotation(bone, actual.rotation_difference(desired) @ bone.matrix.to_quaternion())


def plant_leg(rig, names, points, target, yaw):
    upper, middle, foot = (rig.pose.bones[name] for name in names)
    length_up = (points[1] - points[0]).length
    length_down = (points[2] - points[1]).length
    a, b = upper.head.copy(), middle.head.copy()
    delta = target - a
    axis = delta.normalized()
    reach = min(delta.length, (length_up + length_down) * .998)
    reach = max(reach, abs(length_up - length_down) + .001)
    bend = ((b-a) - axis * axis.dot(b-a)).normalized()
    travel = (length_up**2 - length_down**2 + reach**2) / (2*reach)
    bend_amount = sqrt(max(0, length_up**2 - travel**2))
    aim_segment(upper, a + axis*travel + bend*bend_amount)
    aim_segment(middle, a + axis*reach)
    align = Matrix.Rotation(yaw, 3, 'Z').to_quaternion()
    put_world_rotation(foot, align @ foot.bone.matrix_local.to_quaternion())


def motion_pose(rig, legs, name, time):
    for bone in rig.pose.bones:
        bone.rotation_mode = 'QUATERNION'
        bone.matrix_basis = Matrix.Identity(4)
    root = rig.pose.bones['Trunk']
    yaw = 0.
    drop = 0.
    if name == 'run':
        root_offset = .034 + .053*sin(tau*2*time - .6)
        pitch, roll = 1.6*sin(tau*time), 1.02*sin(tau*time + .35)
    elif name == 'turn':
        yaw = radians(31)*smooth(0., 1., time)
        root_offset = -.014 + .050*sin(pi*time)**2
        pitch, roll = .8*sin(tau*time), -2.1*sin(pi*time)**2
    else:
        drop = sin(pi*smooth(0., .49, time))**2
        recoil = sin(pi*smooth(.28, 1., time))**2 * .21
        root_offset = -.099*drop - .050*recoil
        pitch, roll = -3.8*drop + 2.4*recoil, 2.9*drop
    rotation = Matrix.Rotation(yaw, 3, 'Z')
    rotation_x = Matrix.Rotation(radians(pitch), 3, 'X')
    rotation_y = Matrix.Rotation(radians(roll), 3, 'Y')
    root_rest = root.bone.head_local.copy()
    root.matrix = (Matrix.Translation(root_rest + Vector((.102*drop, .14*drop, root_offset)))
                   @ (rotation @ rotation_y @ rotation_x).to_4x4() @ root.bone.matrix_local.to_quaternion().to_matrix().to_4x4())
    rotate_bone(rig, 'Neck', X, -2.2*sin(tau*time) - 4.0*drop)
    rotate_bone(rig, 'Head', Z, 5*sin(pi*time) if name == 'turn' else -3.2*drop)
    for index in range(5):
        rotate_bone(rig, f'Tail.{index:02d}', Z, (3+index*.76)*sin(tau*time - .48*index) + 3.4*drop)
        rotate_bone(rig, f'Tail.{index:02d}', X, -1.9*sin(tau*time - .55*index) + 2*drop)
    bpy.context.view_layer.update()
    for i, (prefix, (names, points)) in enumerate(legs.items()):
        target = points[2].copy()
        target.z -= .041 if prefix.startswith('LegRear') else .002
        foot_yaw = 0.
        if name == 'run':
            phase = (time + (.50 if i in (1, 2) else 0.)) % 1.
            if phase < .57:
                travel = -.137 + .274*phase/.57
            else:
                swing = (phase-.57)/.43
                travel = .137 - .274*smooth(0, 1, swing)
                target.z += .143*sin(pi*swing)**2
            target.y += travel
        elif name == 'turn':
            # 两对脚分别微步调整，脚掌朝向持续跟随兽身，减小原衣甲弯折。
            phase = time + (.5 if i in (1,2) else 0.)
            wave = max(0., sin(tau*phase))**2
            foot_yaw = yaw + radians(1.95)*sin(tau*phase)*sin(pi*time)
            target = root_rest + Matrix.Rotation(foot_yaw, 3, 'Z') @ (target - root_rest)
            target.z += .098*wave
        else:
            target.y += (.10 if i % 2 == 0 else -.060)*drop
            target.x += (.10 if i < 2 else -.09)*drop
            if i == 0:
                target.z += .111*drop
        plant_leg(rig, names, points, target, foot_yaw)


def author_actions(rig, legs):
    scene = bpy.context.scene
    scene.render.fps = 30
    rig.animation_data_create()
    actions = []
    for name, frames in ACTIONS.items():
        action = bpy.data.actions.new(name)
        rig.animation_data.action = action
        for frame in range(1, frames+1):
            motion_pose(rig, legs, name, (frame-1)/(frames-1))
            for bone in rig.pose.bones:
                bone.keyframe_insert('rotation_quaternion', frame=frame, group=bone.name)
                bone.keyframe_insert('location', frame=frame, group=bone.name)
        rig.animation_data.action = None
        actions.append(action)
    for action in actions:
        track = rig.animation_data.nla_tracks.new()
        track.name = action.name
        strip = track.strips.new(action.name, 1, action)
        strip.action_slot = action.slots[0]
    rest(rig)


def rest(rig):
    for track in rig.animation_data.nla_tracks:
        track.mute = True
    rig.animation_data.action = None
    for bone in rig.pose.bones:
        bone.matrix_basis = Matrix.Identity(4)
    bpy.context.view_layer.update()


class Joinery:
    """将可分辨的闭合零件放入同一个静态 GLB 网格。"""

    def __init__(self, materials, sides):
        self.sides = sides
        self.materials = materials
        self.vertices = []
        self.faces = []
        self.indices = []

    def shape(self, vertices, faces, material):
        start = len(self.vertices)
        self.vertices.extend(vertices)
        self.faces.extend(tuple(start + index for index in face) for face in faces)
        self.indices.extend([self.materials.index(material)] * len(faces))

    def turned(self, rings, material, center=(0, 0, 0), *, sides=None):
        sides = sides or self.sides
        x, y, z = center
        points = [(x + radius*cos(i*tau/sides), y + radius*sin(i*tau/sides), z + height)
                  for radius, height in rings for i in range(sides)]
        faces = [(row*sides+i, row*sides+(i+1)%sides, (row+1)*sides+(i+1)%sides, (row+1)*sides+i)
                 for row in range(len(rings)-1) for i in range(sides)]
        faces.extend([tuple(reversed(range(sides))), tuple(range(len(points)-sides, len(points)))])
        self.shape(points, faces, material)

    def tube(self, path, radius, material, sides=6):
        points = [Vector(point) for point in path]
        vertices = []
        for i, point in enumerate(points):
            direction = (points[min(i+1, len(points)-1)] - points[max(0, i-1)]).normalized()
            tangent = direction.cross(Vector((0, 0, 1)))
            if tangent.length_squared < 1e-4:
                tangent = direction.cross(Vector((1, 0, 0)))
            tangent.normalize()
            normal = direction.cross(tangent)
            width = radius if isinstance(radius, (int, float)) else radius[i]
            vertices.extend(point + width*(cos(j*tau/sides)*tangent + sin(j*tau/sides)*normal)
                            for j in range(sides))
        faces = [(row*sides+i, row*sides+(i+1)%sides, (row+1)*sides+(i+1)%sides, (row+1)*sides+i)
                 for row in range(len(points)-1) for i in range(sides)]
        faces.extend([tuple(reversed(range(sides))), tuple(range(len(vertices)-sides, len(vertices)))])
        self.shape(vertices, faces, material)

    def slab(self, center, dimensions, material, yaw=0.):
        x, y, z = center
        a, b, c = (value/2 for value in dimensions)
        points = [(x + dx*cos(yaw)-dy*sin(yaw), y + dx*sin(yaw)+dy*cos(yaw), z + dz)
                  for dz in (-c, c) for dx, dy in ((-a,-b), (a,-b), (a,b), (-a,b))]
        self.shape(points, [(3,2,1,0), (4,5,6,7), (0,1,5,4), (1,2,6,5), (2,3,7,6), (3,0,4,7)], material)

    def object(self, name):
        data = bpy.data.meshes.new(name)
        data.from_pydata(self.vertices, [], self.faces)
        for material in self.materials:
            data.materials.append(material)
        for face, index in zip(data.polygons, self.indices, strict=True):
            face.material_index = index
        topology = bmesh.new()
        topology.from_mesh(data)
        bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
        topology.to_mesh(data)
        topology.free()
        uv = data.uv_layers.new(name='PavilionSurface')
        for face in data.polygons:
            face.use_smooth = len(face.vertices) == 4 and face.area < .093
            # 给零件展开连续按米计的纹样。顶面、侧面分别使用对应平面。
            omit = max(range(3), key=lambda axis: abs(face.normal[axis]))
            axes = [axis for axis in range(3) if axis != omit]
            for index in face.loop_indices:
                point = data.vertices[data.loops[index].vertex_index].co
                uv.uv[index].vector = [point[axis]*.86 for axis in axes]
        data.update()
        obj = bpy.data.objects.new(name, data)
        bpy.context.collection.objects.link(obj)
        return obj


def finish_material(name, color, patch, metallic, roughness, seed):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    surface = material.node_tree.nodes.get('Principled BSDF')
    surface.inputs['Base Color'].default_value = (*color, 1)
    surface.inputs['Metallic'].default_value = metallic
    surface.inputs['Roughness'].default_value = roughness
    side = 256
    a, b = np.meshgrid(np.arange(side)/side*tau, np.arange(side)/side*tau)
    rng = np.random.default_rng(seed)
    drift = (.48 * np.sin(3*a + 6*b + 1.4*np.cos(5*a - 6*b)) + .37*np.cos(7*a-b)
             + .15*np.cos(2*a + 11*b + 1.7*np.sin(2*b)) + .18*rng.normal(size=a.shape))
    corrosion = np.clip((drift + .37)*.9, 0, 1)[..., None]
    rgb = np.array(color)*(1-corrosion) + np.array(patch)*corrosion
    rgb = np.clip(rgb * (1. + .17*rng.uniform(-1,1,size=a.shape)[...,None]), 0, 1)
    img = bpy.data.images.new(name + 'Surface', width=side, height=side, alpha=False)
    img.colorspace_settings.name = 'sRGB'
    srgb = np.where(rgb <= .0031308, rgb*12.92, 1.055*rgb**(1/2.4)-.055)
    img.pixels.foreach_set(np.concatenate((srgb, np.ones((*a.shape,1))),axis=-1).astype(np.float32).ravel())
    img.pack()
    tex = material.node_tree.nodes.new('ShaderNodeTexImage')
    tex.image = img
    material.node_tree.links.new(tex.outputs['Color'], surface.inputs['Base Color'])
    return material


def pavilion_materials():
    return [finish_material(name, color, patch, metal, rough, i+23)
            for i, (name, color, patch, metal, rough) in enumerate((
                ('Pavilion_DarkBronze', (.094,.061,.037), (.031,.038,.030), .45,.64),
                ('Pavilion_WornRims', (.25,.17,.090), (.077,.089,.064), .48,.50),
                ('Pavilion_Verdigris', (.037,.147,.17), (.065,.089,.076), .25,.65),
                ('Pavilion_BlackTeak', (.097,.066,.038), (.032,.022,.018), .10,.73),
                ('Pavilion_WovenBlue', (.055,.171,.19), (.030,.073,.086), 0,.86),
                ('Pavilion_WovenSand', (.32,.22,.13), (.15,.094,.058), 0,.91),
                ('Pavilion_WovenRust', (.21,.076,.044), (.085,.041,.034), 0,.86),
            ))]


def arc_points(start, end, half_height, count):
    a, b = Vector(start), Vector(end)
    return [a.lerp(b, k/count) + Vector((0,0,half_height*sin(pi*k/count))) for k in range(count+1)]


def make_pavilion(level):
    bronze, rims, patina, teak, rug, sand, rust = pavilion_materials()
    segments = (32, 20, 12)[level]
    join = Joinery([bronze, rims, patina, teak, rug, sand, rust], segments)
    join.turned(((.91,.135),(1.17,.15),(1.275,.219),(1.27,.345),(1.205,.368)), bronze)
    for radius, height, material in ((1.258, .218, rims), (1.289, .267, bronze), (1.278, .334, rims)):
        join.turned(((radius-.04,height-.017),(radius,height-.011),(radius,height+.012),(radius-.03,height+.019)), material)
    join.turned(((1.169,.367),(1.159,.384)), teak)
    join.turned(((1.068,.3845),(1.056,.396)), rug)
    for radius, height, material in ((1.076,.398,rims), (.946,.400,sand), (.784,.401,rust), (.37,.404,sand)):
        points = [(radius*cos(tau*i/segments), radius*sin(tau*i/segments), height) for i in range(segments+1)]
        join.tube(points[:-1] + [Vector(points[-1])+Vector((0,.0006,0))], (.006 if level < 2 else .008), material, 4)
    for i in range((16,12,8)[level]):
        theta = tau*i/(16,12,8)[level]
        c, s = cos(theta), sin(theta)
        join.slab((1.263*c,1.263*s,.281), (.074,.064,.149), rims, theta)
        if level < 2:
            for radius in (.60,.87):
                join.slab((radius*c,radius*s,.401),(.14,.043,.010), sand if radius>.7 else rust, theta+pi/4)
    # 后侧栏边留前门，观者可以穿过柱廊看见桌和外圈地毯。
    angles = [radians(value) for value in range(-30,211, (15,20,30)[level])]
    for angle in angles[::(2,2,2)[level]]:
        x, y = 1.207*cos(angle), 1.207*sin(angle)
        join.turned(((.033,0),(.026,.13),(.035,.15),(.012,.173)), bronze, (x,y,.355), sides=6)
    for z, thickness in ((.419,.013),(.477,.013)):
        join.tube([(1.207*cos(a),1.207*sin(a),z) for a in angles], thickness, rims, 5)
    # 两只可拆鞍脚进入对应低鞍梁顶面，底部与独立 GLB 原点共面。
    for side in (-1,1):
        x = side*.45
        join.slab((x,0,.034), (.24,1.02,.068), bronze)
        for y in (-.29,.29):
            join.slab((x,y,.123),(.16,.22,.153), bronze)
            join.slab((x,y,.091),(.177,.228,.043), rims)
    column_count = 8
    columns = [( .770*cos(tau*i/column_count+pi/8), .770*sin(tau*i/column_count+pi/8), .396)
               for i in range(column_count)]
    for x,y,z in columns:
        join.turned(((.092,0),(.081,.042),(.065,.057),(.061,.133),(.041,.156),(.035,.866),
                     (.055,.891),(.074,.937),(.091,.953)), bronze, (x,y,z), sides=(10,8,6)[level])
        for height, radius in ((.119,.068),(.857,.05),(.912,.077)):
            join.turned(((radius,height-.009),(radius,height+.009)), rims,(x,y,z), sides=(10,8,6)[level])
    for a,b in zip(columns, columns[1:]+columns[:1]):
        join.tube(arc_points((*a[:2],1.123),(*b[:2],1.123),.180,(6,4,3)[level]), .033, bronze, 5)
    join.turned(((.816,1.293),(.923,1.356),(.945,1.413),(.890,1.438)), patina)
    join.turned(((.93,1.397),(.957,1.418),(.938,1.444),(.903,1.447)), rims)
    dome = [(.865*cos(a),1.436+.583*sin(a))
            for a in [i*1.48/(7-level) for i in range(8-level)]]
    join.turned(dome,patina)
    for theta in [tau*i/(12,8,6)[level] for i in range((12,8,6)[level])]:
        join.tube([(r*cos(theta),r*sin(theta),h+.009) for r,h in dome], .014, rims, 5)
    for index in (2,4):
        radius, h = dome[index]
        join.turned(((radius+.009,h-.008),(radius+.012,h+.012),(radius-.015,h+.018)), bronze)
    join.turned(((.108,2.013),(.099,2.043),(.039,2.081),(.067,2.122),(.050,2.165),(.010,2.261)), rims, sides=10)
    for side in (-1,1):
        for rear in (-1,1):
            # 弧檐用实心外框和穿孔格栅表达，保持两侧护檐开敞。
            def leaf(u, v):
                x = side*(.58+.92*u+.17*v*u + .06*sin(pi*v)*u)
                y = rear*(.37+.49*v*(.58+.42*u)+.08*sin(pi*u))
                z = 1.41+.62*u*u+.14*v + .30*sin(pi*u)*v + .11*sin(pi*v)*u
                return x,y,z
            cells = (9,6,3)[level]
            def line(start, end):
                return [leaf(start[0]+(end[0]-start[0])*i/cells, start[1]+(end[1]-start[1])*i/cells)
                        for i in range(cells+1)]
            for uv, target in (((0,0),(1,0)),((1,.025),(1,1)),((1,1),(0,1)),((0,.95),(0,.02))):
                join.tube(line(uv,target),.028 if level<2 else .037, patina,6)
            for index in range(1,cells):
                t = index/cells
                join.tube(line((t,.016),(t,.998)),.009 if level<2 else .016,bronze,4)
                join.tube(line((.008,t),(.991,t)),.009 if level<2 else .016,rims,4)
            x,y,z = leaf(1,1)
            join.turned(((.047,-.017),(.054,.014),(.038,.044),(.017,.051)), rims, (x,y,z), sides=7)
            join.tube(arc_points(leaf(.12,.1), (side*1.50,rear*.47,1.524), -.17, (6,4,3)[level]), .032, bronze, 5)
    join.turned(((.25,.395),(.24,.428),(.18,.465),(.135,.572),(.26,.582),(.276,.632),(.258,.652)), teak)
    join.turned(((.255,.643),(.258,.653),(.242,.669)), rims)
    join.turned(((.185,.670),(.18,.678)), patina)
    return join.object('Pavilion')


def fit_mount(body, level):
    bronze = bpy.data.materials['Pavilion_DarkBronze']
    rims = bpy.data.materials['Pavilion_WornRims']
    join = Joinery([bronze,rims], (12,10,6)[level])
    vertices = [vertex.co for vertex in body.data.vertices]
    faces = [list(face.vertices) for face in body.data.polygons]
    bvh = BVHTree.FromPolygons(vertices, faces, all_triangles=True)
    pad_distances = []
    for side in (-1,1):
        x = side*.45
        join.slab((x,0,-.031), (.28,1.14,.062), rims)
        for y in (-.275,.275):
            hit, _, _, _ = bvh.ray_cast(SOCKET + Vector((x,y,.2)), Vector((0,0,-1)), 1.2)
            if hit is None:
                raise ValueError('鞍脚下方找不到兽背。')
            body_top = hit.z-SOCKET.z
            if body_top > -.027:
                raise ValueError(f'兽背与鞍托冲突，接触高度 {body_top:.3f} 米。')
            bottom = body_top-.020
            join.slab((x,y,(bottom-.059)/2),(.20,.31,-.059-bottom), bronze)
            pad_distances.append(round(-body_top,5))
    return join.object('SaddleMount'), pad_distances


def set_bone_parent(obj, rig, name):
    obj.location = SOCKET
    bpy.context.view_layer.update()
    world = obj.matrix_world.copy()
    obj.parent = rig
    obj.parent_type = 'BONE'
    obj.parent_bone = name
    obj.matrix_world = world
    bpy.context.view_layer.update()


def export(path, objects, *, animations=False):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objects:
        obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format='GLB', use_selection=True,
                              export_animations=animations, export_animation_mode='NLA_TRACKS',
                              export_image_format='AUTO', export_unused_images=False,
                              export_def_bones=False, export_all_influences=False)


def decimate(obj, ratio):
    if ratio == 1:
        return
    bpy.context.view_layer.objects.active = obj
    collapse = obj.modifiers.new('Quadric LOD', 'DECIMATE')
    collapse.ratio = ratio
    bpy.ops.object.modifier_apply(modifier=collapse.name)


def check_body(obj):
    report = object_mesh_report(obj, WELD)
    if (report['status'] != 'PASS' or report['normalized']['inward_components'] or
            report['normalized']['undetermined_components']):
        raise ValueError(f'{obj.name} 未通过闭合和面向检查：{report["normalized"]}')
    return report


def foot_groups(obj, legs):
    coordinates = np.asarray([v.co[:] for v in obj.data.vertices])
    floor = {}
    for label in legs:
        is_front = label.startswith('LegFront')
        positive = label[-1]=='L'
        mask = ((coordinates[:,0] > .52 if positive else coordinates[:,0] < -.52)
                & (coordinates[:,1] < -.9 if is_front else coordinates[:,1] > .48))
        low = coordinates[mask,2].min()
        floor[label] = np.where(mask & (coordinates[:,2] < low+.055))[0]
        if len(floor[label]) < 4 or low > .07:
            raise ValueError(f'{label} 缺少可读的脚底：高度 {low:.5f} 米。')
    return floor


def gait_review(obj, rig, legs):
    reference = mesh_snapshot(obj)
    groups = foot_groups(obj, legs)
    rows = {}
    for action, count in ACTIONS.items():
        feet = {name: [] for name in legs}
        max_move = max_stretch = max_p99 = 0.
        min_compression = 1.
        stretched = squeezed = 0
        for frame in range(count):
            motion_pose(rig, legs, action, frame/(count-1))
            snapshot = mesh_snapshot(obj)
            measured = measure_deformation(reference, snapshot)
            max_move = max(float(measured['max_vertex_motion_m']), max_move)
            max_stretch = max(float(measured['max_edge_ratio']), max_stretch)
            max_p99 = max(float(measured['edge_ratio_p99']), max_p99)
            a, b = reference.edges.T
            original_lengths = np.linalg.norm(reference.points[a] - reference.points[b], axis=1)
            reliable = original_lengths > .00001
            lengths = np.linalg.norm(snapshot.points[a] - snapshot.points[b], axis=1)
            min_compression = min(float((lengths[reliable] / original_lengths[reliable]).min()), min_compression)
            stretched = max(measured['edge_stretch_over_1_5'], stretched)
            squeezed = max(measured['edge_compression_under_0_5'], squeezed)
            for name, indices in groups.items():
                feet[name].append(float(snapshot.points[indices, 2].min()))
        rows[action] = {'frames': count, 'vertex_motion_m': max_move,
                        'max_edge_stretch': max_stretch, 'min_edge_ratio': min_compression,
                        'max_edge_ratio_p99': max_p99,
                        'max_stretched_edges_per_frame': stretched, 'max_squeezed_edges_per_frame': squeezed,
                        'feet_min_max_m': {name: [min(values), max(values)] for name, values in feet.items()},
                        'worst_ground_depth_m': max(0., -min(min(values) for values in feet.values()))}
    rest(rig)
    return rows


def check_export(path, original):
    doc, binary = asset_data(path)
    nodes = {row['name']: row for row in doc['nodes']}
    if doc['nodes'][nodes['PavilionSocket']['children'][0]]['name'] != 'Pavilion':
        raise ValueError(f'{path.name} 的独立亭架未挂于亭座骨。')
    if 'skin' in nodes['Pavilion'] or 'skin' not in nodes[BODY]:
        raise ValueError(f'{path.name} 的兽体和亭架蒙皮关系错误。')
    if {row['name'] for row in doc.get('animations', [])} != set(ACTIONS):
        raise ValueError(f'{path.name} 动作导出不完整。')
    if albedo_bytes(doc,binary,MATERIAL) != original:
        raise ValueError(f'{path.name} 的原始 4K 底色字节改变。')
    return doc


def produce(output):
    output.mkdir(parents=True, exist_ok=True)
    if file_sha256(SOURCE) != SOURCE_SHA:
        raise ValueError('Studio 原件与核验指纹不符。')
    raw, raw_binary = asset_data(SOURCE)
    original_image = albedo_bytes(raw,raw_binary,raw['materials'][0]['name'])
    levels = {}
    for level, ratio in enumerate(LEVELS):
        load_glb(SOURCE)
        source = next(obj for obj in bpy.context.scene.objects if obj.type=='MESH')
        source_report = object_mesh_report(source, WELD)
        body, corrections = seal_body(source)
        for obj in list(bpy.context.scene.objects):
            if obj != body:
                bpy.data.objects.remove(obj, do_unlink=True)
        decimate(body, ratio)
        topology = check_body(body)
        pavilion = make_pavilion(level)
        mount, pad_depths = fit_mount(body, level)
        pavilion.data.calc_loop_triangles()
        mount.data.calc_loop_triangles()
        pavilion_topology = check_body(pavilion)
        mount_topology = check_body(mount)
        if level == 0:
            export(output / 'Pavilion.glb', [pavilion])
            export(output / 'SaddleMount.glb', [mount])
        rig = new_armature('PavilionBeastRig')
        specs, legs, tail = bone_specs()
        add_chains(rig, specs)
        rig.data.bones['PavilionSocket'].use_deform = False
        assign_weights(body, rig, legs, tail)
        set_bone_parent(pavilion,rig,'PavilionSocket')
        set_bone_parent(mount,rig,'Trunk')
        author_actions(rig, legs)
        review = gait_review(body, rig, legs)
        for track in rig.animation_data.nla_tracks:
            track.mute = False
        path = output / f'LOD{level}.glb'
        export(path, [rig, body, pavilion, mount], animations=True)
        doc = check_export(path, original_image)
        skin = doc['skins'][0]
        levels[path.stem] = {
            'file': path.name, 'sha256': file_sha256(path), 'bones': [doc['nodes'][i]['name'] for i in skin['joints']],
            'body_topology': topology, 'body_triangles': topology['source_triangles'],
            'pavilion_triangles': len(pavilion.data.loop_triangles), 'mount_triangles': len(mount.data.loop_triangles),
            'pavilion_open_edges': pavilion_topology['normalized']['boundary_edges'],
            'mount_open_edges': mount_topology['normalized']['boundary_edges'],
            'saddle_fit_ray_depths_m': pad_depths, 'deformation': review,
        }
        print(f'{path.stem} 兽体 {topology["source_triangles"]} 面，亭架 {len(pavilion.data.loop_triangles)} 面。', flush=True)
    out_report = {
        'source': str(SOURCE.relative_to(ROOT)), 'source_sha256': SOURCE_SHA,
        'pavilion_reference': str(PAVILION_REFERENCE.relative_to(ROOT)),
        'pavilion_reference_sha256': file_sha256(PAVILION_REFERENCE),
        'albedo_sha256': hashlib.sha256(original_image).hexdigest(), 'albedo_size_px': [4096, 4096],
        'blender': bpy.app.version_string, 'front_blender': '-Y', 'ground_blender': 'Z=0',
        'scale_m_per_source_unit': SCALE, 'body_center_raw_x': MID_X, 'pavilion_socket_blender_xyz_m': list(SOCKET),
        'source_topology': source_report, 'repairs': corrections, 'levels': levels,
        'loose_pavilion_sha256': file_sha256(output / 'Pavilion.glb'),
        'loose_saddle_sha256': file_sha256(output / 'SaddleMount.glb'),
    }
    (output / 'blender-report.json').write_text(json.dumps(out_report, ensure_ascii=False, indent=2)+'\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=AREA / 'finished-local-v1')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    output = args.output.resolve()
    if output.parent != AREA or not output.name.startswith('finished-local-'):
        parser.error('成品输出必须位于驮亭角兽素材目录，使用 finished-local-* 子目录。')
    produce(output)


if __name__ == '__main__':
    main()
