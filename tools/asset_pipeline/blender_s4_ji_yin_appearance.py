"""在极阴已验动作绑定件上制作短须束和带搭接边的肩鳞。"""

import argparse
import json
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, load_glb, object_mesh_report
from blender_rig import mesh_snapshot
from blender_s4_ji_yin_material import linear, srgb
from blender_s4_ji_yin_rig import bind, inspect_poses, weights
from blender_s4_ji_yin_whitebox import FRONT_PAULDRON, polygon_feather
from blender_s4_qu_hun_material import make_material, save_image
from blender_s4_qu_hun_rig import smooth
from blender_s4_zi_ling_rig import rest_drift, rest_geometry


def surface_tree(body):
    points = [body.matrix_world @ vertex.co for vertex in body.data.vertices]
    body.data.calc_loop_triangles()
    faces = [tuple(triangle.vertices) for triangle in body.data.loop_triangles]
    return BVHTree.FromPolygons(points, faces, all_triangles=True)


def detail_material(output, label, dark, light, metal, fibers):
    u, v = np.meshgrid(np.linspace(0, 1, 256), np.linspace(0, 1, 256))
    bundle = np.sin(2*np.pi*(fibers*u + .22*np.sin(12*v))) * .5 + .5
    thin = np.cos(2*np.pi*(2.14*fibers*u - .25*np.cos(21*v))) * .5 + .5
    lip = smooth(.66, .93, v)
    shade = np.clip(.22 + .30*bundle + .095*thin + .23*lip, 0, 1)
    color = linear(dark)*(1-shade[..., None]) + linear(light)*shade[..., None]
    normal = np.stack((.5 + .085*(bundle-.5), .5 + .07*(thin-.5), np.ones_like(u)), axis=2)
    packed = np.stack((np.ones_like(u), .64-.09*metal-.11*lip+.06*bundle,
                       .08*metal+.38*metal*lip+np.zeros_like(u)), axis=2)
    material = make_material(
        save_image(output, label+"-basecolor", srgb(color), False),
        save_image(output, label+"-normal", normal, True),
        save_image(output, label+"-metallic-roughness", packed, True),
    )
    material.name = label
    return material


class Patch:
    def __init__(self):
        self.points = []
        self.faces = []
        self.uvs = []

    def row_shell(self, outside, inside, uv, reverse):
        """添加带回边的羽片，两面与四周闭合。"""
        rows, cols, _ = outside.shape
        count = rows*cols
        start = len(self.points)
        self.points.extend(np.concatenate((outside.reshape(-1, 3), inside.reshape(-1, 3))))
        self.uvs.extend(np.concatenate((uv, uv)))
        faces = []
        for row in range(rows-1):
            for col in range(cols-1):
                first = row*cols+col
                front = (first, first+1, first+1+cols, first+cols)
                faces.extend((front, tuple(index+count for index in reversed(front))))
        edge = list(range(cols))
        edge.extend((row+1)*cols-1 for row in range(1, rows))
        edge.extend(range(count-2, count-cols-1, -1))
        edge.extend(row*cols for row in range(rows-2, 0, -1))
        faces.extend((right, left, left+count, right+count) for left, right in zip(edge, edge[1:]+edge[:1]))
        self.faces.extend(tuple(start+index for index in (reversed(face) if reverse else face)) for face in faces)

    def bundle(self, center, radii):
        """添加从根部至分离末端的闭合须束。"""
        rings, sectors = len(center), 8
        angles = np.linspace(0, 2*np.pi, sectors, endpoint=False)
        start = len(self.points)
        for ring, (point, (rx, ry)) in enumerate(zip(center, radii, strict=True)):
            for col, angle in enumerate(angles):
                self.points.append(point + (rx*np.cos(angle), ry*np.sin(angle), 0))
                self.uvs.append((col/sectors, ring/(rings-1)))
        for row in range(rings-1):
            for col in range(sectors):
                first = row*sectors
                adjacent = (col+1) % sectors
                self.faces.append((start+first+col, start+first+sectors+col,
                                   start+first+sectors+adjacent, start+first+adjacent))
        self.faces.append(tuple(start+col for col in range(sectors)))
        self.faces.append(tuple(start+(rings-1)*sectors+col for col in reversed(range(sectors))))

    def build(self, name, material):
        data = bpy.data.meshes.new(name)
        data.from_pydata(self.points, [], self.faces)
        data.update()
        obj = bpy.data.objects.new(name, data)
        bpy.context.collection.objects.link(obj)
        obj.data.materials.append(material)
        uv = data.uv_layers.new(name="UVMap")
        for face in data.polygons:
            face.use_smooth = True
            for index in face.loop_indices:
                uv.data[index].uv = self.uvs[data.loops[index].vertex_index]
        return obj


