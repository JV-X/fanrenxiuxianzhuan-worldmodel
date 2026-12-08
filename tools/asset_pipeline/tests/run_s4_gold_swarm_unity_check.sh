#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
assets="$root/assets/production/s4_batch2_xinghai/beasts/gold-insect-swarm"
output="$assets/unity-check"
graphics=(-nographics)
run_name=unity-swarm-check
mode="${1:-}"
case "$mode" in
    --capture) graphics=(-swarmCapture); run_name=unity-swarm-metal-check ;;
    --build-player|--play-player|--player) output="$assets/unity-runtime-dust" ;;
    '') ;;
    *) printf '%s\n' '用法：bash tools/asset_pipeline/tests/run_s4_gold_swarm_unity_check.sh [--capture|--build-player|--play-player|--player]' >&2; exit 2 ;;
esac
project="$output/project"
bundle="$output/GoldSwarm.app"
scripts="$root/tools/asset_pipeline/tests/s4_gold_swarm"
shared="$root/unity-client/Assets/Scripts"
manifest="$output/inputs.json"
report="$output/$run_name.json"

mkdir -p "$output"
lock="$output/.run-lock"
mkdir "$lock" || { printf '%s\n' '另一进程正在检查噬金虫' >&2; exit 2; }
trap 'rmdir "$lock"' EXIT
if [[ "$mode" != --play-player ]]; then
    mkdir -p "$project/Assets/Editor" "$project/Assets/Imports" "$project/Packages" "$project/ProjectSettings"
    cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
    cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
    cp "$scripts/GoldSwarmCheck.cs" "$project/Assets/Editor/"
    for name in GoldSwarmInputs.cs GoldSwarmMotionCheck.cs; do
        cp "$shared/S4Landmark$name" "$project/Assets/$name"
    done
    python3 - "$assets" "$project" "$manifest" <<'PY'
import hashlib
import json
from pathlib import Path
import struct
import sys

assets, project, manifest = map(Path, sys.argv[1:])
contract = json.loads((assets / 'swarm.unity.json').read_text(encoding='utf-8'))
samples = {'gather': 1.5, 'dash': 2.0}


def unity_position(value):
    return dict(zip('xyz', (-value[0], value[1], value[2])))


levels = []
for lod, (entry, count) in enumerate(zip(contract['levels'], (54, 36, 18), strict=True)):
    source = assets / f'Swarm_LOD{lod}.glb'
    payload = source.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()
    if entry['agentCount'] != count or entry['swarmFile'] != source.name or digest != entry['swarmSha256']:
        raise SystemExit(f'虫群文件与交接单不符：{source}')
    json_size, tag = struct.unpack_from('<I4s', payload, 12)
    if tag != b'JSON':
        raise SystemExit(f'虫群 GLB 缺少清单：{source}')
    glb = json.loads(payload[20:20 + json_size])
    binary_index = 28 + json_size

    def accessor(index, fmt):
        data = glb['accessors'][index]
        view = glb['bufferViews'][data['bufferView']]
        start = binary_index + view.get('byteOffset', 0) + data.get('byteOffset', 0)
        size = view.get('byteStride', struct.calcsize(fmt))
        return [struct.unpack_from(fmt, payload, start + size * i) for i in range(data['count'])]

    actions = []
    for clip in glb['animations']:
        when = samples[clip['name']]
        agents = []
        for channel in clip['channels']:
            target = channel['target']
            name = glb['nodes'][target['node']]['name']
            if target['path'] != 'translation' or not name.removeprefix('Insect_').isdigit():
                continue
            sampler = clip['samplers'][channel['sampler']]
            times = [value[0] for value in accessor(sampler['input'], '<f')]
            index = min(range(len(times)), key=lambda index: abs(times[index] - when))
            if abs(times[index] - when) > 1e-5:
                raise SystemExit(f'{source} 的 {clip["name"]} 缺少规定帧 {when}')
            positions = accessor(sampler['output'], '<3f')
            agents.append({'name': name, 'start': unity_position(positions[0]),
                           'sample': unity_position(positions[index])})
        if len(agents) != count:
            raise SystemExit(f'{source} 的 {clip["name"]} 个体曲线数不符')
        actions.append({'name': clip['name'], 'time': when, 'agents': sorted(agents, key=lambda a: a['name'])})
    if {entry['name'] for entry in actions} != set(samples):
        raise SystemExit(f'{source} 缺少聚形或掠过动作')
    dest = project / 'Assets/Imports' / source.name
    if not dest.exists() or dest.read_bytes() != payload:
        dest.write_bytes(payload)
    levels.append({'lod': lod, 'path': f'Assets/Imports/{source.name}', 'sha256': digest,
                   'count': count, 'motions': actions})

