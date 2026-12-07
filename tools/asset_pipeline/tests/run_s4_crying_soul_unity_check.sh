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
hammer=0
hammer_args=()
case "${1:-}" in
    ''|--headless) ;;
    --capture) mode=-soulCapture; prefix=unity-metal ;;
    --build-player) build_player=1 ;;
    --play-player) play_player=1 ;;
    *) printf '%s\n' '用法：bash tools/asset_pipeline/tests/run_s4_crying_soul_unity_check.sh [--capture|--build-player|--play-player|--headless] [--hammer]' >&2; exit 2 ;;
esac
if [[ "${2:-}" == --hammer && $# == 2 ]]; then
    hammer=1
    hammer_args=(-soulHammer)
elif (( $# > 1 )); then
    printf '%s\n' '第二个参数仅支持 --hammer' >&2
    exit 2
fi

mkdir -p "$output"
lock="$output/.run-lock"
mkdir "$lock" || { printf '%s\n' '另一进程正在验收啼魂兽' >&2; exit 2; }
trap 'rmdir "$lock"' EXIT
manifest="$output/inputs.json"
if (( hammer )); then
    output="$output/hammer"
    mkdir -p "$output"
fi
report="$output/$prefix.json"
app="$output/CryingSoul.app"
prepare=(python3 "$root/tools/asset_pipeline/tests/crying_soul_unity_inputs.py" "$source_dir" "$project" "$manifest")
if (( play_player )); then
    "${prepare[@]}" --reuse-manifest
else
    "${prepare[@]}"
    mkdir -p "$project/Assets/Imports" "$project/Packages" "$project/ProjectSettings"
    cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
    cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
    rm -f "$project/Assets/Editor/CryingSoulCheck.cs" "$project/Assets/Editor/CryingSoulCheck.cs.meta"
    rm -f "$project/Assets/CryingSoulHammer.cs" "$project/Assets/CryingSoulHammer.cs.meta"
    cp "$root"/tools/asset_pipeline/tests/s4_crying_soul/*.cs "$project/Assets/"
    cp "$root"/unity-client/Assets/Scripts/S4LandmarkCryingSoulHammer.cs "$project/Assets/"
fi
if (( build_player )); then
    unity run "$project" --timeout 600 --log-file "$output/player-build.log" --no-tail -- -nographics \
        -executeMethod CryingSoulCheck.Build -soulInputs "$manifest" -soulBuild "$app" ${hammer_args[@]+"${hammer_args[@]}"}
    exit
fi
if (( play_player )); then
    shots="$output/player"
    mkdir -p "$shots"
    report="$shots/unity-player.json"
    rm -f "$report" "$shots"/{rest,guard,tail}-metal.png "$shots"/combat-*-metal.png "$shots"/hammer-*-metal.png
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
        rm -f "$output"/{rest,guard,tail}-metal.png "$output"/combat-*-metal.png "$output"/hammer-*-metal.png
    fi
    unity run "$project" --timeout 330 --log-file "$output/$prefix.log" --no-tail -- "$mode" \
        -executeMethod CryingSoulCheck.Run -soulInputs "$manifest" -soulReport "$report" ${hammer_args[@]+"${hammer_args[@]}"}
fi
python3 - "$report" "$manifest" "$play_player" "$hammer" <<'PY'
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
if result.get('hammerTrial', False) != (sys.argv[4] == '1'):
    raise SystemExit('当前 Player 与请求的啼魂验收模式不同，请重新构建')
for level in result['levels']:
    print(f'LOD{level["lod"]}：{level["boneCount"]} 骨，双动作、贴地及碰撞通过')
    expected = manifest['levels'][level['lod']].get('combatClip')
    if expected:
        combat = level.get('combat')
        if not combat or combat['name'] != expected:
            raise SystemExit(f'LOD{level["lod"]} 缺少 {expected} 的实测回执')
        if not combat.get('frozenColliderRejected') or len(combat.get('palmSamples', [])) != 10:
            raise SystemExit(f'LOD{level["lod"]} 缺少独立掌心探针和冻结碰撞体反例，请重新构建验收程序')
        print(f'LOD{level["lod"]}：参战转身 {combat["turnDeg"]:.1f}°、俯冲 {combat["diveLeanDeg"]:.1f}°、'
              f'前移 {combat["travelM"]:.3f} 米、掌心命中 {combat["handProbeHits"]}/10、'
              f'中心最大误差 {combat["maxPalmCenterErrorM"] * 1000:.3f} 毫米、'
              f'实际碰撞体位移 {combat["palmColliderTravelM"]:.3f} 米，冻结对照命中 {combat["frozenProbeHits"]}/10')
    if sys.argv[4] == '1':
        hammer = level.get('hammer') or {}
        if not hammer.get('pass'):
            raise SystemExit(f'LOD{level["lod"]} 缺少实体抓柄、挥击和脱手反例')
        print(f'LOD{level["lod"]}：锤柄抓握和假人受击通过，抓空、空挥与脱手均未扣血')
    for capture in level['captures']:
        if capture['file'].startswith(('combat-', 'hammer-')):
            print(f'{capture["file"]}：同机位动作画面')
            continue
        print(f'{capture["file"]}：金色、蓝色和红色像素达标')
        if capture['changedPixelsFromRest']:
            print(f'同机位抬手与休止画面差异：{capture["changedPixelsFromRest"]} 像素')
PY
