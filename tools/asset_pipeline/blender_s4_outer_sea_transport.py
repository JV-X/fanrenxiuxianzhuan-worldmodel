"""生成第 121 集外海传送厅和匿名落脚点。场景单位为米，主路线沿 Blender 的 -Y。"""

import hashlib
import json
import math
import random
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'assets/production/s4_batch2_xinghai/landmarks/outer-sea-transport'
HALL = 'outer-sea-transport-hall-ep121'
DAIS = 'outer-sea-transport-dais-ep121'


def pigment(name, rgb, metal=0.0, roughness=.62, emission=0., grain=False):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*rgb, 1.)
    material.use_nodes = True
    shader = material.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = (*rgb, 1.)
    shader.inputs['Metallic'].default_value = metal
    shader.inputs['Roughness'].default_value = roughness
    shader.inputs['Emission Color'].default_value = (*rgb, 1.)
    shader.inputs['Emission Strength'].default_value = emission
    if grain:
        size = 256
        rng = np.random.default_rng(121)
        y, x = np.mgrid[0:size, 0:size]
        shade = np.ones((size, size))
        for cells, weight in ((8, .06), (24, .065), (72, .055), (128, .04)):
            cloud = rng.normal(0., 1., (cells, cells))
            px, py = x * (cells / size), y * (cells / size)
            ix, iy = px.astype(int), py.astype(int)
            u, v = px - ix, py - iy
            u, v = u*u*(3.-2.*u), v*v*(3.-2.*v)
            a = cloud[iy, ix]*(1-u) + cloud[iy, (ix+1)%cells]*u
            b = cloud[(iy+1)%cells, ix]*(1-u) + cloud[(iy+1)%cells, (ix+1)%cells]*u
            shade += weight * (a*(1-v) + b*v)
        shade = np.clip(shade + rng.normal(0., .065, (size, size)), .66, 1.34)
        linear = shade[:, :, None] * np.array(rgb)[None, None, :]
        srgb = np.where(linear <= .0031308, linear * 12.92, 1.055 * linear ** (1 / 2.4) - .055)
        rgba = np.concatenate([srgb, np.ones((size, size, 1))], axis=2).astype(np.float32)
        image = bpy.data.images.new(name + ' grain', size, size, alpha=False)
        image.pixels.foreach_set(rgba.ravel())
        image.pack()
        texture = material.node_tree.nodes.new('ShaderNodeTexImage')
        texture.image = image
        material.node_tree.links.new(texture.outputs['Color'], shader.inputs['Base Color'])
    return material


def mesh(name, vertices, faces, material, smooth=False, location=(0., 0., 0.)):
    data = bpy.data.meshes.new(name + ' mesh')
    data.from_pydata(vertices, [], faces)
    data.update()
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    obj.data.materials.append(material)
    uv_layer = data.uv_layers.new(name='UVMap')
    for poly in data.polygons:
        poly.use_smooth = smooth
        for loop in poly.loop_indices:
            co = data.vertices[data.loops[loop].vertex_index].co
            if abs(poly.normal.z) > .5:
                uv = (co.x * .72, co.y * .72)
            elif abs(poly.normal.x) > .5:
                uv = (co.y * .72, co.z * .72)
            else:
                uv = (co.x * .72, co.z * .72)
            uv_layer.data[loop].uv = uv
    return obj


def box(name, center, dimensions, material, rotation=0.):
    x, y, z = (dimension * .5 for dimension in dimensions)
    ring = [(-x, -y), (x, -y), (x, y), (-x, y)]
    vertices = [(px, py, height) for height in (-z, z) for px, py in ring]
    faces = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    obj = mesh(name, vertices, faces, material, location=center)
    obj.rotation_euler.z = rotation
    return obj


def round_band(name, location, profile, material, sides=64, start=0., sweep=math.tau):
    angles = [start + sweep * i / sides for i in range(sides + 1)]
    vertices = [(radius*math.cos(a), radius*math.sin(a), z) for radius, z in profile for a in angles]
    n = sides + 1
    faces = [(i*n+j, i*n+j+1, (i+1)*n+j+1, (i+1)*n+j)
             for i in range(len(profile)-1) for j in range(sides)]
    if sweep < math.tau:
        faces.extend([tuple(i*n for i in reversed(range(len(profile)-1))),
                      tuple(i*n+sides for i in range(len(profile)-1))])
    return mesh(name, vertices, faces, material, location=location)


