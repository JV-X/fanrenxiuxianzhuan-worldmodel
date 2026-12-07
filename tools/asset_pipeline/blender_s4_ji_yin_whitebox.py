"""Local, reproducible sculpt pass for the normalized Ji Yin whitebox."""

import argparse
from hashlib import sha256
import json
from math import cos, exp, floor, pi
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

SOURCE_SHA256 = "88a686442d8b9c3bdaa0352bdd9ec1bbfc6a092626cf53e52fd0ca1390d63626"
FRONT_DIRECTION = Vector((0, 1, 0))

# Traced on the orthographic preview, in Blender's X / Z plane.
FRONT_PAULDRON = (
    (.096, 1.289), (.169, 1.302), (.222, 1.326), (.277, 1.363),
    (.307, 1.402), (.325, 1.482), (.325, 1.533), (.280, 1.522),
    (.230, 1.523), (.190, 1.534), (.146, 1.545), (.140, 1.510),
    (.121, 1.461), (.108, 1.399), (.102, 1.347),
)


def smoothstep(start, end, value):
    t = min(1.0, max(0.0, (value - start) / (end - start)))
    return t * t * (3 - 2 * t)


def gaussian(delta, width):
    return exp(-(delta / width) ** 2)


def polygon_feather(x, z, boundary, width):
    inside = False
    distance_sq = float("inf")
    for index, (x0, z0) in enumerate(boundary):
        x1, z1 = boundary[(index + 1) % len(boundary)]
        dx, dz = x1 - x0, z1 - z0
        if (z0 > z) != (z1 > z) and x < x0 + dx * ((z - z0) / dz):
            inside = not inside
        t = min(1.0, max(0.0, ((x - x0) * dx + (z - z0) * dz) / (dx * dx + dz * dz)))
        distance_sq = min(distance_sq, (x - x0 - t * dx) ** 2 + (z - z0 - t * dz) ** 2)
    return smoothstep(0.003, width, distance_sq ** .5) if inside else 0.0


def face_relief(x, z):
    side_x = abs(x + .002)
    eye_t = (side_x - .028) / .021
    eye_taper = 1 - smoothstep(.67, 1.04, abs(eye_t))
    eye_line = 1.669 + .0038 * eye_t - .0010 * eye_t ** 2
    crease = z - eye_line
    half_opening = .0015 + .0046 * eye_taper
    eye = eye_taper * (
        -.0073 * gaussian(crease, .0060)
        + .0040 * gaussian(crease - half_opening, .0023)
        + .0032 * gaussian(crease + half_opening, .0026)
        -.0015 * gaussian(crease + .010, .0047)
    )
    eye_surface = (eye_t / .93) ** 2 + (crease / .0063) ** 2
    eye_globe = .0127 * (1 - smoothstep(.17, 1.0, eye_surface))
    brow = gaussian(side_x - .023, .023) * (
        .0033 * gaussian(crease - .014, .0078)
        -.0014 * gaussian(crease - .022, .0038)
    )
    frown = -.0024 * gaussian(side_x - .009, .0025) * gaussian(z - 1.697, .014)
    lower_eye_fold = -.0021 * gaussian(side_x - .035, .017) * gaussian(
        z - (1.653 + .28 * (side_x - .035)), .0028
    )

    lip_t = (x + .002) / .027
    lip_taper = 1 - smoothstep(.70, 1.13, abs(lip_t))
    lip_line = 1.6025 + .0024 * (1 - lip_t * lip_t) + .0009 * (1 - cos(2 * pi * lip_t))
    lip_delta = z - lip_line
    mouth = lip_taper * (
        -.0060 * gaussian(lip_delta, .0028)
        + .0034 * gaussian(lip_delta - .0045, .0033)
        + .0045 * gaussian(lip_delta + .0056, .0039)
        -.0020 * gaussian(lip_delta + .0110, .0031)
    )
    mouth_corner = -.0032 * gaussian(side_x - .028, .0043) * gaussian(z - 1.602, .0045)
    fold_x = .013 + .59 * (1.626 - z) + .20 * (1.626 - z) ** 2
    fold_mask = smoothstep(1.597, 1.608, z) * (1 - smoothstep(1.624, 1.633, z))
    nasolabial = fold_mask * (
        -.0035 * gaussian(side_x - fold_x, .0033)
        + .0020 * gaussian(side_x - fold_x - .0043, .0039)
    )
    nostril = -.0038 * gaussian(side_x - .0117, .0042) * gaussian(z - 1.627, .0029)
    cheek = .0040 * gaussian(side_x - .038, .019) * gaussian(z - 1.640, .012)
    return eye + eye_globe + brow + frown + lower_eye_fold + mouth + mouth_corner + nasolabial + nostril + cheek


