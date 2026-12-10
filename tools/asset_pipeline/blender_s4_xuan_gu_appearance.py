"""在玄骨 v3 骨架上修整眼尾、连续立领和错落护喉。"""

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_s4_qu_hun_material as atlas
from blender_qc import file_sha256


SOURCE_SHA = "b9abe7196af6b5ad612e0b571d71dce201d3bbce4cfc0d65e6d6508e96fab062"
FACE_BOUNDS = (-.084, .084, 1.53, 1.74)
EYE_BOUNDS = (.011, .048, 1.645, 1.679)
EYES = ("XuanGu_20", "XuanGu_21")
# 沿原片护喉的五条脊线，分别给定根部与尖端高度、上缘偏折及片宽。
GORGET = (
    (1.447, 1.560, -.008, 1.28),
    (1.432, 1.548, -.004, .90),
    (1.420, 1.552, .002, .97),
    (1.434, 1.545, .003, .89),
    (1.445, 1.558, .008, 1.26),
)


def smooth(low, high, value):
    fraction = np.clip((value - low) / (high - low), 0, 1)
    return fraction * fraction * (3 - 2 * fraction)


def line(value, radius):
    return np.exp(-(value / radius) ** 2)


def color_mix(current, color, weight):
    weight = np.asarray(weight)[..., None]
    return current * (1 - weight) + np.asarray(color) * weight


def eye_center(side):
    return 1.6595 + .30 * (side - .0295)


def edit_eye(point):
    side = abs(point.x)
    # 沿眼睑轮廓收窄眼片，同时保持眼球后壁闭合。
    prior_axis = 1.6598 + .115 * (side - .0295)
    outside = min(1., abs(side - .0295) / .0132)
    squash = .29 + .23 * (1 - outside)
    point.z = float(eye_center(side)) + squash * (point.z - prior_axis)
    point.y += .0004 + .0016 * outside * outside
    return point


def edit_collar(point):
    # 胸部固定，立领上缘在下颌两侧展开。
    rise = float(smooth(1.46, 1.553, point.z))
    lateral = float(smooth(.015, .048, abs(point.x)))
    point.x *= 1 + .30 * rise
    point.z += .018 * rise * lateral
    point.y -= .0025 * rise * lateral
    return point


def move_points(obj, operation):
    to_world = obj.matrix_world
    to_mesh = to_world.inverted()
    maximum = 0.
    for vertex in obj.data.vertices:
        original = to_world @ vertex.co
        moved = operation(original.copy())
        vertex.co = to_mesh @ moved
        maximum = max(maximum, (moved - original).length)
    obj.data.update()
    return maximum


def body_front(body):
    body_to_mesh = body.matrix_world.inverted()
    forward = body_to_mesh.to_3x3() @ Vector((0, 1, 0))

    def surface(x, z):
        ray = body_to_mesh @ Vector((x, -.60, z))
        hit, at, _, _ = body.ray_cast(ray, forward)
        if not hit:
            raise ValueError(f"护喉未贴合衣身：{x:.4f}, {z:.4f}")
        return (body.matrix_world @ at).y

    return surface


def gorget_shape(obj, surface, bottom, top, offset, width):
    to_world = obj.matrix_world
    to_mesh = to_world.inverted()
    points = [to_world @ vertex.co for vertex in obj.data.vertices]
    rows = {}
    for point in points:
        rows.setdefault(round(point.z, 4), []).append(point.x)
    centers = {height: .5 * (min(xs) + max(xs)) for height, xs in rows.items()}

    maximum = 0.
    for vertex, point in zip(obj.data.vertices, points):
        height = float(np.clip((point.z - 1.424) / .129, 0, 1))
        center = centers[round(point.z, 4)]
        # 上缘外张，沿下缘收成尖片。在护喉健壮的旧网格上保留原顶点和权重。
        ridge = float(smooth(.60, .97, height))
        blade = .38 + .62 * float(smooth(.05, .33, height)) + .44 * ridge
        x = center + (point.x - center) * width * blade + offset * ridge
        z = bottom + (top - bottom) * height
        z += (point.x - center) * (1.0 if offset > 0 else -1.0) * ridge
        clearance = surface(point.x, point.z) - point.y
        y = surface(x, z) - clearance - .0015 * ridge
        moved = Vector((x, y, z))
        vertex.co = to_mesh @ moved
        maximum = max(maximum, (moved - point).length)
    obj.data.update()
    return maximum, max((to_world @ vertex.co).z for vertex in obj.data.vertices)


