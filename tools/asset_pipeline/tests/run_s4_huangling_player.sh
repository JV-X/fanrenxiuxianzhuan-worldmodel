#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
props="$root/assets/production/s4_common_kit/props"
project="$props/unity-anchor-check/project"
output="$props/huangling-effect-evidence"
source="$props/huangling-ding-ep194"
mode="${1:---all}"
case "$mode" in
    --all|--build-only|--run-only) ;;
    *) echo '用法：run_s4_huangling_player.sh [--build-only|--run-only]' >&2; exit 2 ;;
esac
bundle="$output/Huangling.app"
if [[ "$mode" != "--run-only" ]]; then
    mkdir -p "$output" "$project/Assets/Editor" "$project/Assets/Props/huangling-ding-ep194" \
        "$project/Packages" "$project/ProjectSettings"
    cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
    cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
    cp "$root/unity-client/Assets/Scripts/"S4HuanglingDing{.cs,Light.shader} "$project/Assets/"
    cp "$root/tools/asset_pipeline/tests/s4_huangling/HuanglingPlayer.cs" "$project/Assets/"
    cp "$root/tools/asset_pipeline/tests/s4_huangling/HuanglingBuild.cs" "$project/Assets/Editor/"
    cp "$source"/LOD{0,1,2}.glb "$project/Assets/Props/huangling-ding-ep194/"
    unity run "$project" --timeout 900 --log-file "$output/build.log" --no-tail -- -nographics \
        -executeMethod HuanglingBuild.Run -huanglingBuild "$bundle" -huanglingInputs "$source/asset_report.json"
fi
if [[ "$mode" == "--build-only" ]]; then
    exit 0
fi
rm -f "$output/player-result.json"
executable="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$bundle/Contents/Info.plist")"
python3 - "$bundle/Contents/MacOS/$executable" "$output" <<'PYPLAYER'
import subprocess
import sys
from pathlib import Path

app, output = map(Path, sys.argv[1:])
subprocess.run([str(app), '-batchmode', '-force-metal', '-screen-fullscreen', '0',
                '-screen-width', '720', '-screen-height', '480', '-huanglingOutput', str(output),
                '-logFile', str(output / 'player.log')], check=True, timeout=90)
PYPLAYER
python3 - "$output" "$source" <<'PY'
import json
from pathlib import Path
import sys

output, source = map(Path, sys.argv[1:])
report = json.loads((output / 'player-result.json').read_text())
levels = json.loads((source / 'asset_report.json').read_text())['lods']
assert report['passed'] and [l['glbSha256'] for l in report['levels']] == [l['sha256'] for l in levels], report
for name in ('idle.png', 'active.png', 'reset.png'):
    assert (output / name).stat().st_size > 1000, name
for row in report['levels']:
    print(f"LOD{row['lod']}：{row['triangles']} 面，升高 {row['liftM']:.3f} 米，放大 {row['scaleRatio']:.2f} 倍，"
          f"青绿光 {row['jadePixels']}、金光 {row['goldPixels']} 像素，复位误差 {row['returnErrorM']:.6f} 米")
PY
