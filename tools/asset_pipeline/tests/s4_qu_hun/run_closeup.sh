#!/usr/bin/env bash
set -euo pipefail

sources="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$sources" rev-parse --show-toplevel)"
character="$root/assets/production/s4_batch2_xinghai/character-boards/qu-hun"
variant="${S4_CHARACTER:-qu-hun-closeup-v6}"
case "$variant" in
qu-hun-closeup-v4|qu-hun-closeup-v5|qu-hun-closeup-v6) ;;
*) printf '%s\n' '未知曲魂近景版本。' >&2; exit 2 ;;
esac
level="${variant##*-}"
project="$character/gameplay-check-closeup-$level/UnityCheck"
output="$character/texture-closeup-$level/unity-closeup"
main_root="$(git -C "$root" worktree list --porcelain | sed -n '1s/^worktree //p')"
python_bin="${PYTHON_BIN:-$main_root/.venv/bin/python}"
expected="$(jq -er --arg id "$variant" '.[$id].sha256' "$sources/../s4_next_humanoids/characters.json")"

case "${1:-}" in
build)
    test "$(shasum -a 256 "$project/Assets/Character/Actor.glb" | cut -d ' ' -f 1)" = "$expected"
    cp "$sources/QuHunCloseUpCheck.cs" "$project/Assets/Editor/"
    cp "$sources/QuHunCloseUpPreview.cs" "$project/Assets/"
    mkdir -p "$output"
    unity run "$project" --timeout 420 --log-file "$output/build.log" --no-tail -- \
        -nographics -job-worker-count 2 -executeMethod QuHunCloseUpCheck.Build -quHunPreview "$output" -s4GameCharacter "$variant"
    jq -e --arg sha "$expected" '.passed and .sourceSha256 == $sha' "$output/unity-closeup-import.json"
    ;;
play)
    name="${2:-}"
    if [[ ! "$name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]]; then
        printf '%s\n' '请填写新的英文回执目录名。' >&2
        exit 2
    fi
    frames="$output/$name"
    mkdir "$frames"
    "$output/S4QuHunCloseUp.app/Contents/MacOS/S4QuHunCloseUp" -force-metal -job-worker-count 2 \
        -screen-fullscreen 0 -screen-width 1280 -screen-height 720 -quHunFrames "$frames" -logFile "$frames/player.log"
    jq -e --arg sha "$expected" '.sourceSha256 == $sha and .graphics == "Metal" and .width == 1280 and .height == 720 and (.views | length == 5)' "$frames/metal-closeup.json"
    "$python_bin" "$sources/review_closeup.py" "$frames" "$character/holdout"
    ;;
*) printf '%s\n' '用法为 run_closeup.sh build 或 run_closeup.sh play 回执目录名' >&2; exit 2 ;;
esac
