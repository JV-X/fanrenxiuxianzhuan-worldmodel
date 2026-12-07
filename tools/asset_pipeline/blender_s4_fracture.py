"""生成互补的不规则断面与局部烧灼颜色。"""

import math

import bmesh
import bpy
from mathutils import Vector, noise


# 根据母型包围盒定位，每个刀体同时给出交集与差集。
# 第一列是待切碎块在列表中的位置，两侧共享完全相同的凹凸断面。
FRACTURE_SEEDS = {"rock": 515, "pine": 513, "shed": 631, "pillar": 637}


CUTS = {
    "rock": (
        (0, (0.48, 0.51, 0.41), (1.0, 0.28, -0.43)),
        (0, (0.30, 0.42, 0.43), (0.01, 1.0, 0.0)),
        (2, (0.68, 0.48, 0.46), (0.18, 1.0, -0.26)),
        (3, (0.67, 0.59, 0.38), (0.79, -0.77, 0.42)),
    ),
    "pine": (
        (0, (0.51, 0.34, 0.221), (0.07, 0.05, 1.0)),
        (1, (0.51, 0.34, 0.283), (-0.05, 0.08, 1.0)),
        (2, (0.51, 0.36, 0.343), (0.06, -0.03, 1.0)),
    ),
    "pillar": (
        (0, (0.48, 0.49, 0.30), (0.34, -0.20, 1.0)),
        (1, (0.51, 0.52, 0.52), (-0.44, 0.21, 1.0)),
        (2, (0.49, 0.51, 0.73), (0.40, 0.32, 1.0)),
    ),
}


def mesh_bounds(mesh):
    coordinates = [vertex.co for vertex in mesh.vertices]
    return tuple(Vector(fn(co[axis] for co in coordinates) for axis in range(3)) for fn in (min, max))


def cutter_relief(x, y, scale, cut_number, kind):
    sample = Vector((x / scale, y / scale, cut_number * 2.3))
    if kind == "pine":
        # 顺树干纤维延伸的粗撕裂，叠加窄条纹。
        fiber = noise.noise_vector(Vector((sample.x * 9, sample.y * 3, sample.z)))[0]
        grooves = math.sin(sample.x * 23 + sample.y * 8 + fiber * 3)
        # 干体裂口较窄，避免将低垂枝叶误切为碎木。
        return scale * (0.020 * fiber + 0.006 * grooves)
    large = noise.noise_vector(sample * 3.9)[0]
    detail = noise.noise_vector(sample * 9.7)[1]
    ridge = math.sin(5.5 * sample.x - 7.0 * sample.y + 1.3 * cut_number + 2.8 * large)
    return scale * (0.087 * large + 0.029 * detail + 0.023 * ridge)


