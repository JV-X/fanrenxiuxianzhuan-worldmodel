#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/../../.." && pwd)"
baseline="$(cd "${1:?请填入王蝉已校准的基线目录}" && pwd)"
output="$(cd "${2:?请填入王蝉拆件目录}" && pwd)"
project="$output/UnityCheck"

mkdir -p "$project/Assets/Editor" "$project/Assets/Character" "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
cp "$root/unity-client/Assets/Editor/S0HumanoidPose.cs" "$project/Assets/Editor/"
cp "$root/tools/asset_pipeline/tests/s4_wang_chan_panels/WangChanPanelCheck.cs" "$project/Assets/Editor/"
cp "$baseline/WangChan-rigged-whitebox.glb" "$project/Assets/Character/WangChanBaseline.glb"
cp "$baseline/rig-report.json" "$output/reference-rig-report.json"
cp "$output/WangChan-panel-study.glb" "$project/Assets/Character/WangChanPanels.glb"
unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
    -- -nographics -executeMethod WangChanPanelCheck.Run -s4WangChanPanelReport "$output/unity-panel-check.json"
