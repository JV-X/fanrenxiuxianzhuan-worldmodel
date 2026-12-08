"""核对栖落样板、原山鸦、离线验收以及构建源码的输入指纹。"""

import hashlib
import json
import struct

from paths import CANDIDATE, LEVELS, MOVES, SURFACES, TOOLS


def read_glb(path):
    data = path.read_bytes()
    magic, version, size, length, tag = struct.unpack_from("<4sIII4s", data)
    if (magic, version, size, tag) != (b"glTF", 2, len(data), b"JSON") or length > len(data) - 28:
        raise ValueError(f"{path} 的 GLB 文件头无效")
    binary_length, binary_tag = struct.unpack_from("<I4s", data, 20 + length)
    if binary_tag != b"BIN\x00" or len(data) != 28 + length + binary_length:
        raise ValueError(f"{path} 的 GLB 缓冲区无效")
    return json.loads(data[20:20 + length]), data[28 + length:]


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def validate_model(pack, level, entry):
    source = CANDIDATE / f"{level}.glb"
    gate = read_json(CANDIDATE / "gate-a" / f"{level}-result.json")
    if gate["asset_status"] != "PASS" or sha(source) != entry["source_sha256"] or gate["asset_sha256"] != entry["source_sha256"]:
        raise ValueError(f"{level} 原山鸦与已通过关卡 A 的回执指纹不符")
    path = pack / source.name
    if sha(path) != entry["sha256"]:
        raise ValueError(f"{level} 栖落 GLB 与样板指纹不符")
    original, original_binary = read_glb(source)
    current, binary = read_glb(path)
    if len(current["skins"]) != 1 or len(current["skins"][0]["joints"]) != 15:
        raise ValueError(f"{level} 栖落样板须沿用 15 骨")
    if tuple(clip["name"] for clip in current["animations"]) != MOVES:
        raise ValueError(f"{level} 缺少两段原动作或横枝与坡面的动作")
    if (current["animations"][:2] != original["animations"] or not binary.startswith(original_binary)
            or any(current[key] != original[key] for key in ("nodes", "skins", "materials", "images", "textures"))
            or any(current[key][:len(original[key])] != original[key] for key in ("accessors", "bufferViews"))):
        raise ValueError(f"{level} 的原骨架、美术或动作数据已变")
    mesh = current["meshes"][0]
    if mesh.get("weights") != [0.] or mesh.get("extras", {}).get("targetNames") != ["PerchCurl"]:
        raise ValueError(f"{level} 缺少初始关闭的 PerchCurl 通道")
    if len(mesh["primitives"]) != len(original["meshes"][0]["primitives"]):
        raise ValueError(f"{level} 的原网格分组已变")
    for before, after in zip(original["meshes"][0]["primitives"], mesh["primitives"], strict=True):
        if {key: val for key, val in after.items() if key != "targets"} != before:
            raise ValueError(f"{level} 的原网格数据入口已变")
    return entry["sha256"]


def contract_for(pack):
    manifest_path = pack / "surfaces.json"
    proof_path = pack / "contact-proof.json"
    manifest = read_json(manifest_path)
    proof = read_json(proof_path)
    if manifest["provenance"] != "自由视角补全" or manifest["preserved_bones"] != 15 or manifest["duration_seconds"] != 1.2:
        raise ValueError("栖落样板的来源、骨骼或动作时长不符")
    if set(manifest["levels"]) != set(LEVELS) or set(proof) != set(LEVELS):
        raise ValueError("三档样板或离线验收资料不全")
    if manifest["branch"]["contact"] != {
        "radius": .247, "center_y": -.607, "center_z": 0., "locked_from_seconds": .78,
    } or manifest["slope"]["contact"] != {
        "height_at_origin": -.36, "rise": 0.21255656167002213, "degrees": 12, "locked_from_seconds": .78,
    }:
        raise ValueError("样板须使用已验收的固定横枝和 12° 坡面")
    assets = {}
    for name, clip in zip(SURFACES, MOVES[2:], strict=True):
        path = pack / f"{name}.glb"
        entry = manifest[name]
        if sha(path) != entry["sha256"] or entry["clip"] != clip:
            raise ValueError(f"{name} 表面或关联动作的指纹不符")
        assets[path.name] = entry["sha256"]
    for level in LEVELS:
        assets[f"{level}.glb"] = validate_model(pack, level, manifest["levels"][level])
        if set(proof[level]) != set(SURFACES):
            raise ValueError(f"{level} 缺少横枝或坡面离线回执")
        for label in SURFACES:
            row = proof[level][label]
            if (row["samples"] != 145 or not .48 <= row["first_contact_seconds"] <= .93
                    or not 0 <= row["worst_penetration_m"] <= .004
                    or not 0 <= row["hold_tip_drift_m"] < .0025
                    or len(row["final_nearest_contact_m"]) != 2
                    or any(abs(gap) > .0045 for gap in row["final_nearest_contact_m"])):
                raise ValueError(f"{level} {label} 的离线接触检查未达门槛")
    return {
        "assets": assets,
        "original_models": {level: manifest["levels"][level]["source_sha256"] for level in LEVELS},
        "surface_manifest_sha256": sha(manifest_path),
        "contact_proof_sha256": sha(proof_path),
        "viewer_scripts": {name: sha(TOOLS / name) for name in ("CrowPerchBuild.cs", "CrowPerchTrial.cs")},
    }
