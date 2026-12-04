#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
source_dir="$root/assets/han-li/tripo/hd"
destination="$root/unity-client/Assets/Resources/LocalModels"
for asset in HanLi-game.glb FlyingSword.glb; do
  if [[ ! -s "$source_dir/$asset" ]]; then
    printf '找不到本地模型：%s\n' "$source_dir/$asset" >&2
    exit 1
  fi
done
mkdir -p "$destination"
cp -- "$source_dir/HanLi-game.glb" "$destination/HanLi.glb"
cp -- "$source_dir/FlyingSword.glb" "$destination/FlyingSword.glb"
printf '已导入韩立和飞剑：%s\n' "$destination"
