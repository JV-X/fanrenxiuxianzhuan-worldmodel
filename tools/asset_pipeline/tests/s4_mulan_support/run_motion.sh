#!/usr/bin/env bash
set -euo pipefail

sources="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$sources" rev-parse --show-toplevel)"
main_root="$(git -C "$root" worktree list --porcelain | sed -n '1s/^worktree //p')"
python_bin="${PYTHON_BIN:-$main_root/.venv/bin/python}"
character="${2:?请提供 bi-shen-shi 或 ku-yao}"
shared="$sources/../s4_next_humanoids"
baselines="$sources/../s4_yuan_yin"
config="$shared/characters.json"

case "$character" in bi-shen-shi|ku-yao) ;; *) exit 2 ;; esac
role="$root/assets/production/$(jq -er --arg id "$character" '.[$id].folder' "$config")"
asset="$role/$(jq -er --arg id "$character" '.[$id].source' "$config")"
expected="$(jq -er --arg id "$character" '.[$id].sha256' "$config")"
test "$(shasum -a 256 "$asset" | cut -d ' ' -f 1)" = "$expected"
out="$role/gameplay-check-v4-drape"
project="$out/UnityCheck"
app="$out/S4MulanMotion.app"

case "${1:-}" in
build)
    revision=dbfd9117e78af5002d0a69ec4cff81ef69325777
    mkdir -p "$project"/Assets/{Character,Motions,Editor,Scripts} "$project/Packages" "$project/ProjectSettings"
    git -C "$root" archive "$revision" unity-client/Packages unity-client/ProjectSettings unity-client/Assets/Settings \
        unity-client/Assets/Settings.meta unity-client/Assets/Editor/S0HumanoidPose.cs \
        unity-client/Assets/Scripts/{S4LandmarkHanLiDisplay,S4LandmarkHanLiFeet,S0ShoeIk,S0HitTransition,S0Ragdoll}.cs | \
        tar --strip-components 1 -x -C "$project"
    cp "$root/unity-client/Assets/Scripts/S4CrowdTunicCollision.cs" "$project/Assets/Scripts/"
    cp "$baselines/YuanYinGameBuilder.cs" "$project/Assets/Editor/"
    cp "$baselines/"{YuanYinGameCheck,YinYueSpiritRobe,YuanYaoSkirt}.cs "$project/Assets/"
    cp "$shared/RagdollClothContact.cs" "$sources/MulanSupportMotion.cs" "$project/Assets/"
    patch -s -d "$project" -p1 < "$shared/next-characters.patch"
    patch -s -d "$project" -p1 < "$shared/mulan-support.patch"
    "$python_bin" "$sources/motion_gameplay.py" patch "$project/Assets/YuanYinGameCheck.cs" \
        "$project/Assets/Scripts/S4CrowdTunicCollision.cs"
    cp "$asset" "$project/Assets/Character/Actor.glb"
    for clip in idle walk run jump sword-swing hit-reaction; do
        cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$clip.fbx" "$project/Assets/Motions/"
    done
    unity run "$project" --timeout 420 --log-file "$out/build.log" --no-tail -- -nographics -job-worker-count 2 \
        -executeMethod YuanYinGameBuilder.Build -s4GameApp "$app" -s4GameCharacter "$character"
    ;;
play-offscreen)
    name="${3:?请提供新回执目录}"
    [[ "$name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] || exit 2
    run="$out/$name"
    mkdir "$run"
    mkdir "$run/frames"
    "$app/Contents/MacOS/S4YuanYinGame" -batchmode -mulanOffscreen -force-metal -job-worker-count 2 \
        -screen-fullscreen 0 -screen-width 1280 -screen-height 720 -logFile "$run/player.log" \
        -s4GameOutput "$run" "${@:4}"
    test -f "$run/gameplay.json"
    ffmpeg -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$run/frames/%04d.jpg" \
        -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$run/gameplay.mp4"
    "$python_bin" "$sources/motion_gameplay.py" summarize "$run" "$asset" "$expected" "$character"
    ;;
*) printf '%s\n' '用法为 run_motion.sh build|play-offscreen 角色 [回执目录] [Player 参数]' >&2; exit 2 ;;
esac
