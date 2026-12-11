#!/usr/bin/env bash
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$here" rev-parse --show-toplevel)"
python_bin="${PYTHON_BIN:-$root/.venv/bin/python}"
character="${2:?请提供 ling-yu-ling 或 le-shang-shi}"
case "$character" in
ling-yu-ling) role=s4_batch2_xinghai/character-boards/ling-yu-ling ;;
le-shang-shi) role=s4_batch3_mulan/character-boards/le-shang-shi ;;
*) exit 2 ;;
esac
finished="$root/assets/production/$role/studio-p2-finished-v1"
gameplay="$finished/gameplay-check"
project="$gameplay/UnityCheck"
app="$gameplay/S4SecondaryHumanoid.app"
shared="$here/../s4_next_humanoids"
baselines="$here/../s4_yuan_yin"
support="$here/../s4_mulan_support"
asset="$finished/lod/LOD0.glb"
expected="$(jq -er '.levels.LOD0.sha256' "$finished/rig-report.json")"
test "$(shasum -a 256 "$asset" | cut -d ' ' -f 1)" = "$expected"

case "${1:-}" in
build)
    revision=dbfd9117e78af5002d0a69ec4cff81ef69325777
    mkdir -p "$project"/Assets/{Character,Motions,Editor,Scripts} "$project/Packages" "$project/ProjectSettings"
    git -C "$root" archive "$revision" unity-client/Packages unity-client/ProjectSettings unity-client/Assets/Settings \
        unity-client/Assets/Settings.meta unity-client/Assets/Editor/S0HumanoidPose.cs \
        unity-client/Assets/Scripts/{S4LandmarkHanLiDisplay,S4LandmarkHanLiFeet,S0ShoeIk,S0HitTransition,S0Ragdoll}.cs | \
        tar --strip-components 1 -x -C "$project"
    cp "$root/unity-client/Assets/Scripts/S4CrowdTunicCollision.cs" "$project/Assets/Scripts/"
    cp "$here/SecondaryHumanoidCheck.cs" "$baselines/YuanYinGameBuilder.cs" "$project/Assets/Editor/"
    cp "$baselines/"{YuanYinGameCheck,YinYueSpiritRobe,YuanYaoSkirt}.cs "$project/Assets/"
    cp "$shared/RagdollClothContact.cs" "$support/MulanSupportMotion.cs" "$here/SecondaryBootClearance.cs" "$project/Assets/"
    patch -s -d "$project" -p1 < "$shared/next-characters.patch"
    patch -s -d "$project" -p1 < "$shared/mulan-support.patch"
    "$python_bin" "$support/motion_gameplay.py" patch "$project/Assets/YuanYinGameCheck.cs" \
        "$project/Assets/Scripts/S4CrowdTunicCollision.cs"
    "$python_bin" "$here/stage_motion.py" "$project/Assets/MulanSupportMotion.cs" \
        "$project/Assets/YuanYinGameCheck.cs"
    cp "$asset" "$project/Assets/Character/Actor.glb"
    cp "$finished/lod/"{LOD1,LOD2}.glb "$project/Assets/Character/"
    for clip in idle walk run jump sword-swing hit-reaction; do
        cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$clip.fbx" "$project/Assets/Motions/"
    done
    unity run "$project" --timeout 840 --log-file "$gameplay/unity-import.log" --no-tail -- -nographics -job-worker-count 2 \
        -executeMethod SecondaryHumanoidCheck.Check -secondaryHumanoidReceipt "$gameplay/unity-import.json"
    jq -e --slurpfile report "$finished/rig-report.json" \
        '.passed and all(.levels[]; .sha256 == $report[0].levels[.level].sha256 and
        .triangles == $report[0].levels[.level].triangles)' "$gameplay/unity-import.json"
    unity run "$project" --timeout 840 --log-file "$gameplay/build.log" --no-tail -- -nographics -job-worker-count 2 \
        -executeMethod YuanYinGameBuilder.Build -s4GameApp "$app" -s4GameCharacter "$character"
    ;;
play)
    name="${3:?请提供新回执目录}"
    [[ "$name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] || exit 2
    run="$gameplay/$name"
    mkdir "$run"
    mkdir "$run/frames"
    "$app/Contents/MacOS/S4YuanYinGame" -batchmode -mulanOffscreen -force-metal -job-worker-count 2 \
        -screen-fullscreen 0 -screen-width 1280 -screen-height 720 -logFile "$run/player.log" \
        -s4GameOutput "$run" "${@:4}"
    test -f "$run/gameplay.json"
    ffmpeg -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$run/frames/%04d.jpg" \
        -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$run/gameplay.mp4"
    "$python_bin" "$support/motion_gameplay.py" summarize "$run" "$asset" "$expected" "$character"
    ;;
*) printf '%s\n' '用法为 run.sh build|play 角色 [回执目录] [Player 参数]' >&2; exit 2 ;;
esac