def beard_relief(x, z):
    # Each path is fitted to the existing chin tuft. Valleys remain visible below the lip.
    amplitude = 0.0
    for root_x, tip_x, tip_z, width, rise in (
        (-.022, -.031, 1.553, .0029, .0062),
        (-.016, -.023, 1.548, .0038, .0084),
        (-.009, -.014, 1.542, .0036, .0098),
        (-.002, -.003, 1.538, .0042, .0103),
        (.006, .004, 1.542, .0032, .0095),
        (.013, .012, 1.546, .0034, .0087),
        (.019, .020, 1.550, .0029, .0068),
    ):
        root_z = 1.579 - .16 * abs(root_x)
        t = min(1.0, max(0.0, (root_z - z) / (root_z - tip_z)))
        center = root_x + (tip_x - root_x) * t + .0016 * cos(pi * t)
        envelope = smoothstep(tip_z, tip_z + .006, z) * (1 - smoothstep(root_z - .004, root_z + .003, z))
        strand = rise * envelope * gaussian(x - center, width * (1 - .35 * t))
        amplitude = max(amplitude, strand)
    recess = .0030 * gaussian(x + .002, .027) * gaussian(z - 1.557, .016)
    return amplitude * .78 - recess


def scale_relief(u, z, flute_height=.00045):
    column_width = .040
    row_height = .044
    band = floor(u / column_width)
    row = (z - 1.290) / row_height + .5 * (band % 2)
    scallop = .34 * (.5 - .5 * cos(2 * pi * row))
    across = (u / column_width - scallop) % 1
    lip = smoothstep(.02, .64, across) * (1 - smoothstep(.73, .995, across))
    seam = gaussian((row + .5) % 1 - .5, .127)
    grooves = 1.0 - .47 * seam
    flute = flute_height * cos(2 * pi * (row * 5 - .13 * across)) * lip
    return .0080 * lip * grooves + flute - .0017 * seam * lip


def rear_pauldron_mask(x, y, z):
    lower = 1.274 + 1.49 * x * x
    upper = 1.546 - .032 * smoothstep(.090, .240, x)
    min_depth = .076 - .15 * x
    return (
        smoothstep(lower + .010, lower + .026, z)
        * (1 - smoothstep(upper - .012, upper + .002, z))
        * (1 - smoothstep(.306, .328, x))
        * smoothstep(min_depth, min_depth + .040, y)
    )


def mesh_surface(topology, matrix):
    topology.verts.index_update()
    points = [matrix @ vertex.co for vertex in topology.verts]
    triangles = [tuple(vertex.index for vertex in face.verts) for face in topology.faces]
    return BVHTree.FromPolygons(points, triangles, all_triangles=True)


def soften_front_armor(topology, matrix, inverse, surface):
    selected = {}
    for vertex in topology.verts:
        x, y, z = matrix @ vertex.co
        if not (.095 < abs(x) < .327 and 1.287 < z < 1.546 and y < -.033):
            continue
        edge_mask = polygon_feather(abs(x), z, FRONT_PAULDRON, .026)
        if not edge_mask:
            continue
        hit, normal, _, _ = surface.ray_cast(Vector((x, -2, z)), FRONT_DIRECTION)
        if hit is not None and abs(hit.y - y) < .0005:
            selected[vertex] = edge_mask * smoothstep(.18, .53, -normal.y)
    for _ in range(11):
        updates = {}
        for vertex, weight in selected.items():
            x, y, z = matrix @ vertex.co
            linked = [(matrix @ edge.other_vert(vertex).co).y for edge in vertex.link_edges]
            average = sum(linked) / len(linked)
            updates[vertex] = inverse @ Vector((x, y + (average - y) * weight * .67, z))
        for vertex, co in updates.items():
            vertex.co = co


def crossings(points, triangles, vertex_sets):
    tree = BVHTree.FromPolygons(points, triangles, all_triangles=True)
    return {
        (a, b) for a, b in tree.overlap(tree)
        if a < b and vertex_sets[a].isdisjoint(vertex_sets[b])
    }


