"""生成松桃山谷—越国城镇的独立美术覆盖层。使用合体场世界坐标，不生成碰撞。"""

import argparse
import hashlib
import json
import math
import random
import struct
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_s4_landmarks import BENCHMARKS, PALETTE, MeshBatch

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / 'assets/production/s4_common_kit/landmark-kit'
OUTPUT = ROOT / 'assets/production/s4_common_kit/landmark-transition-tiannan'
TILES = {'pine-valley': 0, 'yue-town': 76}
ART = 'tiannan-pine-yue-edge.glb'
LIP_OFFSET = .009
# 左右进场道中心 x=0/76，横向主路中心 z=43；米数来自合体场构建器。
ROAD_Z = 43
BOX = (-26, 102, -25, 49)
LIFT = .014
STEP = .5
SOIL = (.22, .25, .22)
ROAD = (.34, .31, .24)
# 决策以合体场已有松绿、土棕、青灰石和旧道路肩为准。
MOSS = np.array(PALETTE['moss'][0])
EARTH = np.array(PALETTE['earth'][0])


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_hashes():
    paths = {name: KIT / f'{name}.glb' for name in TILES}
    paths.update({name: BENCHMARKS / name / 'lods/LOD2.glb' for name in ('Pine', 'RidgeRock')})
    return {name: digest(path) for name, path in paths.items()}


def blender_point(x, z, h):
    return (-x, -z, h)


def load_glb(path):
    before = set(bpy.context.scene.objects)
    bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
    return set(bpy.context.scene.objects) - before


def terrain_models():
    surfaces = {}
    for name, offset in TILES.items():
        objects = load_glb(KIT / f'{name}.glb')
        for obj in objects:
            if obj.parent not in objects:
                obj.location.x -= offset
        bpy.context.view_layer.update()
        terrain = next(obj for obj in objects if obj.name.split('.')[0] == 'Solid_Terrain')
        positions = [terrain.matrix_world @ vertex.co for vertex in terrain.data.vertices]
        faces = [tuple(poly.vertices) for poly in terrain.data.polygons]
        surfaces[name] = BVHTree.FromPolygons(positions, faces)
    return surfaces


def tile_height(surface, x, z):
    hit, _, _, _ = surface.ray_cast(Vector(blender_point(x, z, 5)), Vector((0, 0, -1)), 9)
    if hit is None:
        raise ValueError(f'旧地表取样失败：{x=:.4f}, {z=:.4f}')
    return hit.z


def height(surfaces, support, x, z):
    if support in TILES:
        # 射线向地块内侧偏一丝，避免恰好打中共享顶点外缘时被 BVH 舍入。
        center = TILES[support]
        x = min(center + 31.99998, max(center - 31.99998, x))
        z = min(31.99998, max(-31.99998, z))
        return tile_height(surfaces[support], x, z)
    return {'fill': -.15, 'road': -.01, 'entrance': -.02}[support]


def support_name(x, z):
    if 40 < z < 46:
        return 'road'
    entrance = min(abs(x), abs(x - 76))
    if 32 < z < 40 and entrance < 2.20:
        return 'entrance'
    if z < 32:
        if x < 32:
            return 'pine-valley'
        if x > 44:
            return 'yue-town'
    return 'fill'


def smooth(low, high, values):
    t = np.clip((values - low) / (high - low), 0, 1)
    return t*t*(3-2*t)


def opacity(x, z):
    noise = .45*np.sin(.47*x+.29*z) + .28*np.sin(.92*x-.71*z) + .24*np.cos(1.28*x+.77*z)
    lateral = (1 - smooth(5.0, 13.6, abs(x-37.6) + 1.6*noise)) * (1-smooth(30, 36, z))
    apron = 1 - smooth(4.2, 11.0, abs(z-35.7) + 2.1*noise)
    roadside = 1 - smooth(1.5, 4.0, abs(z-42.1) + .95*noise)
    long_fade = smooth(-26., -14., x) * (1-smooth(88., 102., x)) * smooth(-25., -13., z)
    perpendicular = np.minimum(np.abs(x), np.abs(x-76))
    spur = 1 - smooth(2.55, 4.15, perpendicular)
    spur_use = (1 - smooth(37.5, 41.3, z)) * smooth(21.5, 24.5, z)
    road = smooth(1.8, 3.5, abs(z-ROAD_Z))
    return np.maximum(lateral, np.maximum(apron*.92, roadside*.78))*long_fade*road*(1 - spur*spur_use)


