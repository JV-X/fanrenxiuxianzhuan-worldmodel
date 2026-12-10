#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
character="$root/assets/production/s4_batch3_mulan/character-boards/nan-gong-wan"
candidate="$character/texture/local-pbr-v3-collar"
project="$candidate/UnityCheck"
output="$candidate/unity"
source="$root/unity-client"
mkdir -p "$output" "$project/Assets/Editor" "$project/Assets/Character" "$project/Assets/Settings" "$project/Packages" "$project/ProjectSettings"
for item in Packages ProjectSettings Assets/Settings; do
    rsync -a --exclude PackageManagerSettings.asset "$source/$item/" "$project/$item/"
done
install -m 0644 "$source/Assets/Settings.meta" "$project/Assets/Settings.meta"
install -m 0644 "$root/tools/asset_pipeline/tests/s4_nan_gong_wan/NanGongWanCollarCheck.cs" "$project/Assets/Editor/"
install -m 0644 "$character/texture/local-pbr-v2/material.glb" "$project/Assets/Character/Before.glb"
install -m 0644 "$candidate/material.glb" "$project/Assets/Character/After.glb"
rm -f "$output/unity-collar-report.json"
unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
    -- -force-metal -job-worker-count 2 -executeMethod NanGongWanCollarCheck.Run -s4NanGongWanCollarOutput "$output"
jq -e --slurpfile local "$candidate/collar-report.json" '
    .passed and .beforeSha256 == $local[0].source_sha256 and .afterSha256 == $local[0].candidate_sha256
' "$output/unity-collar-report.json" >/dev/null