def restrict_displacement(rest, sculpted, triangles):
    """Back down the sculpt locally if it adds intersections to the imported surface."""
    vertex_sets = [frozenset(triangle) for triangle in triangles]
    original_crossings = crossings(rest, triangles, vertex_sets)
    revised = sculpted.copy()
    rejected = set()
    touching = [[] for _ in rest]
    for face, triangle in enumerate(triangles):
        for vertex in triangle:
            touching[vertex].append(face)
    for attempt in range(16):
        extra = crossings(revised, triangles, vertex_sets) - original_crossings
        if not extra:
            return revised, len(original_crossings), len(rejected)
        affected = {vertex for a, b in extra for face in (a, b) for vertex in triangles[face]}
        if attempt >= 8:
            neighbors = {face for vertex in affected for face in touching[vertex]}
            affected.update(vertex for face in neighbors for vertex in triangles[face])
        rejected.update(affected)
        for i in affected:
            revised[i] = rest[i] if attempt >= 8 else rest[i].lerp(revised[i], .45)
    raise ValueError(f"局部浮雕仍新增 {len(extra)} 对相交面")


def sculpt(mesh):
    matrix = mesh.matrix_world.copy()
    inverse = matrix.inverted()
    topology = bmesh.new()
    topology.from_mesh(mesh.data)
    rest_depth = topology.verts.layers.float.new("RestDepth")
    for vertex in topology.verts:
        vertex[rest_depth] = (matrix @ vertex.co).y
    soften_front_armor(topology, matrix, inverse, mesh_surface(topology, matrix))
    surface = mesh_surface(topology, matrix)
    # The back shoulder on the donor has edges more than five centimeters
    # across. Its scale seam is small enough to fall between the old samples.
    rear_edges, face_edges, armor_edges = [], [], []
    for edge in topology.edges:
        x, y, z = matrix @ ((edge.verts[0].co + edge.verts[1].co) * .5)
        if abs(x) < .339 and 1.260 < z < 1.572 and y > .024:
            rear_edges.append(edge)
        elif abs(x) < .072 and 1.528 < z < 1.728 and y < -.027:
            face_edges.append(edge)
        elif .081 < abs(x) < .339 and 1.260 < z < 1.572 and y < -.027:
            armor_edges.append(edge)
    for edges, cuts in ((rear_edges, 8), (face_edges, 5), (armor_edges, 3)):
        bmesh.ops.subdivide_edges(topology, edges=[edge for edge in edges if edge.is_valid],
                                  cuts=cuts, use_grid_fill=True)
    bmesh.ops.triangulate(topology, faces=list(topology.faces))
    topology.verts.index_update()
    rest = []
    deformed = []

    for vertex in topology.verts:
        x, y, z = matrix @ vertex.co
        rest.append(Vector((x, vertex[rest_depth], z)))
        ax = abs(x)
        displacement = 0.0
        front_face = ax < .062 and y < -.040 and 1.528 < z < 1.725
        front_shoulder = .095 < ax < .327 and 1.287 < z < 1.546 and y < -.033
        if front_face:
            # Transform the entire local depth profile continuously. A near-hit
            # filter would move facing triangles across their unshifted neighbors.
            face_mask = (1 - smoothstep(.047, .062, ax)) * (1 - smoothstep(-.109, -.040, y))
            displacement -= face_mask * (face_relief(x, z) + beard_relief(x, z))
        if front_shoulder:
            hit, normal, _, _ = surface.ray_cast(Vector((x, -2, z)), FRONT_DIRECTION)
            if hit is not None and abs(hit.y - y) < .0035:
                visible = 1 - smoothstep(.0005, .0035, abs(hit.y - y))
                shoulder_mask = polygon_feather(ax, z, FRONT_PAULDRON, .020)
                curved_x = ax + .40 * (1.49 - z) + .92 * (1.49 - z) ** 2
                displacement -= visible * shoulder_mask * smoothstep(.10, .44, -normal.y) * scale_relief(curved_x, z)
        if ax < .331 and 1.262 < z < 1.575 and y > .045:
            curved_x = ax + .28 * (1.47 - z) + .55 * (1.47 - z) ** 2
            displacement += .84 * rear_pauldron_mask(ax, y, z) * scale_relief(curved_x, z, flute_height=0)
        deformed.append(Vector((x, y + displacement, z)))

    triangles = [tuple(vertex.index for vertex in face.verts) for face in topology.faces]
    revised, preexisting_crossings, limited_vertices = restrict_displacement(rest, deformed, triangles)
    for vertex, position in zip(topology.verts, revised):
        vertex.co = inverse @ position
    topology.verts.layers.float.remove(rest_depth)
    bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
    topology.to_mesh(mesh.data)
    topology.free()
    if mesh.data.has_custom_normals:
        bpy.context.view_layer.objects.active = mesh
        bpy.ops.mesh.customdata_custom_splitnormals_clear()
    mesh.data.update()
    for face in mesh.data.polygons:
        face.use_smooth = True
    return {"subdivided_baseline_crossing_pairs": preexisting_crossings,
            "vertices_with_relief_limited": limited_vertices,
            "new_crossing_pairs": 0}


