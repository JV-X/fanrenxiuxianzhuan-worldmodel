"""在山鸦的三档 GLB 中追加自由补全栖落样板，保留原两动作。"""

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import struct

import numpy as np

from crow_glb import PARAMETERS, accessor, foot_meshes, matrices, mix_sample, normalized, transformed_feet

from inputs import read_glb
from paths import CANDIDATE, INPUT, local_input
UP = np.array((0., 1., 0.))
X = np.array((1., 0., 0.))
BRANCH_RADIUS = .247
CROWN = -.36
SLOPE = math.radians(12)
SLOPE_RISE = math.tan(SLOPE)
LOCK = .78
DURATION = 1.2
MODEL = (("branch", "mountain-crow-03-perch"), ("slope", "mountain-crow-04-slope"))


def ease(x, start, end):
    t = np.clip((x - start) / (end - start), 0., 1.)
    return t * t * (3. - 2. * t)


def turn(axis, radians):
    return np.append(normalized(axis) * math.sin(radians / 2), math.cos(radians / 2))


def product(a, b):
    vector = a[3] * b[:3] + b[3] * a[:3] + np.cross(a[:3], b[:3])
    return normalized(np.append(vector, a[3] * b[3] - a[:3] @ b[:3]))


def inverse(q):
    return q * (-1., -1., -1., 1.)


def rotate(q, v):
    uv = np.cross(q[:3], v)
    return v + 2 * (q[3] * uv + np.cross(q[:3], uv))


def aim(source, target):
    start, end = normalized(source), normalized(target)
    quat = np.append(np.cross(start, end), 1 + start @ end)
    assert np.linalg.norm(quat) > .01, "腿骨目标方向突然反转"
    return normalized(quat)


def interpolate(a, b, t):
    if a @ b < 0:
        b = -b
    return normalized(a + (b - a) * t)


def emit_glb(path, doc, binary):
    doc["buffers"] = [{"byteLength": len(binary)}]
    payload = json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode()
    payload += b" " * (-len(payload) % 4)
    binary = bytes(binary) + b"\0" * (-len(binary) % 4)
    path.write_bytes(struct.pack("<4sIII4s", b"glTF", 2, 28 + len(payload) + len(binary), len(payload), b"JSON")
                     + payload + struct.pack("<I4s", len(binary), b"BIN\0") + binary)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def add_array(doc, binary, values, shape, *, index=False):
    values = np.asarray(values, dtype="<u2" if index else "<f4")
    assert len(binary) % 4 == 0
    view = len(doc["bufferViews"])
    data = values.tobytes()
    doc["bufferViews"].append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(data)})
    binary.extend(data)
    binary.extend(b"\0" * (-len(binary) % 4))
    access = len(doc["accessors"])
    bound = values.reshape(len(values), -1)
    doc["accessors"].append({"bufferView": view, "componentType": 5123 if index else 5126,
                             "count": len(values), "type": shape,
                             "min": bound.min(axis=0).tolist(), "max": bound.max(axis=0).tolist()})
    return access


