"""导出并验证玄骨 v4 技术试产三档，不替代外观关卡 A。"""

import argparse
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from blender_lod import LOD_RATIOS, ReducedMeshError, export_level, verify_level
from blender_qc import file_sha256, glb_document


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("source_report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    source = args.source.resolve()
    source_report = json.loads(args.source_report.read_text(encoding="utf-8"))
    if source_report["asset_sha256"] != file_sha256(source):
        raise ValueError("玄骨 GLB 与技术回执指纹不符")
    if source_report["checks"]["pbr"]["status"] != "PASS":
        raise ValueError("玄骨成品缺少完整 PBR")

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    document = glb_document(source)
    levels = {}
    with tempfile.TemporaryDirectory(prefix=".xuan-gu-lod-") as temporary:
        staging = Path(temporary)
        for name, ratio in LOD_RATIOS.items():
            path = staging / f"{name}.glb"
            export_level(source, path, ratio, 1e-6)
            try:
                report = verify_level(document, path, 1e-6, source_report)
            except ReducedMeshError as failure:
                if ratio == 1:
                    raise
                export_level(source, path, ratio, 1e-6, failure.meshes)
                report = verify_level(document, path, 1e-6, source_report)
                report["unreduced_parts"] = failure.meshes
            report["target_ratio"] = ratio
            levels[name] = report
            print(name, report["triangles"], report["face_components"], report.get("unreduced_parts", {}), flush=True)
        counts = [levels[name]["triangles"] for name in LOD_RATIOS]
        source_count = sum(mesh["source_triangles"] for mesh in source_report["meshes"])
        if counts[0] != source_count or not all(a > b for a, b in zip(counts, counts[1:])):
            raise ValueError(f"玄骨三档面数不符或递减关系错误：{counts}")
        for report in levels.values():
            (staging / report["file"]).replace(output / report["file"])
    receipt = {
        "source_sha256": file_sha256(source),
        "levels": levels,
        "scope": "技术试产。外观关卡 A 未通过，因此这些 LOD 不作为正式成品发布。",
    }
    (output / "technical-report.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
