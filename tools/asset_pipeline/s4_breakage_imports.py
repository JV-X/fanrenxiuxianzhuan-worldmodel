"""校验并复制供 Unity 使用的四态外观与碰撞模型。"""

import hashlib
import json
import shutil
import sys
from pathlib import Path

KIND_NAMES = ("rock", "pine", "shed", "pillar")
ASSET_DIRS = ("rock-breakage", "tree-breakage", "shed-breakage", "pillar-breakage")


def prepare_breakage(project, source_dirs):
    selected = {kind: Path(source).resolve()
                for kind, source in zip(KIND_NAMES, source_dirs, strict=True) if source}
    imports = project / "Assets/S4Generated/Imports"
    sources = []
    expected_debris = {"rock": range(4, 7), "pine": (4,), "shed": (9,), "pillar": (4,)}
    production = "pine" in selected
    for kind, source in selected.items():
        report = json.loads((source / "breakage_report.json").read_text(encoding="utf-8"))
        levels = [report["states"], *(report["lods"][level] for level in ("LOD1", "LOD2"))]
        debris = levels[0]["fractured"]["closed_meshes"]
        whole = 7 if kind == "shed" else 1
        if production or kind in ("shed", "pillar"):
            if report.get("kind") != kind or debris not in expected_debris[kind] or not report.get("collision"):
                raise SystemExit(f"{kind} 缺少本轮破坏模型或低面数碰撞代理：{source}")
        if kind == "shed" and report["collision"]["shell_counts"].get("ShedIntact") != whole:
            raise SystemExit("木棚完好碰撞体必须保留七个独立闭合构件")
        for models in levels:
            if any(models[shape]["closed_meshes"] != count for shape, count in
                   (("intact", whole), ("burning", whole), ("fractured", debris), ("burning_fractured", debris))):
                raise SystemExit(f"{kind} 的四态结点数跨 LOD 不一致：{source}")
        for level, states in enumerate(levels):
            for state in ("intact", "burning", "fractured", "burning_fractured"):
                record = states[state]
                glb = (source / record["file"]).resolve(strict=True)
                if not glb.is_relative_to(source):
                    raise SystemExit(f"GLB 不在素材目录内：{glb}")
                payload = glb.read_bytes()
                digest = hashlib.sha256(payload).hexdigest()
                if digest != record["sha256"]:
                    raise SystemExit(f"GLB 与 Blender 检查报告指纹不符：{glb}")
                target = imports / kind / f"LOD{level}" / f"{state}.glb"
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                    target.write_bytes(payload)
                sources.append({"asset": kind, "state": state, "level": level,
                                "triangles": record["triangles"], "sha256": digest,
                                "source": str(glb)})
        target = imports / kind / "collision.glb"
        collision = report.get("collision")
        if collision:
            glb = (source / collision["file"]).resolve(strict=True)
            if not glb.is_relative_to(source):
                raise SystemExit(f"碰撞 GLB 不在素材目录内：{glb}")
            payload = glb.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if digest != collision["sha256"]:
                raise SystemExit(f"碰撞 GLB 与 Blender 检查报告指纹不符：{glb}")
            if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                target.write_bytes(payload)
            sources.append({"asset": kind, "state": "collision", "sha256": digest, "source": str(glb)})
        else:
            target.unlink(missing_ok=True)
    for kind in set(KIND_NAMES) - selected.keys():
        shutil.rmtree(imports / kind, ignore_errors=True)
    return sources


if __name__ == "__main__":
    project, output = map(Path, sys.argv[1:3])
    sources = prepare_breakage(project, sys.argv[3:])
    manifest = (json.dumps(sources, ensure_ascii=False, indent=2) + "\n").encode()
    (output / "inputs.json").write_bytes(manifest)
    (project / "Assets/S4Generated/InputManifest.sha256.txt").write_text(
        hashlib.sha256(manifest).hexdigest() + "\n", encoding="ascii")
