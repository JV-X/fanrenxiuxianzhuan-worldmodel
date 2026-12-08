#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
output="${1:-$root/assets/production/s4_batch1_tiannan/character-boards/wang-chan/rig}"
output="$(cd "$output" && pwd)"
project="$output/UnityCheck"
mkdir -p "$project/Assets/Editor" "$project/Assets/Character" "$project/Assets/Motions" \
    "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
cp "$root/tools/asset_pipeline/tests/s4_wang_chan/WangChanAvatarCheck.cs" "$project/Assets/Editor/"
cp "$root/tools/asset_pipeline/tests/s4_wang_chan/WangChanRealtimePlayer.cs" "$project/Assets/"
cp "$root/unity-client/Assets/Editor/S0HumanoidPose.cs" "$project/Assets/Editor/"
cp "$root/tools/asset_pipeline/s4_wang_chan/WangChanRobePlayback.cs" "$project/Assets/"
cp "$root/unity-client/Assets/Scripts/S4HanLiClothClearance.cs" "$project/Assets/"
cp "$output/WangChan-rigged-whitebox.glb" "$project/Assets/Character/WangChan.glb"
for motion in walk run jump sword-swing; do
    cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$motion.fbx" "$project/Assets/Motions/"
done
extra=()
clip_file=""
source_geometry=""
player_mode=""
shift "$(( $# > 0 ? 1 : 0 ))"
while [[ $# -gt 0 ]]; do
    case "$1" in
    --geometry)
        extra+=(-s4WangChanGeometry "$output/unity-motion-geometry.bin")
        ;;
    --robe-clips)
        clip_file="$(cd "$(dirname "${2:?缺少衣袍位移文件}")" && pwd)/$(basename "$2")"
        extra+=(-s4WangChanRobeClips "$clip_file")
        shift
        ;;
    --robe-source-geometry)
        source_geometry="$(cd "$(dirname "${2:?缺少原始烘焙几何}")" && pwd)/$(basename "$2")"
        extra+=(-s4WangChanRobeSourceGeometry "$source_geometry")
        shift
        ;;
    --midpoints)
        extra+=(-s4WangChanMidpoints)
        ;;
    --realtime-cloth)
        extra+=(-s4WangChanRealtime)
        ;;
    --build-realtime-player|--play-realtime-player)
        player_mode="$1"
        ;;
    *)
        printf '%s\n' '用法：run_s4_wang_chan_unity_check.sh [输出目录] [--geometry] [--robe-clips 位移文件 --robe-source-geometry 原始烘焙几何 | --realtime-cloth] [--midpoints] [--build-realtime-player | --play-realtime-player]' >&2
        exit 2
        ;;
    esac
    shift
done
if [[ -n "$clip_file" && -z "$source_geometry" || -z "$clip_file" && -n "$source_geometry" ]]; then
    printf '%s\n' '王蝉衣袍回放需要同时提供位移包和原始烘焙几何。' >&2
    exit 2
fi
if [[ -n "$player_mode" ]]; then
    app="$output/S4WangChan.app"
    if [[ "$player_mode" == --build-realtime-player ]]; then
        mkdir -p "$project/Assets/Settings"
        rsync -a "$root/unity-client/Assets/Settings/" "$project/Assets/Settings/"
        cp "$root/unity-client/Assets/Settings.meta" "$project/Assets/"
        cp "$root/unity-client/ProjectSettings/"{GraphicsSettings,QualitySettings}.asset "$project/ProjectSettings/"
        unity run "$project" --timeout 450 --log-file "$output/unity-build.log" --no-tail \
            -- -nographics -executeMethod WangChanAvatarCheck.Run -s4WangChanReport "$output/unity-build.json" \
            -s4WangChanPlayer "$app"
    else
        python3 - "$app/Contents/MacOS/S4WangChan" "$output" <<'PY'
import hashlib
import json
from pathlib import Path
import subprocess
import sys

player, output = map(Path, sys.argv[1:])
report = output / "unity-realtime-player.json"
report.unlink(missing_ok=True)
result = subprocess.run([str(player), "-screen-fullscreen", "0", "-screen-width", "1280",
                         "-screen-height", "720", "-logFile", str(output / "unity-player.log"),
                         "-s4WangChanOutput", str(output)], timeout=90)
data = json.loads(report.read_text(encoding="utf-8"))
expected = hashlib.sha256((output / "WangChan-rigged-whitebox.glb").read_bytes()).hexdigest()
if result.returncode or not data["passed"] or data["sourceSha256"] != expected:
    raise SystemExit(f"王蝉实时衣袍独立包验收失败：{report}")
print(f"王蝉实时修正 Player {data['graphicsDevice']}，报告 {report}")
PY
    fi
    exit 0
fi
unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
    -- -nographics -executeMethod WangChanAvatarCheck.Run -s4WangChanReport "$output/unity-check.json" \
    ${extra[@]+"${extra[@]}"}