manifest.write_text(json.dumps({'levels': levels}, indent=2) + '\n', encoding='utf-8')
PY
fi

if [[ "$mode" == --build-player || "$mode" == --player ]]; then
    cp "$scripts/GoldSwarmPlayerBuild.cs" "$project/Assets/Editor/"
    cp "$scripts/GoldSwarmPlayer.cs" "$project/Assets/"
    for name in GoldSwarmDust.cs GoldSwarmDust.shader; do
        cp "$shared/S4Landmark$name" "$project/Assets/$name"
    done
    unity run "$project" --timeout 600 --log-file "$output/build.log" --no-tail -- -nographics \
        -executeMethod GoldSwarmPlayerBuild.Run -swarmInputs "$manifest" -swarmPlayer "$bundle"
    python3 - "$output/build.log" <<'PYBUILD'
from pathlib import Path
import sys

log = Path(sys.argv[1])
if "Shader error in 'WorldModel/GoldSwarmDust'" in log.read_text(errors='replace'):
    raise SystemExit(f'噬金虫亮尘着色器编译失败，详见 {log}')
PYBUILD
fi
if [[ "$mode" == --build-player ]]; then
    exit 0
fi
if [[ "$mode" == --player || "$mode" == --play-player ]]; then
    if [[ ! -f "$bundle/Contents/Info.plist" ]]; then
        printf '%s\n' '请先运行 --build-player 生成噬金虫独立播放器。' >&2
        exit 2
    fi
    executable="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$bundle/Contents/Info.plist")"
    python3 - "$bundle/Contents/MacOS/$executable" "$output" "$assets" <<'PYPLAYER'
import hashlib
import json
from pathlib import Path
import subprocess
import sys

app, output, assets = map(Path, sys.argv[1:])
report_path = output / 'player-result.json'
report_path.unlink(missing_ok=True)
run = subprocess.run([str(app), '-batchmode', '-force-metal', '-screen-fullscreen', '0',
                      '-screen-width', '760', '-screen-height', '456', '-swarmOutput', str(output),
                      '-logFile', str(output / 'player.log')], timeout=90)
if not report_path.is_file():
    raise SystemExit(f'噬金虫独立 Player 未生成回执，详见 {output / "player.log"}')
result = json.loads(report_path.read_text())
if run.returncode or not result['passed'] or result['graphics'] != 'Metal' or not result['standalone']:
    raise SystemExit(result.get('error') or '噬金虫独立 Metal 验收失败')
if result['inputsSha256'] != hashlib.sha256((output / 'inputs.json').read_bytes()).hexdigest():
    raise SystemExit('噬金虫独立播放器内的输入指纹与当前构建输入不符。')
contract = json.loads((assets / 'swarm.unity.json').read_text())['levels']
if len(result['levels']) != 3 or len(contract) != 3:
    raise SystemExit('噬金虫独立回执缺少档位。')
for lod, (level, required) in enumerate(zip(result['levels'], contract, strict=True)):
    if (level['lod'], level['count'], level['sha256']) != (lod, required['agentCount'], required['swarmSha256']):
        raise SystemExit(f'LOD{lod} 虫群数量或文件指纹不符。')
    if len(level['motions']) != 2 or {check['name'] for check in level['motions']} != {'dash', 'gather'}:
        raise SystemExit(f'LOD{lod} 回执未包含两段动作。')
    for check in level['motions']:
        screenshots = [output / name for name in check['screenshots']]
        if len(screenshots) != 3 or not all(shot.is_file() and shot.stat().st_size > 1000 for shot in screenshots):
            raise SystemExit(f'LOD{lod} {check["name"]} 回执缺少同机位的三张截图。')
        print(f'LOD{level["lod"]} {check["name"]}：{level["count"]} 虫、{check["flecks"]} 亮尘，'
              f'暖金像素明显增亮 {check["goldPixelsAdded"]} 处，源同步最大误差 {check["sourceErrorM"]:.6f} 米')
PYPLAYER
    exit 0
fi

rm -f "$report"
unity run "$project" --timeout 300 --log-file "$output/$run_name.log" --no-tail -- \
    "${graphics[@]}" -executeMethod GoldSwarmCheck.Run -swarmInputs "$manifest" -swarmReport "$report"
python3 - "$report" <<'PY'
import json
from pathlib import Path
import sys

report = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
if not report['passed']:
    raise SystemExit('\n'.join(report['failures']))
for entry in report['levels']:
    print(f'LOD{entry["lod"]}：{entry["count"]} 虫，{entry["wings"]} 翼节点，{len(entry["motions"])} 段通过')
PY