def palette_texture():
    min_x, max_x, min_z, max_z = BOX
    width, depth = 1024, 592
    x, z = np.meshgrid(np.linspace(min_x,max_x,width),np.linspace(min_z,max_z,depth))
    cover = opacity(x,z)
    macro = .46*np.sin(.48*x+.53*z) + .34*np.cos(.25*x-.77*z) + .2*np.sin(1.34*x+.9*z)
    rng = np.random.default_rng(391)
    fine = rng.normal(0, .038, x.shape)
    mossness = 1 - smooth(17., 81., x + 14.*macro)
    ground = MOSS*mossness[..., None] + EARTH*(1-mossness[..., None])
    verge = smooth(1.5, 5.5, abs(z-ROAD_Z) + .78*macro)
    blend = ground*verge[..., None] + np.array(ROAD)*(1-verge[..., None])
    color = np.clip(blend * (1+.10*macro[..., None]+fine[..., None]), .0,1.)
    pixels = np.concatenate([color, cover[..., None]], axis=2).astype(np.float32)
    image = bpy.data.images.new('Tiannan roadside moss and earth', width, depth, alpha=True)
    image.pixels.foreach_set(pixels.ravel())
    image.pack()
    material = bpy.data.materials.new('Tiannan roadside earth blend')
    material.use_nodes = True
    material.surface_render_method = 'DITHERED'
    mat = material.node_tree.nodes.get('Principled BSDF')
    mat.inputs['Roughness'].default_value = .92
    image_node = material.node_tree.nodes.new('ShaderNodeTexImage')
    image_node.image = image
    material.node_tree.links.new(image_node.outputs['Color'], mat.inputs['Base Color'])
    material.node_tree.links.new(image_node.outputs['Alpha'], mat.inputs['Alpha'])
    return material


def new_mesh(label, vertices, faces, material):
    mesh = bpy.data.meshes.new(label)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(label, mesh)
    bpy.context.collection.objects.link(obj)
    mesh.materials.append(material)
    return obj


def add_patches(surfaces):
    material = palette_texture()
    min_x, max_x, min_z, max_z = BOX
    x_cuts = (min_x, -2.2, 2.2, 32., 44., 73.8, 78.2, max_x)
    z_cuts = (min_z, 23., 32., 40., 46., max_z)
    top = MeshBatch('Tiannan color and soil overlay')
    samples = []
    for west, east in zip(x_cuts, x_cuts[1:]):
        for south, north in zip(z_cuts,z_cuts[1:]):
            region = support_name((west+east)*.5, (north+south)*.5)
            coords_x, coords_z = (np.linspace(a,b, int(math.ceil((b-a)/STEP))+1) for a,b in ((west,east),(south,north)))
            columns = len(coords_x)
            z, x = np.meshgrid(coords_z, coords_x, indexing='ij')
            visible = opacity(x,z) > .001
            indices = {}
            vertices, faces = [], []
            for row in range(len(coords_z)-1):
                for col in range(columns-1):
                    if not visible[row:row+2,col:col+2].any():
                        continue
                    corners = [(row,col),(row,col+1),(row+1,col+1),(row+1,col)]
                    for item in corners:
                        if item not in indices:
                            xp, zp = float(x[item]), float(z[item])
                            indices[item] = len(vertices)
                            vertices.append(blender_point(xp,zp,height(surfaces,region,xp,zp)+LIFT))
                    a,b,c,d = (indices[item] for item in corners)
                    faces.extend(((a,b,c),(a,c,d)))
                    for tri in ((a,b,c),(a,c,d)):
                        pos = sum((Vector(vertices[index]) for index in tri), Vector()) / 3
                        if opacity(-pos.x, -pos.y) > .025:
                            expected = height(surfaces, region, -pos.x, -pos.y)
                            samples.append(abs(pos.z-expected))
            top.add(vertices,faces)
    overlay = new_mesh(top.name, top.vertices, top.faces, material)
    apply_uv(overlay)
    return overlay, samples


