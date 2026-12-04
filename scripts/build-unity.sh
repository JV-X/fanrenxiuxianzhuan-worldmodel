#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
platform="${1:?请提供 macOS 或 Windows}"
case "$platform" in
  macOS) unity_target=StandaloneOSX; output_name=WorldModel.app ;;
  Windows) unity_target=StandaloneWindows64; output_name=WorldModel.exe ;;
  *) printf '不支持的平台：%s\n' "$platform" >&2; exit 2 ;;
esac

unity_bin="${WORLDMODEL_UNITY:-unity}"
dest="${WORLDMODEL_BUILD_ROOT:-$root/unity-client/Builds}/$platform"
mkdir -p "$dest"
dest="$(cd -- "$dest" && pwd -P)"
if [[ -e "$dest/$output_name" ]]; then
  printf '构建产物已存在，请先移动：%s\n' "$dest/$output_name" >&2
  exit 2
fi
staging="$(mktemp -d "${TMPDIR:-/tmp}/worldmodel-unity-$platform.XXXXXXXX")"
trap 'rm -rf -- "$staging"' EXIT
cp -R "$root/unity-client/Assets" "$root/unity-client/Packages" "$root/unity-client/ProjectSettings" "$staging/"
cd "$root"
model_args=()
if [[ -n "${WORLDMODEL_NEURAL_WEIGHTS:-}" ]]; then
  model_args=(--neural-weights "$WORLDMODEL_NEURAL_WEIGHTS")
fi
uv run --no-project --python 3.12 python -B -m runtime.package_unity "$platform" "$staging/Assets/StreamingAssets" "${model_args[@]}"
"$unity_bin" --non-interactive build "$staging" --target "$unity_target" \
  --output "$dest/$output_name" --log-file "$dest/build.log" --no-tail
printf '%s\n' "$dest/$output_name"
