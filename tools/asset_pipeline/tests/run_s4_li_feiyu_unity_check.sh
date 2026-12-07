#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
output="$(cd "${1:?请提供厉飞雨本地绑定目录}" && pwd)"
project="${S4_LI_FEIYU_PROJECT:-$output/UnityCheck}"
mkdir -p "$project/Assets/Editor" "$project/Assets/Character" "$project/Assets/Motions" "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
cp "$root/tools/asset_pipeline/tests/s4_li_feiyu/LiFeiyuCheck.cs" "$root/unity-client/Assets/Editor/S0HumanoidPose.cs" "$project/Assets/Editor/"
cp "$output/LiFeiyu-rig.glb" "$project/Assets/Character/LiFeiyu.glb"
for motion in walk run jump sword-swing; do
    cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$motion.fbx" "$project/Assets/Motions/"
done
unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
    -- -nographics -executeMethod LiFeiyuCheck.Run -s4LiFeiyuReport "$output/unity-rig.json"