def make_beard(body, output):
    # 将旧须根藏在新束后方，收窄原来的整片尖端。
    source = surface_tree(body)
    matrix, inverse = body.matrix_world, body.matrix_world.inverted()
    for vertex in body.data.vertices:
        point = matrix @ vertex.co
        x, y, z = point
        mask = (1-smooth(.017, .025, abs(x))) * (1-smooth(-.125, -.105, y))
        mask *= smooth(1.523, 1.536, z) * (1-smooth(1.564, 1.599, z))
        point.x *= 1-.32*mask
        point.y += .010*mask
        vertex.co = inverse @ point
    body.data.update()

    patch = Patch()
    up = np.linspace(0, 1, 14)
    strands = (
        (-.016, -.024, 1.556, .0031), (-.013, -.018, 1.543, .0034),
        (-.009, -.014, 1.538, .0036), (-.005, -.006, 1.532, .0039),
        (-.001, .001, 1.528, .0041), (.004, .006, 1.534, .0038),
        (.009, .014, 1.540, .0037), (.013, .021, 1.547, .0032),
        (.017, .024, 1.554, .0029),
    )
    for row, (root_x, tip_x, tip_z, width) in enumerate(strands):
        root_z = 1.598 - .45*abs(root_x) + .0025*np.sin(1.8*row)
        x = root_x + (tip_x-root_x)*up + .0036*np.sin(np.pi*up + .3*row)*up
        z = root_z + (tip_z+.004-root_z)*up
        front = []
        for t, px, pz in zip(up, x, z, strict=True):
            hit, _, _, _ = source.ray_cast(Vector((px, -.42, pz)), Vector((0, 1, 0)), .35)
            profile = -.142 - .013*np.sin(2.2*t)
            front.append(min(hit.y if hit is not None else profile, profile))
        front = np.asarray(front)
        for _ in range(3):
            front[1:-1] = .25*front[:-2] + .5*front[1:-1] + .25*front[2:]
        y = front + .0055*(1-up)**2 - .006*np.sin(2.15*up) - .0016*np.sin(row)
        taper = (.06+.94*np.sin(np.pi*up)**.54) * (1-.16*up)
        patch.bundle(np.column_stack((x, y, z)), np.column_stack((width*taper, .65*width*taper)))
    material = detail_material(output, "JiYin-silver-beard", (50, 53, 50), (146, 144, 133), .03, 17)
    return patch.build("JiYin_BeardTufts", material), len(strands)


def armor_point(source, x, z, front):
    sign = -1 if front else 1
    hit, normal, _, _ = source.ray_cast(Vector((x, .50*sign, z)), Vector((0, -sign, 0)), .53)
    if hit is None or normal.y*sign < .25 or hit.y*sign < .034:
        return None
    # 在贴合原罩的同时保留真实翘起的叶缘。
    return hit.y


def make_scales(body, output):
    source = surface_tree(body)
    horizontal, vertical = np.meshgrid(np.linspace(-1, 1, 6), np.linspace(-1, 1, 5))
    u, v = horizontal.ravel(), vertical.ravel()
    uv = np.column_stack(((u+1)/2, (1-v)/2))
    patch = Patch()
    count = 0
    base_positions = []
    for is_front in (True, False):
        direction = -1 if is_front else 1
        for side in (-1, 1):
            for column, centered in enumerate(np.arange(.016, .335, .033)):
                if is_front and centered < .111:
                    continue
                for row, height in enumerate(np.arange(1.291, 1.553, .028)):
                    z = height + .012*(column%2)
                    low = (1.293 if is_front else 1.266) + 1.55*centered**2
                    high = 1.539 - .008*smooth(.16, .30, centered)
                    if not low+.009 <= z <= high-.006:
                        continue
                    # 柱形底皮上的片梢随肩罩向外上拱，鳞角错排。
                    angled = np.clip(.25+.90*(centered-.15), .18, .41)
                    half_width = .0174*(.95+.08*np.cos(row))
                    half_height = .0145
                    taper = .86 + .14*np.cos(.46*np.pi*v)
                    axis_x = centered + angled*(1.46-z)**2 + side*.0006*np.sin(row*3+column)
                    xx = axis_x + half_width*u*taper + .003*v
                    tips = .0052*np.cos(.69*np.pi*u) * smooth(.22, 1.0, -v)
                    zz = z + half_height*v + .007*u - tips
                    if is_front:
                        if polygon_feather(axis_x, z, FRONT_PAULDRON, .010) < .24:
                            continue
                        for index, (px, pz) in enumerate(zip(xx, zz, strict=True)):
                            # 临近金领的片沿弧面收脚，避免整列断空或压住金边。
                            for ratio in (1., .85, .69, .54, .39):
                                new_x = axis_x + ratio*(px-axis_x)
                                new_z = z + ratio*(pz-z)
                                if polygon_feather(new_x, new_z, FRONT_PAULDRON, .008) >= .14:
                                    xx[index], zz[index] = new_x, new_z
                                    break
                    x = side*xx
                    y = [armor_point(source, px, pz, is_front) for px, pz in zip(x, zz, strict=True)]
                    if any(py is None for py in y) or max(y)-min(y) > .078:
                        continue
                    lip = smooth(.25, 1.0, -v) * (.72+.28*np.cos(.50*np.pi*u))
                    relief = .0008 + .0034*lip + .0006*(1-u*u)*(1-v*v)
                    base = np.column_stack((x, y, zz))
                    surface = base.copy()
                    surface[:, 1] += direction*relief
                    surface = surface.reshape(*horizontal.shape, 3)
                    inside = surface - (0, direction*.0017, 0)
                    patch.row_shell(surface, inside, uv, side*direction > 0)
                    base_positions.extend(np.concatenate((base, base)))
                    count += 1
    material = detail_material(output, "JiYin-lapped-blue-scales", (19, 33, 55), (48, 73, 109), .80, 18)
    return patch.build("JiYin_PauldronScales", material), count, np.asarray(base_positions)