def ring(name, center, inner, outer, bottom, top, material, sides=64, start=0., sweep=math.tau):
    lo = max(inner, .001)
    return round_band(name, center, [(lo, bottom), (outer, bottom), (outer, top), (lo, top), (lo, bottom)],
                      material, sides, start, sweep)


def anchor(name, place):
    obj = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(obj)
    obj.location = place


def streak(name, start, end, width, material):
    start, end = Vector(start), Vector(end)
    obj = box(name, (start + end) * .5, (width, width, (end - start).length), material)
    obj.rotation_euler = (end - start).to_track_quat('Z', 'Y').to_euler()
    return obj


def station(index, center, scale, colors):
    stone, blue, steel, bronze, cyan, jade, shade = colors
    def shell(label, inner, outer, bottom, top, mat):
        return ring(label, center, inner * scale, outer * scale, bottom * scale, top * scale, mat, 48)

    shell('Station undercap', .28, 1.43, -.73, -.60, blue)
    shell('Station lower fascia', .10, 1.73, -.59, -.47, steel)
    shell('Station body', 0., 1.68, -.47, -.09, shade)
    shell('Station upper fascia', .06, 1.76, -.10, -.02, steel)
    shell('Station pale face', 0., 1.68, -.03, .015, stone)
    shell('Station blue light under lip', 1.33, 1.38, -.741, -.724, cyan)
    shell('Station blue light inside lower disc', .90, .925, -.747, -.726, cyan)
    shell('Station outer inlay', 1.49, 1.51, .014, .024, bronze)
    shell('Station inner maze edge', .48, .51, .014, .024, steel)
    shell('Station inner seal', .19, .215, .015, .032, cyan)
    for n in range(8):
        a = math.tau * n / 8
        r = scale * (1.13 if n % 2 else 1.58)
        x, y = center[:2]
        ring('Station jade stud', (x + r*math.cos(a), y + r*math.sin(a), center[2]), 0., .074*scale,
             .022, .050, jade, 4, start=a)
        for upper in (.254, .375):
            px, py = x + 1.695*scale*math.cos(a), y + 1.695*scale*math.sin(a)
            box('Station metal strap', (px, py, center[2] - upper*scale), (.092, .12, .20), steel, a)
        if n % 2:
            ring('Station face etching', center, .85*scale, .868*scale, .014, .023, bronze, 5, a, .4)
    anchor(f'StationAxis_{index:02}', (center[0], center[1], center[2] - .75*scale))


