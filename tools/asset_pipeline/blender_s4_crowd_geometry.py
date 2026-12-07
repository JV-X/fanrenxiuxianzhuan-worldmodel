"""群演零件的封闭网格、可重定向蒙皮与分层缝线。"""

import math
from collections import defaultdict

import bmesh
import bpy
from mathutils import Vector

from blender_rig import add_chains, add_deformer, new_armature


SCALES = (1.0, 0.67, 0.40)
SIDES = ((-1, "Right"), (1, "Left"))


def blend(first, second, fraction):
    fraction = max(0.0, min(1.0, fraction))
    if first == second or fraction == 0.0:
        return {first: 1.0}
    if fraction == 1.0:
        return {second: 1.0}
    return {first: 1 - fraction, second: fraction}


class Parts:
    def __init__(self, rig, materials, lod):
        self.rig = rig
        self.materials = materials
        self.lod = lod
        self.vertices = []
        self.weights = []
        self.faces = []
        self.face_materials = []
        self.uv = []

    def detail(self, sides):
        return max(6, int(sides * SCALES[self.lod]) // 2 * 2)

    def ring_shell(self, rings, material, weights, sides=20):
        start = len(self.vertices)
        self.vertices.extend(point for ring in rings for point in ring)
        self.weights.extend(weight for ring in weights for weight in ring)
        r_count = len(rings)

        def face(indices, uv):
            self.faces.append(tuple(start + index for index in indices))
            self.face_materials.append(material)
            self.uv.append(uv)

        for layer in range(r_count - 1):
            for i in range(sides):
                j = (i + 1) % sides
                face(
                    (layer * sides + i, layer * sides + j, (layer + 1) * sides + j, (layer + 1) * sides + i),
                    ((i / sides, layer / (r_count - 1)), ((i + 1) / sides, layer / (r_count - 1)),
                     ((i + 1) / sides, (layer + 1) / (r_count - 1)), (i / sides, (layer + 1) / (r_count - 1))),
                )
        for layer in (0, r_count - 1):
            indices = range(sides) if layer else reversed(range(sides))
            indices = list(indices)
            face((layer * sides + i for i in indices), tuple(
                (0.5 + 0.48 * math.cos(math.tau * i / sides), 0.5 + 0.48 * math.sin(math.tau * i / sides)) for i in indices
            ))

    def loft(self, rows, material, weights, *, sides=20):
        """米制水平截面成壳，逐截面给各主骨或随动骨权重。"""
        sides = self.detail(sides)
        rings = [[(x + rx * math.cos(angle), y + ry * math.sin(angle), z)
                  for angle in (math.tau * i / sides for i in range(sides))]
                 for z, x, y, rx, ry in rows]
        self.ring_shell(rings, material, [[weight] * sides for weight in weights], sides)

    def pipe(self, rows, material, weights, *, sides=16):
        """沿曲线制作护臂、垂发、佩带。"""
        sides = self.detail(sides)
        rings = []
        for index, (point, rx, ry) in enumerate(rows):
            previous = Vector(rows[max(0, index - 1)][0])
            following = Vector(rows[min(len(rows) - 1, index + 1)][0])
            axis = (following - previous).normalized()
            # 以 Y 轴为主要参照，让同一条带子在不同细节层级下保持扁平方向。
            x = Vector((0, 1, 0)).cross(axis)
            if x.length < 1e-6:
                x = Vector((1, 0, 0)).cross(axis)
            x.normalize()
            y = axis.cross(x)
            rings.append([Vector(point) + x * rx * math.cos(angle) + y * ry * math.sin(angle)
                          for angle in (math.tau * i / sides for i in range(sides))])
        self.ring_shell(rings, material, [[weight] * sides for weight in weights], sides)

    def ellipsoid(self, center, radii, material, weight, *, sides=20, rows=9):
        x, y, z = center
        rx, ry, rz = radii
        count = max(4, int(rows * SCALES[self.lod]))
        samples = [(z + rz * math.sin(phi), x, y, rx * math.cos(phi), ry * math.cos(phi))
                   for phi in (-1.50 + 3.0 * i / (count - 1) for i in range(count))]
        self.loft(samples, material, [weight] * count, sides=sides)

    def finish(self, name):
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.vertices, [], self.faces)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.collection.objects.link(obj)
        slots = {key: index for index, key in enumerate(dict.fromkeys(self.face_materials))}
        for key in slots:
            mesh.materials.append(self.materials[key])
        uv = mesh.uv_layers.new(name="UVMap")
        for polygon, material, points in zip(mesh.polygons, self.face_materials, self.uv, strict=True):
            polygon.material_index = slots[material]
            polygon.use_smooth = True
            for loop, point in zip(polygon.loop_indices, points, strict=True):
                uv.uv[loop].vector = point
        topology = bmesh.new()
        try:
            topology.from_mesh(mesh)
            bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
            topology.to_mesh(mesh)
        finally:
            topology.free()
        grouped = defaultdict(list)
        for index, weights in enumerate(self.weights):
            for name, weight in weights.items():
                grouped[name, round(weight, 6)].append(index)
        groups = {}
        for (name, weight), indices in grouped.items():
            group = groups.get(name) or obj.vertex_groups.new(name=name)
            groups[name] = group
            group.add(indices, weight, "REPLACE")
        mesh.update()
        add_deformer(obj, self.rig)
        return obj


