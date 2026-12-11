#!/usr/bin/env bash
set -euo pipefail

source_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
root="$(git -C "$source_dir" rev-parse --show-toplevel)"
main_root="$(git -C "$root" worktree list --porcelain | sed -n '1s/^worktree //p')"
python_bin="${PYTHON_BIN:-$main_root/.venv/bin/python}"
lod_dir="$(cd "${2:?请提供玄骨三档目录}" && pwd -P)"
appearance="$(dirname "$lod_dir")"
asset="$lod_dir/LOD0.glb"
expected="$(jq -er '.levels.LOD0 | select(.status=="PASS") | .sha256' "$lod_dir/technical-report.json")"
actual="$(shasum -a 256 "$asset" | cut -d ' ' -f 1)"
[[ "$actual" == "$expected" ]] || { printf '%s\n' '玄骨 LOD0 与技术回执指纹不一致。' >&2; exit 1; }
run_folder="${S4_XUAN_GU_GAMEPLAY_DIR:-gameplay-check}"
[[ "$run_folder" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] || exit 2
out="$appearance/$run_folder"
project="$out/UnityCheck"
app="$out/S4XuanGuRobeGame.app"

case "${1:-}" in
    build)
        shared="$source_dir/../s4_next_humanoids"
        bases="$source_dir/../s4_yuan_yin"
        revision=dbfd9117e78af5002d0a69ec4cff81ef69325777
        mkdir -p "$project"/Assets/{Character,Motions,Editor,Scripts}
        git -C "$root" archive "$revision" unity-client/Packages unity-client/ProjectSettings unity-client/Assets/Settings \
            unity-client/Assets/Settings.meta unity-client/Assets/Editor/S0HumanoidPose.cs \
            unity-client/Assets/Scripts/{S4LandmarkHanLiDisplay,S4LandmarkHanLiFeet,S0ShoeIk,S0HitTransition,S0Ragdoll}.cs | \
            tar --strip-components 1 -x -C "$project"
        cp "$root/unity-client/Assets/Scripts/S4CrowdTunicCollision.cs" "$project/Assets/Scripts/"
        cp "$bases/YuanYinGameBuilder.cs" "$project/Assets/Editor/"
        cp "$bases"/{YuanYinGameCheck,YinYueSpiritRobe,YuanYaoSkirt}.cs "$project/Assets/"
        cp "$shared/RagdollClothContact.cs" "$source_dir/XuanGuContinuousRobe.cs" "$project/Assets/"
        patch -s -d "$project" -p1 < "$shared/next-characters.patch"
        "$python_bin" "$source_dir/robe_gameplay.py" patch "$project/Assets/YuanYinGameCheck.cs"
        cp "$asset" "$project/Assets/Character/Actor.glb"
        for clip in idle walk run jump sword-swing hit-reaction; do
            cp "$root/assets/production/s0_benchmarks/unity-input/Motions/$clip.fbx" "$project/Assets/Motions/"
        done
        unity run "$project" --timeout 420 --log-file "$out/build.log" --no-tail -- -nographics -job-worker-count 2 \
            -executeMethod YuanYinGameBuilder.Build -s4GameApp "$app" -s4GameCharacter xuan-gu
        ;;
    play|play-offscreen|summarize)
        run_name="${3:?请提供回执目录名}"
        [[ "$run_name" =~ ^[a-zA-Z0-9][a-zA-Z0-9_-]*$ ]] || exit 2
        run="$out/$run_name"
        if [[ "$1" != summarize ]]; then
            mkdir "$run"
            mkdir "$run/frames"
            if [[ "$1" == play-offscreen ]]; then
                launch=("$app/Contents/MacOS/S4YuanYinGame" -batchmode -xuanGuOffscreen)
            else
                launch=(open -W -n "$app" --args)
            fi
            "${launch[@]}" -force-metal -job-worker-count 2 -screen-fullscreen 0 \
                -screen-width 1280 -screen-height 720 -logFile "$run/player.log" -s4GameOutput "$run" \
                -s4GameRunThighLimitDegrees 34 -s4GameRunKneeLimitDegrees 65 "${@:4}"
            test -f "$run/gameplay.json"
        else
            ffmpeg -y -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$run/frames/%04d.jpg" \
                -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$run/gameplay.mp4"
            S4_CHARACTER=xuan-gu "$python_bin" "$source_dir/robe_gameplay.py" summarize "$run" "$asset" "$expected"
        fi
        ;;
    *)
        printf '%s\n' '用法为 run_robe_gameplay.sh build|play|play-offscreen|summarize 玄骨三档目录 [回执目录名] [Player 参数]' >&2
        exit 2
        ;;
esac
