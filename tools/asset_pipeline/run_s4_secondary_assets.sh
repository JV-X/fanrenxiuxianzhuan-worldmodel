#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
area="$root/assets/production/s4_common_kit"
output="$area/unity-secondary-assets"
mode=both
while (( $# )); do
    case "$1" in
        --build-only|--play-only) [[ "$mode" == both ]] || exit 2; mode="$1"; shift ;;
        --output) (( $# >= 2 )) || exit 2; output="$2"; shift 2 ;;
        -h|--help)
            printf '%s\n' '用法：bash tools/asset_pipeline/run_s4_secondary_assets.sh [--output 本地目录] [--build-only|--play-only]'
            exit ;;
        *) printf '未知参数：%s\n' "$1" >&2; exit 2 ;;
    esac
done
output="$(python3 - "$area" "$output" <<'PY'
from pathlib import Path
import sys

area, output = (Path(value).resolve() for value in sys.argv[1:])
if output.parent != area or not output.name.startswith("unity-secondary-assets"):
    raise SystemExit("输出须为 assets/production/s4_common_kit 下的 unity-secondary-assets* 目录。")
output.mkdir(parents=True, exist_ok=True)
print(output)
PY
)"
mkdir "$output/.run-lock" || { printf '联合入场正在使用 %s\n' "$output" >&2; exit 2; }
trap 'rmdir "$output/.run-lock"' EXIT

project="$output/project"
app="$output/S4SecondaryAssets.app"
imports="$project/Assets/S4SecondaryGenerated/Imports"
check="$root/tools/asset_pipeline/s4_secondary_assets.py"
python_bin="${PYTHON_BIN:-$root/.venv/bin/python}"
if [[ "$mode" != --play-only ]]; then
    "$python_bin" "$check" prepare "$root" "$imports"
    for directory in Assets Packages ProjectSettings; do
        rsync -a --delete --exclude PackageManagerSettings.asset --exclude /S0Generated --exclude /S0Generated.meta \
            --exclude /S4SecondaryGenerated --exclude /S4SecondaryGenerated.meta \
            "$root/unity-client/$directory/" "$project/$directory/"
    done
    unity run "$project" --timeout 900 --log-file "$output/unity-build.log" --no-tail \
        -- -executeMethod S4LandmarkLab.BuildSecondaryAssets -s4SecondaryPlayer "$app"
    install -m 0644 "$imports/inputs.json" "$output/inputs.json"
fi
if [[ "$mode" == --build-only ]]; then
    printf '已构建 S4 次级成品联合入场程序：%s\n' "$app"
    exit
fi

audit="$output/audit"
mkdir -p "$audit"
rm -f "$audit/unity-report.json"
python3 - "$app" "$audit" <<'PY'
from pathlib import Path
import subprocess
import sys

app, audit = (Path(value) for value in sys.argv[1:])
subprocess.run([str(app / "Contents/MacOS/S4SecondaryAssets"), "-screen-width", "1920", "-screen-height", "1080",
                "-screen-fullscreen", "0", "-force-metal", "-logFile", str(audit / "unity-player.log"),
                "-s4SecondaryOutput", str(audit)], timeout=300, check=True)
PY
"$python_bin" "$check" verify "$output/inputs.json" "$audit"
