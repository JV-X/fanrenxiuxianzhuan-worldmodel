#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
if [[ $# -ne 2 ]]; then
    printf '%s\n' '用法：bash tools/s5/build_windows.sh <权重目录> <S5-4通过回执>' >&2
    exit 1
fi

weights="$1"
acceptance="$2"
project="${S5_UNITY_PROJECT:-$root/assets/qa/s5/full-library-workspace/unity-client}"
version="${S5_VERSION:-v0.1.0}"
exe_name="FanrenWorld.exe"
folder_name="FanrenWorld-${version}-Windows-x64"
zip_name="${folder_name}.zip"
destination="${S5_WINDOWS_OUT:-$root/assets/builds/$version}"
logs="$root/assets/qa/s5/windows-build"

uv sync --locked
mkdir -p "$destination" "$logs"
stage="$(mktemp -d "$destination/.build-win.XXXXXX")"
trap 'rm -rf -- "$stage"' EXIT

app_dir="$stage/$folder_name"
mkdir -p "$app_dir"
exe_path="$app_dir/$exe_name"

unity build "$project" --timeout 1200 --log-file "$logs/build.log" --no-tail \
    --target StandaloneWindows64 --execute-method S3.S3SceneBuilder.BuildM2Windows \
    --output "$exe_path" --provenance-path "$logs/provenance.json" --allow-dirty-build

if ! grep -Eq '^S3_BUILD_PASS ' "$logs/build.log" || grep -En 'Shader error|error CS|BuildFailedException' "$logs/build.log"; then
    printf '%s\n' 'Windows M2 离线包 Unity 构建未通过。' >&2
    exit 1
fi

uv run --locked python -m tools.s5.stage_windows "$app_dir" --weights "$weights" --acceptance "$acceptance"

# 移除 Unity 调试爆破目录以缩小离线包体积（保留主程序、数据与所有运行库）
rm -rf "$app_dir"/*_BurstDebugInformation_DoNotShip "$app_dir"/*_BackUpThisFolder_ButDontShipItWithYourGame

uv run --locked python - "$stage" "$folder_name" "$stage/$zip_name" <<'PY'
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile

stage = Path(sys.argv[1])
root = stage / sys.argv[2]
archive = Path(sys.argv[3])
with ZipFile(archive, "w", compression=ZIP_DEFLATED, compresslevel=6) as zf:
    for path in sorted(root.rglob("*")):
        if path.is_file():
            zf.write(path, path.relative_to(stage).as_posix())
PY

mv -f "$stage/$zip_name" "$destination/$zip_name"
printf '%s\n' "$destination/$zip_name"
