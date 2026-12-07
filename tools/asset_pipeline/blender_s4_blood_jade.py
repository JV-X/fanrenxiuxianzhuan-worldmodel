"""按第 112 集制作血玉蜘蛛的灰白甲、暗眼和钩足。"""

import math

from mathutils import Vector


BLOOD_JADE_SPIDER = "blood-jade-spider"
JADE_PALETTE = {
    "jade-shell": ((.57, .73, .75), .02, .28),
    "jade-joint": ((.24, .44, .45), .02, .35),
    "jade-claw": ((.22, .40, .48), .015, .27),
    "jade-eye": ((.008, .019, .019), 0, .16),
}

LEG_CENTERS = (
    ((.45, -.52, .75), (.91, -.94, 1.82), (1.82, -1.37, 1.07), (2.19, -1.61, .015)),
    ((.53, -.29, .83), (1.00, -.56, 1.89), (1.92, -.68, 1.00), (2.40, -.80, .015)),
    ((.60, .02, .93), (.96, .34, 1.72), (1.69, .65, .91), (2.14, .83, .015)),
    ((.56, .28, .96), (.88, .77, 1.61), (1.44, 1.13, .81), (1.83, 1.47, .015)),
)


def add_jade_shell(design, sides):
    design.bones.extend([
        ("Trunk", None, (0, .28, .88), (0, -.24, .95)),
        ("Abdomen", "Trunk", (0, .22, .96), (0, .91, 1.18)),
        ("Face", "Trunk", (0, -.24, .95), (0, -.71, 1.05)),
    ])
    design.sweep("Abdomen", (
        ((0, .06, .94), .29, .25), ((0, .38, 1.09), .57, .44),
        ((0, .67, 1.17), .73, .60), ((0, 1.02, 1.22), .70, .61),
        ((0, 1.30, 1.23), .53, .51), ((0, 1.47, 1.21), .28, .29),
        ((0, 1.54, 1.18), .08, .11),
    ), "jade-shell")
    design.sweep("Trunk", (
        ((0, -.66, .77), .18, .14), ((0, -.47, .78), .43, .25),
        ((0, -.21, .84), .57, .34), ((0, .13, .94), .58, .37),
        ((0, .37, .97), .41, .32), ((0, .58, .98), .23, .20),
    ), "jade-joint")
    design.sweep("Abdomen", (
        ((0, .19, .81), .29, .14), ((0, .42, .76), .49, .22),
        ((0, .76, .77), .57, .26), ((0, 1.10, .87), .49, .20),
        ((0, 1.32, 1.00), .27, .16),
    ), "jade-joint")
    design.sweep("Face", (
        ((0, -.97, 1.05), .15, .12), ((0, -.90, 1.12), .33, .20),
        ((0, -.76, 1.19), .50, .25), ((0, -.57, 1.25), .46, .28),
        ((0, -.41, 1.24), .41, .25), ((0, -.27, 1.19), .28, .17),
    ), "jade-shell")
    for label, side in sides:
        for x, y, z, size in ((.24, -.934, 1.10, .056), (.40, -.856, 1.16, .070)):
            axis = (side * .35, -.92, -.07)
            design.shell("Face", (side * x, y + .036, z), .146, size * 1.35, size * 1.46, "jade-shell", axis)
            design.shell("Face", (side * x, y - .033, z), .085, size, size * .84, "jade-eye", axis)
        add_mouthparts(design, label, side)
        for index, centers in enumerate(LEG_CENTERS, 1):
            add_jade_leg(design, label, side, index, centers)


def add_mouthparts(design, label, side):
    fang = f"Fang.{label}"
    a, b = (side * .22, -.82, .92), (side * .17, -1.01, .48)
    design.bones.append((fang, "Face", a, b))
    design.sweep(fang, (
        (a, .089, .078), ((side * .26, -.95, .81), .101, .089),
        ((side * .25, -1.04, .66), .073, .064), ((side * .21, -1.07, .53), .034, .041),
        (b, .012, .014),
    ), "jade-claw")
    design.sweep("Face", (
        ((side * .36, -.75, .93), .080, .075), ((side * .42, -.87, .79), .10, .079),
        ((side * .41, -.94, .60), .065, .052), ((side * .36, -.96, .51), .015, .016),
    ), "jade-joint")


def add_jade_leg(design, label, side, index, centers):
    points = [Vector((side * x, y, z)) for x, y, z in centers]
    bones = design.chain(f"Leg{index}.{label}", "Trunk", points)
    regular_profile = ((-.12, .62), (0, .98), (.19, 1), (.43, .79), (.72, .69), (.96, .64), (1.08, .43))
    claw_profile = ((-.13, .61), (0, .90), (.18, 1), (.40, .83), (.62, .55), (.83, .27), (1, .058))
    for segment, bone in enumerate(bones):
        a, b = points[segment:segment + 2]
        width = (.143, .164, .139)[segment] * (1.04 if index <= 2 else .94)
        profile = claw_profile if segment == 2 else regular_profile
        stations = []
        for along, scale in profile:
            center = a.lerp(b, along)
            if segment == 2:
                # 镜头中足端先向外撑开，靠近地面时勾回。
                center.x += side * .18 * math.sin(math.pi * max(0, along))
                center.y -= .061 * math.sin(math.pi * max(0, along))
            stations.append((center, width * scale, width * scale * .76))
        design.sweep(bone, stations, "jade-claw" if segment == 2 else "jade-shell")
        if segment:
            design.shell(bone, a, .252 - segment * .03, width * .93, width * .95, "jade-joint", axis=b - a)
