#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
character="$root/assets/production/s4_batch2_xinghai/character-boards/zi-ling"
fit="$character/veil-candidate/static-fit-v3"
body="$character/whitebox-p2-separate-veil/ZiLing-P2-return-shells.glb"
veil="$fit/ZiLing-veil-static-fit.glb"
report="$fit/static-fit-report.json"

digest() {
    shasum -a 256 "$1" | awk '{print $1}'
}

body_hash="$(digest "$body")"
veil_hash="$(digest "$veil")"
jq -e --arg body "$body_hash" --arg veil "$veil_hash" '
    .body_sha256 == $body and .measurements.static_fit.sha256 == $veil and
    (.measurements.static_fit.parts | length == 6 and all(.[]; .closed and .body_intersection_pairs == 0))
' "$report" >/dev/null

output="$fit/unity-graphics"
project="$output/project"
mkdir -p "$project/Assets/Editor" "$project/Assets/Character" "$project/Assets/Settings" \
    "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root"/unity-client/ProjectSettings/{ProjectVersion.txt,GraphicsSettings.asset,QualitySettings.asset} \
    "$project/ProjectSettings/"
cp "$root/unity-client/Assets/Settings.meta" "$project/Assets/"
rsync -a "$root/unity-client/Assets/Settings/" "$project/Assets/Settings/"
cp "$root/tools/asset_pipeline/tests/s4_veil/ZiLingVeilCheck.cs" "$project/Assets/Editor/"
cp "$body" "$project/Assets/Character/P2Body.glb"
cp "$veil" "$project/Assets/Character/Veil.glb"

run_report="$output/unity-veil-report.json"
rm -f "$run_report"
unity run "$project" --timeout 300 --log-file "$output/unity-editor.log" --no-tail \
    -- -force-metal -job-worker-count 2 -executeMethod ZiLingVeilCheck.Run -s4VeilOutput "$output"
jq -e --arg body "$body_hash" --arg veil "$veil_hash" '
    .passed and .bodySha256 == $body and .veilSha256 == $veil
' "$run_report" >/dev/null
printf '%s\n' "紫灵面纱 Unity 图形复验通过。$run_report"