def apply_uv(obj):
    min_x, max_x, min_z, max_z = BOX
    uv = obj.data.uv_layers.new()
    for loop in obj.data.loops:
        x,y,_ = obj.data.vertices[loop.vertex_index].co
        uv.uv[loop.index].vector = ((-x-min_x)/(max_x-min_x),(-y-min_z)/(max_z-min_z))


def tint_old_exposed_edges(surfaces, material):
    # 旧台底与填土顶之间保留了 15 厘米。沿原立面贴一层薄土色，避免露出整根黑线。
    lip = MeshBatch('Tiannan soil tint on old relative level')
    min_x, max_x, min_z, _ = BOX
    bands = (('pine-valley', [(x,32) for x in np.linspace(min_x,32,117)], (0., LIP_OFFSET)),
             ('yue-town', [(x,32) for x in np.linspace(44,max_x,117)], (0., LIP_OFFSET)),
             ('pine-valley', [(32,z) for z in np.linspace(min_z,32,115)], (LIP_OFFSET, 0.)),
             ('yue-town', [(44,z) for z in np.linspace(min_z,32,115)], (-LIP_OFFSET, 0.)))
    for name, points, (dx,dz) in bands:
        for (x,z), (nx,nz) in zip(points,points[1:]):
            if min(abs(x),abs(x-76),abs(nx),abs(nx-76)) < 2.21 or max(opacity(x,z),opacity(nx,nz)) < .001:
                continue
            h = height(surfaces,name,x,z)
            nh = height(surfaces,name,nx,nz)
            corners = [blender_point(x+dx,z+dz,-.15), blender_point(nx+dx,nz+dz,-.15),
                       blender_point(nx+dx,nz+dz,nh+LIFT), blender_point(x+dx,z+dz,h+LIFT)]
            lip.add(corners, [(0,1,2),(0,2,3)])
    face_material = material.copy()
    face_material.name = 'Tiannan shaded soil face'
    surface = face_material.node_tree.nodes.get('Principled BSDF')
    image = surface.inputs['Base Color'].links[0].from_socket
    face_material.node_tree.links.new(image, surface.inputs['Emission Color'])
    surface.inputs['Emission Strength'].default_value = .17
    model = new_mesh(lip.name, lip.vertices, lip.faces, face_material)
    model.data.normals_split_custom_set_from_vertices([(0.,0.,1.)]*len(model.data.vertices))
    for face in model.data.polygons:
        face.use_smooth = True
    apply_uv(model)
    return model


def flat_material(name, rgb):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.diffuse_color = (*rgb,1.)
    shader = material.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*rgb,1.)
    shader.inputs['Roughness'].default_value = .88
    return material


def base_box(name, x_limits, z_limits, top, mat):
    a,b=x_limits
    c,d=z_limits
    bpy.ops.mesh.primitive_cube_add(location=blender_point((a+b)/2,(c+d)/2,top-.30))
    node=bpy.context.object
    node.name=name
    node.dimensions=(b-a,d-c,.60)
    node.data.materials.append(mat)
    return node


def original_connectors():
    soil = flat_material('Original link soil', SOIL)
    road = flat_material('Original travel surface', ROAD)
    return [base_box('Original North ground margin', (-32.,108.), (32.,54.), -.15, soil),
            base_box('Original link pine to town', (32.,44.), (-32.,32.), -.15, soil),
            base_box('Original row road', (-32.,108.), (40.,46.), -.01, road),
            *(base_box('Original entrance', (x-2.20,x+2.20),(31.96,43.04),-.02,road) for x in TILES.values())]