def make_rig(profile):
    height = profile.height
    shoulder = profile.shoulder
    hip_x = profile.hip * .52
    wrist = shoulder + height * .269
    elbow = shoulder + height * .135
    specs = [
        ("Hips", None, (0, .026, height * .513), (0, .022, height * .572)),
        ("Spine", "Hips", (0, .022, height * .572), (0, .014, height * .675)),
        ("Chest", "Spine", (0, .014, height * .675), (0, .004, height * .775)),
        ("Neck", "Chest", (0, .004, height * .775), (0, .004, height * .831)),
        ("Head", "Neck", (0, .004, height * .831), (0, .006, height * .982)),
        ("HairTail", "Head", (0, .055, height * .94), (0, .109, height * .79)),
        ("RobeBack", "Hips", (0, .050, height * .53), (0, .10, height * .30)),
    ]
    for side, label in SIDES:
        upper_name, lower_name, foot_name = (f"{label}_{item}" for item in ("UpperLeg", "LowerLeg", "Foot"))
        legs = [(side * hip_x, .021, height * .51), (side * hip_x * 1.12, .005, height * .275),
                (side * hip_x * 1.15, .025, height * .065), (side * hip_x * 1.15, -.081, height * .026),
                (side * hip_x * 1.15, -.134, height * .023)]
        specs.extend((name, parent, first, second) for name, parent, first, second in zip(
            (upper_name, lower_name, foot_name, f"{label}_Toes"),
            ("Hips", upper_name, lower_name, foot_name), legs[:-1], legs[1:], strict=True,
        ))
        arm = [(side * shoulder, .0, height * .773), (side * elbow, .0, height * .773),
               (side * wrist, .0, height * .773), (side * (wrist + .105), -.009, height * .773)]
        previous = f"{label}_Shoulder"
        specs.append((previous, "Chest", (side * shoulder * .25, 0, height * .773), arm[0]))
        for kind, first, second in zip(("UpperArm", "LowerArm", "Hand"), arm[:-1], arm[1:], strict=True):
            name = f"{label}_{kind}"
            specs.append((name, previous, first, second))
            previous = name
        specs.append((f"{label}_Sleeve", f"{label}_LowerArm", arm[2], (side * wrist, 0, height * .697)))
    rig = new_armature("S4CrowdRig")
    add_chains(rig, specs)
    return rig