def gorget_bridge(output, rig, surface):
    # 薄桥沿口沿折成浅 V，两个外瓣留出镂空，金属脊在中心压住护喉。
    xs = (-.045, -.040, -.034, -.025, -.014, -.003, .008, .020, .031, .040, .044)
    centers = (1.566, 1.561, 1.554, 1.546, 1.542, 1.541, 1.541, 1.545, 1.550, 1.558, 1.564)
    widths = (.0011, .0024, .0027, .0021, .0026, .0034, .0028, .0022, .0025, .0021, .0009)
    steps = 8
    points = []
    row_positions = np.linspace(xs[0], xs[-1], 31)
    for x in row_positions:
        z = float(np.interp(x, xs, centers))
        width = float(np.interp(x, xs, widths))
        slope = (np.interp(x + .0003, xs, centers) - np.interp(x - .0003, xs, centers)) / .0006
        cross = Vector((-slope, 0., 1.)).normalized()
        y = surface(x, z) - .0125 - .002 * float(line(x, .034))
        for index in range(steps):
            theta = math.tau * index / steps
            point = Vector((x, y - .0017 * math.sin(theta), z))
            point += cross * (width * math.cos(theta))
            points.append(tuple(point))
    faces = [tuple(reversed(range(steps)))]
    for row in range(len(row_positions) - 1):
        for index in range(steps):
            first = row * steps + index
            next_point = row * steps + (index + 1) % steps
            faces.append((first, next_point, next_point + steps, first + steps))
    faces.append(tuple(range(len(points) - steps, len(points))))

    name = "XuanGu_GorgetBridge"
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, (), faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.parent = rig
    modifier = obj.modifiers.new("Gorget bridge skin", "ARMATURE")
    modifier.object = rig
    chest = obj.vertex_groups.new(name="Chest")
    neck = obj.vertex_groups.new(name="Neck")
    for vertex in mesh.vertices:
        blend = float(smooth(1.455, 1.551, vertex.co.z))
        chest.add([vertex.index], 1 - blend, "REPLACE")
        neck.add([vertex.index], blend, "REPLACE")

    uv = mesh.uv_layers.new()
    for face in mesh.polygons:
        face.use_smooth = True
        for index in face.loop_indices:
            row, edge = divmod(mesh.loops[index].vertex_index, steps)
            if edge == 0 and any(vertex % steps == steps - 1 for vertex in face.vertices):
                edge = steps
            uv.data[index].uv = (row / (len(row_positions) - 1), edge / steps)

    u, v = np.meshgrid(np.linspace(0, 1, 128), np.linspace(0, 1, 128))
    patina = .26 + .12 * np.cos(u * 53 + np.sin(v * math.tau) * 3) + .14 * np.cos(v * math.tau)
    gold = color_mix(np.array((.55, .342, .152)), (.284, .167, .074), patina)
    normal = np.broadcast_to(np.array((.5, .5, 1), dtype=np.float32), gold.shape)
    maps = np.broadcast_to(np.array((1., .36, .78), dtype=np.float32), gold.shape)
    material = atlas.make_material(
        atlas.save_image(output, name + "-basecolor", gold, False),
        atlas.save_image(output, name + "-normal", normal, True),
        atlas.save_image(output, name + "-metallic-roughness", maps, True),
    )
    material.name = name
    mesh.materials.append(material)
    return obj


