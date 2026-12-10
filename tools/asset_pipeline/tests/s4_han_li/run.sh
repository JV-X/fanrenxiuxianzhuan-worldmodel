#!/usr/bin/env bash
set -euo pipefail

sources="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$sources" rev-parse --show-toplevel)"
formal="$root/assets/production/s4_batch1_tiannan/han-li/formal"
character="${S4_CHARACTER:-han-li}"
model="$formal/lods/LOD0.glb"
expected=01e3e603a68606d9156edcadfc800073e87b9680adc632aa691cc16d2cadb2a0
case "$character" in
han-li) ;;
wang-chan)
    formal="$root/assets/production/s4_batch1_tiannan/character-boards/wang-chan"
    rig="$formal/rig-painted-v3"
    model="$rig/WangChan-rigged-whitebox.glb"
    expected="$(jq -er 'select(.asset_status == "PASS").asset_sha256' "$rig/A-report.json")"
    ;;
*) printf '%s\n' 'S4_CHARACTER 须为 han-li 或 wang-chan。' >&2; exit 2 ;;
esac
folder="$formal/gameplay-check"
check="$folder/UnityCheck"
app="$folder/S4HanLiGameSword.app"
revision=dbfd9117e78af5002d0a69ec4cff81ef69325777

case "${1:-}" in
build)
    mkdir -p "$check"/Assets/{Character,Motions,Editor,Scripts} "$check/Packages" "$check/ProjectSettings"
    git -C "$root" archive "$revision" unity-client/Packages unity-client/ProjectSettings unity-client/Assets/Settings \
        unity-client/Assets/Settings.meta unity-client/Assets/Editor/S0HumanoidPose.cs \
        unity-client/Assets/Scripts/{S4LandmarkHanLiDisplay,S4LandmarkHanLiFeet,S0ShoeIk,S0HitTransition,S0Ragdoll}.cs | \
        tar --strip-components 1 -x -C "$check"
    cp "$root/unity-client/Assets/Scripts/S4CrowdTunicCollision.cs" "$check/Assets/Scripts/"
    cp "$root/unity-client/Assets/Scripts/S4HanLiSwordGrip.cs" "$check/Assets/Scripts/"
    cp "$sources/HanLiGameBuilder.cs" "$check/Assets/Editor/"
    cp "$sources/HanLiGameCheck.cs" "$check/Assets/"
    cp "$sources/WangChanRobeFit.cs" "$check/Assets/"
    cp "$model" "$check/Assets/Character/HanLi.glb"
    if [[ "$character" == han-li ]]; then
        sword="$root/assets/production/s4_common_kit/props/bamboo-cloud-swords-ep087"
        sword_hash="$(shasum -a 256 "$sword/LOD0.glb" | cut -d ' ' -f 1)"
        if [[ "$sword_hash" != "$(jq -er '.lods[0].sha256' "$sword/asset_report.json")" ]]; then
            printf '%s\n' '青竹蜂云剑 LOD0 与道具验收指纹不一致。' >&2
            exit 1
        fi
        cp "$sword/LOD0.glb" "$check/Assets/Character/BambooSword.glb"
    fi
    for clip in idle walk run jump sword-swing hit-reaction; do
        cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$clip.fbx" "$check/Assets/Motions/"
    done
    model_hash="$(shasum -a 256 "$check/Assets/Character/HanLi.glb" | cut -d ' ' -f 1)"
    if [[ "$model_hash" != "$expected" ]]; then
        printf '角色 %s 与本轮验收指纹不一致。\n' "$character" >&2
        exit 1
    fi
    unity run "$check" --timeout 420 --log-file "$folder/build-fitted.log" --no-tail -- -nographics -job-worker-count 2 \
        -executeMethod HanLiGameBuilder.Build -hanLiGameApp "$app" -s4GameCharacter "$character"
    ;;
play)
    name="${2:-}"
    if [[ ! "$name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]]; then
        printf '%s\n' '请填写新的英文回执目录名。' >&2
        exit 2
    fi
    out="$folder/$name"
    mkdir "$out"
    mkdir "$out/frames"
    camera=()
    if [[ "${S4_GAME_FRONT_VIEW:-0}" == 1 ]]; then
        camera=(-s4GameFrontView)
    fi
    "$app/Contents/MacOS/S4HanLiGame" -force-metal -job-worker-count 2 -screen-fullscreen 0 \
        -screen-width 1280 -screen-height 720 -logFile "$out/player.log" -hanLiGameOutput "$out" ${camera[@]+"${camera[@]}"}
    ffmpeg -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$out/frames/%04d.jpg" \
        -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$out/gameplay.mp4"
    "${PYTHON_BIN:-$root/.venv/bin/python}" "$sources/summarize.py" "$out" --require-attack
    ;;
*) printf '%s\n' '用法：run.sh build 或 run.sh play 回执目录名' >&2; exit 2 ;;
esac