def body_pieces(parts, profile):
    h, w, hip, shoulder = profile.height, profile.waist, profile.hip, profile.shoulder
    parts.loft(
        [(h * t, 0, .01, rx, ry) for t, rx, ry in ((.48, hip * .80, .076), (.54, hip * .90, .085),
         (.63, w * .9, .075), (.72, shoulder * .83, .088), (.773, shoulder * .94, .070), (.796, .045, .044))],
        "inner", [{"Hips": 1}, {"Hips": 1}, blend("Spine", "Chest", .48), {"Chest": 1}, {"Chest": 1}, {"Chest": 1}],
    )
    parts.loft([(h * t, 0, 0, rx, ry) for t, rx, ry in ((.787, .039, .038), (.812, .041, .041),
                       (.841, .045, .046))], "skin", [{"Neck": 1}] * 3, sides=18)
    for side, label in SIDES:
        x = side * hip * .6
        upper, lower, foot, toes = (f"{label}_{part}" for part in ("UpperLeg", "LowerLeg", "Foot", "Toes"))
        parts.loft([(h * t, x, y, rx, ry) for t, y, rx, ry in ((.051, .02, .038, .041), (.11, .019, .046, .049),
                    (.25, .004, .051, .055), (.30, .004, .055, .058), (.40, .012, .066, .069),
                    (.482, .02, .075, .073), (.515, .023, .076, .075))],
                   "inner", [{lower: 1}, {lower: 1}, blend(lower, upper, .3), blend(lower, upper, .64),
                             {upper: 1}, {upper: 1}, blend(upper, "Hips", .28)], sides=16)
        # 一条闭合鞋壳覆盖前掌，跨趾根平滑过渡，鞋底接地为 0。
        parts.pipe([((x, y, z), rx, rz) for y, z, rx, rz in (
            (.066, .041, .036, .041), (.034, .041, .047, .041), (-.024, .036, .049, .036),
            (-.072, .033, .047, .033), (-.111, .027, .045, .027), (-.149, .022, .030, .022),
        )], "boots", [{foot: 1}, {foot: 1}, {foot: 1}, blend(foot, toes, .32), blend(foot, toes, .86), {toes: 1}], sides=16)
        parts.loft([(.068, x, .012, .047, .050), (h * .094, x, .016, .038, .042),
                    (h * .122, x, .016, .042, .044)], "boots", [{foot: 1}, {lower: 1}, {lower: 1}], sides=16)
        wrist, z = shoulder + h * .269, h * .773
        hand = {f"{label}_Hand": 1}
        parts.ellipsoid((side * (wrist + .057), -.004, z), (.059, .027, .033), "skin", hand, sides=16, rows=7)
        parts.ellipsoid((side * (wrist + .035), -.022, z - .017), (.032, .019, .018), "skin", hand, sides=12, rows=5)