def face_color(x, z):
    side = abs(x)
    axis = eye_center(side)
    span = (side - .0302) / .0164
    taper = 1 - smooth(.69, 1.12, abs(span))
    curve = np.sqrt(np.maximum(0, 1 - span * span))
    eye_offset = z - axis
    red = line(eye_offset + .0049 * curve + .0016, .0060) * taper
    lower = line(eye_offset + .00465 * curve, .00135) * taper
    upper = line(eye_offset - .0037 * curve, .00142) * taper
    wing_span = (side - .040) / .017
    wing_axis = axis + np.interp(wing_span, (0, .54, 1), (.002, .0026, .0047))
    wing = line(z - wing_axis, np.maximum(.00035, .00165 * (1 - .78 * wing_span)))
    wing_weight = smooth(.035, .041, side) * (1 - smooth(.052, .058, side))
    wing *= wing_weight
    red += .50 * line(z - wing_axis + .0024, .0039) * wing_weight
    brow_axis = 1.6766 + .31 * (side - .030) - .0019 * span ** 2
    brow = line(z - brow_axis, .00245) * (1 - smooth(.65, 1.23, abs(span - .02)))
    cheek = line(side - .029, .018) * line(z - 1.621, .019)
    nose = line(x, .009) * line(z - 1.635, .029)
    temples = smooth(.035, .072, side) * line(z - 1.635, .049)
    chin = 1 - smooth(1.569, 1.591, z)
    brow_shadow = line(side - .017, .018) * line(z - 1.675, .014)
    base = color_mix(np.array((.490, .350, .285)), (.578, .420, .352), .21 + .27 * nose + .19 * cheek)
    base = color_mix(base, (.335, .214, .179), np.clip(.45 * temples + .43 * chin + .15 * brow_shadow, 0, .72))
    base = color_mix(base, (.330, .055, .067), np.minimum(.80 * red, .86))
    base = color_mix(base, (.129, .028, .028), .61 * lower)
    base = color_mix(base, (.041, .018, .021), np.clip(.88 * upper + .82 * wing, 0, 1))
    base = color_mix(base, (.069, .032, .024), .94 * brow)
    nostril = line(side - .0109, .0030) * line(z - 1.618 - .11 * (side - .011), .0018)
    base = color_mix(base, (.318, .207, .173), .52 * nostril)
    lip_span = x / .0228
    mouth = z - (1.5929 + .00155 * lip_span ** 2)
    lip_width = 1 - smooth(.65, 1.14, abs(lip_span))
    lip = line(mouth + .0007, .0046) * lip_width
    seam = line(mouth, .0011) * lip_width
    base = color_mix(base, (.432, .240, .230), .61 * lip)
    base = color_mix(base, (.197, .088, .084), .72 * seam)
    return np.clip(base, 0, 1)


def eye_color(side, z):
    center = eye_center(.0302) + .0001
    radius = np.hypot((side - .0302) / .00455, (z - center) / .0042)
    angle = np.arctan2(z - center, side - .0302)
    rim = 1 - smooth(.80, 1.0, radius)
    iris = 1 - smooth(.72, .89, radius)
    pupil = 1 - smooth(.38, .52, radius)
    red_corner = smooth(.006, .013, abs(side - .0295))
    sclera = color_mix(np.array((.530, .502, .483)), (.341, .240, .240), .72 * red_corner)
    sclera = color_mix(sclera, (.086, .105, .117), rim)
    iris_color = np.array((.119, .163, .190)) * (1 + .16 * np.cos(29 * angle + 8 * radius)[..., None])
    sclera = color_mix(sclera, iris_color, iris)
    return color_mix(sclera, (.023, .026, .035), pupil)


def chart_material(output, name, bounds, paint, roughness, size):
    x_min, x_max, z_min, z_max = bounds
    x, z = np.meshgrid(np.linspace(x_min, x_max, size), np.linspace(z_min, z_max, size))
    color = paint(x, z).astype(np.float32)
    normal = np.broadcast_to(np.array((.5, .5, 1), dtype=np.float32), color.shape)
    surface = np.broadcast_to(np.array((1., roughness, .01), dtype=np.float32), color.shape)
    material = atlas.make_material(
        atlas.save_image(output, name + "-basecolor", color, False),
        atlas.save_image(output, name + "-normal", normal, True),
        atlas.save_image(output, name + "-metallic-roughness", surface, True),
    )
    material.name = name
    return material


def collar_top(y):
    # 领口在正面伏在下巴以下，沿颈侧起高，在耳饰后方收口。
    return np.interp(-y, (0, .023, .047, .075, .104, .136),
                     (1.635, 1.633, 1.619, 1.596, 1.566, 1.556))


