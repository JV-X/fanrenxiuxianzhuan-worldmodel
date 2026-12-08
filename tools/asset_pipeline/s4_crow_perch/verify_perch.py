"""校验山鸦栖落包的实际模型和触地姿态，使用纯 CPU。"""

import argparse
import hashlib
from pathlib import Path
import json

import numpy as np

from crow_glb import accessor, foot_meshes, matrices, mix_sample, transformed_feet
from inputs import read_glb
from paths import CANDIDATE, INPUT, MOVES, local_input


def clearance(points, label, contact):
    if label == "branch":
        return np.hypot(points[:, 1] - contact["center_y"], points[:, 2] - contact["center_z"]) - contact["radius"]
    rise = contact["rise"]
    return (points[:, 1] - contact["height_at_origin"] - points[:, 2] * rise) / np.hypot(1, rise)


def verify_surface(pack, label, receipt):
    path = pack / f"{label}.glb"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == receipt["sha256"]
    doc, binary = read_glb(path)
    assert len(doc["meshes"]) == 1
    primitive = doc["meshes"][0]["primitives"][0]
    vertices = accessor(doc, binary, primitive["attributes"]["POSITION"])
    faces = accessor(doc, binary, primitive["indices"]).reshape(-1, 3)
    normals = accessor(doc, binary, primitive["attributes"]["NORMAL"])
    normals = normals[faces].mean(axis=1)
    triangles = vertices[faces]
    wind = np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
    assert np.min(np.sum(wind * normals, axis=1)) > 0, label
    distances = clearance(vertices, label, receipt["contact"])
    if label == "branch":
        distances = distances[distances > -.01]
    assert np.max(np.abs(distances)) < 1e-6, label


def tips_at_hold(positioned, contact, label):
    _, claws_rest, claws_posed, _ = positioned[1]
    _, feet_rest, feet_posed, _ = positioned[0]
    front_near, rear_near, front_wrap, rear_wrap = [], [], [], []
    for side in (-1, 1):
        for x0, x1 in ((.074, .112), (.114, .151), (.156, .199)):
            forward = (claws_rest[:, 0] * side > x0) & (claws_rest[:, 0] * side < x1) & (claws_rest[:, 2] > .163)
            points = claws_posed[forward]
            front_near.append(float(np.min(clearance(points, label, contact))))
            if label == "branch":
                front_wrap.append(float(np.degrees(np.max(np.arctan2(points[:, 2], points[:, 1] - contact["center_y"])))))
        behind = (feet_rest[:, 0] * side > .15) & (feet_rest[:, 2] < -.198) & (feet_rest[:, 1] < .08)
        points = feet_posed[behind]
        rear_near.append(float(np.min(clearance(points, label, contact))))
        if label == "branch":
            rear_wrap.append(float(np.degrees(np.max(np.arctan2(-points[:, 2], points[:, 1] - contact["center_y"])))))
    assert max(front_near + rear_near) < .008, (label, front_near, rear_near)
    if label == "branch":
        assert min(front_wrap + rear_wrap) > 38, (front_wrap, rear_wrap)
    return {"each_front_tip_gap_m": front_near, "each_rear_tip_gap_m": rear_near,
            "front_wrap_degrees": front_wrap, "rear_wrap_degrees": rear_wrap}