def read_mesh(path):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path))
    mesh, = (obj for obj in bpy.context.scene.objects if obj.type == "MESH")
    return mesh


def neutral_preview(mesh, directory, prefix):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 20
    scene.cycles.use_denoising = True
    scene.world = bpy.data.worlds.new("Neutral gray")
    background = scene.world.node_tree.nodes["Background"]
    background.inputs[0].default_value = (.16, .16, .16, 1)
    background.inputs[1].default_value = .62
    scene.view_settings.view_transform = "AgX"

    gray = bpy.data.materials.new("Neutral clay")
    shader = gray.node_tree.nodes["Principled BSDF"]
    shader.inputs["Base Color"].default_value = (.39, .39, .39, 1)
    shader.inputs["Roughness"].default_value = .58
    mesh.data.materials.clear()
    mesh.data.materials.append(gray)

    focus = Vector((0, 0, 1.55))
    for name, location, power, size in (
        ("Key", (-1.25, -1.65, 2.58), 105, .72),
        ("Rear key", (1.19, 1.66, 2.43), 100, .74),
        ("Fill", (.78, -1.72, 1.62), 39, .98),
    ):
        lamp = bpy.data.lights.new(name, "AREA")
        lamp.energy, lamp.shape, lamp.size = power, "DISK", size
        obj = bpy.data.objects.new(name, lamp)
        scene.collection.objects.link(obj)
        obj.location = location
        obj.rotation_euler = (focus - obj.location).to_track_quat("-Z", "Y").to_euler()

    camera = bpy.data.objects.new("Whitebox camera", bpy.data.cameras.new("Whitebox camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    camera.data.type = "ORTHO"
    scene.render.resolution_x = scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    for name, center, direction, scale in (
        ("front", (0, 0, .90), (0, -1, .04), 2.0),
        ("back", (0, 0, .90), (0, 1, .08), 2.0),
        ("face", (0, 0, 1.648), (-.06, -1, .02), .29),
        ("face-quarter", (0, 0, 1.54), (-.39, -1, .04), .62),
        ("shoulder-rear", (0, 0, 1.47), (-.30, 1, .13), .73),
    ):
        target = Vector(center)
        camera.location = target + Vector(direction) * 4
        camera.rotation_euler = (target - camera.location).to_track_quat("-Z", "Y").to_euler()
        camera.data.ortho_scale = scale
        scene.render.filepath = str(directory / f"{prefix}-{name}.png")
        bpy.ops.render.render(write_still=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = args.baseline.resolve()
    output = args.output.resolve()
    if source == output:
        parser.error("候选与基线必须使用不同的路径")
    if sha256(source.read_bytes()).hexdigest() != SOURCE_SHA256:
        parser.error("该修整参数只适用于已确认的极阴归一化白模")
    output.parent.mkdir(parents=True, exist_ok=True)
    mesh = read_mesh(source)
    audit = sculpt(mesh)
    bpy.ops.export_scene.gltf(filepath=str(output), export_format="GLB", export_animations=False)
    audit["asset_sha256"] = sha256(output.read_bytes()).hexdigest()
    output.with_suffix(".sculpt.json").write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    if args.preview:
        neutral_preview(read_mesh(source), output.parent, "baseline")
        neutral_preview(read_mesh(output), output.parent, "candidate")


if __name__ == "__main__":
    main()
