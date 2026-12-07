#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
assets="$root/assets/production/s4_batch2_xinghai/beasts/gold-insect-swarm"
output="$assets/unity-check"
project="$output/project"
graphics=(-nographics)
run_name=unity-swarm-check
case "${1:-}" in
    --capture) graphics=(-swarmCapture); run_name=unity-swarm-metal-check ;;
    '') ;;
    *) printf '%s\n' '用法：bash tools/asset_pipeline/tests/run_s4_gold_swarm_unity_check.sh [--capture]' >&2; exit 2 ;;
esac

mkdir -p "$project/Assets/Editor" "$project/Assets/Imports" "$project/Packages" "$project/ProjectSettings"
lock="$output/.run-lock"
mkdir "$lock" || { printf '%s\n' '另一进程正在检查噬金虫' >&2; exit 2; }
trap 'rmdir "$lock"' EXIT
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
cp "$root/tools/asset_pipeline/tests/s4_gold_swarm/GoldSwarmCheck.cs" "$project/Assets/Editor/"

manifest="$output/inputs.json"
report="$output/$run_name.json"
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
