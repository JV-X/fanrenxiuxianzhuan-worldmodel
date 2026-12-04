#!/usr/bin/env bash
set -euo pipefail

source_video="${1:?请提供第 15 集重制版的本地 MP4 路径}"
root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
output_dir="$root/assets/encounters"
output="$output_dir/mo-jiao-encounter.mp4"

if [[ -e "$output" ]]; then
  printf '过场已存在：%s\n' "$output"
  exit 0
fi

mkdir -p "$output_dir"
temporary="$(mktemp "$output_dir/.mo-jiao-encounter.XXXXXXXX")"
trap 'rm -f -- "$temporary"' EXIT
ffmpeg -hide_banner -loglevel error -nostdin -y -ss 00:04:44 -i "$source_video" -t 26 \
  -map 0:v:0 -map 0:a:0 -vf 'scale=1920:-2' -c:v libx264 -preset fast -crf 19 \
  -pix_fmt yuv420p -c:a aac -b:a 160k -movflags +faststart -f mp4 "$temporary"
ln -- "$temporary" "$output"
printf '%s\n' "$output"
