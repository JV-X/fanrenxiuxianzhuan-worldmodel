#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
props="$root/assets/production/s4_common_kit/props"
output="$props/unity-anchor-check"
project="$output/project"
mkdir -p "$project/Assets/Editor" "$project/Assets/Props" "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
cp "$root/tools/asset_pipeline/tests/s4_props/PropAnchorCheck.cs" "$project/Assets/Editor/"

manifest="$output/inputs.json"
python3 - "$props" "$project" "$manifest" <<'PY'
import hashlib
import json
import math
import sys
from pathlib import Path

props, project, output = map(Path, sys.argv[1:])
assets = {
    "ep003-green-vial": ("VialGrip", "VialMouth"),
    "ep016-boxed-ward-disc": ("DiscVfx", "BoxHinge"),
    "bronze-bowl-lamps-ep058": ("LampFlame",),
}
models = []
for key, anchors in assets.items():
    folder = (props / key).resolve(strict=True)
    if folder.parent != props:
        raise SystemExit(f"道具来源目录不符：{folder}")
    report = json.loads((folder / "asset_report.json").read_text(encoding="utf-8"))
    if report["asset_id"] != key or len(report["lods"]) != 3:
        raise SystemExit(f"需要三个 Blender 质检档位：{key}")
    for lod, row in enumerate(report["lods"]):
        name = f"LOD{lod}.glb"
        if row["file"] != name or set(row["anchors_gltf_m"]) != set(anchors):
            raise SystemExit(f"道具档位或挂点名称不符：{key}/{name}")
        source = (folder / name).resolve(strict=True)
        if source.parent != folder:
            raise SystemExit(f"道具 GLB 来源目录不符：{source}")
        payload = source.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sha256"]:
            raise SystemExit(f"道具 GLB 与 Blender 检查报告指纹不符：{source}")
        nodes = []
        for anchor in anchors:
            x, y, z = row["anchors_gltf_m"][anchor]
            if not all(math.isfinite(item) for item in (x, y, z)):
                raise SystemExit(f"挂点坐标无效：{source}/{anchor}")
            # glTFast 用反转 X 将 glTF 右手坐标换成 Unity 左手坐标。
            nodes.append({"name": anchor, "position": {"x": -x, "y": y, "z": z}})
        path = f"Assets/Props/{key}/{name}"
        dest = project / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists() or dest.read_bytes() != payload:
            dest.write_bytes(payload)
        models.append({
            "asset": key, "lod": lod, "path": path, "sourceSha256": digest,
            "triangles": row["triangles"], "anchors": nodes,
        })
output.write_text(json.dumps({"models": models}, indent=2) + "\n", encoding="utf-8")
PY

report="$output/unity-prop-anchor-check.json"
rm -f "$report"
unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
    -- -executeMethod PropAnchorCheck.Run -s4PropManifest "$manifest" -s4PropReport "$report"
python3 - "$manifest" "$report" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

manifest, output = map(Path, sys.argv[1:])
report = json.loads(output.read_text(encoding="utf-8"))
if not report["passed"] or report["manifestSha256"] != hashlib.sha256(manifest.read_bytes()).hexdigest():
    raise SystemExit("Unity 道具挂点验收未通过或报告输入指纹不符")
print(f"Unity {report['unity']}：{len(report['levels'])}/9 档导入，"
      f"{sum(len(row['anchors']) for row in report['levels'])}/15 挂点对照，"
      f"{len(report['follow'])}/3 档灯焰挂载随实体移动")
PY
