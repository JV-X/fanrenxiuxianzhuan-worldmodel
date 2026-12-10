#!/usr/bin/env bash
set -euo pipefail

source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$source_dir" rev-parse --show-toplevel)"
lods="$(cd "${1:?请提供玄骨三档技术试产目录}" && pwd -P)"
report="$lods/technical-report.json"
project="$lods/UnityCheck"

for level in LOD0 LOD1 LOD2; do
    expected="$(jq -er --arg level "$level" '.levels[$level] | select(.status=="PASS") | .sha256' "$report")"
    actual="$(shasum -a 256 "$lods/$level.glb" | cut -d ' ' -f 1)"
    if [[ "$expected" != "$actual" ]]; then
        printf '%s\n' "玄骨 $level 模型与技术回执指纹不一致。" >&2
        exit 1
    fi
done

mkdir -p "$project/Assets/Character" "$project/Assets/Editor"
git -C "$root" archive HEAD unity-client/Packages unity-client/ProjectSettings unity-client/Assets/Settings \
    unity-client/Assets/Settings.meta unity-client/Assets/Editor/S0HumanoidPose.cs |
    tar --strip-components 1 -x -C "$project"
cp "$source_dir/XuanGuImportCheck.cs" "$project/Assets/Editor/"
cp "$source_dir/XuanGuPreview.cs" "$project/Assets/"
cp "$lods/"LOD{0,1,2}.glb "$project/Assets/Character/"
preview=()
if [[ "${2:-}" == "--preview" ]]; then
    preview=(-xuanGuApp "$lods/S4XuanGuPreview.app")
fi
unity run "$project" --timeout 420 --log-file "$lods/unity-import.log" --no-tail -- \
    -nographics -job-worker-count 2 -executeMethod XuanGuImportCheck.Check -xuanGuReport "$lods/unity-import.json" ${preview[@]+"${preview[@]}"}
jq -e --slurpfile technical "$report" '
    (.levels | length == 3) and all(.levels[]; . as $row | $technical[0].levels[$row.name] as $source |
      $row.sha256 == $source.sha256 and $row.triangles == $source.triangles and $row.humanoidBones == 21)
' "$lods/unity-import.json"
