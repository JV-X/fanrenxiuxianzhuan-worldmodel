"""在南宫婉现有彩版上加立领、银边和镂空银饰，回读后渲染同机位。"""
import argparse
import json
import math
from pathlib import Path
import struct
import sys
from tempfile import TemporaryDirectory

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from blender_qc import file_sha256, glb_document, object_mesh_report
from blender_rig import import_asset

CHARACTER = HERE.parents[1] / "assets/production/s4_batch3_mulan/character-boards/nan-gong-wan"
BASE = CHARACTER / "texture/local-pbr-v2/material.glb"
OUTPUT = CHARACTER / "texture/local-pbr-v3-collar"
SOURCE_SHA = "a8ea93d3344030465fb25abacab458f75bdbd5d8a23e893e156eecd6e6751df6"
RENDER_VIEWS = (
    ("front", (0, -.035, 1.42), (.07, -1, .05), .53),
    ("oblique", (0, -.025, 1.425), (-.54, -1, .07), .50),
    ("reverse", (0, -.025, 1.425), (.59, -1, .07), .50),
)


def material(name, color, roughness, metal=0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    mat.use_nodes = True
    surface = mat.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (*color, 1)
    surface.inputs["Roughness"].default_value = roughness
    surface.inputs["Metallic"].default_value = metal
    return mat


def curve(points, count):
    points = np.asarray(points, dtype=float)
    samples = []
    for step in np.linspace(0, len(points)-1, count):
        segment = min(int(step), len(points)-2)
        fraction = step-segment
        a, b = points[segment:segment+2]
        entering = (b-points[max(0, segment-1)])*.5
        leaving = (points[min(segment+2, len(points)-1)]-a)*.5
        t2, t3 = fraction**2, fraction**3
        samples.append(Vector((2*t3-3*t2+1)*a + (t3-2*t2+fraction)*entering
                              + (-2*t3+3*t2)*b + (t3-t2)*leaving))
    return samples


def mesh_part(name, points, faces, mat):
    data = bpy.data.meshes.new(name)
    data.from_pydata(points, [], faces)
    topology = bmesh.new()
    topology.from_mesh(data)
    bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
    if topology.calc_volume(signed=True) < 0:
        bmesh.ops.reverse_faces(topology, faces=list(topology.faces))
    topology.to_mesh(data)
    topology.free()
    data.update()
    obj = bpy.data.objects.new(name, data)
    obj.data.materials.append(mat)
    bpy.context.collection.objects.link(obj)
    for face in data.polygons:
        face.use_smooth = len(face.vertices) == 4
    return obj


def tube(name, points, width, metal, height=None):
    sides = 8
    points = list(points)
    vertices = []
    for i, point in enumerate(points):
        tangent = (points[min(i+1,len(points)-1)]-points[max(0,i-1)]).normalized()
        cross = tangent.cross(Vector((0, -1, 0)))
        if cross.length < .01:
            cross = tangent.cross(Vector((1,0,0)))
        cross.normalize()
        normal = tangent.cross(cross)
        for j in range(sides):
            angle = math.tau*j/sides
            vertices.append(point + math.cos(angle)*width*cross + math.sin(angle)*(height or width)*normal)
    return mesh_part(name, vertices, [
        (row*sides+j, row*sides+(j+1)%sides, (row+1)*sides+(j+1)%sides, (row+1)*sides+j)
        for row in range(len(points)-1) for j in range(sides)
    ] + [tuple(reversed(range(sides))), tuple(range(len(vertices)-sides,len(vertices)))], metal)


def collar(tree, sign, silk, binding, thread):
    # 底部一直沿原衣外表，领尖抬起于颈侧，往后转入长发下方。
    inner = curve([(.037,-.160,1.176),(.043,-.168,1.231),(.049,-.155,1.281),
                   (.075,-.090,1.368),(.075,-.060,1.415),(.064,-.026,1.439),
                   (.059,.009,1.448),(.051,.037,1.426)], 68)
    outer = curve([(.046,-.160,1.176),(.070,-.170,1.232),(.082,-.156,1.285),
                   (.099,-.104,1.344),(.102,-.087,1.398),(.080,-.035,1.417),
                   (.067,.008,1.426),(.053,.038,1.408)], 68)
    sections = 12
    points = []
    for i, (top, foot) in enumerate(zip(inner, outer, strict=True)):
        for j in range(sections+1):
            blend = j/sections
            p = top.lerp(foot, blend)
            p.x *= sign
            p.y -= .0035 * math.sin(math.pi*blend)
            if p.z < 1.399:
                hit, _, _, _ = tree.ray_cast(Vector((p.x,-1,p.z)), Vector((0,1,0)),2)
                if hit is not None:
                    clearance = .0060 + .0022 * math.sin(math.pi*blend)
                    p.y = min(p.y, hit.y-clearance)
            points.append(p)
    rows = len(inner)
    row = sections+1
    layer = len(points)
    vertices = points + [p+Vector((0,.0025,0)) for p in points]
    faces = []
    for i in range(rows-1):
        for j in range(sections):
            index = i*row+j
            corners = (index,index+1,index+row+1,index+row)
            faces.append(corners)
            faces.append(tuple(k+layer for k in reversed(corners)))
    border = [*range(row),*(i*row+sections for i in range(1,rows)),
              *range(layer-2,layer-row-1,-1),*(i*row for i in range(rows-2,0,-1))]
    for a, b in zip(border, border[1:]+border[:1],strict=True):
        faces.append((a,b,b+layer,a+layer))
    side = "L" if sign<0 else "R"
    pieces = [mesh_part("StandingCollar_"+side, vertices, faces, silk)]
    for label, part in (("Inner",0),("Outer",sections)):
        rods = [points[i*row+part] + Vector((0,-.0006,0)) for i in range(rows)]
        pieces.append(tube(f"Binding_{label}_{side}", rods, .00115, binding, .00065))
    for k, start in enumerate((12, 23, 34, 46)):
        seam = []
        for i in range(19):
            t = i/18
            progress = start+t*5
            first = int(progress)
            spread = .49 + .19*math.sin(t*math.tau)
            cross = spread*sections
            column = int(cross)
            near = points[first*row+column].lerp(points[first*row+column+1],cross-column)
            far = points[(first+1)*row+column].lerp(points[(first+1)*row+column+1],cross-column)
            p = near.lerp(far,progress-first)
            p.y -= .0015
            seam.append(p)
        pieces.append(tube(f"Embroidery_{side}_{k}", seam, .00042, thread, .00036))
    return pieces


def ornament(tree, metal):
    pieces = []
    trace = ((.037,1.648),(.060,1.639),(.074,1.620),(.078,1.597),
             (.071,1.581),(.056,1.582),(.051,1.592),(.060,1.601),(.068,1.596))
    for sign in (-1,1):
        side = "L" if sign<0 else "R"
        for index, coordinates in enumerate((trace,
                ((.032,1.643),(.049,1.625),(.051,1.611),(.061,1.600),(.076,1.601),(.088,1.615)),
                ((.071,1.582),(.078,1.574),(.079,1.562),(.072,1.550)))):
            fitted = []
            for item in curve([(sign*x,0,z) for x,z in coordinates], 36):
                hit, _, _, _ = tree.ray_cast(Vector((item.x,-1,item.z)),Vector((0,1,0)),2)
                if hit is not None and (not fitted or (hit-fitted[-1]).length > .0004):
                    fitted.append(hit-Vector((0,.0020,0)))
            if len(fitted)>4:
                for _ in range(3):
                    fitted = [fitted[0],*(fitted[i-1]*.24+fitted[i]*.52+fitted[i+1]*.24
                                         for i in range(1,len(fitted)-1)),fitted[-1]]
                pieces.append(tube(f"SilverFiligree_{side}_{index}", fitted, .0012, metal, .00078))
    return pieces


def render_stage():
    scene = bpy.context.scene
    world = bpy.data.worlds.new("Neutral")
    world.use_nodes = True
    world.node_tree.nodes.get("Background").inputs[0].default_value = (.32,.32,.32,1)
    world.node_tree.nodes.get("Background").inputs[1].default_value = .42
    scene.world = world
    for tag, point, energy, size in (("Key",(1.75,-2.5,3.1),320,1.6),
            ("Fill",(-1.7,-1.64,2.1),110,1.2),("Rim",(1.2,1.82,2.26),205,1.1)):
        light = bpy.data.objects.new(tag,bpy.data.lights.new(tag,type="AREA"))
        scene.collection.objects.link(light)
        light.location = point
        light.rotation_euler = (Vector((0,0,1.35))-light.location).to_track_quat("-Z","Y").to_euler()
        light.data.energy, light.data.size = energy, size
    camera = bpy.data.objects.new("Check",bpy.data.cameras.new("Check"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = "ORTHO"
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 12
    scene.cycles.use_denoising = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.resolution_x = scene.render.resolution_y = 640
    return scene, camera


def read_glb_payload(path):
    data = path.read_bytes()
    magic, version, size, length, kind = struct.unpack_from("<4sIIII",data)
    if (magic,version,size,kind) != (b"glTF",2,len(data),0x4E4F534A):
        raise ValueError(f"{path} 不是可合入的单缓冲 GLB")
    binary_length, binary_kind = struct.unpack_from("<II",data,20+length)
    if binary_kind != 0x004E4942 or 28+length+binary_length != size:
        raise ValueError(f"{path} 二进制数据长度有误")
    return json.loads(data[20:20+length]), data[28+length:]


def attach_to_base(additions, destination):
    base, original_bytes = read_glb_payload(BASE)
    addon, addon_bytes = read_glb_payload(additions)
    if set(addon)-{"asset","scene","scenes","nodes","meshes","materials","accessors","bufferViews","buffers"}:
        raise ValueError("配件导出不符合纯几何约定")
    offsets = {key:len(base[key]) for key in ("nodes","meshes","materials","accessors","bufferViews")}
    for view in addon["bufferViews"]:
        view["byteOffset"] = view.get("byteOffset",0)+len(original_bytes)
    for accessor in addon["accessors"]:
        accessor["bufferView"] += offsets["bufferViews"]
    for mesh in addon["meshes"]:
        for primitive in mesh["primitives"]:
            primitive["attributes"] = {attribute:index+offsets["accessors"]
                                       for attribute,index in primitive["attributes"].items()}
            primitive["indices"] += offsets["accessors"]
            primitive["material"] += offsets["materials"]
    for node in addon["nodes"]:
        if node.keys()-{"mesh","name","matrix","translation","rotation","scale"}:
            raise ValueError("配件应以独立网格挂入")
        node["mesh"] += offsets["meshes"]
    for key in offsets:
        base[key].extend(addon[key])
    base["scenes"][base["scene"]]["nodes"].extend(index+offsets["nodes"]
        for index in addon["scenes"][addon["scene"]]["nodes"])
    binary = original_bytes + addon_bytes
    base["buffers"][0]["byteLength"] = len(binary)
    payload = json.dumps(base,ensure_ascii=False,separators=(",",":")).encode()
    payload += b" " * (-len(payload)%4)
    destination.write_bytes(struct.pack("<4sIIII",b"glTF",2,28+len(payload)+len(binary),len(payload),0x4E4F534A)
                            +payload+struct.pack("<II",len(binary),0x004E4942)+binary)
    merged, data = read_glb_payload(destination)
    original, _ = read_glb_payload(BASE)
    for key, offset in offsets.items():
        if merged[key][:offset] != original[key]:
            raise ValueError(f"底版原字段被改写：{key}")
    if not data.startswith(original_bytes):
        raise ValueError("底版位置、法线、UV 或原贴图数据被改写")
    return len(original_bytes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:] if "--" in sys.argv else [])
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if file_sha256(BASE) != SOURCE_SHA:
        raise ValueError("南宫婉底版指纹不符")
    [body], _ = import_asset(BASE)
    points = [body.matrix_world@vertex.co for vertex in body.data.vertices]
    tree = BVHTree.FromPolygons(points,[tuple(face.vertices) for face in body.data.polygons])
    before = object_mesh_report(body,1e-6)
    silk = material("StandCollar_DyedSilk", (.013,.036,.087), .59, .06)
    binding = material("StandCollar_Edge", (.22,.31,.39), .43, .24)
    thread = material("StandCollar_Embroidery", (.12,.21,.30), .54, .13)
    metal = material("SilverHeadFiligree", (.48,.59,.72), .29, .83)
    pieces = [part for sign in (-1,1) for part in collar(tree,sign,silk,binding,thread)]
    pieces.extend(ornament(tree,metal))
    if not any(piece.name.startswith("SilverFiligree_") for piece in pieces):
        raise ValueError("银饰未能贴合发髻")
    bpy.ops.object.select_all(action="DESELECT")
    for mesh in pieces:
        mesh.select_set(True)
    destination = output/"material.glb"
    with TemporaryDirectory() as temporary:
        additions = Path(temporary)/"collar-and-silver.glb"
        bpy.ops.export_scene.gltf(filepath=str(additions), export_format="GLB", use_selection=True,
                                  export_animations=False)
        preserved_size = attach_to_base(additions, destination)
    meshes, _ = import_asset(destination)
    document = glb_document(destination)
    verify = {mesh.name:object_mesh_report(mesh,1e-6) for mesh in meshes}
    if len(meshes) != len(pieces)+1 or any(part["status"]!="PASS" or
                part["normalized"]["inward_components"] for part in verify.values()):
        raise ValueError([(name,v["normalized"]) for name,v in verify.items() if v["status"]!="PASS"
                          or v["normalized"]["inward_components"]])
    body_key = next(name for name in verify if name.startswith("NanGongWan"))
    if verify[body_key]["source_triangles"] != before["source_triangles"]:
        raise ValueError("导出的衣身面数变化")
    body_material = next(mat for mat in document["materials"] if mat["name"]=="NanGongWan_BlueWhiteRobe")
    pbr = body_material["pbrMetallicRoughness"]
    if not ("baseColorTexture" in pbr and "metallicRoughnessTexture" in pbr and "normalTexture" in body_material):
        raise ValueError("衣身 PBR 贴图缺失")
    report = {
        "stage":"彩版立领与银饰候选，外观 A 待验",
        "source_sha256":SOURCE_SHA, "candidate_sha256":file_sha256(destination),
        "base_triangles":before["source_triangles"], "original_binary_bytes_preserved":preserved_size,
        "geometry":{name:{"triangles":v["source_triangles"],"topology":v["normalized"]} for name,v in verify.items()},
        "materials":[m["name"] for m in document["materials"]],
        "body_pbr_channels":["baseColor","metallicRoughness","normal"],
    }
    (output/"collar-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    if args.no_render:
        return
    for label, model in (("before", BASE), ("after", destination)):
        import_asset(model)
        scene, camera = render_stage()
        for name, target, look, span in RENDER_VIEWS:
            aim = Vector(target)
            direction = Vector(look).normalized()
            camera.location = aim + direction*3
            camera.rotation_euler = (-direction).to_track_quat("-Z","Y").to_euler()
            camera.data.ortho_scale = span
            scene.render.filepath = str(output/f"{label}-{name}.png")
            bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
