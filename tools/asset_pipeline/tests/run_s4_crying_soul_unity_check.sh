#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
source_dir="${S4_CRYING_SOUL_ASSET_DIR:-$root/assets/production/s4_batch2_xinghai/beasts/crying-soul-beast}"
source_dir="$(cd "$source_dir" && pwd)"
output="$source_dir/unity-check"
project="$output/project"
mode=-nographics
prefix=unity-headless
build_player=0
play_player=0
case "${1:-}" in
    '') ;;
    --capture) mode=-soulCapture; prefix=unity-metal ;;
    --build-player) build_player=1 ;;
    --play-player) play_player=1 ;;
    *) printf '%s\n' '用法：bash tools/asset_pipeline/tests/run_s4_crying_soul_unity_check.sh [--capture|--build-player|--play-player]' >&2; exit 2 ;;
esac

mkdir -p "$output"
lock="$output/.run-lock"
mkdir "$lock" || { printf '%s\n' '另一进程正在验收啼魂兽' >&2; exit 2; }
trap 'rmdir "$lock"' EXIT
manifest="$output/inputs.json"
report="$output/$prefix.json"
app="$output/CryingSoul.app"
if (( ! play_player )); then
    mkdir -p "$project/Assets/Imports" "$project/Packages" "$project/ProjectSettings"
    cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
    cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
    rm -f "$project/Assets/Editor/CryingSoulCheck.cs" "$project/Assets/Editor/CryingSoulCheck.cs.meta"
    cp "$root/tools/asset_pipeline/tests/s4_crying_soul/CryingSoulCheck.cs" "$project/Assets/"
    python3 - "$source_dir" "$project" "$manifest" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

source, project, manifest = map(Path, sys.argv[1:])
report = json.loads((source / 'beast-report.json').read_text(encoding='utf-8'))
combat_clip = report.get('combat', {}).get('clip', '')
rows = []
for lod in range(3):
    row = report['levels'][f'LOD{lod}']
    model = source / f'LOD{lod}.glb'
    data = model.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if sha != row['sha256'] or len(row['bones_blender_xyz_m']) != 23:
        raise SystemExit(f'模型与 Blender 交接指纹不一致：{model}')
    relative = f'Assets/Imports/{model.name}'
    destination = project / relative
    if not destination.exists() or destination.read_bytes() != data:
        destination.write_bytes(data)
    rows.append({'lod': lod, 'path': relative, 'sha256': sha, 'triangles': row['triangles'],
                 'boneCount': 23, 'combatClip': combat_clip})
manifest.write_text(json.dumps({'levels': rows}, indent=2) + '\n', encoding='utf-8')
PY
fi
if (( build_player )); then
    unity run "$project" --timeout 600 --log-file "$output/player-build.log" --no-tail -- -nographics \
        -executeMethod CryingSoulCheck.Build -soulInputs "$manifest" -soulBuild "$app"
    exit
fi
if (( play_player )); then
    shots="$output/player"
    mkdir -p "$shots"
    report="$shots/unity-player.json"
    rm -f "$report" "$shots"/{rest,guard,tail}-metal.png "$shots"/combat-*-metal.png
    executable="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app/Contents/Info.plist")"
    python3 - "$app/Contents/MacOS/$executable" "$shots" "$report" <<'PYPLAYER'
import subprocess
import sys
from pathlib import Path

app, shots, report = map(Path, sys.argv[1:])
subprocess.run([str(app), '-batchmode', '-force-metal', '-screen-fullscreen', '0',
                '-screen-width', '720', '-screen-height', '648', '-soulReport', str(report),
                '-logFile', str(shots / 'player.log')], check=True, timeout=90)
PYPLAYER
else
    rm -f "$report"
    if [[ "$mode" == -soulCapture ]]; then
        rm -f "$output"/{rest,guard,tail}-metal.png "$output"/combat-*-metal.png
    fi
    unity run "$project" --timeout 330 --log-file "$output/$prefix.log" --no-tail -- "$mode" \
        -executeMethod CryingSoulCheck.Run -soulInputs "$manifest" -soulReport "$report"
fi
python3 - "$report" "$manifest" "$play_player" <<'PY'
import json
from pathlib import Path
import sys

result = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
manifest = json.loads(Path(sys.argv[2]).read_text(encoding='utf-8'))
if not result['passed']:
    raise SystemExit('\n'.join(result['failures']))
if [row['sha256'] for row in result['levels']] != [row['sha256'] for row in manifest['levels']]:
    raise SystemExit('实测模型与输入清单指纹不一致')
if sys.argv[3] == '1' and not (result['standalone'] and result['graphics'] == 'Metal'):
    raise SystemExit('结果不是独立 Metal Player 实测')
for level in result['levels']:
    print(f'LOD{level["lod"]}：{level["boneCount"]} 骨，双动作、贴地及碰撞通过')
    expected = manifest['levels'][level['lod']].get('combatClip')
    if expected:
        combat = level.get('combat')
        if not combat or combat['name'] != expected:
            raise SystemExit(f'LOD{level["lod"]} 缺少 {expected} 的实测回执')
        print(f'LOD{level["lod"]}：参战转身 {combat["turnDeg"]:.1f}°、俯冲 {combat["diveLeanDeg"]:.1f}°、'
              f'前移 {combat["travelM"]:.3f} 米、手部碰撞采样 {combat["handProbeHits"]}/10')
    for capture in level['captures']:
        if capture['file'].startswith('combat-'):
            print(f'{capture["file"]}：同机位参战画面')
            continue
        print(f'{capture["file"]}：金色、蓝色和红色像素达标')
        if capture['changedPixelsFromRest']:
            print(f'同机位抬手与休止画面差异：{capture["changedPixelsFromRest"]} 像素')
PY
