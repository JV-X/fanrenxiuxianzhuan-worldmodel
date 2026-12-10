#!/usr/bin/env bash
set -euo pipefail

sources="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$sources" rev-parse --show-toplevel)"
rig="$(cd "${1:?请填写配角绑定输出目录}" && pwd -P)"
case "${2:?请填写角色标识}" in
bi-shen-shi) name=BiShenShi ;;
ku-yao) name=KuYao ;;
*) printf '%s\n' '未知配角。' >&2; exit 2 ;;
esac
model="$rig/$name-rigged.glb"
expected="$(jq -er '.output_sha256' "$rig/rig-report.json")"
test "$(shasum -a 256 "$model" | cut -d ' ' -f 1)" = "$expected"
project="$rig/UnityCheck"
mkdir -p "$project/Assets/Character" "$project/Assets/Editor"
git -C "$root" archive HEAD unity-client/Packages unity-client/ProjectSettings \
    unity-client/Assets/Settings unity-client/Assets/Settings.meta \
    unity-client/Assets/Editor/S0HumanoidPose.cs | tar --strip-components 1 -x -C "$project"
cp "$sources/MulanSupportCheck.cs" "$project/Assets/Editor/"
cp "$model" "$project/Assets/Character/Actor.glb"
unity run "$project" --timeout 420 --log-file "$rig/unity-rig.log" --no-tail -- \
    -nographics -job-worker-count 2 -executeMethod MulanSupportCheck.Check -mulanSupportReport "$rig/unity-rig.json"
jq -e --arg sha "$expected" '.passed and .sourceSha256 == $sha' "$rig/unity-rig.json"
