#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
output="$root/assets/production/s4_common_kit/crowd"
project="$output/UnityCheck"
mkdir -p "$project/Assets/Editor" "$project/Assets/Pilot" "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
cp "$root/tools/asset_pipeline/tests/s4_crowd/CrowdAvatarCheck.cs" "$project/Assets/Editor/"

python3 - "$output" "$project" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

output, project = map(Path, sys.argv[1:])
report = json.loads((output / "crowd-report.json").read_text(encoding="utf-8"))
samples = [row for row in report["variants"] if row["pose_check"] is not None]
if len(samples) != 5 or len({sample["recipe"]["faction"] for sample in samples}) != 5:
    raise SystemExit("需要从五个门派选出的 Blender 质检样本")
imports = project / "Assets/Pilot"
for row in samples:
    lod = row["levels"][0]
    source = (output / lod["file"]).resolve(strict=True)
    if not source.is_relative_to(output):
        raise SystemExit(f"群演素材目录不符：{source}")
    payload = source.read_bytes()
    if hashlib.sha256(payload).hexdigest() != lod["sha256"]:
        raise SystemExit(f"群演 GLB 与报告指纹不符：{source}")
    destination = imports / f"{row['recipe']['key']}.glb"
    if not destination.exists() or destination.read_bytes() != payload:
        destination.write_bytes(payload)
PY

report="$output/unity-avatar-check.json"
rm -f "$report"
unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
    -- -executeMethod CrowdAvatarCheck.Run -s4CrowdReport "$report"
python3 - "$report" <<'PY'
import json
import sys
from pathlib import Path

report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if not report["passed"]:
    raise SystemExit("群演 Humanoid 验收失败")
print(f"Unity {report['unity']} 群演 Humanoid 与肩部、足趾蒙皮：{len(report['rows'])}/5")
PY