def simplify_source(name, ratio):
    path = BENCHMARKS / name / 'lods/LOD2.glb'
    objects = load_glb(path)
    sources = []
    for obj in sorted(objects, key=lambda node: node.name):
        if obj.type != 'MESH':
            continue
        decimate = obj.modifiers.new('Minimum distant silhouette', 'DECIMATE')
        decimate.ratio = ratio
        bpy.context.view_layer.update()
        data = bpy.data.meshes.new_from_object(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()))
        data.transform(obj.matrix_world)
        sources.append(data)
    for obj in objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    return sources


def make_vegetation(surfaces):
    rng = random.Random(31603)
    pines = simplify_source('Pine', .21)
    rocks = simplify_source('RidgeRock', .085)
    collection = []
    positions = []
    # 松原侧用相互错开的树团，进城前改为矮针叶、露岩和土坡边草。
    trees = ((-18,35,.52),(-14,33,.60),(-9,36,.35),(7,34,.51),(10,36,.67),(18,32.6,.74),
             (23,36,.51),(29,34,.66),(34.4,36,.49),(39,30,.67),(37.5,22,.55),(34,12.7,.52),
             (40.5,10,.40),(31.5,-3,.58),(37.5,-5.5,.52),(34,-14,.56),(42,-17,.38),
             (47,34,.52),(53,35,.40),(59,33,.34),(68,35,.28),(84,34.4,.31))
    def place(label, models, x, z, scale, ratio):
        foot = height(surfaces, support_name(x,z), x, z)
        yaw = rng.uniform(-math.pi, math.pi)
        tag = f'{label}_{len(positions):02}'
        for data in models:
            obj = bpy.data.objects.new(tag, data)
            bpy.context.collection.objects.link(obj)
            obj.location = blender_point(x, z, foot - .037)
            obj.rotation_euler.z = yaw
            obj.scale = (scale, scale, scale * ratio)
            collection.append(obj)
        positions.append({'kind':label, 'x':x, 'z':z})

    for x, z, scale in trees:
        place('EdgePine', pines, x, z, scale * .78, rng.uniform(.92, 1.38))

    grass = [MeshBatch(f'Verge grass shade {n}') for n in range(3)]
    def tuft(x, z, count, spread, tall):
        for _ in range(count):
            px, pz = x + rng.uniform(-spread, spread), z + rng.uniform(-spread, spread)
            if abs(pz - ROAD_Z) < 3.0 or min(abs(px), abs(px-76)) < 2.8:
                continue
            base = height(surfaces, support_name(px,pz), px, pz)
            angle = rng.uniform(0, math.tau)
            w = rng.uniform(.015, .046)
            cx, cy, c = blender_point(px, pz, base + .013)
            tx, ty = w*math.cos(angle), w*math.sin(angle)
            vx, vy = .05 * math.sin(angle), .07 * math.cos(angle)
            grass[rng.randrange(3)].add([(cx-tx,cy-ty,c),(cx+tx,cy+ty,c),
                                       (cx+vx,cy+vy,c + rng.uniform(.045,tall))], [(0,1,2)])

    for _ in range(980):
        x, z = rng.uniform(-23.,96.), rng.uniform(-20.,48.)
        if opacity(x,z) < .56 or abs(z-ROAD_Z) < 3.35 or min(abs(x),abs(x-76)) < 3.1:
            continue
        tuft(x, z, rng.randint(3,6), .19, .235)
        if rng.random() > .94:
            place('VergeRock', rocks, x, z, rng.uniform(.14,.37), .68)
    for x, z in ((48.2,32),(51.1,32),(53.9,32),(58.2,32),(70.1,32),(81.2,32),(84,32),
                 (44,25.9),(44,21.0),(44,18.4),(44,12.4),(44,9.8),(44,-5.0),
                 (32,23.3),(32,18.1),(32,7.1),(32,1.8),(31.8,-8.2),(28.1,32),(15.6,32),(6.2,32),(-9.1,32)):
        hue = rng.uniform(.23,.48)
        for side in (-1,1):
            tuft(x + side*.23, z + side*.24, 11, hue, .34)
        if rng.random() > .63:
            place('VergeRock', rocks, x+.28, z+.33, rng.uniform(.16,.31), .69)
    groundcover_bands = (
        ('north', 32, (11,13.8,27,29.5,44.2,48.6,50.0,55.2,56.1,61.1,65.6,69.4,81.5,84.4)),
        ('lateral', 44, (9.7,13.3,16.8,20.2,22.3,26.0,27.6,31.9)),
        ('lateral', 32, (5.2,9.0,14.5,18.6,20.2,22.5,27.8,31.8)),
    )
    for kind, fixed, edges in groundcover_bands:
        for start, finish in zip(edges[::2], edges[1::2], strict=True):
            for value in np.arange(start, finish, .29):
                offset = .12 + .27*math.sin(value*1.41) + .14*math.sin(value*2.67)
                x, z = (float(value), fixed + offset) if kind == 'north' else (fixed + offset, float(value))
                tuft(x, z, rng.randint(10,16), .26, .36)
                if rng.random() > .69:
                    tuft(x+.43, z+.35, 7, .31, .25)
    for batch, rgb in zip(grass, ((.138,.185,.062),(.191,.226,.080),(.219,.244,.095)), strict=True):
        material = flat_material(batch.name, rgb)
        material.use_backface_culling = False
        collection.append(new_mesh(batch.name,batch.vertices,batch.faces,material))
    return collection, positions


