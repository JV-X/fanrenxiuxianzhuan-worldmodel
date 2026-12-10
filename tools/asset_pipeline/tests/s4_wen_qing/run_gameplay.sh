#!/usr/bin/env bash
set -euo pipefail

source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$source_dir" rev-parse --show-toplevel)"
rig="$root/assets/production/s4_batch2_xinghai/character-boards/twin-saints/source-completed/wen-qing/rig-candidate"
folder="$rig/gameplay-check"
check="$folder/UnityCheck"

select_lod() {
    lod="$1"
    if [[ ! "$lod" =~ ^LOD[012]$ ]]; then
        printf '%s\n' 'LOD 须为 LOD0、LOD1 或 LOD2。' >&2
        exit 2
    fi
    app="$folder/players/$lod/S4WenQingGame.app"
}

case "${1:-}" in
build)
    select_lod "${2:-LOD0}"
    mkdir -p "$check"/Assets/{Editor,Character,Motions,Settings} "$check/Packages" "$check/ProjectSettings"
    mkdir -p "$(dirname "$app")"
    cp "$root/unity-client/Packages/manifest.json" "$root/unity-client/Packages/packages-lock.json" "$check/Packages/"
    cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$root/unity-client/ProjectSettings/GraphicsSettings.asset" \
        "$root/unity-client/ProjectSettings/QualitySettings.asset" "$check/ProjectSettings/"
    rsync -a "$root/unity-client/Assets/Settings/" "$check/Assets/Settings/"
    cp "$root/unity-client/Assets/Settings.meta" "$check/Assets/"
    cp "$root/unity-client/Assets/Editor/S0HumanoidPose.cs" "$source_dir/WenQingGameBuilder.cs" "$check/Assets/Editor/"
    cp "$source_dir/WenQingSkirtLift.cs" "$source_dir/WenQingGameCheck.cs" "$source_dir/WenQingPalmStrike.cs" \
        "$root/unity-client/Assets/Scripts/S0ShoeIk.cs" "$root/unity-client/Assets/Scripts/S0HitTransition.cs" \
        "$root/unity-client/Assets/Scripts/S0Ragdoll.cs" "$root/unity-client/Assets/Scripts/S4CrowdTunicCollision.cs" \
        "$check/Assets/"
    for clip in idle walk run jump sword-swing hit-reaction; do
        cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$clip.fbx" "$check/Assets/Motions/"
    done
    cp "$rig/waist-smooth/lods/$lod.glb" "$check/Assets/Character/WenQing.glb"
    expected="$(jq -er --arg lod "$lod" 'select(.asset_status == "PASS").lods[$lod].sha256' "$rig/waist-smooth/A-rigged.json")"
    actual="$(shasum -a 256 "$check/Assets/Character/WenQing.glb" | cut -d ' ' -f 1)"
    if [[ "$actual" != "$expected" ]]; then
        printf '%s\n' '温青模型与关卡 A 回执指纹不一致。' >&2
        exit 1
    fi
    if [[ "$lod" != LOD0 ]]; then
        cp "$rig/waist-smooth/lods/LOD0.glb" "$check/Assets/Character/PhysicsLOD0.glb"
        physics_expected="$(jq -er '.lods.LOD0.sha256' "$rig/waist-smooth/A-rigged.json")"
        physics_actual="$(shasum -a 256 "$check/Assets/Character/PhysicsLOD0.glb" | cut -d ' ' -f 1)"
        if [[ "$physics_expected" != "$physics_actual" ]]; then
            printf '%s\n' '温青共用物理模型与 LOD0 指纹不一致。' >&2
            exit 1
        fi
    fi
    unity run "$check" --timeout 420 --log-file "$folder/build-review-fixes-$lod.log" --no-tail -- -nographics -job-worker-count 1 \
        -executeMethod WenQingGameBuilder.Build -wenQingApp "$app" -wenQingLOD "$lod"
    ;;
play)
    name="${2:-}"
    select_lod "${3:-LOD0}"
    if [[ ! "$name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]]; then
        printf '%s\n' '请填写新的英文回执目录名。' >&2
        exit 2
    fi
    output="$folder/$name"
    mkdir "$output"
    mkdir "$output/frames"
    "$app/Contents/MacOS/S4WenQingGame" -force-metal -job-worker-count 1 -screen-fullscreen 0 \
        -screen-width 1280 -screen-height 720 -logFile "$output/player.log" -wenQingGameOutput "$output"
    ffmpeg -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$output/frames/%04d.png" \
        -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$output/gameplay.mp4"
    WEN_QING_GAMEPLAY_REPORT="$output/gameplay.json" \
        WEN_QING_GAMEPLAY_LOD="$lod" "${PYTHON_BIN:-$root/.venv/bin/python}" "$source_dir/test_gameplay_contract.py"
    ;;
*)
    printf '%s\n' '用法：run_gameplay.sh build [LOD0] 或 run_gameplay.sh play 新回执目录 [LOD0]' >&2
    exit 2
    ;;
esac