def add_curl(doc, binary):
    mesh = doc["meshes"][0]
    mesh["weights"] = [0.]
    mesh["extras"] = {"targetNames": ["PerchCurl"]}
    joints = doc["skins"][0]["joints"]
    foot_indices = [i for i, joint in enumerate(joints) if doc["nodes"][joint]["name"] in ("Talons.L.02", "Talons.R.02")]
    for primitive in mesh["primitives"]:
        attrs = primitive["attributes"]
        points = accessor(doc, binary, attrs["POSITION"]).astype(np.float64)
        normal = accessor(doc, binary, attrs["NORMAL"]).astype(np.float64)
        weights = accessor(doc, binary, attrs["WEIGHTS_0"])
        influences = accessor(doc, binary, attrs["JOINTS_0"])
        support = np.sum(weights * np.isin(influences, foot_indices), axis=1)
        # 脚掌下部沿横枝弯曲，逐渐收起影响，避免改动与胫骨重叠的踝口。
        blend = support * (1 - ease(points[:, 1], .094, .137))
        angle = points[:, 2] / BRANCH_RADIUS
        inset_start, inset_end = .145, .183
        front_inset = .004 * ease(points[:, 2], inset_start, inset_end)
        radial = BRANCH_RADIUS + points[:, 1] - .052 - front_inset
        cos, sin = np.cos(angle), np.sin(angle)
        delta = np.zeros_like(points)
        delta[:, 1] = (radial * cos - BRANCH_RADIUS + .052 - points[:, 1]) * blend
        delta[:, 2] = (radial * sin - points[:, 2]) * blend
        # 从同一形变梯度计算法线，避免向下收拢的趾甲保留扩大前的高光方向。
        t = np.clip((points[:, 1] - .094) / (.137 - .094), 0., 1.)
        dy = -support * 6 * t * (1 - t) / (.137 - .094)
        raw_y = radial * cos - BRANCH_RADIUS + .052 - points[:, 1]
        raw_z = radial * sin - points[:, 2]
        yy = 1 + dy * raw_y + blend * (cos - 1)
        zy = dy * raw_z + blend * sin
        along = np.clip((points[:, 2] - inset_start) / (inset_end - inset_start), 0., 1.)
        radial_z = -.004 * 6 * along * (1 - along) / (inset_end - inset_start)
        yz = blend * (radial_z * cos - radial * sin / BRANCH_RADIUS)
        zz = 1 + blend * (radial_z * sin + radial * cos / BRANCH_RADIUS - 1)
        new_normal = np.column_stack((
            normal[:, 0] * (yy * zz - zy * yz),
            zz * normal[:, 1] - zy * normal[:, 2],
            -yz * normal[:, 1] + yy * normal[:, 2],
        ))
        d_normal = new_normal / np.linalg.norm(new_normal, axis=1, keepdims=True) - normal
        primitive["targets"] = [{"POSITION": add_array(doc, binary, delta, "VEC3"),
                                  "NORMAL": add_array(doc, binary, d_normal, "VEC3")}]


@dataclass
class Leg:
    upper: int
    middle: int
    ankle: int
    upper_length: float
    lower_length: float
    knee_hint: np.ndarray
    ankle_at_join: np.ndarray
    ankle_rotation_at_join: np.ndarray


def solve_leg(pose, leg, hip, target, foot_rotation, trunk_rotation, neutral):
    a, b = leg.upper_length, leg.lower_length
    distance = np.linalg.norm(target - hip)
    direction = normalized(target - hip)
    d = np.clip(distance, abs(a - b) + .002, a + b - .002)
    target = hip + direction * d
    bend = normalized(leg.knee_hint - direction * (leg.knee_hint @ direction))
    projection = (a*a - b*b + d*d) / (2*d)
    knee = hip + direction * projection + bend * math.sqrt(a*a - projection*projection)
    upper = product(trunk_rotation, neutral[leg.upper]["rotation"])
    upper = product(aim(rotate(upper, UP), knee - hip), upper)
    middle = product(upper, neutral[leg.middle]["rotation"])
    middle = product(aim(rotate(middle, UP), target - knee), middle)
    pose[leg.upper]["rotation"] = product(inverse(trunk_rotation), upper)
    pose[leg.middle]["rotation"] = product(inverse(upper), middle)
    pose[leg.ankle]["rotation"] = product(inverse(middle), foot_rotation)


def landing_positions(label, doc, binary, feet, neutral):
    positioned = list(transformed_feet(doc, binary, feet, neutral, float(label == "branch")))
    pads = np.concatenate([model[original[:, 1] < .125] for _, original, model, _ in positioned])
    if label == "branch":
        lo, hi = -.60, -.30
        for _ in range(24):
            shift = (lo + hi) * .5
            radial = np.hypot(pads[:, 1] + shift - (CROWN - BRANCH_RADIUS), pads[:, 2])
            if radial.min() < BRANCH_RADIUS + .0043:
                lo = shift
            else:
                hi = shift
        return (lo + hi) * .5, turn(X, 0)
    shift = CROWN - pads[:, 1].min() / math.cos(SLOPE) + .0014
    return shift, turn(X, -SLOPE)


def choose_folded(doc, binary, clip, neutral, names):
    wing_tip = names["Wing.L.02"]
    pose_at = [(i / 24., mix_sample(doc, binary, clip, i / 24.)[0]) for i in range(1, 26)]
    return min(pose_at, key=lambda item: abs(item[1][wing_tip]["rotation"] @ neutral[wing_tip]["rotation"]))


