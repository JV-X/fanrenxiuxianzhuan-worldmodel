#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
source_dir="$root/assets/han-li/tripo/hd"
destination="$root/unity-client/Assets/Resources/LocalModels"
phase_dir="$root/assets/phase-one/models"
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

if [[ -d "$phase_dir" ]]; then
  for asset in NangongWan.glb Pine.glb RidgeRock.glb MossRock.glb Soil.jpg Grass.jpg Rock.jpg; do
    if [[ -s "$phase_dir/$asset" ]]; then
      cp -- "$phase_dir/$asset" "$destination/"
    fi
  done
  if [[ -s "$phase_dir/Yinyue-rigged.glb" ]]; then
    cp -- "$phase_dir/Yinyue-rigged.glb" "$destination/Yinyue.glb"
  fi
  if [[ -s "$phase_dir/MoJiao-rigged.glb" ]]; then
    cp -- "$phase_dir/MoJiao-rigged.glb" "$destination/MoJiao.glb"
  fi
  printf '已导入可用的第一阶段素材：%s\n' "$phase_dir"
fi
