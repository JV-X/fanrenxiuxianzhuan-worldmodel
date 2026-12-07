"""沿原衣片边拆分王蝉双层外袍，保留面、UV、骨骼权重与姿态修正。"""

import argparse
from collections import defaultdict
from pathlib import Path
import json
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, object_mesh_report
from blender_rig import add_deformer, import_asset, mesh_snapshot, reset_pose, rotate_bone, select_active
from blender_s4_wang_chan_rig import pose_specs, sleeve_masks, source_layout

ROBE = "WangChan_00"
PANELS = ("Torso", "LeftSleeve", "RightSleeve", "Skirt", "FrontFlap")


def ring_edges(vertices):
    return zip(vertices, vertices[1:]+vertices[:1], strict=True)


def sorted_edge(first, second):
    return (min(first, second), max(first, second))


class Layer:
    """外层与里层用不同的对角线三角化，将共享边之间的原四边片找回来。"""

    def __init__(self, mesh, half, outer):
        offset = 0 if outer else half
        self.faces = {}
        self.edges = defaultdict(list)
        for polygon in mesh.polygons:
            source = list(polygon.vertices)
            if all((vertex<half)==outer for vertex in source):
                vertices = [vertex-offset for vertex in source]
                self.faces[polygon.index] = vertices
                for first, second in ring_edges(vertices):
                    self.edges[sorted_edge(first, second)].append(polygon.index)

    def recover_cells(self, shared):
        links = {face: face for face in self.faces}

        def root(face):
            while links[face]!=face:
                face = links[face]
            return face

        for edge, polygons in self.edges.items():
            if edge in shared:
                continue
            if len(polygons)!=2:
                raise ValueError("外袍表层和里层的原始轮廓不对应")
            first, second = polygons
            links[root(second)] = root(first)
        reduced = defaultdict(list)
        for face in links:
            reduced[root(face)].append(face)
        result = {}
        for faces in reduced.values():
            vertices=tuple(sorted({vertex for face in faces for vertex in self.faces[face]}))
            if len(vertices) not in (3, 4) or vertices in result:
                raise ValueError("外袍存在无法无损恢复的原始衣片")
            result[vertices] = faces
        return result


def split_front_flap(points, front, cells, owner):
    skirt = {face for face in front.faces if owner[face] == "Skirt"}
    links = defaultdict(list)
    for faces in front.edges.values():
        if len(faces) == 2 and all(face in skirt for face in faces):
            first, second = faces
            links[first].append(second)
            links[second].append(first)
    components = []
    while skirt:
        start = skirt.pop()
        component = {start}
        pending = [start]
        while pending:
            for neighbor in links[pending.pop()]:
                if neighbor in skirt:
                    skirt.remove(neighbor)
                    component.add(neighbor)
                    pending.append(neighbor)
        components.append(component)
    if len(components) != 2:
        raise ValueError("王蝉前垂片与环裙的连接关系变化")
    front_flap = min(components,key=lambda component: np.mean(
        [points[vertex,1] for face in component for vertex in front.faces[face]]))
    for outer, lining in cells:
        if outer[0] in front_flap:
            for face in outer+lining:
                owner[face] = "FrontFlap"


