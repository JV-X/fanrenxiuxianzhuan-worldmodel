"""山鸦本地样板使用的 GLB 读取、骨姿和脚爪网格采样。"""

import numpy as np

PARAMETERS = ("translation", "rotation", "scale")
DIMS = {"SCALAR": 1, "VEC3": 3, "VEC4": 4, "MAT4": 16}
TYPES = {5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}


def accessor(doc, binary, index):
    record = doc["accessors"][index]
    view = doc["bufferViews"][record["bufferView"]]
    assert "byteStride" not in view, index
    shape = (record["count"], DIMS[record["type"]])
    value = np.frombuffer(binary, dtype=TYPES[record["componentType"]], count=shape[0] * shape[1],
                          offset=view.get("byteOffset", 0) + record.get("byteOffset", 0)).reshape(shape)
    return value.copy() if isinstance(binary, bytearray) else value


def normalized(v):
    return v / np.linalg.norm(v)


def mix_sample(doc, binary, animation, seconds):
    pose = {index: dict(zip(PARAMETERS, (
        np.array(node.get("translation", [0., 0., 0.])), np.array(node.get("rotation", [0., 0., 0., 1.])),
        np.array(node.get("scale", [1., 1., 1.]))), strict=True)) for index, node in enumerate(doc["nodes"])}
    weight = 0.
    for channel in animation["channels"]:
        sampler = animation["samplers"][channel["sampler"]]
        interpolation = sampler.get("interpolation", "LINEAR")
        assert interpolation in ("STEP", "LINEAR"), interpolation
        time = accessor(doc, binary, sampler["input"]).ravel()
        values = accessor(doc, binary, sampler["output"]).astype(np.float64)
        index = np.clip(np.searchsorted(time, seconds, side="right"), 1, len(time) - 1)
        phase = float(np.clip((seconds - time[index - 1]) / (time[index] - time[index - 1]), 0., 1.))
        a, b = values[index - 1], values[index]
        path = channel["target"]["path"]
        if interpolation == "STEP":
            value = b if phase == 1 else a
        elif path == "rotation":
            a, b = normalized(a), normalized(b)
            cosine = a @ b
            if cosine < 0:
                cosine, b = -cosine, -b
            if cosine < .9999:
                span = np.arccos(cosine)
                value = (np.sin((1 - phase) * span) * a + np.sin(phase * span) * b) / np.sin(span)
            else:
                value = normalized((1 - phase) * a + phase * b)
        else:
            value = (1 - phase) * a + phase * b
        if path == "weights":
            weight = float(value[0])
        else:
            pose[channel["target"]["node"]][path] = value
    return pose, weight


def matrices(doc, pose):
    parents = {child: parent for parent, node in enumerate(doc["nodes"]) for child in node.get("children", [])}
    output = {}

    def visit(index):
        if index not in output:
            t, q, s = (pose[index][field] for field in PARAMETERS)
            x, y, z, w = normalized(q)
            local = np.eye(4)
            local[:3, :3] = np.array((
                (1 - 2*(y*y + z*z), 2*(x*y - w*z), 2*(x*z + w*y)),
                (2*(x*y + w*z), 1 - 2*(x*x + z*z), 2*(y*z - w*x)),
                (2*(x*z - w*y), 2*(y*z + w*x), 1 - 2*(x*x + y*y)),
            )) * s
            local[:3, 3] = t
            output[index] = visit(parents[index]) @ local if index in parents else local
        return output[index]

    return np.stack([visit(index) for index in range(len(doc["nodes"]))])


def foot_meshes(doc, binary):
    skin = doc["skins"][0]
    sources = []
    joints = np.array(skin["joints"])
    for primitive in doc["meshes"][0]["primitives"]:
        name = doc["materials"][primitive["material"]]["name"]
        if name not in {"foot", "claw"}:
            continue
        attrs = primitive["attributes"]
        points = accessor(doc, binary, attrs["POSITION"]).astype(np.float64)
        weights = accessor(doc, binary, attrs["WEIGHTS_0"])
        indices = joints[accessor(doc, binary, attrs["JOINTS_0"])]
        triangles = accessor(doc, binary, primitive["indices"]).reshape(-1, 3)
        delta = accessor(doc, binary, primitive["targets"][0]["POSITION"]) if "targets" in primitive else np.zeros_like(points)
        sources.append((name, points, weights, indices, triangles, delta))
    return sources


def transformed_feet(doc, binary, arrays, pose, weight):
    skin = doc["skins"][0]
    inverse = accessor(doc, binary, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    joint_matrices = dict(zip(skin["joints"], matrices(doc, pose)[skin["joints"]] @ inverse, strict=True))
    lookup = np.stack([joint_matrices.get(index, np.eye(4)) for index in range(len(doc["nodes"]))])
    for label, points, weights, joints, triangles, delta in arrays:
        base = points + delta * weight
        selected = lookup[joints]
        result = (np.einsum("nkij,nj->nki", selected[:, :, :3, :3], base) + selected[:, :, :3, 3])
        yield label, points, np.sum(result * weights[:, :, None], axis=1), triangles