def face_pieces(parts, profile, appearance, hair_style):
    h, s = profile.height, profile.head
    head = {"Head": 1}
    origin = h * .825
    shape = ((.002, .035, .038), (.015, .047, .054), (.033, .061, .061), (.054, .072, .068),
             (.080, .078, .070), (.100, .077, .072), (.122, .078, .071), (.146, .073, .066),
             (.165, .051, .049), (.177, .027, .026))
    count = parts.detail(40)
    rings = []
    for index, (z, rx, ry) in enumerate(shape):
        jaw = appearance["jaw"] if index < 4 else 1
        ring = []
        for direction in range(count):
            angle = math.tau * direction / count
            x, side = math.cos(angle), math.sin(angle)
            nose = math.exp(-(x / .19) ** 2 - ((z - .066) / .022) ** 2) * .019 * appearance["nose"]
            mullion = (nose if side < 0 else 0)
            ring.append((s * rx * jaw * x, s * (ry * side - mullion), origin + s * z))
        rings.append(ring)
    parts.ring_shell(rings, "skin", [[head] * count for _ in rings], count)
    for side, _ in SIDES:
        xx = side * .033 * s
        parts.ellipsoid((side * .072 * s, .001, origin + .070 * s), (.013 * s, .015 * s, .022 * s), "skin", head,
                        sides=14, rows=6)
        parts.ellipsoid((xx, -.063 * s, origin + .085 * s), (.017 * s, .008 * s, .0058 * s), "eyes", head,
                        sides=14, rows=5)
        parts.ellipsoid((xx + side * .001, -.071 * s, origin + .085 * s), (.0053 * s, .0028 * s, .0053 * s),
                        "brows", head, sides=12, rows=5)
        parts.pipe([((xx + side * dx * s, y * s, origin + (z * s)), .0046 * s, .0042 * s) for dx, y, z in
                    ((-.016, -.065, .099), (0, -.072, .104 * appearance["brow"] ** .14), (.017, -.056, .102))],
                   "brows", [head] * 3, sides=8)
    parts.ellipsoid((0, -.057 * s, origin + .036 * s), (.022 * s, .009 * s, .0055 * s), "lips", head,
                    sides=16, rows=5)
    # 头顶分缝，后颈发层从侧脸退让，不遮五官。
    parts.loft([(origin + s * z, x * s, y * s, s * rx, s * ry) for z, x, y, rx, ry in (
        (.105, 0, .041, .066, .043), (.128, 0, .027, .082, .057), (.150, -.003, .012, .081, .069),
        (.173, -.006, .008, .064, .058), (.193, -.004, .008, .038, .036), (.201, 0, .012, .018, .018),
    )], "hair", [head] * 6, sides=28)
    for side, _ in SIDES:
        parts.pipe([((side * s * x, s * y, origin + s * z), s * a, s * b) for x, y, z, a, b in (
            (.035, -.048, .165, .014, .012), (.059, -.045, .144, .018, .010),
            (.070, -.016, .114, .013, .009), (.066, .022, .084, .007, .009),
        )], "hair", [head] * 4, sides=14)
    if hair_style == "pony":
        tail = {"HairTail": 1}
        parts.pipe([((s * x, s * y, origin + s * z), s * a, s * b) for x, y, z, a, b in (
            (0, .059, .176, .038, .026), (.009, .085, .136, .034, .022), (.021, .092, .072, .025, .017),
            (.028, .109, -.009, .020, .016), (.020, .103, -.081, .007, .009),
        )], "hair", [head, blend("Head", "HairTail", .45), tail, tail, tail], sides=16)
        parts.ellipsoid((0, .067 * s, origin + .166 * s), (.038 * s, .025 * s, .012 * s),
                        "trim", head, sides=14, rows=6)
    else:
        bun = .039 if hair_style == "crown" else .030
        parts.ellipsoid((-.007 * s, .016 * s, origin + .207 * s), (bun * s, .028 * s, .028 * s),
                        "hair", head, sides=22, rows=8)
        if hair_style == "crown":
            parts.loft([(origin + z * s, 0, .014 * s, size * s, size * .72 * s) for z, size in
                         ((.184, .041), (.201, .035), (.221, .028), (.229, .014))], "trim", [head] * 4, sides=12)
            parts.pipe([((x * s, .016 * s, origin + z * s), s * .0028, s * .0031)
                        for x, z in ((-.070, .198), (0, .204), (.063, .208))], "metal", [head] * 3, sides=8)


