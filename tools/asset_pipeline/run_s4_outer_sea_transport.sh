#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
area="$root/assets/production/s4_batch2_xinghai/landmarks/outer-sea-transport"
props="$root/assets/production/s4_common_kit/props/outer-sea-transport-dais-ep121"
output="$area/unity"
project="$output/project"
app="$output/S4OuterSeaTransport.app"
mode="${1:-all}"
case "$mode" in
    all|--build-only|--play-only|--prepare-only) ;;
    *) printf '用法：bash tools/asset_pipeline/run_s4_outer_sea_transport.sh [--prepare-only|--build-only|--play-only]\n' >&2; exit 2 ;;
esac
mkdir -p "$output"
lock="$output/.run-lock"
if ! mkdir "$lock" 2>/dev/null; then
    printf '外海传送厅已有一项验收在运行。\n' >&2
    exit 2
fi
trap 'rmdir "$lock"' EXIT

if [[ "$mode" != --play-only ]]; then
    python3 "$root/tools/asset_pipeline/tests/test_outer_sea_transport_assets.py"
    src="$root/unity-client"
    imports="$project/Assets/OuterSeaTransportGenerated/Imports"
    mkdir -p "$project/Assets/Scripts" "$project/Assets/Editor" "$imports"
    for folder in Packages ProjectSettings Assets/Settings; do
        mkdir -p "$project/$folder"
        rsync -a --exclude PackageManagerSettings.asset "$src/$folder/" "$project/$folder/"
    done
    install -m 0644 "$src/Assets/Settings.meta" "$project/Assets/Settings.meta"
    install -m 0644 "$src/Assets/Scripts/"S4OuterSeaTransport{,Route}.cs{,.meta} "$project/Assets/Scripts/"
    install -m 0644 "$src/Assets/Scripts/S4OuterSeaTransportGlow.shader"{,.meta} "$project/Assets/Scripts/"
    install -m 0644 "$src/Assets/Editor/S4OuterSeaTransportBuild.cs"{,.meta} "$project/Assets/Editor/"
    install -m 0644 "$root/tools/asset_pipeline/tests/outer_sea_transport/S4OuterSeaTransportPlayCheck.cs" "$project/Assets/Scripts/"
    python3 - "$area" "$props" "$imports" <<'PY'
import hashlib
import json
import shutil
import sys
from pathlib import Path

area, props, imports = map(Path, sys.argv[1:])
raw = (area / 'manifest.json').read_bytes()
manifest = json.loads(raw)
renames = [(area / manifest['file'], manifest['file'])]
renames += [(props / entry['file'], 'Dais' + entry['file']) for entry in manifest['dais_lods']]
for path, alias in renames:
    target = imports / alias
    if not target.is_file() or target.read_bytes() != path.read_bytes():
        shutil.copyfile(path, target)
(imports / 'fingerprint.txt').write_text(hashlib.sha256(raw).hexdigest() + '\n')
PY
    if [[ "$mode" == --prepare-only ]]; then
        exit 0
    fi
    unity run "$project" --timeout 420 --log-file "$output/unity-editor.log" --no-tail \
        -- -executeMethod S4OuterSeaTransportBuild.Build -s4TransportPlayer "$app"
    if [[ "$mode" == --build-only ]]; then
        exit 0
    fi
fi

python3 - "$app/Contents/MacOS/S4OuterSeaTransport" "$output" "$area/manifest.json" <<'PY'
import hashlib
import json
import subprocess
import sys
from pathlib import Path

app, output, manifest = map(Path, sys.argv[1:])
report = output / 'unity-report.json'
log = output / 'unity-player.log'
report.unlink(missing_ok=True)
frames = ('01-hall-walk', '02-dais-standby', '03-dais-energized', '04-arrival-landing', '05-arrival-exit')
for frame in frames:
    (output / (frame + '.png')).unlink(missing_ok=True)
try:
    player = subprocess.run([str(app), '-screen-fullscreen', '0', '-screen-width', '1280', '-screen-height', '720',
                            '-logFile', str(log), '-s4TransportEvidence', str(output)], timeout=110)
except subprocess.TimeoutExpired:
    raise SystemExit(f'外海传送厅 Player 运行超时，见 {log}')
if not report.is_file():
    raise SystemExit(f'Unity 未生成实机报告，见 {log}')
verdict = json.loads(report.read_text())
if verdict['inputSha256'] != hashlib.sha256(manifest.read_bytes()).hexdigest():
    raise SystemExit('实机程序与当前场景清单指纹不一致，请重新构建。')
if any(not (output / (frame + '.png')).is_file() for frame in frames):
    raise SystemExit(f'实机截图不完整，见 {log}')
if player.returncode != 0 or verdict['status'] != 'PASS':
    raise SystemExit(f'外海传送厅实机验收失败，见 {report}')
print(f"Unity {verdict['graphics']}：步行上阵 {verdict['approachMeters']:.2f} 米，"
      f"落脚后走出 {verdict['exitMeters']:.2f} 米，传送 {verdict['transportCount']} 次。报告 {report}")
PY
