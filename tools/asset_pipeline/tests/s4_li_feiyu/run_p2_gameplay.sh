#!/usr/bin/env bash
set -euo pipefail

sources="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$sources" rev-parse --show-toplevel)"
shared="$sources/../s4_yuan_yin"
next="$sources/../s4_next_humanoids"
python_bin="${PYTHON_BIN:-$root/.venv/bin/python}"
rig_name="${S4_LFY_RIG:-rig-p2-whitebox-v1}"
if [[ ! "$rig_name" =~ ^rig-p2-[a-z0-9-]+$ ]]; then
    printf '%s\n' '需要厉飞雨 P2 本地绑定目录名。' >&2
    exit 2
fi
actor=s4_batch1_tiannan/character-boards/li-feiyu
rig="$root/assets/production/$actor/$rig_name"
model="$rig/rigged.glb"
expected="$(jq -er '.output_sha256' "$rig/rig-report.json")"
folder="$rig/gameplay-check"
if [[ "${S4_LFY_DRAPE:-0}" == 1 ]]; then
    folder="$rig/gameplay-check-drape"
fi
check="$folder/UnityCheck"
app="$folder/S4LiFeiyuP2Game.app"
revision=dbfd9117e78af5002d0a69ec4cff81ef69325777
character="li-feiyu-${rig_name#rig-}"

case "${1:-}" in
build)
    test "$(shasum -a 256 "$model" | cut -d ' ' -f 1)" = "$expected"
    mkdir -p "$check"/Assets/{Character,Motions,Editor,Scripts} "$check/Packages" "$check/ProjectSettings"
    git -C "$root" archive "$revision" unity-client/Packages unity-client/ProjectSettings unity-client/Assets/Settings \
        unity-client/Assets/Settings.meta unity-client/Assets/Editor/S0HumanoidPose.cs \
        unity-client/Assets/Scripts/{S4LandmarkHanLiDisplay,S4LandmarkHanLiFeet,S0ShoeIk,S0HitTransition,S0Ragdoll}.cs | \
        tar --strip-components 1 -x -C "$check"
    cp "$root/unity-client/Assets/Scripts/S4CrowdTunicCollision.cs" "$check/Assets/Scripts/"
    cp "$shared/YuanYinGameBuilder.cs" "$check/Assets/Editor/"
    cp "$shared/"{YuanYinGameCheck,YinYueSpiritRobe,YuanYaoSkirt}.cs "$next/RagdollClothContact.cs" "$check/Assets/"
    patch -s -d "$check" -p1 < "$next/next-characters.patch"
    if [[ "${S4_LFY_DRAPE:-0}" == 1 ]]; then
        cp "$sources/LiFeiyuFallDrape.cs" "$check/Assets/"
        patch -s -d "$check" -p1 < "$sources/fall-drape.patch"
    fi
    cp "$model" "$check/Assets/Character/Actor.glb"
    for clip in idle walk run jump sword-swing hit-reaction; do
        cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$clip.fbx" "$check/Assets/Motions/"
    done
    unity run "$check" --timeout "${S4_LFY_BUILD_TIMEOUT:-900}" --log-file "$folder/build.log" --no-tail -- -nographics -job-worker-count 2 \
        -executeMethod YuanYinGameBuilder.Build -s4GameApp "$app" -s4GameCharacter "$character"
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
    open -g -j -n -W -a "$app" --args -force-metal -job-worker-count 2 -screen-fullscreen 0 \
        -screen-width 1280 -screen-height 720 -logFile "$out/player.log" -s4GameOutput "$out" "${@:3}"
    ffmpeg -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$out/frames/%04d.jpg" \
        -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$out/gameplay.mp4"
    "$python_bin" "$sources/summarize_p2_gameplay.py" "$out" "$actor" "$expected" "$character" "$rig_name"
    ;;
*) printf '%s\n' '用法是 run_p2_gameplay.sh build 或 run_p2_gameplay.sh play 回执目录名 [Player 参数]' >&2; exit 2 ;;
esac