def hall(colors):
    stone, blue, steel, bronze, cyan, jade, shade = colors
    ring('Solid_HallFloor', (0, 0, 0), 0, 11.86, -.46, 0, stone, 112)
    for r in (3.2, 4.9, 7.7, 10.4, 11.24):
        ring('Floor expansion seam', (0, 0, 0), r, r+.028, .000, .013, shade, 112)
    for k in range(16):
        a = math.tau * k / 16
        p = (4.9*math.cos(a), 4.9*math.sin(a), .009)
        q = (11.23*math.cos(a), 11.23*math.sin(a), .009)
        streak('Floor radial joint', p, q, .022, shade)

    start = math.radians(108)
    sweep = math.radians(324)
    for height, inner, outside, thickness, material in (
        (.04, 11.01, 11.85, .32, steel), (.34, 11.24, 11.89, .18, blue),
        (5.66, 11.42, 12.03, .13, shade), (8.68, 10.85, 12.04, .42, blue),
        (8.51, 11.17, 12.02, .18, steel), (8.44, 11.05, 11.11, .019, bronze),
    ):
        ring('Circular cornice', (0, 0, 0), inner, outside, height, height+thickness, material, 96, start, sweep)
    ring('Solid_CircularHallWall', (0, 0, 0), 11.79, 12.22, 0., 9.18, shade, 96, start, sweep)
    for i in range(18):
        a = start + (i+.5) * sweep / 18
        ca, sa = math.cos(a), math.sin(a)
        box('Recessed radial wall panel', (ca*11.63, sa*11.63, 4.55), (.37, 3.01, 8.17), blue, a)
        box('Pillar recessed bay shadow', (ca*11.41, sa*11.41, 4.46), (.12, 2.57, 7.48), shade, a)
        for b in (-.035, .035):
            c = a + b
            box('Cool stone pilaster inset', (11.31 * math.cos(c), 11.31 * math.sin(c), 4.56),
                (.21, .24, 8.16), blue, c)
        box('Thin vertical blue guide', (ca*11.143, sa*11.143, 4.47), (.018, .053, 6.95), cyan, a)
        for z in (.49, 5.58, 8.55):
            box('Pilaster footing and cap', (ca*11.31, sa*11.31, z), (.68, 1.14, .30), blue, a)
    for radius, thickness, material in ((3.70, .44, steel), (5.5, .37, blue), (8.32, .48, steel),
                                         (10.41, .26, blue), (5.85, .024, cyan)):
        ring('Vault circular rib', (0, 0, 0), radius, radius+thickness, 8.78-thickness, 9.13, material, 96)
    ring('Centre vault ceiling', (0, 0, 0), 0, 11.94, 9.10, 9.33, shade, 104)
    ring('Central oculus collar', (0, 0, 0), 1.69, 3.46, 8.33, 8.48, blue, 80)
    ring('Central oculus edge', (0, 0, 0), 1.72, 1.78, 8.29, 8.34, cyan, 80)
    for i in range(12):
        a = math.tau*i/12
        box('Vault radial tie', (6.13*math.cos(a), 6.13*math.sin(a), 8.94), (8.54, .25, .37), blue, a)
    for x in (-3.40, 3.40):
        box('Solid_PortalJamb', (x, 11.18, 2.46), (.80, 1.32, 4.92), blue)
        box('Portal bevel trim', (x*.93, 10.46, 2.56), (.28, .42, 4.74), steel)
        box('Portal blue edge', (x*.899, 10.23, 2.56), (.026, .05, 4.39), cyan)
        box('Solid_EntranceTunnelWall', (x, 14.97, 2.52), (.54, 7.12, 5.04), shade)
    box('Portal header', (0, 11.13, 5.05), (7.41, 1.32, .55), blue)
    box('Entrance vault', (0, 14.6, 5.17), (7.3, 7.7, .35), blue)
    box('Solid_EntryFloor', (0, 14.09, -.23), (6.8, 8.28, .46), stone)
    box('Solid_EntryEnd', (0, 18.38, 1.58), (6.89, .34, 3.16), blue)
    for y in (10.54, 12.34, 14.10, 15.88, 17.66):
        box('Threshold tile seam', (0, y, .008), (6.56, .022, .018), shade)

    ring('Raised platform undercroft', (0, -.48, 0), 0, 4.10, -.16, .41, blue, 80)
    ring('Lower deck gold rim', (0, -.48, 0), 4.04, 4.15, .43, .49, bronze, 80)
    ring('Solid_DaisApproach', (0, -.48, 0), 0, 4.07, .46, 1.08, stone, 80)
    ring('Walkway outer lip', (0, -.48, 0), 3.96, 4.10, .82, .95, steel, 80)
    ring('Raised court fine circle', (0, -.48, 0), 3.66, 3.70, 1.08, 1.091, bronze, 80)
    box('Solid_HallCauseway', (0, 3.28, .50), (4.80, 3.24, 1.14), stone)
    for i in range(6):
        height = (i+1)*.18
        front = 7.40 - i*.42
        back = front-.43
        box(f'Solid_HallStep_{i:02}', (0, (front+back)*.5, height*.5), (4.66, .433, height), stone)
        box('Cyan chamfer on stair nose', (0, front+.003, height-.037), (4.25, .020, .017), cyan)
        for x in (-2.35, 2.35):
            box('Bronze corner on stair edge', (x, (front+back)*.5, height-.056), (.10, .431, .125), bronze)
    for i in range(3):
        front = 3.06 - i*.29
        height = .16*(i+1)
        box(f'Solid_DaisStep_{i:02}', (0, front-.146, 1.08+height*.5), (1.73, .296, height), steel)
        box('Fine cyan line on dais step', (0, front+.002, 1.08+height-.032), (1.55, .022, .015), cyan)
    for x in (-2.34, 2.34):
        box('Bronze causeway edging', (x, 3.29, 1.073), (.060, 3.23, .025), bronze)

    locations = [(-6.3, 2.25, 1.08, 1.23), (6.3, 2.25, 1.08, 1.23),
                 (-6.9, -4.70, 3.90, 1.08), (6.9, -4.70, 3.90, 1.08),
                 (0, -8.72, 3.64, 1.24), (-7.82, .43, 6.83, .84), (7.82, .43, 6.83, .84)]
    rng = random.Random(121)
    for i, (x, y, z, size) in enumerate(locations):
        station(i, (x, y, z), size, colors)
        ring('Station upper seal', (x, y, 7.75), .71*size, .75*size, -.060, -.039, cyan, 44)
        ring('Station upper crown', (x, y, 7.75), .31*size, .97*size, .0, .22, blue, 44)
        foot = 0.14 if z < 1.1 else .81
        streak('Station thin conducting light', (x, y, foot), (x, y, z-.78*size), .027, cyan)
        stars = [(x + dx, y + .18 + rng.uniform(-.30, .30), max(.3, z - .86 + dz))
                 for dx, dz in ((-.95, -.14), (-.42, .17), (.02, -.04), (.54, .43), (.84, .03))]
        for left, right in ((0, 1), (1, 2), (2, 3), (2, 4)):
            streak('Auxiliary constellation lines', stars[left], stars[right], .015, cyan)
        for star in stars:
            ring('Auxiliary star seeds', star, 0., .037, -.015, .018, cyan, 5)
    for angle in (189, 312):
        ring('Distant elevated gallery', (0, 0, 0), 7.15, 10.42, 1.60, 1.87, blue, 28,
             math.radians(angle), math.radians(57))
    anchor('HallStart', (0., 10.65, .025))
    anchor('HallView', (-2.45, 8.15, 2.93))
    anchor('DaisPlacement', (0., 0., 1.08))


