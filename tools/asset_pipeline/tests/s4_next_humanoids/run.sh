#!/usr/bin/env bash
set -euo pipefail

sources="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$sources" rev-parse --show-toplevel)"
character="${S4_CHARACTER:-ling-xiao-feng}"
shared_sources="$sources/../s4_yuan_yin"
config="$sources/characters.json"
main_root="$(git -C "$root" worktree list --porcelain | sed -n '1s/^worktree //p')"
python_bin="${PYTHON_BIN:-$main_root/.venv/bin/python}"
character_dir="$root/assets/production/$(jq -er --arg id "$character" '.[$id].folder' "$config")"
model="$character_dir/$(jq -er --arg id "$character" '.[$id].source' "$config")"
expected="$(jq -er --arg id "$character" '.[$id].sha256' "$config")"
gameplay="$(jq -er --arg id "$character" '.[$id].gameplay // "gameplay-check"' "$config")"
folder="$character_dir/$gameplay"
check="$folder/UnityCheck"
app="$folder/S4NextHumanoidGame.app"
revision=dbfd9117e78af5002d0a69ec4cff81ef69325777

case "${1:-}" in
build)
    model_hash="$(shasum -a 256 "$model" | cut -d ' ' -f 1)"
    if [[ "$model_hash" != "$expected" ]]; then
        printf '角色 %s 与本轮验收指纹不一致。\n' "$character" >&2
        exit 1
    fi
    mkdir -p "$check"/Assets/{Character,Motions,Editor,Scripts} "$check/Packages" "$check/ProjectSettings"
    git -C "$root" archive "$revision" unity-client/Packages unity-client/ProjectSettings unity-client/Assets/Settings \
        unity-client/Assets/Settings.meta unity-client/Assets/Editor/S0HumanoidPose.cs \
        unity-client/Assets/Scripts/{S4LandmarkHanLiDisplay,S4LandmarkHanLiFeet,S0ShoeIk,S0HitTransition,S0Ragdoll}.cs | \
        tar --strip-components 1 -x -C "$check"
    cp "$root/unity-client/Assets/Scripts/S4CrowdTunicCollision.cs" "$check/Assets/Scripts/"
    cp "$shared_sources/YuanYinGameBuilder.cs" "$check/Assets/Editor/"
    cp "$shared_sources/YuanYinGameCheck.cs" "$sources/RagdollClothContact.cs" "$check/Assets/"
    patch -s -d "$check" -p1 < "$sources/next-characters.patch"
    gameplay_patch="$(jq -er --arg id "$character" '.[$id].gameplay_patch // ""' "$config")"
    if [[ -n "$gameplay_patch" ]]; then
        patch -s -d "$check" -p1 < "$sources/$gameplay_patch"
    fi
    cp "$shared_sources"/{YinYueSpiritRobe,YuanYaoSkirt}.cs "$check/Assets/"
    cp "$model" "$check/Assets/Character/Actor.glb"
    for clip in idle walk run jump sword-swing hit-reaction; do
        cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$clip.fbx" "$check/Assets/Motions/"
    done
    unity run "$check" --timeout 420 --log-file "$folder/build.log" --no-tail -- -nographics -job-worker-count 2 \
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
    "$app/Contents/MacOS/S4YuanYinGame" -force-metal -job-worker-count 2 -screen-fullscreen 0 \
        -screen-width 1280 -screen-height 720 -logFile "$out/player.log" -s4GameOutput "$out" "${@:3}"
    ffmpeg -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$out/frames/%04d.jpg" \
        -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$out/gameplay.mp4"
    if [[ "${S4_ALLOW_FAILED_BASELINE:-0}" == 1 ]]; then
        flags=(--baseline)
    else
        flags=()
    fi
    S4_CHARACTER="$character" "$python_bin" "$sources/summarize.py" "$out" ${flags[@]+"${flags[@]}"}
    ;;
*) printf '%s\n' '用法是 run.sh build 或 run.sh play 回执目录名 [Player 参数]' >&2; exit 2 ;;
esac