def set_chart(obj, material, bounds, *, face_only):
    uv = obj.data.uv_layers.active.data
    matrix = obj.matrix_world
    x_min, x_max, z_min, z_max = bounds
    obj.data.materials.append(material)
    index = len(obj.data.materials) - 1
    count = 0
    for polygon in obj.data.polygons:
        x, y, z = matrix @ polygon.center
        if face_only:
            outward = matrix.to_3x3() @ polygon.normal
            across = abs(x) < .061 and 1.562 < z < 1.721
            blend_edge = abs(x) < .071 and y < -.10 and outward.y < -.35
            front_skin = y < -.078 and z > collar_top(y) - .001
            if not ((across or blend_edge and 1.570 < z < 1.715) and front_skin and outward.y < -.15):
                continue
        polygon.material_index = index
        count += 1
        for loop_index in polygon.loop_indices:
            corner = obj.data.loops[loop_index]
            gx, _, gz = matrix @ obj.data.vertices[corner.vertex_index].co
            if not face_only:
                gx = abs(gx)
            uv[loop_index].uv = ((gx - x_min) / (x_max - x_min), (gz - z_min) / (z_max - z_min))
    return count


def read_image(image):
    if tuple(image.size) != (atlas.SIZE, atlas.SIZE):
        raise ValueError(f"{image.name} 图集尺寸与 v3 不一致")
    rgba = np.empty(atlas.SIZE * atlas.SIZE * 4, dtype=np.float32)
    image.pixels.foreach_get(rgba)
    return rgba.reshape(atlas.SIZE, atlas.SIZE, 4)[:, :, :3].copy()


def atlas_occupancy(parts):
    coverage = np.zeros((atlas.SIZE, atlas.SIZE), dtype=bool)
    for part in parts:
        data = part.data
        data.calc_loop_triangles()
        uv = np.array([tuple(loop.uv) for loop in data.uv_layers.active.data]) * (atlas.SIZE - 1)
        for triangle in data.loop_triangles:
            raster = atlas.raster_triangle(uv[list(triangle.loops)])
            if raster is not None:
                rows, columns, _ = raster
                coverage[rows, columns] = True
    return coverage


def edit_neck_material(output, body, rear, material):
    images = [node.image for node in material.node_tree.nodes if node.type == "TEX_IMAGE"]
    images = {Path(image.filepath).stem: image for image in images}
    original_maps = ("basecolor", "normal", "metallic-roughness")
    base, normal, surface = (read_image(images[name]) for name in original_maps)
    parts = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    hair = [obj for obj in parts if obj.name in {"XuanGu_07", "XuanGu_19", "XuanGu_RearHair"}]
    untouched = atlas_occupancy(obj for obj in parts if obj not in (body, rear, *hair))
    strands = atlas_occupancy(hair)
    coverage = untouched | strands
    base[strands & ~untouched] *= .69
    surface[strands & ~untouched, 1] = .62
    selected = np.zeros(base.shape[:2], dtype=bool)
    for obj in (body, rear):
        position, direction, occupancy = atlas.raster_atlas((obj,))
        coverage |= occupancy != 0
        mask = (occupancy != 0) & ~untouched & ~strands
        x, y, z = position[mask].T
        side = abs(x)
        top = collar_top(y)
        width = .078 + .019 * smooth(1.34, 1.56, z)
        outer = 1 - smooth(width, width + .012, side)
        collar = smooth(1.245, 1.338, z) * (1 - smooth(top - .002, top + .002, z)) * outer
        if obj == body:
            # 发丝下的颈侧为立领，靠近镜头的下颌仍为皮肤。
            jaw = smooth(.100, .126, -y) * smooth(1.548, 1.566, z)
            collar *= 1 - jaw
            _, ny, _ = direction[mask].T
            face = smooth(1.561, 1.584, z) * smooth(.060, .103, -y)
            face *= 1 - smooth(1.707, 1.731, z)
            face *= 1 - smooth(.058, .076, side)
            face *= .75 + .25 * smooth(.10, .72, -ny)
            base[mask] = color_mix(base[mask], face_color(x, z), face)
            normal[mask] = color_mix(normal[mask], (.5, .5, 1), .74 * face)
            surface[mask] = color_mix(surface[mask], (1, .61, .01), face)
        else:
            face = np.zeros_like(side)
        hem = line(z - (top - .004), .0020) * collar
        fold = line(z - (1.479 + .79 * side), .0038) * collar
        twill = (1 + np.cos(780 * x + 180 * y - 450 * z)) * .5
        cloth = color_mix(np.array((.020, .029, .046)), (.064, .095, .142),
                         .10 * twill + .43 * hem + .31 * fold)
        base[mask] = color_mix(base[mask], cloth, collar)
        normal[mask] = color_mix(normal[mask], (.5, .5, 1), collar * .97)
        surface[mask] = color_mix(surface[mask], (1, .79, .008), collar)
        selected[mask] = np.maximum(collar, face) > .001

    # 用重绘后的各岛边缘重铺空白区域，避免双线性和 mip 采到旧肤色。
    collar_pixels = np.count_nonzero(selected)
    return (
        atlas.save_image(output, "xuan-gu-robe-basecolor", atlas.bleed(coverage, base), False),
        atlas.save_image(output, "xuan-gu-robe-normal", atlas.bleed(coverage, normal), True),
        atlas.save_image(output, "xuan-gu-robe-metallic-roughness", atlas.bleed(coverage, surface), True),
        int(collar_pixels),
    )


