#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
uv sync --locked
mkdir -p assets/builds/s3-m1 assets/qa/s3
destination="$root/assets/builds/s3-m1"
logs="$root/assets/qa/s3"
stage="$(mktemp -d "$destination/.build.XXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
app="$stage/M1山海试玩.app"

unity run "$root/unity-client" --timeout 600 --log-file "$logs/build.log" --no-tail -- \
    -executeMethod S3.S3SceneBuilder.FullBuild -s3BuildPath "$app"
if rg -n 'Shader error|error CS|BuildFailedException' "$logs/build.log"; then
    printf '%s\n' '构建日志存在着色器或编译错误。' >&2
    exit 1
fi
uv run --locked python -m tools.s3.stage_runtime "$app"
codesign --force --sign - "$app"
codesign --verify --strict "$app"
ditto -c -k --sequesterRsrc --keepParent "$app" "$stage/M1山海试玩.zip"

if [[ -e "$destination/M1山海试玩.app" ]]; then
    mv "$destination/M1山海试玩.app" "$stage/previous.app"
fi
if ! mv "$app" "$destination/M1山海试玩.app"; then
    if [[ -e "$stage/previous.app" ]]; then
        mv "$stage/previous.app" "$destination/M1山海试玩.app"
    fi
    exit 1
fi
mv -f "$stage/M1山海试玩.zip" "$destination/M1山海试玩.zip"
printf '%s\n' "$destination/M1山海试玩.app" "$destination/M1山海试玩.zip"