def partition(robe):
    snap = mesh_snapshot(robe)
    half = len(snap.points)//2
    original = robe.data
    if len(snap.points)%2 or not np.allclose(np.linalg.norm(snap.points[:half]-snap.points[half:],axis=1),.00062,atol=.00001):
        raise ValueError("原外袍里层和表层顶点顺序变化")
    front, lining = Layer(original,half,True), Layer(original,half,False)
    shared = front.edges.keys() & lining.edges.keys()
    outer_cells, inner_cells = front.recover_cells(shared), lining.recover_cells(shared)
    if outer_cells.keys()!=inner_cells.keys():
        raise ValueError("表层和内衬的原始衣片不一致")
    weight = sleeve_masks(snap)[:half]
    face_owner = {}
    for vertices, outer in outer_cells.items():
        ids = list(vertices)
        center = snap.points[ids].mean(0)
        if weight[ids].mean()>.52:
            label = "LeftSleeve" if center[0]>=0 else "RightSleeve"
        else:
            label = "Skirt" if center[2]<.971 else "Torso"
        for face in outer+inner_cells[vertices]:
            face_owner[face] = label
    split_front_flap(snap.points,front,
                     [(out,inner_cells[vertices]) for vertices,out in outer_cells.items()],face_owner)
    for face in original.polygons:
        if face.index in face_owner:
            continue
        boundary = tuple(sorted({vertex%half for vertex in face.vertices}))
        attached = front.edges[boundary]
        if len(boundary)!=2 or len(attached)!=1:
            raise ValueError("外袍原封边不能对应到表面")
        face_owner[face.index]=face_owner[attached[0]]

    cuts = defaultdict(list)
    for edge in sorted(shared):
        adjacent = front.edges[edge]
        if len(adjacent)!=2:
            continue
        first, second = adjacent
        if face_owner[first]==face_owner[second]:
            continue
        for face in adjacent:
            ring = front.faces[face]
            a,b=next((a,b) for a,b in ring_edges(ring) if sorted_edge(a,b)==edge)
            cuts[face_owner[face]].append((a,b,face))
    return face_owner, cuts, half, len(outer_cells)


def vertex_uvs(source, layer):
    result={}
    for polygon in source.polygons:
        for loop, vertex in zip(polygon.loop_indices,polygon.vertices,strict=True):
            result.setdefault(vertex,tuple(layer.data[loop].uv))
    return result


def split_mesh(robe, rig, label, source_faces, cuts, half):
    source=robe.data
    all_faces=[list(source.polygons[index].vertices) for index in source_faces]
    all_faces += [(b,a,a+half,b+half) for a,b,_ in cuts]
    used=sorted({vertex for face in all_faces for vertex in face})
    new_ids={vertex:index for index,vertex in enumerate(used)}
    mesh=bpy.data.meshes.new(f"{ROBE}_{label}")
    mesh.from_pydata([source.vertices[index].co for index in used],[],
                     [[new_ids[vertex] for vertex in face] for face in all_faces])
    mesh.update()
    if mesh.validate():
        raise ValueError(f"{label} 拆件生成无效网格")
    for material in source.materials:
        mesh.materials.append(material)
    obj=bpy.data.objects.new(mesh.name,mesh)
    bpy.context.collection.objects.link(obj)
    obj.matrix_world=robe.matrix_world.copy()
    loop_map=[]
    for face_index, polygon in enumerate(mesh.polygons):
        if face_index<len(source_faces):
            donor=source.polygons[source_faces[face_index]]
            polygon.material_index=donor.material_index
            polygon.use_smooth=donor.use_smooth
            loop_map.extend(list(donor.loop_indices))
        else:
            polygon.use_smooth=False
            donor=source.polygons[cuts[face_index-len(source_faces)][2]]
            polygon.material_index=donor.material_index
            loop_map.extend([None]*polygon.loop_total)
    source_normals=source.corner_normals
    target_normals=mesh.corner_normals
    mesh.normals_split_custom_set([tuple(source_normals[index].vector) if index is not None
                                  else tuple(target_normals[loop].vector)
                                  for loop,index in enumerate(loop_map)])
    for old_layer in source.uv_layers:
        uv=mesh.uv_layers.new(name=old_layer.name,do_init=False)
        by_vertex=vertex_uvs(source,old_layer)
        for index, target in enumerate(uv.data):
            src=loop_map[index]
            target.uv=old_layer.data[src].uv if src is not None else by_vertex[used[mesh.loops[index].vertex_index]]
            if src is not None and tuple(target.uv)!=tuple(old_layer.data[src].uv):
                raise ValueError(f"{label} 原衣片 UV 变化")

    groups=[obj.vertex_groups.new(name=group.name) for group in robe.vertex_groups]
    for target, previous in enumerate(used):
        for group in source.vertices[previous].groups:
            groups[group.group].add([target],group.weight,"REPLACE")
    if source.shape_keys:
        for source_key in source.shape_keys.key_blocks:
            key=obj.shape_key_add(name=source_key.name,from_mix=False)
            for target, previous in enumerate(used):
                key.data[target].co=source_key.data[previous].co
    add_deformer(obj,rig)
    topology=object_mesh_report(obj,1e-6)
    if (topology["status"]!="PASS" or topology["face_components"]!=1
            or topology["normalized"]["inward_components"]):
        raise ValueError(f"{label} 未形成独立水密衣片 {topology}")
    result={"topology":topology,"source_faces":len(source_faces),"new_internal_faces":len(cuts),
            "preserved_uv_corners":sum(index is not None for index in loop_map)*len(source.uv_layers)}
    return obj,np.asarray(used),result


