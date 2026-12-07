"""按三档 GLB 的实际动作表准备并复查啼魂 Unity 实机清单。"""

import argparse
import hashlib
import json
from pathlib import Path
import struct


LEGACY_CLIPS = frozenset(("look-and-guard", "tail-sweep"))
COMBAT_CLIP = "air-dive-land"


def clip_names(data, model):
    magic, version, total, json_size, first_chunk = struct.unpack_from("<4sIII4s", data)
    if (magic, version, total, first_chunk) != (b"glTF", 2, len(data), b"JSON") or json_size > total - 20:
        raise ValueError(f"GLB 动作表无法读取：{model}")
    document = json.loads(data[20:20 + json_size])
    names = [clip["name"] for clip in document.get("animations", [])]
    unique = frozenset(names)
    if len(unique) != len(names) or unique not in (LEGACY_CLIPS, LEGACY_CLIPS | {COMBAT_CLIP}):
        raise ValueError(f"GLB 动作表不受支持：{model}，{names}")
    return unique


def prepare(source, project, manifest, *, reuse_manifest=False):
    report = json.loads((source / "beast-report.json").read_text(encoding="utf-8"))
    batch_clips = None
    rows = []
    copies = []
    for lod in range(3):
        model = source / f"LOD{lod}.glb"
        official = report["levels"][model.stem]
        data = model.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != official["sha256"] or len(official["bones_blender_xyz_m"]) != 23:
            raise ValueError(f"模型与 Blender 交接指纹不一致：{model}")
        clips = clip_names(data, model)
        if batch_clips is None:
            batch_clips = clips
        elif clips != batch_clips:
            raise ValueError(f"三档 GLB 的动作表不一致：{model}，{sorted(clips)}")
        relative = f"Assets/Imports/{model.name}"
        rows.append({"lod": lod, "path": relative, "sha256": digest, "triangles": official["triangles"],
                     "boneCount": 23, "combatClip": COMBAT_CLIP if COMBAT_CLIP in clips else ""})
        copies.append((project / relative, data))
    if "combat" in report and report["combat"].get("clip") != rows[0]["combatClip"]:
        raise ValueError("Blender 交接报告的参战动作与 GLB 动作表不一致")
    resolved = {"levels": rows}
    if reuse_manifest:
        saved = json.loads(manifest.read_text(encoding="utf-8"))
        if saved != resolved:
            raise ValueError("已有实机清单与源 GLB 不一致，请重新构建独立程序")
        return
    for destination, data in copies:
        if not destination.exists() or destination.read_bytes() != data:
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
    manifest.write_text(json.dumps(resolved, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("project", type=Path)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--reuse-manifest", action="store_true")
    args = parser.parse_args()
    try:
        prepare(args.source, args.project, args.manifest, reuse_manifest=args.reuse_manifest)
    except (AttributeError, KeyError, OSError, TypeError, ValueError, struct.error) as error:
        parser.exit(1, f"啼魂实机输入未通过校验：{error}\n")


if __name__ == "__main__":
    main()