def append_clip(doc, binary, label, name, time, neutral, folded, legs, names):
    trunk, head, tail = (names[key] for key in ("Trunk", "Head", "Tail"))
    feet = foot_meshes(doc, binary)
    offset, grade = landing_positions(label, doc, binary, feet, neutral)
    locked = [rotate(grade, leg.ankle_at_join) + np.array((0., offset, 0.)) for leg in legs]
    frames, curl = [], []
    for t in time:
        pose = {index: fields.copy() for index, fields in neutral.items()}
        frames.append(pose)
        grip = ease(t, .47, .75) if label == "branch" else 0.
        curl.append(grip)
        if t == 0.:
            continue
        descent = ease(t, .045, .80)
        compress = ease(t, .61, .78) - ease(t, .80, 1.07)
        brake = ease(t, .02, .29) - ease(t, .31, .77)
        nod = ease(t, .61, .78) - ease(t, .79, 1.06)
        bank = ease(t, .13, .73)
        root = neutral[trunk]["rotation"]
        pitch = math.radians(-8 * brake + 5 * compress - 2 * bank)
        root_angle = product(turn(X, pitch), root)
        pose[trunk]["rotation"] = root_angle
        pose[trunk]["translation"] = neutral[trunk]["translation"] + (
            0., (offset - .063) * descent - .025 * compress, .095 * ease(t, .08, .90))
        pose[head]["rotation"] = product(neutral[head]["rotation"], turn(X, math.radians(-7 * nod)))
        pose[tail]["rotation"] = product(neutral[tail]["rotation"], turn(X, math.radians(6 * brake - 3 * nod)))
        wing_amount = ease(t, .08, .89)
        for key, index in names.items():
            if key.startswith("Wing."):
                pose[index]["rotation"] = interpolate(neutral[index]["rotation"], folded[index]["rotation"], wing_amount)
        transform = matrices(doc, pose)
        for leg, final in zip(legs, locked, strict=True):
            landing = ease(t, .045, LOCK)
            flex = 4 * landing * (1 - landing)
            target = leg.ankle_at_join * (1 - landing) + final * landing
            target += (0., .040 * flex, .066 * flex)
            foot_rotation = product(
                interpolate(turn(X, math.radians(-9 * flex)), grade, landing),
                leg.ankle_rotation_at_join)
            solve_leg(pose, leg, transform[leg.upper, :3, 3], target, foot_rotation, root_angle, neutral)
    channels, samplers = [], []
    shared = add_array(doc, binary, time, "SCALAR")
    for node in doc["skins"][0]["joints"]:
        for field in PARAMETERS:
            channels.append({"sampler": len(samplers), "target": {"node": node, "path": field}})
            rows = np.stack([frame[node][field] for frame in frames])
            if field == "rotation":
                for index in range(1, len(rows)):
                    if rows[index - 1] @ rows[index] < 0:
                        rows[index] *= -1
            samplers.append({"input": shared, "interpolation": "LINEAR", "output": add_array(
                doc, binary, rows, "VEC4" if field == "rotation" else "VEC3")})
    mesh_node = next(index for index, node in enumerate(doc["nodes"]) if node.get("mesh") == 0)
    channels.append({"sampler": len(samplers), "target": {"node": mesh_node, "path": "weights"}})
    samplers.append({"input": shared, "interpolation": "LINEAR", "output": add_array(doc, binary, curl, "SCALAR")})
    doc["animations"].append({"name": name, "channels": channels, "samplers": samplers})