def verify(pack):
    receipt = json.loads((pack / "surfaces.json").read_text(encoding="utf-8"))
    proof = {}
    for label in ("branch", "slope"):
        verify_surface(pack, label, receipt[label])
    for lod in range(3):
        source, base = read_glb(CANDIDATE / f"LOD{lod}.glb")
        path = pack / f"LOD{lod}.glb"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == receipt["levels"][f"LOD{lod}"]["sha256"]
        doc, binary = read_glb(path)
        assert [clip["name"] for clip in doc["animations"]] == list(MOVES)
        assert doc["animations"][:2] == source["animations"]
        assert doc["skins"] == source["skins"] and len(doc["skins"][0]["joints"]) == 15
        assert doc["nodes"] == source["nodes"] and doc["materials"] == source["materials"]
        assert doc["textures"] == source["textures"] and doc["images"] == source["images"]
        assert doc["accessors"][:len(source["accessors"])] == source["accessors"]
        assert doc["bufferViews"][:len(source["bufferViews"])] == source["bufferViews"]
        assert binary[:len(base)] == base
        arrays = foot_meshes(doc, binary)
        proof[f"LOD{lod}"] = {}
        for animation, label in zip(doc["animations"][2:], ("branch", "slope"), strict=True):
            contact = receipt[label]["contact"]
            start, start_weight = mix_sample(doc, binary, animation, 0.)
            finish, _ = mix_sample(doc, binary, doc["animations"][1], 2.)
            join_jump = np.max(np.abs(matrices(doc, start) - matrices(doc, finish)))
            assert join_jump < 1e-6 and start_weight == 0., (lod, label, join_jump)
            samples = []
            pads = []
            rolling = None
            for i in range(145):
                time = i / 120.
                pose, weight = mix_sample(doc, binary, animation, time)
                positioned = list(transformed_feet(doc, binary, arrays, pose, weight))
                sides = []
                for side in (-1, 1):
                    selected = []
                    for material, model, points, triangles in positioned:
                        mask = (model[:, 0] * side > 0) & (model[:, 1] < .125)
                        verts = points[mask]
                        faces = points[triangles[mask[triangles].all(axis=1)]]
                        probes = np.concatenate((verts, faces.mean(axis=1), ((faces + np.roll(faces, 1, axis=1)) * .5).reshape(-1, 3)))
                        selected.append(probes)
                    probes = np.concatenate(selected)
                    signed = clearance(probes, label, contact)
                    sharp = positioned[1]
                    front = (sharp[1][:, 0] * side > 0) & (sharp[1][:, 2] > .18)
                    back_model, back_points = positioned[0][1:3]
                    back = (back_model[:, 0] * side > 0) & (back_model[:, 2] < -.198) & (back_model[:, 1] < .08)
                    sides.append((float(signed.min()), sharp[2][front].mean(axis=0), back_points[back].mean(axis=0)))
                samples.append([side[0] for side in sides])
                if time >= contact["locked_from_seconds"]:
                    pads.append([[side[1].tolist(), side[2].tolist()] for side in sides])
                if label == "branch" and i == 144:
                    uncurl = list(transformed_feet(doc, binary, arrays, pose, 0.))
                    rolling = float(positioned[1][2][:, 1].min() - uncurl[1][2][:, 1].min())
            samples, pads = np.array(samples), np.array(pads)
            drift = np.max(np.linalg.norm(pads - pads[0], axis=-1))
            near = np.max(np.abs(samples[-1]))
            contacts = np.flatnonzero(np.max(samples, axis=1) < .002)
            assert len(contacts), (lod, label, "没有双足同步接触")
            first = float(contacts[0] / 120.)
            assert first >= .48 and first < .93, (lod, label, first)
            assert np.min(samples) >= -.004, (lod, label, samples.min())
            assert near <= .0045 and drift < .0025, (lod, label, near, drift)
            assert np.min(samples[0]) > .29, (lod, label, samples[0])
            assert rolling is None or rolling < -.05, (lod, label, rolling)
            proof[f"LOD{lod}"][label] = {
                "samples": len(samples), "first_contact_seconds": first, "worst_penetration_m": max(0., float(-np.min(samples))),
                "hold_tip_drift_m": float(drift), "final_nearest_contact_m": samples[-1].tolist(),
                "initial_skeleton_pose_max_difference_m": float(join_jump), "front_claw_wrap_down_m": -rolling if rolling is not None else None,
                **tips_at_hold(positioned, contact, label),
            }
    (pack / "contact-proof.json").write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(proof, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=INPUT)
    verify(local_input(parser.parse_args().inputs))