def binding_state():
    rig, = (obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
    bones = tuple((bone.name, bone.parent.name if bone.parent else "", tuple(bone.head_local), tuple(bone.tail_local))
                  for bone in rig.data.bones)
    weights = {}
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        digest = hashlib.sha256()
        for vertex in obj.data.vertices:
            groups = tuple((obj.vertex_groups[item.group].name, item.weight) for item in vertex.groups)
            digest.update(repr(groups).encode())
        weights[obj.name] = digest.hexdigest()
    return bones, weights


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source, output = args.source.resolve(), args.output.resolve()
    if file_sha256(source) != SOURCE_SHA:
        raise ValueError("玄骨 v3 底稿指纹不一致")
    output.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.open_mainfile(filepath=str(source))
    old_binding = binding_state()

    body = bpy.data.objects["XuanGu_00"]
    rear = bpy.data.objects["XuanGu_11"]
    original = body.data.materials[0]
    base, normal, surface, neck_count = edit_neck_material(output, body, rear, original)
    robe = atlas.make_material(base, normal, surface)
    robe.name = "XuanGu_BlueRobeV7"
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH":
            obj.data.materials[0] = robe

    face = chart_material(output, "XuanGu_FaceV7", FACE_BOUNDS, face_color, .57, 768)
    faces = set_chart(body, face, FACE_BOUNDS, face_only=True)
    eyes = chart_material(output, "XuanGu_EyesV7", EYE_BOUNDS, eye_color, .33, 256)
    motion = {}
    for name in EYES:
        obj = bpy.data.objects[name]
        motion[name] = move_points(obj, edit_eye)
        obj.data.materials.clear()
        set_chart(obj, eyes, EYE_BOUNDS, face_only=False)

    collar = bpy.data.objects["XuanGu_StandingCollarInsert"]
    motion[collar.name] = move_points(collar, edit_collar)
    tips = []
    front = body_front(body)
    for index, shape in enumerate(GORGET, start=1):
        rib = bpy.data.objects[f"XuanGu_GorgetRib_{index}"]
        motion[rib.name], tip = gorget_shape(rib, front, *shape)
        tips.append(tip)
    if max(tips) - min(tips) < .012:
        raise ValueError("玄骨护喉上缘没有形成错落")
    if binding_state() != old_binding or faces < 120 or neck_count < 500 or max(motion.values()) > .042:
        raise ValueError("玄骨造型改动超出绑定或上色范围")
    bridge = gorget_bridge(output, collar.parent, front)
    bpy.context.preferences.filepaths.save_version = 0
    model = output / "XuanGu-appearance-v7.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(model.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", export_skins=True,
                              export_animations=False, export_all_influences=True)
    report = {
        "source_sha256": SOURCE_SHA,
        "asset_sha256": file_sha256(model),
        "continuous_face_surface_faces": faces,
        "recolored_collar_texels": neck_count,
        "geometry_max_motion_m": motion,
        "gorget_tip_heights_m": tips,
        "gorget_bridge_vertices": len(bridge.data.vertices),
        "bones_identical": len(old_binding[0]),
        "mesh_weights_identical": len(old_binding[1]),
        "paid_points": 0,
    }
    (output / "retouch.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(report, flush=True)


if __name__ == "__main__":
    main()