def make_model(lod, output):
    source = CANDIDATE / f"LOD{lod}.glb"
    doc, original = read_glb(source)
    binary = bytearray(original)
    neutral, _ = mix_sample(doc, binary, doc["animations"][1], 2.)
    names = {node["name"]: index for index, node in enumerate(doc["nodes"])}
    folded_at, folded = choose_folded(doc, binary, doc["animations"][1], neutral, names)
    transform = matrices(doc, neutral)
    legs = []
    for side in ("L", "R"):
        upper, middle, ankle = [names[f"Talons.{side}.{i:02d}"] for i in range(3)]
        point = transform[:, :3, 3]
        hint = normalized(point[middle] - point[upper])
        ankle_rotation = neutral[names["Trunk"]]["rotation"]
        for index in (upper, middle, ankle):
            ankle_rotation = product(ankle_rotation, neutral[index]["rotation"])
        legs.append(Leg(upper, middle, ankle, np.linalg.norm(neutral[middle]["translation"]),
                        np.linalg.norm(neutral[ankle]["translation"]), hint, point[ankle], ankle_rotation))
    add_curl(doc, binary)
    time = np.linspace(0, DURATION, 121)
    for label, name in MODEL:
        append_clip(doc, binary, label, name, time, neutral, folded, legs, names)
    destination = output / source.name
    return {"sha256": emit_glb(destination, doc, binary), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "pre_contact_wing_pose_source_seconds": folded_at}


def surface_glb(output, name, rings, normals, triangles, color):
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": name, "mesh": 0}],
           "accessors": [], "bufferViews": [], "materials": [{"name": name, "pbrMetallicRoughness": {
               "baseColorFactor": [*color, 1.], "roughnessFactor": .94, "metallicFactor": 0.}}],
           "meshes": [{"name": name}]}
    binary = bytearray()
    positions = add_array(doc, binary, rings, "VEC3")
    normal = add_array(doc, binary, normals, "VEC3")
    faces = add_array(doc, binary, np.ravel(triangles), "SCALAR", index=True)
    doc["meshes"][0]["primitives"] = [{"attributes": {"POSITION": positions, "NORMAL": normal},
                                      "indices": faces, "material": 0}]
    return emit_glb(output / f"{name}.glb", doc, binary)


def make_surfaces(output):
    step = 96
    angles = np.arange(step) * 2 * math.pi / step
    radials = np.column_stack((np.zeros(step), np.cos(angles), np.sin(angles)))
    vertices, normals, faces = [], [], []
    for x in (-1.1, 1.1):
        vertices.extend(radials * BRANCH_RADIUS + (x, CROWN - BRANCH_RADIUS, 0.))
        normals.extend(radials)
    for i in range(step):
        j = (i + 1) % step
        faces.extend(((i, j, i + step), (j, j + step, i + step)))
    for end, x in enumerate((-1.1, 1.1)):
        center = len(vertices)
        vertices.append((x, CROWN - BRANCH_RADIUS, 0.))
        cap_dir = (-1, 0., 0.) if end == 0 else (1, 0., 0.)
        normals.append(cap_dir)
        for i in range(step):
            vertices.append(vertices[end * step + i])
            normals.append(cap_dir)
        for i in range(step):
            a, b = center + i + 1, center + (i + 1) % step + 1
            faces.append((center, b, a) if end == 0 else (center, a, b))
    branch = surface_glb(output, "branch", vertices, normals, faces, (.18, .095, .050))
    flat = [(-1.3, CROWN + SLOPE_RISE * z, z) for z in (-1.2, 1.2)]
    flat.extend([(1.3, CROWN + SLOPE_RISE * z, z) for z in (-1.2, 1.2)])
    slope = surface_glb(output, "slope", flat, [(0., math.cos(SLOPE), -math.sin(SLOPE))] * 4,
                        [(0, 1, 2), (1, 3, 2)], (.21, .23, .19))
    return {
        "branch": {"sha256": branch, "clip": MODEL[0][1], "contact": {"radius": BRANCH_RADIUS,
                   "center_y": CROWN - BRANCH_RADIUS, "center_z": 0., "locked_from_seconds": LOCK}},
        "slope": {"sha256": slope, "clip": MODEL[1][1], "contact": {"height_at_origin": CROWN,
                  "rise": SLOPE_RISE, "degrees": 12, "locked_from_seconds": LOCK}},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=INPUT)
    output = local_input(parser.parse_args().output)
    output.mkdir(parents=True, exist_ok=True)
    manifest = {"provenance": "自由视角补全", "preserved_bones": 15, "duration_seconds": DURATION, **make_surfaces(output)}
    manifest["levels"] = {f"LOD{i}": make_model(i, output) for i in range(3)}
    (output / "surfaces.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print({level: entry["sha256"][:12] for level, entry in manifest["levels"].items()})


if __name__ == "__main__":
    main()
