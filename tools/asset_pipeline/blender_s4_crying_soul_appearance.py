"""第 096／106 集小体啼魂的眼口轮廓和顺毛层。"""

import math

import numpy as np
from mathutils import Vector


REFINED_COLORS = {
    "gold": ((.094, .064, .007), .79),
    "gold-light": ((.120, .083, .012), .79),
    "guard-hair": ((.085, .049, .010), .81),
    "cream": ((.184, .159, .076), .82),
    "skin": ((.026, .107, .202), .55),
    "nose": ((.191, .017, .024), .47),
    "mouth": ((.069, .008, .018), .57),
    "eyelid": ((.013, .032, .063), .53),
    "iris": ((.58, .259, .023), .30),
    "red-fur": ((.263, .012, .009), .76),
    "forehead-red": ((.118, .013, .008), .81),
    "nostril": ((.015, .002, .004), .68),
}


def fur_pattern(u, v):
    turn = .32 * np.sin(math.tau * (2 * v + 3 * u)) + .42 * np.sin(math.tau * (7 * u - v))
    primary = np.sin(math.tau * (77 * u + .5 * v + turn))
    secondary = np.cos(math.tau * (133 * u - 1.6 * v + .53 * turn))
    long_grain = .54 * primary + .27 * secondary + .19 * np.sin(math.tau * (38 * u - .8 * v))
    shadows = np.cos(math.tau * (11 * u + 1.16 * v + turn))
    return .75 + .19 * long_grain + .16 * shadows, .012 * long_grain + .005 * shadows


def sweep_lock(q, bone, start, end, width, material, *, lateral=(1, 0, 0), rise=-.002):
    start, end = Vector(start), Vector(end)
    belly = start.lerp(end, .43)
    belly.y += rise
    shoulder = start.lerp(end, .75)
    shoulder.y += rise * .65
    resolution = q.resolution
    try:
        q.resolution = 8 if resolution >= 18 else 6
        q.sweep(bone, ((start, width * .59, width * .44), (belly, width, width * .66),
                       (shoulder, width * .66, width * .38), (end, width * .09, width * .09)),
                material, lateral=lateral)
    finally:
        q.resolution = resolution


def shaped_face_mask(q):
    stations = (
        (.498, -.111, .018, .015), (.502, -.116, .043, .024), (.509, -.118, .056, .037),
        (.519, -.121, .062, .049), (.527, -.118, .063, .054), (.536, -.111, .072, .054),
        (.545, -.104, .082, .052), (.557, -.099, .095, .051), (.569, -.095, .103, .051),
        (.583, -.090, .105, .052), (.594, -.086, .103, .049), (.607, -.086, .091, .046),
        (.619, -.080, .064, .039), (.626, -.071, .023, .014), (.628, -.063, .010, .007),
    )
    first, count = len(q.points), q.resolution
    for z, center, span, depth in stations:
        for i in range(count):
            angle = math.tau * i / count
            y = center + depth * math.sin(angle)
            q.points.append(Vector((span * math.cos(angle), y, z)))
    q.close_rings("Head", "skin", first, count, [(z - .498) / .130 for z, _, _, _ in stations])


def sculpt_face(q, lod):
    q.loft("Head", (0, .007, .437), (0, .008, .703), .136, .139, "gold", (
        (0, .35), (.06, .55), (.12, .70), (.19, .83), (.27, .92), (.35, .977), (.43, 1),
        (.51, 1), (.59, .981), (.67, .941), (.74, .876), (.81, .786), (.87, .666), (.92, .531),
        (.96, .368), (1, .14),
    ), direction_hint=(1, 0, 0))
    shaped_face_mask(q)
    q.shell("Jaw", (0, -.115, .503), .085, .010, .052, "skin", axis=(0, -1, .09))
    q.sweep("Head", (((-.009, -.018, .644), .053, .038), ((-.004, -.017, .671), .044, .033),
                     ((.002, -.015, .691), .029, .024), ((.009, -.009, .710), .018, .014),
                     ((.020, .000, .728), .009, .008), ((.031, .006, .743), .001, .001)), "gold")
    for i in range((13, 9, 5)[lod]):
        fraction = i / ((13, 9, 5)[lod] - 1) - .5
        sweep_lock(q, "Head", (fraction * .109, -.077 + .025 * abs(fraction), .657),
                   (.008 + fraction * .055, -.049 + .025 * abs(fraction), .703 - .046 * abs(fraction)),
                   .0069, "gold", rise=-.005)
    for i in range(3):
        x = .0005 + (i - 1) * .004
        sweep_lock(q, "Head", (x, -.114, .626), (x + .003, -.090, .670 - .005 * abs(i - 1)),
                   .003, "forehead-red", rise=-.007)
    q.shell("Head", (0, -.155, .553), .049, .016, .027, "nose", axis=(0, -1, -.17))
    for side in (-1, 1):
        sculpt_eye(q, side)
        q.shell("Head", (side * .011, -.174, .548), .009, .0077, .0048, "nostril", axis=(side * .39, -1, -.32))
        q.sweep("Jaw", [((side * x, y, z), w, w * .72) for x, y, z, w in (
            (.0002, -.171, .520, .0017), (.016, -.169, .518, .0015), (.033, -.155, .513, .0018),
            (.047, -.143, .509, .0022), (.052, -.134, .508, .0025), (.054, -.134, .511, .0012),
        )], "mouth", lateral=(0, 1, 0))
        q.shell("Head", (side * .123, -.012, .552), .038, .018, .014, "skin", axis=(side * .81, -.12, .04))
        q.shell("Head", (side * .137, -.018, .551), .010, .012, .009, "eyelid", axis=(side, -.40, .04))
        comb_cheek(q, lod, side)


