#!/usr/bin/env bash
set -euo pipefail

sources="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$sources" rev-parse --show-toplevel)"
shared="$sources/../s4_yuan_yin"
main_root="$(git -C "$root" worktree list --porcelain | sed -n '1s/^worktree //p')"
python_bin="${PYTHON_BIN:-$main_root/.venv/bin/python}"
actor="s4_batch2_xinghai/character-boards/zi-ling"
rig_name="${S4_ZI_LING_RIG:-rig-local-v3}"
if [[ ! "$rig_name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]]; then
    printf '%s\n' '紫灵候选必须是角色素材目录下的单层目录名。' >&2
    exit 2
fi
rig="$root/assets/production/$actor/$rig_name"
model="$rig/ZiLing-P2-rigged.glb"
expected="$(jq -er '.output_sha256' "$rig/rig-report.json")"
folder="$rig/gameplay-check"
check="$folder/UnityCheck"
app="$folder/S4ZiLingGame.app"
revision=dbfd9117e78af5002d0a69ec4cff81ef69325777

case "${1:-}" in
build)
    test "$(shasum -a 256 "$model" | cut -d ' ' -f 1)" = "$expected"
    mkdir -p "$check"/Assets/{Character,Motions,Editor,Scripts} "$check/Packages" "$check/ProjectSettings"
    git -C "$root" archive "$revision" unity-client/Packages unity-client/ProjectSettings unity-client/Assets/Settings \
        unity-client/Assets/Settings.meta unity-client/Assets/Editor/S0HumanoidPose.cs \
        unity-client/Assets/Scripts/{S4LandmarkHanLiDisplay,S4LandmarkHanLiFeet,S0ShoeIk,S0HitTransition,S0Ragdoll}.cs | \
        tar --strip-components 1 -x -C "$check"
    cp "$root/unity-client/Assets/Scripts/"{S4CrowdTunicCollision,S4ZiLingStreamers}.cs "$check/Assets/Scripts/"
    cp "$shared/YuanYinGameBuilder.cs" "$check/Assets/Editor/"
    cp "$shared/"{YuanYinGameCheck,YinYueSpiritRobe,YuanYaoSkirt}.cs "$check/Assets/"
    cp "$sources/../s4_next_humanoids/RagdollClothContact.cs" "$check/Assets/"
    patch -s -d "$check" -p1 < "$sources/gameplay.patch"
    cp "$model" "$check/Assets/Character/Actor.glb"
    for clip in idle walk run jump sword-swing hit-reaction; do
        cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$clip.fbx" "$check/Assets/Motions/"
    done
    unity run "$check" --timeout 420 --log-file "$folder/build.log" --no-tail -- -nographics -job-worker-count 2 \
        -executeMethod YuanYinGameBuilder.Build -s4GameApp "$app" -s4GameCharacter zi-ling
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
    "$app/Contents/MacOS/S4YuanYinGame" -force-metal -job-worker-count 2 -screen-fullscreen 0 \
        -screen-width 1280 -screen-height 720 -logFile "$out/player.log" -s4GameOutput "$out" "${@:3}"
    ffmpeg -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$out/frames/%04d.jpg" \
        -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$out/gameplay.mp4"
    "$python_bin" "$sources/summarize_gameplay.py" "$out" "$actor" "$expected" "$rig_name"
    ;;
*) printf '%s\n' '用法是 run_gameplay.sh build 或 run_gameplay.sh play 回执目录名 [Player 参数]' >&2; exit 2 ;;
esac