def mountains(colors):
    stone, blue, steel, bronze, cyan, jade, shade = colors
    metal = pigment('Faded terrace stone', (.115, .173, .221), .05, .87, grain=True)
    rock = [pigment('Indigo scree %s' % num, rgb, 0., .94, grain=True) for num, rgb in enumerate((
        (.050, .078, .110), (.065, .099, .133), (.085, .128, .158), (.104, .153, .185)))]
    x = -46.
    ring('Solid_ArrivalCourt', (x, 0, 0), 0, 3.0, -.54, 0, metal, 44)
    ring('Arrival muted mantle', (x, 0, 0), 2.72, 2.77, -.012, .004, blue, 48)
    ring('Arrival ring inset', (x, 0, 0), 1.77, 1.80, 0., .009, steel, 48)
    ring('Arrival stone seam', (x, 0, 0), 1.46, 1.479, 0., .007, shade, 48)
    ring('Arrival small landing circle', (x, 0, 0), .64, .669, 0., .009, bronze, 40)
    for i in range(6):
        a = math.tau*i/6
        r = 2.58
        box('Landing paired studs', (x+r*math.cos(a), r*math.sin(a), .02), (.12, .12, .05), steel, a)
    box('Solid_ArrivalPath', (x, -4.62, -.26), (3.30, 5.82, .504), metal)
    box('Solid_ArrivalLookout', (x, -7.82, -.26), (5.22, 2.13, .505), metal)
    for i in range(8):
        box('Terrace slit seam', (x, -2.09-i*.78, -.004), (3.29, .021, .018), shade)
    for sign in (-1, 1):
        for y in (-2.6, -4.4, -6.22):
            box('Solid_TerraceRailingPost', (x+sign*1.63, y, .34), (.28, .29, .70), steel)
            box('Small arrival lamps', (x+sign*1.63, y, .59), (.13, .14, .15), cyan)
        box('Solid_TerraceRailing', (x+sign*1.63, -4.46, .43), (.23, 4.15, .12), blue)
    for i in range(6):
        box('Solid_TerraceEnd', (x-2.14+i*.85, -8.68, .32), (.88, .37, .65), steel)
    # 测试台附着在前景岩脊，后方峰线和细光柱来自原片夜景的构图信息。
    rng = random.Random(613)
    def outcrop(name, cx, cy, radius, low, high, material, seed):
        roll = random.Random(seed)
        n = 12
        angles = [math.tau*(i+roll.uniform(-.23, .23))/n for i in range(n)]
        vertices = []
        for tier, z in enumerate((low, low+(high-low)*.29, low+(high-low)*.56, low+(high-low)*.76, high)):
            drift = (roll.uniform(-.20,.20)*tier, roll.uniform(-.20,.20)*tier)
            scale = (1.36, 1.17, .95, .71, .30)[tier]
            for a in angles:
                r = radius * scale * roll.uniform(.80, 1.24)
                vertices.append((cx+r*math.cos(a)+drift[0], cy+r*math.sin(a)+drift[1], z+roll.uniform(-radius*.33, radius*.26)))
        faces = [tuple(reversed(range(n)))]
        for tier in range(4):
            for i in range(n):
                j = (i+1)%n
                a, b, c, d = tier*n+i, tier*n+j, (tier+1)*n+j, (tier+1)*n+i
                faces.extend(((a, b, c), (a, c, d)))
        faces.append(tuple(range(n*4, n*5)))
        mesh(name, vertices, faces, material)
    outcrop('Near gray ridge', x, -3.4, 6.3, -17., -2.30, rock[2], 4)
    for idx in range(63):
        band = idx % 3
        cy = rng.uniform(-29., -12.) - 24.*band
        cx = x + rng.uniform(-36., 36.)
        radius = rng.uniform(2.2, 6.2) * (1. + band*.20)
        high = rng.uniform(-11., 9. + 6.*band)
        outcrop(f'Mountain ridge tier {band}', cx, cy, radius, -29. - band*4, high, rock[band], idx+17)
    for index, (ox, oy, height, span) in enumerate(((-13., -27., 5., 20.), (6.7, -33., 9., 30.),
                                                    (20., -49., 16., 23.), (-24., -42., 11., 21.))):
        outcrop('Mountain ridge under light', x+ox, oy, 4.5, -26., height, rock[3], index+188)
        ring('Night horizon column', (x+ox, oy, height), 0, .155 if index == 1 else .072,
             -.16, span, cyan, 8)
    box('Distant water and low cloud line', (x, -52, -19), (123, 118, .26), rock[0])
    anchor('ArrivalLanding', (x, -.09, .025))
    anchor('ArrivalExit', (x, -7.72, .025))
    anchor('ArrivalView', (x+2.42, 2.13, 2.43))


