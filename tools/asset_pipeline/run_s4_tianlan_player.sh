#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
sources="$root/tools/asset_pipeline/tests/s4_tianlan"
study="$root/assets/production/s4_batch3_mulan/beasts/tianlan-avatar"
output="$study/tracked-player"
candidate="$study/candidate"
mode=both
usage() {
    printf '%s\n' '用法：bash tools/asset_pipeline/run_s4_tianlan_player.sh [--prepare-only|--build-only|--play-only|--open] [--output 本地目录] [--candidate 本地素材目录]'
}
while (( $# )); do
    case "$1" in
        --prepare-only|--build-only|--play-only|--open)
            [[ "$mode" == both ]] || { usage >&2; exit 2; }
            mode="$1"
            shift
            ;;
        --candidate)
            (( $# >= 2 )) || { usage >&2; exit 2; }
            candidate="$2"
            shift 2
            ;;
        --output)
            (( $# >= 2 )) || { usage >&2; exit 2; }
            output="$2"
            shift 2
            ;;
        -h|--help) usage; exit ;;
        *) usage >&2; exit 2 ;;
    esac
done

output="$(python3 - "$study" "$output" <<'PY'
from pathlib import Path
import sys

study, output = (Path(arg).resolve() for arg in sys.argv[1:])
if output.parent != study or not output.name.startswith("tracked-player"):
    raise SystemExit("输出须位于天澜候选素材目录下，且目录名须以 tracked-player 开头")
output.mkdir(parents=True, exist_ok=True)
print(output)
PY
)"
lock="$output/.run-lock"
mkdir "$lock" || { printf '天澜玩家包正在运行：%s\n' "$output" >&2; exit 2; }
staging=""
cleanup() {
    if [[ -n "$staging" ]]; then rm -rf -- "$staging"; fi
    rmdir "$lock"
}
trap cleanup EXIT

project="$output/project"
package="$output/player"
app="$package/TianlanAvatar.app"
binary="$app/Contents/MacOS/TianlanAvatar"
if [[ "$mode" == --open ]]; then
    test -x "$binary"
    open "$app"
    exit
fi

if [[ "$mode" != --play-only ]]; then
    unity_source="$root/unity-client"
    mkdir -p "$project/Assets/Editor" "$project/Assets/Scripts" "$project/Assets/Tianlan"
    for directory in Packages ProjectSettings Assets/Settings; do
        mkdir -p "$project/$directory"
        rsync -a --exclude PackageManagerSettings.asset "$unity_source/$directory/" "$project/$directory/"
    done
    install -m 0644 "$unity_source/Assets/Settings.meta" "$project/Assets/Settings.meta"
    for name in S0MoJiaoMotion S0Ragdoll S4BeastActor S4BeastAura S4BeastPhysics S4BeastTrial; do
        install -m 0644 "$unity_source/Assets/Scripts/$name.cs" "$project/Assets/Scripts/"
    done
    for name in TianlanFittedColliders TianlanPlayer TianlanPlayerAudit; do
        install -m 0644 "$sources/$name.cs" "$project/Assets/Scripts/"
    done
    install -m 0644 "$unity_source/Assets/Scripts/TianlanPlayerEffects.cs" "$unity_source/Assets/Scripts/TianlanPlayerStage.shader" "$project/Assets/Scripts/"
    install -m 0644 "$sources/TianlanPlayerBuild.cs" "$project/Assets/Editor/"
    python3 "$sources/stage_player.py" "$candidate" "$project"
    if [[ "$mode" == --prepare-only ]]; then
        printf '天澜素材、代码和构建清单已暂存：%s\n' "$project"
        exit
    fi

    staging="$(mktemp -d "$output/.build-XXXXXX")"
    mkdir "$staging/player"
    unity run "$project" --timeout 600 --log-file "$output/unity-build.log" --no-tail \
        -- -executeMethod TianlanPlayerBuild.Build -s4TianlanPlayer "$staging/player/TianlanAvatar.app"
    test -x "$staging/player/TianlanAvatar.app/Contents/MacOS/TianlanAvatar"
    install -m 0644 "$project/Assets/Tianlan/manifest.json" "$staging/player/inputs.json"
    if [[ -d "$package" ]]; then mv "$package" "$staging/previous"; fi
    if ! mv "$staging/player" "$package"; then
        if [[ -d "$staging/previous" ]]; then
            mv "$staging/previous" "$package" || { printf '旧玩家包保存在 %s\n' "$staging/previous" >&2; staging=""; }
        fi
        exit 1
    fi
    if [[ "$mode" == --build-only ]]; then
        printf '已构建独立玩家包：%s\n' "$app"
        exit
    fi
fi

test -x "$binary"
python3 "$sources/run_player_audit.py" "$package" "$output/audit"