def convert(source, output):
    source = source.resolve()
    output = output.resolve()
    verified = json.loads((source.parent / "rig-report.json").read_text())
    source_hash = file_sha256(source)
    if source_hash != verified["output_sha256"] or output == source.parent:
        raise ValueError("极阴外观候选需要经过绑定验证的源指纹及独立目录")
    load_glb(source)
    scene = bpy.context.scene
    rig = next(obj for obj in scene.objects if obj.type == "ARMATURE")
    body = scene.objects["JiYinP2_01"]
    baseline = [obj for obj in scene.objects if obj.type == "MESH"]
    if len(baseline) != 40:
        raise ValueError("极阴外观候选需要 40 件相同绑定源")
    output.mkdir(parents=True, exist_ok=True)
    before = rest_geometry(baseline)
    beard, bundles = make_beard(body, output)
    scales, scale_count, scale_base = make_scales(body, output)
    if bundles < 7 or scale_count < 32:
        raise ValueError(f"短须或肩鳞数量不足：{bundles}/{scale_count}")
    points = np.asarray([tuple(vertex.co) for vertex in beard.data.vertices])
    field = weights(1, points)
    bind(beard, rig, field)
    bind(scales, rig, weights(1, scale_base))
    bpy.context.view_layer.update()
    geometry_checks = {obj.name: object_mesh_report(obj, 1e-6) for obj in (beard, scales)}
    for name, check in geometry_checks.items():
        if check["status"] != "PASS":
            raise ValueError(f"极阴新部件 {name} 未通过闭合检查")
    unchanged = [obj for obj in baseline if obj != body]
    if {obj.name: before[obj.name] for obj in unchanged} != rest_geometry(unchanged):
        raise ValueError("极阴外观修整波及其他分件")
    meshes = [*baseline, beard, scales]
    rest = rest_geometry(meshes)
    parts = {name:len(item[1]) for name, item in rest.items()}
    poses = inspect_poses(meshes, rig, {obj.name: mesh_snapshot(obj) for obj in meshes})
    destination = output / source.name
    bpy.ops.wm.save_as_mainfile(filepath=str(destination.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(destination), export_format="GLB", export_animations=False,
                              export_all_influences=False, export_apply=False)
    load_glb(destination)
    imported = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    drift = rest_drift(rest, rest_geometry(imported))
    if drift > 1e-5:
        raise ValueError(f"极阴外观 GLB 往返漂移 {drift:.8f} 米")
    report = {
        "source_sha256": source_hash, "output_sha256": file_sha256(destination),
        "meshes": len(imported), "triangles": sum(parts.values()), "beard_bundles": bundles,
        "base_triangles": verified["base_triangles"], "poses": poses,
        "lapped_scales": scale_count, "beard_triangles": parts["JiYin_BeardTufts"],
        "scale_triangles": parts["JiYin_PauldronScales"],
        "new_geometry_closed": all(check["status"] == "PASS" for check in geometry_checks.values()),
        "bind_max_vertex_drift_m": drift, "paid_points": 0,
    }
    (output / "rig-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--")+1:])
    convert(args.source, args.output)


if __name__ == "__main__":
    main()
