#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
character="$root/assets/production/s4_batch2_xinghai/character-boards/zi-ling"
material="${1:-$character/material-local-v4}"
body="$material/ZiLing-P2-local-pbr.glb"
veil="$material/ZiLing-P2-veil-embroidered.glb"
assembled="$material/ZiLing-P2-local-pbr-with-veil.glb"
report="$material/bake-report.json"
output="$material/unity-graphics"
project="$character/material-unity-check/Project"

digest() {
    shasum -a 256 "$1" | awk '{print $1}'
}

body_hash="$(digest "$body")"
veil_hash="$(digest "$veil")"
assembled_hash="$(digest "$assembled")"
jq -e --arg body "$body_hash" --arg veil "$veil_hash" --arg assembled "$assembled_hash" '
    .output_sha256 == $body and .veil_sha256 == $veil and .assembled_sha256 == $assembled
' "$report" >/dev/null

mkdir -p "$output" "$project/Assets/Editor" "$project/Assets/Character" "$project/Assets/Settings" \
    "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root"/unity-client/ProjectSettings/{ProjectVersion.txt,GraphicsSettings.asset,QualitySettings.asset} \
    "$project/ProjectSettings/"
cp "$root/unity-client/Assets/Settings.meta" "$project/Assets/"
rsync -a "$root/unity-client/Assets/Settings/" "$project/Assets/Settings/"
cp "$root/tools/asset_pipeline/tests/s4_zi_ling/ZiLingMaterialCheck.cs" "$project/Assets/Editor/"
cp "$body" "$project/Assets/Character/P2Body.glb"
cp "$veil" "$project/Assets/Character/Veil.glb"
cp "$assembled" "$project/Assets/Character/WithVeil.glb"

run_report="$output/unity-material-report.json"
rm -f "$run_report"
unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
    -- -force-metal -job-worker-count 2 -executeMethod ZiLingMaterialCheck.Run -s4VeilOutput "$output"
jq -e --arg body "$body_hash" --arg veil "$veil_hash" --arg assembled "$assembled_hash" '
    .passed and .bodySha256 == $body and .veilSha256 == $veil and .assembledSha256 == $assembled
' "$run_report" >/dev/null
printf '%s\n' "紫灵本地 PBR、独立面纱和合体版 Unity 图形复验通过。$run_report"
