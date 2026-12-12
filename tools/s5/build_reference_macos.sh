#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"
project="${S5_UNITY_PROJECT:-$root/unity-client}"
title="M2修仙参考试玩"
builder="S3.S3SceneBuilder.BuildM2Reference"
destination="$root/assets/builds/s5-reference"
logs="$root/assets/qa/s5/reference-build"
stage_args=()
if [[ $# -eq 2 ]]; then
    title="凡人修仙世界"
    builder="S3.S3SceneBuilder.BuildM2"
    destination="$root/assets/builds/s5-candidate"
    logs="$root/assets/qa/s5/candidate-build"
    stage_args=(--weights "$1" --acceptance "$2")
elif [[ $# -ne 0 ]]; then
    printf '%s\n' '无参数构建参考包。候选包须依次提供权重目录与 S5-4 通过回执。' >&2
    exit 1
fi
uv sync --locked
mkdir -p "$destination" "$logs"
stage="$(mktemp -d "$destination/.build.XXXXXX")"
trap 'rm -rf -- "$stage"' EXIT
app="$stage/$title.app"

unity build "$project" --timeout 900 --log-file "$logs/build.log" --no-tail \
    --target StandaloneOSX --execute-method "$builder" --output "$app" \
    --provenance-path "$logs/provenance.json" --allow-dirty-build
if ! rg -q '^S3_BUILD_PASS ' "$logs/build.log" || rg -n 'Shader error|error CS|BuildFailedException' "$logs/build.log"; then
    printf '%s\n' 'M2 试玩构建未通过。' >&2
    exit 1
fi
uv run --locked python -m tools.s5.stage_reference "$app" ${stage_args[@]+"${stage_args[@]}"}
codesign --force --sign - "$app"
codesign --verify --strict "$app"
ditto -c -k --sequesterRsrc --keepParent "$app" "$stage/$title.zip"

final_app="$destination/$title.app"
if [[ -e "$final_app" ]]; then
    mv "$final_app" "$stage/previous.app"
fi
if ! mv "$app" "$final_app"; then
    if [[ -e "$stage/previous.app" ]]; then
        mv "$stage/previous.app" "$final_app"
    fi
    exit 1
fi
mv -f "$stage/$title.zip" "$destination/$title.zip"
printf '%s\n' "$final_app" "$destination/$title.zip"
