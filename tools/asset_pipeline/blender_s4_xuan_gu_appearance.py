"""在玄骨 v3 骨架上重制眼形、连续脸部色区与立领。"""

import argparse
import hashlib
import json
from pathlib import Path
import sys

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_s4_qu_hun_material as atlas
from blender_qc import file_sha256


SOURCE_SHA = "b9abe7196af6b5ad612e0b571d71dce201d3bbce4cfc0d65e6d6508e96fab062"
FACE_BOUNDS = (-.084, .084, 1.53, 1.74)
EYE_BOUNDS = (.011, .048, 1.645, 1.679)
EYES = ("XuanGu_20", "XuanGu_21")


def smooth(low, high, value):
    fraction = np.clip((value - low) / (high - low), 0, 1)
    return fraction * fraction * (3 - 2 * fraction)


def line(value, radius):
    return np.exp(-(value / radius) ** 2)


def color_mix(current, color, weight):
    weight = np.asarray(weight)[..., None]
    return current * (1 - weight) + np.asarray(color) * weight


def eye_center(side):
    return 1.6596 + .235 * (side - .0295)


def edit_eye(point):
    side = abs(point.x)
    # 沿眼睑轮廓收窄眼片，同时保持眼球后壁闭合。
    prior_axis = 1.6598 + .115 * (side - .0295)
    outside = min(1., abs(side - .0295) / .0132)
    squash = .41 + .11 * (1 - outside)
    point.z = float(eye_center(side)) + squash * (point.z - prior_axis)
    point.y += .0004 + .0013 * outside * outside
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


def face_color(x, z):
    side = abs(x)
    axis = eye_center(side)
    span = (side - .0296) / .0153
    taper = 1 - smooth(.72, 1.10, abs(span))
    curve = np.sqrt(np.maximum(0, 1 - span * span))
    eye_offset = z - axis
    # 从内眼角到外眼角的暗红晕，稍高的上眼线收成细尖。
    red = line(eye_offset + .0041 * curve + .0014, .0052) * taper
    lower = line(eye_offset + .0041 * curve, .00115) * taper
    upper = line(eye_offset - .0031 * curve, .00125) * taper
    wing = line(eye_offset - .16 * np.maximum(side - .040, 0), .0009)
    wing *= smooth(.035, .041, side) * (1 - smooth(.046, .051, side))
    brow_axis = 1.6758 + .26 * (side - .030) - .0015 * span ** 2
    brow = line(z - brow_axis, .00215) * (1 - smooth(.64, 1.10, abs(span - .04)))
    cheek = line(side - .037, .017) * line(z - 1.622, .030)
    nose = line(x, .009) * line(z - 1.635, .029)
    base = color_mix(np.array((.505, .378, .314)), (.601, .456, .365), .22 + .24 * nose + .20 * cheek)
    base = color_mix(base, (.379, .078, .094), .66 * red)
    base = color_mix(base, (.133, .036, .043), .51 * lower)
    base = color_mix(base, (.059, .037, .042), np.clip(.85 * upper + .73 * wing, 0, 1))
    base = color_mix(base, (.110, .071, .067), .86 * brow)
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
            if not ((across or blend_edge and 1.570 < z < 1.715) and y < -.078 and outward.y < -.15):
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


def edit_neck_material(output, body, rear, material):
    images = [node.image for node in material.node_tree.nodes if node.type == "TEX_IMAGE"]
    images = {Path(image.filepath).stem: image for image in images}
    original_maps = ("basecolor", "normal", "metallic-roughness")
    base, normal, surface = (read_image(images[name]) for name in original_maps)
    selected = np.zeros(base.shape[:2], dtype=bool)
    for obj in (body, rear):
        position, _, occupancy = atlas.raster_atlas([obj])
        mask = occupancy != 0
        x, y, z = position[mask].T
        side = abs(x)
        top = 1.550 + .058 * smooth(.022, .083, side)
        if obj == rear:
            top += .030 * smooth(-.033, .027, y)
        outer = 1 - smooth(.091, .128, side)
        neck = smooth(1.448, 1.497, z) * (1 - smooth(top - .003, top + .003, z)) * outer
        hem = line(z - (top - .0038), .00125) * neck
        folded = line(z - (1.492 + .59 * side), .0018) * neck
        cloth = color_mix(np.array((.078, .115, .171)), (.122, .202, .278), .17 + .53 * hem + .22 * folded)
        base[mask] = color_mix(base[mask], cloth, neck)
        normal[mask] = color_mix(normal[mask], (.5, .5, 1), neck * .91)
        surface[mask] = color_mix(surface[mask], (1, .69, .012), neck)
        selected[mask] |= neck > .001
    return (
        atlas.save_image(output, "xuan-gu-robe-basecolor", base, False),
        atlas.save_image(output, "xuan-gu-robe-normal", normal, True),
        atlas.save_image(output, "xuan-gu-robe-metallic-roughness", surface, True),
        int(selected.sum()),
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
    robe.name = "XuanGu_BlueRobeV4"
    for obj in bpy.context.scene.objects:
        if obj.type == "MESH":
            obj.data.materials[0] = robe

    face = chart_material(output, "XuanGu_FaceV4", FACE_BOUNDS, face_color, .57, 768)
    faces = set_chart(body, face, FACE_BOUNDS, face_only=True)
    eyes = chart_material(output, "XuanGu_EyesV4", EYE_BOUNDS, eye_color, .33, 256)
    motion = {}
    for name in EYES:
        obj = bpy.data.objects[name]
        motion[name] = move_points(obj, edit_eye)
        obj.data.materials.clear()
        set_chart(obj, eyes, EYE_BOUNDS, face_only=False)

    collar = bpy.data.objects["XuanGu_StandingCollarInsert"]
    motion[collar.name] = move_points(collar, edit_collar)
    if binding_state() != old_binding or faces < 120 or neck_count < 500 or max(motion.values()) > .025:
        raise ValueError("玄骨造型改动超出绑定或上色范围")
    bpy.context.preferences.filepaths.save_version = 0
    model = output / "XuanGu-appearance-v4.glb"
    bpy.ops.wm.save_as_mainfile(filepath=str(model.with_suffix(".blend")))
    bpy.ops.export_scene.gltf(filepath=str(model), export_format="GLB", export_skins=True,
                              export_animations=False, export_all_influences=True)
    report = {
        "source_sha256": SOURCE_SHA,
        "asset_sha256": file_sha256(model),
        "continuous_face_surface_faces": faces,
        "recolored_collar_texels": neck_count,
        "geometry_max_motion_m": motion,
        "bones_identical": len(old_binding[0]),
        "mesh_weights_identical": len(old_binding[1]),
        "paid_points": 0,
    }
    (output / "retouch.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(report, flush=True)


if __name__ == "__main__":
    main()