def robe_pieces(parts, profile, faction, trim_style, faction_id):
    h, hip, waist, shoulder = profile.height, profile.hip, profile.waist, profile.shoulder
    torso_weights = [{"Hips": 1}, blend("Hips", "Spine", .54), {"Spine": 1},
                     blend("Spine", "Chest", .45), {"Chest": 1}, {"Chest": 1}, {"Chest": 1}]
    parts.loft([(h * t, 0, y, rx, ry) for t, y, rx, ry in (
        (.481, .01, hip * 1.035, .102), (.535, .01, hip * .94, .104), (.573, .009, waist * 1.05, .102),
        (.638, .012, waist * 1.06, .103), (.708, .01, shoulder * .93, .111), (.764, .006, shoulder * 1.04, .085),
        (.806, .005, .052, .049),
    )], "robe", torso_weights, sides=28)
    # 两片覆襟与胸腰错缝，外侧有窄滚边。
    for side, color in ((-1, "dark"), (1, "trim")):
        rows = [((x * side, y, t * h), rx, ry) for x, y, t, rx, ry in (
            (.040, -.042, .804, .024, .012), (.056, -.082, .755, .029, .013),
            (.027, -.108, .713, .026, .012), (-.025, -.108, .672, .022, .010),
            (-.061, -.098, .627, .020, .009), (-.068, -.096, .571, .016, .009),
        )]
        parts.pipe(rows, color, [{"Chest": 1}] * 3 + [blend("Chest", "Spine", .5), {"Spine": 1}, {"Spine": 1}], sides=12)
    waist_rows = [(h * t, 0, .011, waist * factor, .1 + trim) for t, factor, trim in
                  ((.542, 1.075, .015), (.555, 1.09, .018), (.576, 1.085, .018), (.587, 1.07, .015))]
    parts.loft(waist_rows, "dark", [{"Spine": 1}] * 4, sides=26)
    parts.ellipsoid((-.022, -.106, h * .566), (.032, .012, .025), "metal", {"Spine": 1}, sides=14, rows=6)

    style = {
        "huangfeng": (.24, .073, -.014), "modao": (.31, .060, -.029),
        "xinggong": (.185, .096, .006), "luoyun": (.21, .076, .016),
        "mulan": (.285, .062, .029),
    }
    hem, panel_width, slant = style[faction_id]
    for side, label in SIDES:
        sleeve = f"{label}_Sleeve"
        upper, lower, elbow, wrist = f"{label}_UpperArm", f"{label}_LowerArm", shoulder + h * .135, shoulder + h * .269
        z = h * .773
        cuff = faction.cuff * (.92 + .12 * trim_style)
        profile_rows = (
            (shoulder * .73, z - .007, .036, .026), (shoulder + .012, z - .006, .059, .051),
            (shoulder + .054, z - .007, .071, .058), (elbow - .04, z - .015, .073, .064), (elbow + .044, z - .017, .081, .071),
            (wrist - .053, z - .021, cuff, cuff * .87), (wrist, z - .022, cuff, cuff * .86),
        )
        rows = [((x * side, .003, height), a, b) for x, height, a, b in profile_rows]
        weights = [{"Chest": 1}, blend("Chest", upper, .44), {upper: 1}, blend(upper, lower, .27), {lower: 1},
                   blend(lower, sleeve, .44), blend(lower, sleeve, .59)]
        parts.pipe(rows, "robe", weights, sides=20)
        parts.pipe([((side * (wrist - .028), .003, z - .022), cuff * 1.02, cuff * .89),
                    ((side * wrist, .003, z - .022), cuff * 1.02, cuff * .89)], "trim",
                   [blend(lower, sleeve, .55)] * 2, sides=20)
        parts.pipe([((side * (wrist - .013), 0, z), .036, .039),
                    ((side * (wrist + .033), 0, z), .034, .035)], "dark",
                   [blend(lower, f"{label}_Hand", .22), {f"{label}_Hand": 1}], sides=14)

        # 每侧袍脚和滚边在膝部跟随同侧小腿，向上过渡至大腿及髋。
        upper_leg = f"{label}_UpperLeg"
        lower_leg = f"{label}_LowerLeg"
        transition = .30 + max(0, 1.75 - h) * .80

        def leg_weights(level):
            return blend(upper_leg, lower_leg, (.405 - level) / transition)

        outer = faction.hem * (.93 + trim_style * .16)
        rows = [(h * t, side * x, y, rx, ry) for t, x, y, rx, ry in (
            (.24 + .020 * trim_style, hip * .68, -.011, max(.083, outer * .41), outer * .66),
            (.30, hip * .67, .005, max(.086, outer * .41), outer * .62),
            (.36, hip * .64, .010, max(.088, outer * .40), .123),
            (.44, hip * .59, .011, max(.092, outer * .40), .112), (.53, hip * .40, .012, waist * .72, .109),
            (.558, hip * .39, .013, waist * .65, .105),
        )]
        outer_weights = [leg_weights(z / h) for z, *_ in rows[:3]]
        parts.loft(rows, "robe", outer_weights + [blend(upper_leg, "Hips", .12), blend(upper_leg, "Hips", .83),
                   {"Hips": 1}], sides=26)
        bottom = rows[0]
        trim_rows = [bottom, (bottom[0] + .018, *bottom[1:3], bottom[3] * 1.018, bottom[4] * 1.018)]
        parts.loft(trim_rows, "trim", [leg_weights(z / h) for z, *_ in trim_rows], sides=26)

        # 前垂幅和后披片在腰带下开衩，每片随同侧腿屈曲。腰口仍保持门派原有剪裁。
        offset = trim_style * .014 + side * slant * .18
        front_rows = [(h * t, side * hip * x, y, panel_width * width, depth) for t, x, y, width, depth in (
            (hem + offset, .66, -.138, .43, .014), (hem + .035 + offset, .64, -.140, .42, .016),
            (.38, .58, -.143, .40, .018), (.47, .48, -.111, .40, .019),
            (.562, .37, -.109, .39, .016),
        )]
        front_weights = [leg_weights(z / h) for z, *_ in front_rows[:3]] + [blend(upper_leg, "Hips", .54), {"Hips": 1}]
        parts.loft(front_rows, "dark", front_weights, sides=16)
        parts.pipe([((x + side * rx * .8, y - ry * .78, z), .006, .005) for z, x, y, rx, ry in front_rows],
                   "trim", front_weights, sides=8)

        cape = [(h * t, side * hip * x, y, rx, ry) for t, x, y, rx, ry in (
            (.303 + .055 * trim_style, .64, .172, hip * .37, .017), (.405, .59, .150, hip * .44, .019),
            (.51, .43, .117, hip * .41, .018), (.555, .35, .100, waist * .34, .018),
        )]
        parts.loft(cape, "robe", [leg_weights(cape[0][0] / h), {upper_leg: 1},
                                   blend(upper_leg, "Hips", .72), {"Hips": 1}], sides=16)


def accessory_pieces(parts, profile, name):
    h, hip = profile.height, profile.hip
    waist = {"Spine": 1}
    if name == "satchel":
        parts.ellipsoid((hip * .68, -.075, h * .49), (.058, .043, .058), "leather", waist, sides=18, rows=9)
        parts.pipe([((hip * .68, -.098, h * .51), .049, .010),
                    ((hip * .64, -.11, h * .49), .043, .014)], "trim", [waist] * 2, sides=14)
    elif name == "talisman":
        parts.pipe([((-.06, -.113, h * .555), .011, .022), ((-.07, -.131, h * .495), .012, .033),
                    ((-.093, -.128, h * .462), .010, .016)], "metal", [waist] * 3, sides=10)
        parts.ellipsoid((-.07, -.129, h * .498), (.017, .013, .021), "jade", waist, sides=12, rows=6)
    else:
        chest = {"Chest": 1}
        for i in range(7):
            x = (i - 3) * .019
            parts.ellipsoid((x, -.110, h * .693 + x * x * 8), (.010, .010, .010), "jade",
                            chest, sides=10, rows=5)
        parts.ellipsoid((0, -.122, h * .671), (.014, .009, .024), "metal", chest, sides=12, rows=6)
