#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source_project="$root/unity-client"
candidate="$root/assets/production/s4_batch2_xinghai/beasts/feng-xi-avian-form/local-candidate"
project="$candidate/UnityCheck"
mkdir -p "$candidate"
lock="$candidate/.unity-run-lock"
mkdir "$lock" || { printf '风希编辑器验证正在运行\n' >&2; exit 2; }
trap 'rmdir "$lock"' EXIT
mkdir -p "$project/Assets/Editor" "$project/Assets/FengXi"
for directory in Assets/Settings Packages ProjectSettings; do
    mkdir -p "$project/$directory"
    rsync -a --exclude PackageManagerSettings.asset "$source_project/$directory/" "$project/$directory/"
done
install -m 0644 "$source_project/Assets/Settings.meta" "$project/Assets/Settings.meta"
install -m 0644 "$root/tools/asset_pipeline/tests/s4_feng_xi/FengXiCheck.cs" "$project/Assets/Editor/"
python3 - "$candidate" "$project" <<'PY'
import hashlib
import json
from pathlib import Path
import shutil
import sys

candidate, project = map(Path, sys.argv[1:])
report = json.loads((candidate / "candidate-report.json").read_bytes())
for lod in range(3):
    name = f"LOD{lod}"
    model = candidate / f"{name}.glb"
    if report["levels"][name]["sha256"] != hashlib.sha256(model.read_bytes()).hexdigest():
        raise SystemExit(f"风希 {name} 的文件与当前 Blender 回执不符")
    shutil.copyfile(model, project / "Assets/FengXi" / model.name)
PY
rm -f -- "$candidate/unity-report.json"
unity run "$project" --timeout 420 --log-file "$candidate/unity-editor.log" --no-tail \
    -- -executeMethod FengXiCheck.Run -s4FengXiOutput "$candidate"
test -s "$candidate/unity-report.json"