def keys(mesh, active):
    if mesh.data.shape_keys:
        for key in mesh.data.shape_keys.key_blocks:
            key.value=1 if key.name==active else 0
    bpy.context.view_layer.update()


def verify_split(robe, parts, rig):
    evidence={}
    for label, angles in {"rest":[], **pose_specs()}.items():
        reset_pose(rig)
        active=f"WangChan-{label}"
        for mesh in [robe,*[part[0] for part in parts]]:
            keys(mesh,active)
        for bone,axis,degrees in angles:
            rotate_bone(rig,bone,axis,degrees)
        reference=mesh_snapshot(robe)
        okay={}
        for piece,indices,_ in parts:
            point_errors=np.linalg.norm(mesh_snapshot(piece).points-reference.points[indices],axis=1)
            maximum=float(point_errors.max(initial=0))
            if maximum>1e-6:
                raise ValueError(f"{piece.name} 的 {label} 姿态与同一外袍差 {maximum:.7f} 米")
            okay[piece.name]=maximum
        evidence[label]=okay
    for mesh in [robe,*[part[0] for part in parts]]:
        keys(mesh,None)
    reset_pose(rig)
    return evidence


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    arguments=parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    source=arguments.source.resolve()
    meshes,rig=import_asset(source)
    (robe,)= [obj for obj in meshes if obj.name==ROBE]
    if rig is None:
        raise ValueError("王蝉拆片需要当前已绑定着色原件")
    retained={mesh.name: source_layout(mesh) for mesh in meshes if mesh!=robe}
    owners,cuts,half,cell_count=partition(robe)
    grouped={label:sorted(face for face,name in owners.items() if label==name) for label in PANELS}
    pieces=[split_mesh(robe,rig,label,grouped[label],cuts[label],half) for label in PANELS]
    checks=verify_split(robe,pieces,rig)
    if retained!={mesh.name:source_layout(mesh) for mesh in meshes if mesh!=robe}:
        raise ValueError("外袍以外部件几何变化")
    original_face_count=len(robe.data.polygons)
    original_uv_corners=len(robe.data.loops)*len(robe.data.uv_layers)
    bpy.data.objects.remove(robe,do_unlink=True)
    dest=arguments.output.resolve()
    dest.mkdir(parents=True,exist_ok=True)
    select_active(rig)
    for obj in bpy.context.scene.objects:
        if obj.type=="MESH":
            obj.select_set(True)
    result=dest/"WangChan-panel-study.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(result.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(result),export_format="GLB",use_selection=True,
                              export_animations=False,export_all_influences=False)
    rows={obj.name:record for obj,_,record in pieces}
    if sum(item["source_faces"] for item in rows.values())!=original_face_count:
        raise ValueError("原始衣片面未被完整覆盖")
    if sum(item["preserved_uv_corners"] for item in rows.values())!=original_uv_corners:
        raise ValueError("原始衣片 UV 角未被完整覆盖")
    report={"source_sha256":file_sha256(source),"glb_sha256":file_sha256(result),
            "retained_part_count":len(retained),"recovered_sheet_cells":cell_count,
            "retained_uv_corners":original_uv_corners,"retained_faces":original_face_count,
            "static_and_pose_max_error_m":checks,"cloth_panels":rows,
            "scope":"验证拆件保留外观与动作输出的可行性。继承旧权重与修正，不代表连续动作或相交门禁已改进。"}
    (dest/"panel-study.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    print({name:(row["source_faces"],row["new_internal_faces"]) for name,row in rows.items()})


if __name__=="__main__":
    main()