def probe_seams(surfaces):
    vertices = []
    for name,x in TILES.items():
        heights = [height(surfaces,name,px,32) for px in np.linspace(x-30,x+30,13)]
        vertices.append({'ground':name,'north_min_m':min(heights),'north_max_m':max(heights),
                         'entrance_tile_m':height(surfaces,name,x,32.), 'entrance_link_m':-.02})
    z = np.linspace(-20,29,19)
    pine = [height(surfaces,'pine-valley',32,position) for position in z]
    yue = [height(surfaces,'yue-town',44,position) for position in z]
    north = max(max(abs(a) for a in values) for values in (pine,yue))
    assert north < .00002, north
    return vertices, north


def route_overlap():
    road_x, road_z = np.meshgrid(np.linspace(-25,101,290), np.linspace(41.23,44.77,31))
    points = [(road_x,road_z)]
    for center in TILES.values():
        points.append(np.meshgrid(np.linspace(center-2.18,center+2.18,31),np.linspace(22.9,36.,101)))
    return sum(np.count_nonzero(opacity(x,z) > .01) for x,z in points)


def export(objects):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objects:
        obj.select_set(True)
    path = OUTPUT / ART
    bpy.ops.export_scene.gltf(filepath=str(path),export_format='GLB',use_selection=True,
                              export_cameras=False,export_lights=False,export_yup=True)
    data = path.read_bytes()
    length = struct.unpack_from('<I',data,12)[0]
    gltf = json.loads(data[20:20+length])
    visual_node_names = ('Tiannan color and soil overlay', 'Tiannan soil tint on old relative level',
                         'Verge grass shade ', 'VergeRock_', 'EdgePine_')
    assert all(node['name'].startswith(visual_node_names) and 'mesh' in node for node in gltf['nodes'])
    overlay = next(item for item in gltf['materials'] if item['name'] == 'Tiannan roadside earth blend')
    assert overlay.get('alphaMode') == 'BLEND', '地表连续淡出未导出'
    unique = sum(gltf['accessors'][p['indices']]['count']//3 for mesh in gltf['meshes'] for p in mesh['primitives'])
    submitted = sum(gltf['accessors'][p['indices']]['count']//3 for node in gltf['nodes'] if 'mesh' in node
                    for p in gltf['meshes'][node['mesh']]['primitives'])
    return {'glb_sha256':digest(path),'glb_bytes':len(data),'unique_triangles':unique,'instance_triangles':submitted,
            'glb_nodes':len(gltf['nodes']),'render_nodes':visual_node_names}


def preview(objects):
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = 10
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 3
    scene.render.resolution_x, scene.render.resolution_y = 792,516
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.world = bpy.data.worlds.new('Fixed sky bounce')
    scene.world.use_nodes = True
    bg = scene.world.node_tree.nodes.get('Background')
    bg.inputs['Color'].default_value = (.47,.57,.72,1.)
    bg.inputs['Strength'].default_value = .44
    scene.view_settings.view_transform = 'AgX'
    sun = bpy.data.lights.new('Fixed late afternoon sun','SUN')
    sun.energy = 2.0
    sun.angle = .12
    light = bpy.data.objects.new(sun.name,sun)
    bpy.context.collection.objects.link(light)
    light.rotation_euler = (.5,-.58,-.38)
    camera = bpy.data.cameras.new('Fixed comparison camera')
    camera.lens = 34
    cam = bpy.data.objects.new(camera.name,camera)
    bpy.context.collection.objects.link(cam)
    scene.camera = cam
    for label, eye, target, lens in (('overview',(40,72,40),(39,22,-1),39),
                                     ('walk',(32.5,44.5,1.72),(48,31,1.22),27)):
        cam.location = blender_point(*eye)
        cam.rotation_euler = (Vector(blender_point(*target))-cam.location).to_track_quat('-Z','Y').to_euler()
        camera.lens = lens
        for version, hidden in (('before', True), ('after', False)):
            for obj in objects:
                obj.hide_render = hidden
            scene.render.filepath = str(OUTPUT / f'{label}-{version}.png')
            bpy.ops.render.render(write_still=True)


def main():
    args = argparse.ArgumentParser()
    args.add_argument('--render',action='store_true')
    opts = args.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    raw = source_hashes()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    surfaces = terrain_models()
    original_connectors()
    patch, samples = add_patches(surfaces)
    foliage, points = make_vegetation(surfaces)
    lip = tint_old_exposed_edges(surfaces, patch.data.materials[0])
    objects = [patch,lip,*foliage]
    seams, lateral = probe_seams(surfaces)
    route_samples = route_overlap()
    assert route_samples==0, f'旧行走中线出现覆盖：{route_samples} 个点'
    high_gap = max(samples)
    assert high_gap <= .035, f'表现地表和旧碰撞高度差 {high_gap:.4f} 米'
    assert all(abs(c['entrance_tile_m']-c['entrance_link_m'])<=.03 for c in seams)
    unchanged = raw == source_hashes()
    assert unchanged, '地貌或母素材指纹在生成中发生变化'
    report = {'asset':ART,'origin_unity_m':[0,0,0], 'bounds_xz_m':BOX,'input_sha256':raw,
              'source_terrain_sha256_unchanged':unchanged,
              'route_overlay_samples':int(route_samples),'maximum_visual_gap_m':high_gap,
              'sampled_visible_triangles':len(samples), 'vertical_edge_art_offset_m':LIP_OFFSET, 'lateral_terrain_edge_error_m':lateral,
              'seam_heights':seams, 'trees':sum(row['kind']=='EdgePine' for row in points),
              'rocks':sum(row['kind']=='VergeRock' for row in points),'visual_only':True,
              'verification':'Blender CPU；Unity 合体回归待集成验证',**export(objects)}
    (OUTPUT/'manifest.json').write_text(json.dumps(report,indent=2,ensure_ascii=False)+'\n')
    print('天南林缘样板：', json.dumps(report,ensure_ascii=False))
    if opts.render:
        preview(objects)


if __name__=='__main__':
    main()
