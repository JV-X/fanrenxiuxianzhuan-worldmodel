#!/usr/bin/env bash
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$src" rev-parse --show-toplevel)"
input="$(cd "${1:?请提供 PBR 图集目录}" && pwd -P)"
project="$input/UnityCheck"
asset="$input/JiYin-P2-local-pbr.glb"
expected="$(jq -er '.output_sha256' "$input/bake-report.json")"
actual="$(shasum -a 256 "$asset" | cut -d ' ' -f 1)"
if [[ "$expected" != "$actual" ]]; then
    printf '%s\n' '极阴 PBR 模型与烘焙回执指纹不一致。' >&2
    exit 1
fi

mkdir -p "$project/Assets/Character" "$project/Assets/Editor"
git -C "$root" archive HEAD unity-client/Packages unity-client/ProjectSettings \
    unity-client/Assets/Settings unity-client/Assets/Settings.meta | tar --strip-components 1 -x -C "$project"
cp "$src/JiYinMaterialCheck.cs" "$project/Assets/Editor/"
cp "$asset" "$project/Assets/Character/"
unity run "$project" --timeout 420 --log-file "$input/unity-import.log" --no-tail -- \
    -nographics -job-worker-count 2 -executeMethod JiYinMaterialCheck.Check -jiYinReport "$input/unity-import.json"
jq -e --arg sha "$expected" '.sourceSha256 == $sha and .meshes == 38 and .triangles == 20904' "$input/unity-import.json"