def sculpt_eye(q, side):
    axis = (side * .18, -1, .025)
    q.shell("Head", (side * .056, -.121, .582), .049, .026, .035, "eyelid", axis=axis)
    q.shell("Head", (side * .053, -.141, .579), .016, .020, .027, "iris", axis=axis)
    q.shell("Head", (side * .052, -.147, .585), .010, .012, .015, "pupil", axis=axis)
    contour = ((.024, -.138, .578, .002), (.035, -.148, .590, .003), (.053, -.151, .597, .0043),
               (.073, -.142, .599, .0039), (.087, -.132, .594, .003), (.094, -.123, .585, .001))
    q.sweep("Head", [((side * x, y, z), w, w) for x, y, z, w in contour], "eyelid", lateral=(0, 1, 0))


def comb_cheek(q, lod, side):
    count = (11, 7, 5)[lod]
    for i in range(count):
        fraction = i / (count - 1)
        sweep_lock(q, "Head", (side * (.018 + .056 * fraction), -.121 + .018 * fraction, .617 - .003 * fraction),
                   (side * (.034 + .057 * fraction), -.117 + .032 * fraction, .640 - .017 * fraction),
                   .0046, "cream", rise=-.004)
    count = (22, 15, 9)[lod]
    for i in range(count):
        fraction = i / (count - 1)
        ripple = math.sin(i * 3.61)
        sweep_lock(q, "Head", (side * (.050 + .048 * fraction), -.108 + .046 * fraction, .498 + .075 * fraction),
                   (side * (.088 + .048 * fraction), -.053 + .052 * fraction, .481 + .087 * fraction + .004 * ripple),
                   .010, "gold-light" if i % 3 == 1 else "gold", lateral=(0, 0, 1), rise=-.006)
    for i in range((8, 5, 3)[lod]):
        fraction = i / ((8, 5, 3)[lod] - 1)
        sweep_lock(q, "Head", (side * (.059 + .027 * fraction), -.127 + .016 * fraction, .531 + .032 * fraction),
                   (side * (.092 + .028 * fraction), -.092 + .051 * fraction, .535 + .030 * fraction),
                   .0065, "cream", lateral=(0, 0, 1), rise=-.006)
    for i in range((7, 5, 3)[lod]):
        x = .004 + .0053 * i
        sweep_lock(q, "Jaw", (side * x, -.118 + .22 * x, .496),
                   (side * (x + .011), -.083 + .08 * x, .472 + .30 * x + .002 * math.sin(i)), .0042, "cream")


def comb_mantle(q, lod):
    count = (36, 25, 16)[lod]
    for i in range(count):
        angle = math.tau * i / count
        x, y = math.cos(angle), math.sin(angle)
        sweep_lock(q, "Chest", (.066 * x, .008 + .059 * y, .415),
                   (.104 * x, .008 + .101 * y, .348 + .013 * math.sin(i * 5.12)), .012,
                   "gold-light" if i % 3 == 1 else "gold", lateral=(y, -x, 0), rise=.004 * y)
    for side in (-1, 1):
        for i in range((7, 5, 3)[lod]):
            x = .024 + .008 * i
            sweep_lock(q, "Chest", (side * x, -.082 + .26 * x, .390),
                       (side * (x + .014), -.092 + .17 * x, .350 + .18 * x + .005 * math.sin(i)),
                       .0064, "cream" if i % 3 == 1 else "gold-light", rise=-.004)


def brush_tail(q, lod):
    q.sweep("TailTuft", (((.066, .304, .454), .015, .017), ((.054, .277, .469), .026, .027),
                         ((.038, .243, .473), .033, .025), ((.028, .211, .463), .026, .020),
                         ((.014, .182, .443), .007, .007), ((.012, .173, .435), .0015, .0018)), "red-fur")
    count = (21, 14, 9)[lod]
    for i in range(count):
        angle = math.tau * i / count
        x, z = math.cos(angle), math.sin(angle)
        sweep_lock(q, "TailTuft", (.045 + .022 * x, .264, .470 + .022 * z),
                   (.012 + .017 * x, .173 + .012 * math.sin(i * 2.54), .436 + .021 * z),
                   .0068, "red-fur", lateral=(z, 0, -x))
