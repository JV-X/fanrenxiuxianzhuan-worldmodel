#!/usr/bin/env bash
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$src" rev-parse --show-toplevel)"
rig="$(cd "${1:?请提供极阴绑定目录}" && pwd -P)"
project="$rig/UnityRigCheck"
asset="$rig/JiYin-rigged.glb"
expected="$(jq -er '.output_sha256' "$rig/rig-report.json")"
actual="$(shasum -a 256 "$asset" | cut -d ' ' -f 1)"
test "$expected" = "$actual"
read -r meshes triangles < <(jq -er '[.meshes, .triangles] | @tsv' "$rig/rig-report.json")
jq -e '(.meshes == 40 or (.meshes == 42 and .new_geometry_closed)) and
    .base_triangles == 20904 and .triangles >= 22416 and
    (.poses | length == 5 and all(.[]; .passed))' "$rig/rig-report.json" >/dev/null

mkdir -p "$project/Assets/Character" "$project/Assets/Editor"
git -C "$root" archive HEAD unity-client/Packages unity-client/ProjectSettings \
    unity-client/Assets/Settings unity-client/Assets/Settings.meta \
    unity-client/Assets/Editor/S0HumanoidPose.cs | tar --strip-components 1 -x -C "$project"
cp "$src/JiYinRigCheck.cs" "$project/Assets/Editor/"
cp "$asset" "$project/Assets/Character/"
unity run "$project" --timeout 420 --log-file "$rig/unity-rig.log" --no-tail -- \
    -nographics -job-worker-count 2 -executeMethod JiYinRigCheck.Check -jiYinRigReport "$rig/unity-rig.json"
jq -e --arg sha "$expected" --argjson meshes "$meshes" --argjson triangles "$triangles" '
    .passed and .sourceSha256 == $sha and .meshes == $meshes and .triangles == $triangles and
    .mappedBones == 21 and .innerLegs == 2 and (.appearanceParts == ($meshes - 40))
' "$rig/unity-rig.json"
