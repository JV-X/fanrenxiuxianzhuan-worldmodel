"""回读南宫婉 Tripo P2.0 原件，保留原始文件并生成 Unity 候选及几何和材质验收证据。"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, object_mesh_report, render_neutral_views, run_gate
from blender_rig import import_asset, normalize_asset, select_active


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--stage", choices=("whitebox", "production"), required=True)
    parser.add_argument("--source-forward", choices=("-y", "+y", "-x", "+x"), default="-y")
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = args.source.resolve()
    output = args.destination.resolve()
    if source.suffix.lower() not in {".fbx", ".glb"} or not source.is_file():
        parser.error("请提供已下载的原生 FBX 或 GLB。")
    normalized = output / "NanGongWan-P2-normalized.glb"
    if normalized == source:
        parser.error("原始导出与规范化候选须保留为两个文件。")
    output.mkdir(parents=True, exist_ok=True)
    meshes, rig = import_asset(source)
    if rig is not None:
        raise ValueError("P2.0 原件已带骨架，须按绑定交付另验。")
    native = []
    for mesh in meshes:
        counts = Counter(len(face.vertices) for face in mesh.data.polygons)
        native.append({"faces_by_size": dict(sorted(counts.items())), **object_mesh_report(mesh, 1e-6)})
    normalize_asset(meshes, None, args.source_forward, 1.68, "han-li")
    for mesh in meshes:
        select_active(mesh)
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.ops.export_scene.gltf(filepath=str(normalized), export_format="GLB", export_animations=False)
    profile = json.loads((Path(__file__).resolve().parents[2] /
        "assets/production/s4_batch3_mulan/character-boards/nan-gong-wan/whitebox/profile.json").read_text())
    report = run_gate(normalized, 1e-6, stage=args.stage, profile=profile)
    material = report["checks"]["pbr"]
    maps = [texture for primitive in material.get("primitives", []) for texture in primitive["maps"].values()]
    report["texture_4k_complete"] = args.stage == "production" and bool(maps) and all(
        texture and tuple(texture["resolution_px"]) == (4096, 4096) for texture in maps
    )
    report["native_source_sha256"] = file_sha256(source)
    report["native_meshes"] = native
    report["normalized_source_forward"] = args.source_forward
    if not args.no_render:
        report["neutral_previews"] = {name: str(path) for name, path in render_neutral_views(
            normalized, output / "views", report["profile"]["front_axis"]
        ).items()}
    (output / "p2-review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