def merge_surfaces():
    groups = {}
    for obj in tuple(bpy.context.scene.objects):
        if obj.type == 'MESH' and not obj.name.startswith('Solid_'):
            region = 'Landing' if (obj.location.x < -20 or obj.name.startswith(('Mountain', 'Near gray', 'Distant water'))) else 'Hall'
            key = (region, obj.data.materials[0].name)
            groups.setdefault(key, []).append(obj)
    for (region, material), objects in groups.items():
        bpy.ops.object.select_all(action='DESELECT')
        for obj in objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[0]
        bpy.ops.object.join()
        objects[0].name = region + ' finish - ' + material
    bpy.ops.object.select_all(action='DESELECT')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_manifest():
    catalog = ROOT / 'assets/catalog/ep001_202'
    entry = next(item for item in json.loads((catalog / 'tables/landmarks.json').read_text())
                 if item['asset_id'] == HALL)
    def record(row):
        return {'file': Path(row['file']).name, 'sha256': row['sha256'], 'timecode': row['timecode']}
    props = ROOT / 'assets/production/s4_common_kit/props' / DAIS
    dais = json.loads((props / 'asset_report.json').read_text())
    levels = [{'file': row['file'], 'sha256': row['sha256'], 'triangles': row['triangles']} for row in dais['lods']]
    for row in levels:
        if sha(props / row['file']) != row['sha256']:
            raise ValueError(f"既有阵台素材指纹不符：{row['file']}")
    artifact = OUTPUT / (HALL + '.glb')
    report = {'asset_id': HALL, 'file': artifact.name, 'sha256': sha(artifact), 'dais_asset_id': DAIS,
              'dais_lods': levels, 'references': [record(row) for row in entry['evidence_layers']['原片实证']['frames']],
              'holdout': [record(row) for row in entry['holdout']['frames']],
              'reviewed_additional_episode_seconds': [755, 872, 884, 950, 955],
              'observed': '圆厅高墙、竖直蓝光、轴线阶梯、主阵及错层圆盘。传送后出现夜间峰峦和多道光柱。',
              'procedural_scope': '入口连接走廊、圆厅完整尺寸、阶数、各平台间距以及匿名落脚台和出阵步道为自由视角补全。',
              'destination_confirmed': False}
    (OUTPUT / 'manifest.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    colors = [pigment('Rough blue-gray granite', (.091,.142,.192), .05, .79, grain=True),
              pigment('Blue dressed stone', (.038,.090,.136), .18,.62,grain=True),
              pigment('Cool brushed metal', (.092,.162,.205), .56, .40),
              pigment('Tarnished bronze seal', (.201,.169,.092), .63,.43),
              pigment('Cold blue charged inlay', (.052,.49,.82), .07,.32, emission=2.0),
              pigment('Jade inlays', (.048,.48,.23), .27,.33, emission=.75),
              pigment('Dark-blue seams', (.020,.046,.064), .10,.71)]
    hall(colors)
    mountains(colors)
    merge_surfaces()
    bpy.ops.wm.save_as_mainfile(filepath=str(OUTPUT / 'outer-sea-transport.blend'))
    bpy.ops.export_scene.gltf(filepath=str(OUTPUT / f'{HALL}.glb'), export_format='GLB', export_yup=True,
                              export_cameras=False, export_lights=False, export_extras=False)
    write_manifest()


if __name__ == '__main__':
    main()
