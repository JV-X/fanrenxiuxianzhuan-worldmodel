#!/usr/bin/env bash
set -euo pipefail

src="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$src" rev-parse --show-toplevel)"
character="$root/assets/production/s4_batch2_xinghai/character-boards/zi-ling"
rig="$(cd "${1:-$character/rig-local-v1}" && pwd -P)"
project="$character/material-unity-check/Project"
source="$rig/ZiLing-P2-rigged.glb"
expected="$(jq -er '.output_sha256' "$rig/rig-report.json")"
actual="$(shasum -a 256 "$source" | cut -d ' ' -f 1)"
test "$expected" = "$actual"

mkdir -p "$project/Assets/Character" "$project/Assets/Editor"
git -C "$root" archive HEAD unity-client/Packages unity-client/ProjectSettings \
    unity-client/Assets/Settings unity-client/Assets/Settings.meta \
    unity-client/Assets/Editor/S0HumanoidPose.cs | tar --strip-components 1 -x -C "$project"
cp "$src/ZiLingRigCheck.cs" "$project/Assets/Editor/"
cp "$source" "$project/Assets/Character/ZiLingRigged.glb"
unity run "$project" --timeout 360 --log-file "$rig/unity-rig.log" --no-tail \
    -- -nographics -job-worker-count 2 -executeMethod ZiLingRigCheck.Run -s4RigReport "$rig/unity-rig.json"
jq -e --arg sha "$expected" '.passed and .sourceSha256 == $sha' "$rig/unity-rig.json"
