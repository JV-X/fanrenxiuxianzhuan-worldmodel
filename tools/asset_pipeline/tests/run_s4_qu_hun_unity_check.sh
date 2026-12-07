#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/../../.." && pwd)"
input="$(cd "${1:?请填入曲魂骨架输出目录}" && pwd)"
project="$input/UnityCheck"
mkdir -p "$project/Assets/Editor" "$project/Assets/Character" "$project/Assets/Motions" "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
cp "$root/tools/asset_pipeline/tests/s4_qu_hun/QuHunAvatarCheck.cs" "$project/Assets/Editor/"
cp "$root/unity-client/Assets/Editor/S0HumanoidPose.cs" "$project/Assets/Editor/"
cp "$input/QuHun-rigged.glb" "$project/Assets/Character/QuHun.glb"
for motion in walk run jump sword-swing; do
    cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$motion.fbx" "$project/Assets/Motions/"
done
unity run "$project" --timeout 360 --log-file "$input/unity-editor.log" --no-tail \
    -- -nographics -executeMethod QuHunAvatarCheck.Run -s4QuHunReport "$input/unity-check.json"