def build_cutter(bounds, anchor, normal, scale, cut_number, kind, material, uv_name):
    lower, upper = bounds
    direction = Vector(normal).normalized()
    tangent = direction.orthogonal().normalized()
    bitangent = direction.cross(tangent)
    corners = [Vector((x, y, z)) - anchor for x in (lower.x, upper.x)
               for y in (lower.y, upper.y) for z in (lower.z, upper.z)]
    width = max(abs(point.dot(tangent)) for point in corners) * 1.15
    depth = max(abs(point.dot(bitangent)) for point in corners) * 1.15
    height = max(abs(point.dot(direction)) for point in corners) + scale
    columns = max(8, min(46, round(22 * width / scale)))
    rows = max(8, min(46, round(22 * depth / scale)))
    stride = columns + 1
    points, coordinates = [], []
    for row in range(rows + 1):
        y = depth * (2 * row / rows - 1)
        for column in range(columns + 1):
            x = width * (2 * column / columns - 1)
            relief = cutter_relief(x, y, scale, cut_number, kind)
            points.append(anchor + tangent * x + bitangent * y + direction * relief)
            coordinates.append((x / (scale * 0.88) + 0.5, y / (scale * 0.88) + 0.5))
    faces = []
    for row in range(rows):
        for column in range(columns):
            a = row * stride + column
            b, c, d = a + 1, a + stride + 1, a + stride
            if (row + column) % 2:
                faces.extend(((a, d, b), (b, d, c)))
            else:
                faces.extend(((a, c, b), (a, d, c)))
    perimeter = (
        list(range(stride))
        + [row * stride + columns for row in range(1, rows + 1)]
        + [rows * stride + column for column in range(columns - 1, -1, -1)]
        + [row * stride for row in range(rows - 1, 0, -1)]
    )
    top_start = len(points)
    for vertex_index in perimeter:
        edge = points[vertex_index]
        points.append(edge + direction * (height - (edge - anchor).dot(direction)))
        coordinates.append(coordinates[vertex_index])
    for index, here in enumerate(perimeter):
        following = (index + 1) % len(perimeter)
        faces.append((here, perimeter[following], top_start + following, top_start + index))
    faces.append(tuple(range(top_start, top_start + len(perimeter))))
    mesh = bpy.data.meshes.new("S4 Fracture Cutter")
    mesh.from_pydata(points, [], faces)
    mesh.materials.append(material)
    uv = mesh.uv_layers.new(name=uv_name)
    for loop in mesh.loops:
        uv.uv[loop.index].vector = coordinates[loop.vertex_index]
    obj = bpy.data.objects.new("S4 Fracture Cutter", mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def normalized_volume(source, distance, *, rebuild=False):
    topology = bmesh.new()
    try:
        topology.from_mesh(source)
        bmesh.ops.remove_doubles(topology, verts=list(topology.verts), dist=distance)
        if not topology.faces or any(not edge.is_manifold for edge in topology.edges):
            raise ValueError("分裂几何必须闭合")
        bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
        volume = topology.calc_volume(signed=True)
        if volume <= distance ** 3:
            raise ValueError("断块体积不足")
        if rebuild:
            topology.to_mesh(source)
        return volume
    finally:
        topology.free()


def boolean_fragment(source, cutter, operation):
    holder = bpy.data.objects.new("S4 Fragment Work", source.copy())
    bpy.context.collection.objects.link(holder)
    modifier = holder.modifiers.new("S4 Irregular Fracture", "BOOLEAN")
    modifier.operation = operation
    modifier.solver = "EXACT"
    modifier.material_mode = "TRANSFER"
    modifier.object = cutter
    bpy.context.view_layer.objects.active = holder
    try:
        if "FINISHED" not in bpy.ops.object.modifier_apply(modifier=modifier.name):
            raise ValueError("布尔切割修改器未完成")
        return holder.data
    finally:
        bpy.data.objects.remove(holder, do_unlink=True)


def make_fragments(obj, kind, cut_material):
    tolerance = 1e-6
    noise.seed_set(FRACTURE_SEEDS[kind])
    bounds = mesh_bounds(obj.data)
    lower, upper = bounds
    span = upper - lower
    # 松树按高度控制撕裂深度，山石按侧面尺度控制岩面起伏。
    scale = span.z if kind == "pine" else max(span.x, span.y) * 0.72
    parts = [obj.data.copy()]
    total = normalized_volume(parts[0], tolerance, rebuild=True)
    parts[0].materials.append(cut_material)
    uv_name = parts[0].uv_layers.active.name if parts[0].uv_layers.active else "UVMap"
    for cut_number, (target, fractions, normal) in enumerate(CUTS[kind], start=1):
        anchor = lower + Vector(size * fraction for size, fraction in zip(span, fractions, strict=True))
        cutter = build_cutter(bounds, anchor, normal, scale, cut_number, kind, cut_material, uv_name)
        source = parts[target]
        try:
            halves = [boolean_fragment(source, cutter, operation) for operation in ("DIFFERENCE", "INTERSECT")]
            for half in halves:
                normalized_volume(half, tolerance, rebuild=True)
            parts[target:target + 1] = halves
        except ValueError as error:
            raise ValueError(f"{kind} 的第 {cut_number} 道断面未通过闭合检查") from error
        finally:
            mesh = cutter.data
            bpy.data.objects.remove(cutter, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            bpy.data.meshes.remove(source)
    volumes = [normalized_volume(part, tolerance) for part in parts]
    if not math.isclose(sum(volumes), total, abs_tol=tolerance, rel_tol=0.001):
        raise ValueError("碎块合并体积与母型不符")
    if min(volumes) < total * 0.005:
        raise ValueError("存在体积不足母型 0.5% 的碎块")
    return parts


def smoothstep(lo, hi, value):
    t = min(1.0, max(0.0, (value - lo) / (hi - lo)))
    return t * t * (3 - 2 * t)


def soot_vertex_color(position, kind):
    x, y, z = position
    if kind == "pine":
        # 下段树干形成厚焦壳，向上沿背风侧收窄，留下迎风树冠的原色。
        drift = 0.55 - z * 0.14
        distance = ((x - drift) / 0.57) ** 2 + ((y - 0.28) / 0.52) ** 2 + ((z - 0.31) / 0.46) ** 2
        plume = smoothstep(1.58, 0.43, distance)
    elif kind == "shed":
        # 火在前檐一侧形成局部焦斑，布顶的另一侧及背柱保留本色。
        distance = ((x - 0.24) / 0.57) ** 2 + ((y - 0.24) / 0.55) ** 2 + ((z - 0.66) / 0.62) ** 2
        plume = smoothstep(1.50, 0.29, distance)
    elif kind == "pillar":
        distance = ((x - 0.55) / 0.55) ** 2 + ((y - 0.26) / 0.58) ** 2 + ((z - 0.27) / 0.48) ** 2
        plume = smoothstep(1.40, 0.30, distance)
    else:
        distance = ((x - 0.51) / 0.54) ** 2 + ((y - 0.80) / 0.49) ** 2 + ((z - 0.27) / 0.58) ** 2
        plume = smoothstep(1.40, 0.32, distance)
    coarse = noise.noise_vector(position * 9.0)[1]
    granular = noise.noise_vector(position * 31.0)[2]
    mask = smoothstep(0.03, 0.9, plume + (0.17 * coarse + 0.07 * granular) * plume)
    wood = kind in ("pine", "shed")
    frequency = Vector((34, 27, 8) if wood else (24, 18, 15))
    warped = Vector(channel * rate for channel, rate in zip(position, frequency, strict=True))
    crack_lattice = abs(noise.noise_vector(warped)[0])
    crack = (1 - smoothstep(0.014, 0.086, crack_lattice)) * mask
    darkening = 0.94 if wood else 0.86
    black = min(0.983, mask * (darkening + 0.07 * granular) + crack * 0.32)
    # 熏黑边沿留一圈暖灰褐过渡，核心是深炭色。
    warm = (0.34 if wood else 0.22) * mask * (1 - mask) * 4
    return (1 - black, (1 - black) * (1 - warm), (1 - black) * (1 - 1.38 * warm), 1.0)


def image_texture(name, pixels, *, linear=False):
    height, width, _ = pixels.shape
    image = bpy.data.images.new(name, width=width, height=height, alpha=False)
    if linear:
        image.colorspace_settings.name = "Non-Color"
    image.pixels.foreach_set(pixels.astype("float32").ravel())
    image.pack()
    return image


def fracture_material(kind):
    import numpy as np

    label = "Raw Wood" if kind == "pine" else "Fresh Stone"
    material = bpy.data.materials.new(label)
    material.use_nodes = True
    tree = material.node_tree
    surface = tree.nodes.get("Principled BSDF")
    # 将切面颜色、法线、粗糙度写入 GLB，供 Unity 实机直接采样。
    axis = np.linspace(0.0, 1.0, 320, endpoint=False)
    u, v = np.meshgrid(axis, axis)
    random = np.random.default_rng(17431)
    grains = random.normal(0, 0.045, u.shape)
    if kind == "pine":
        radius = np.hypot(u - 0.51, (v - 0.50) * 1.11)
        warp = 0.19 * np.sin(33 * u - 29 * v) + 0.14 * np.sin(67 * u + 44 * v)
        ring = np.maximum(0, np.sin(151 * radius + warp * 3)) ** 9
        fiber = 0.035 * np.sin(275 * u + 19 * v + warp)
        height = 0.54 - 0.20 * ring + fiber + grains * 0.26
        flake = 1.0 - 0.31 * ring + fiber + grains
        color = np.stack([(base * flake + light * v).clip(0, 1) for base, light in
                          ((0.64, 0.10), (0.42, 0.09), (0.23, 0.09))], axis=-1)
    else:
        layers = 0.6 * np.sin(25.9 * u + 52.0 * v + 2.2 * np.sin(39.2 * u - 25.0 * v))
        veins = np.abs(np.sin(57.2 * u - 36.1 * v + layers * 0.8))
        seams = (1 - np.minimum(1, veins / 0.16)) ** 2
        grain = 0.035 * np.sin(204 * u + 122 * v + layers)
        height = 0.55 + 0.11 * layers + grain - seams * 0.15 + grains * 0.22
        flake = 0.91 + 0.23 * layers + grains - 0.26 * seams
        color = np.stack([(base * flake).clip(0, 1) for base in (0.40, 0.405, 0.405)], axis=-1)
    dy, dx = np.gradient(height)
    normal = np.stack((-dx * 3.2, -dy * 3.2, np.ones_like(u)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    normal = 0.5 * normal + 0.5
    metal_rough = np.stack((np.ones_like(u), 0.85 + grains * 0.4, np.zeros_like(u)), axis=-1)

    def texture(suffix, data, linear):
        pixels = np.concatenate((data, np.ones((*u.shape, 1))), axis=2)
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image_texture(f"{label} {suffix}", pixels, linear=linear)
        return node.outputs["Color"]

    tree.links.new(texture("Color", color, False), surface.inputs["Base Color"])
    bump = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(texture("Normal", normal, True), bump.inputs["Color"])
    tree.links.new(bump.outputs["Normal"], surface.inputs["Normal"])
    separate = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(texture("Metal Rough", metal_rough, True), separate.inputs["Color"])
    tree.links.new(separate.outputs["Green"], surface.inputs["Roughness"])
    tree.links.new(separate.outputs["Blue"], surface.inputs["Metallic"])
    return material


SOOT_ATTRIBUTE = "S4 Soot"


def use_soot_vertex_color(material):
    tree = material.node_tree
    surface = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    base = surface.inputs["Base Color"]
    vertex = tree.nodes.new("ShaderNodeVertexColor")
    vertex.layer_name = SOOT_ATTRIBUTE
    if base.is_linked:
        source = base.links[0].from_socket
        multiply = tree.nodes.new("ShaderNodeMix")
        multiply.data_type = "RGBA"
        multiply.blend_type = "MULTIPLY"
        inputs = {socket.identifier: socket for socket in multiply.inputs}
        inputs["Factor_Float"].default_value = 1
        tree.links.new(source, inputs["A_Color"])
        tree.links.new(vertex.outputs["Color"], inputs["B_Color"])
        tree.links.new(next(socket for socket in multiply.outputs if socket.type == "RGBA"), base)
    else:
        tree.links.new(vertex.outputs["Color"], base)


def apply_vertex_colors(obj, origin, size, kind, burned):
    attributes = obj.data.color_attributes
    colors = attributes.get(SOOT_ATTRIBUTE)
    if colors is None:
        colors = attributes.new(SOOT_ATTRIBUTE, "FLOAT_COLOR", "POINT")
    coordinates = [obj.matrix_world @ vertex.co for vertex in obj.data.vertices] if burned else None
    values = []
    for index in range(len(obj.data.vertices)):
        if burned:
            position = Vector((co - lo) / extent for co, lo, extent in zip(coordinates[index], origin, size, strict=True))
            color = soot_vertex_color(position, kind)
        else:
            color = (1, 1, 1, 1)
        values.extend(color)
    colors.data.foreach_set("color", values)

def collision_mesh(source):
    points = [vertex.co for vertex in source.vertices]
    directions = [Vector((x, y, z)) for x, y, z in (
        (1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1),
    )]
    # 在球面稀疏采样支撑点，保留六个轴向范围并控制 PhysX 凸包复杂度。
    golden_angle = math.pi * (3 - math.sqrt(5))
    for index in range(48):
        z = 1 - 2 * (index + 0.5) / 48
        radius = math.sqrt(1 - z * z)
        angle = golden_angle * index
        directions.append(Vector((math.cos(angle) * radius, math.sin(angle) * radius, z)))
    support = {tuple(max(points, key=direction.dot)) for direction in directions}
    hull = bmesh.new()
    try:
        vertices = [hull.verts.new(co) for co in sorted(support)]
        bmesh.ops.convex_hull(hull, input=vertices, use_existing_faces=False)
        bmesh.ops.delete(hull, geom=[vertex for vertex in hull.verts if not vertex.link_faces], context="VERTS")
        bmesh.ops.triangulate(hull, faces=list(hull.faces))
        bmesh.ops.recalc_face_normals(hull, faces=list(hull.faces))
        if not 4 <= len(hull.faces) < 160 or any(not edge.is_manifold for edge in hull.edges):
            raise ValueError("凸碰撞代理无法闭合或面数超限")
        mesh = bpy.data.meshes.new("S4 Convex Collision")
        hull.to_mesh(mesh)
        return mesh
    finally:
        hull.free()
