#!/bin/zsh
set -e

project_dir="$(cd -- "$(dirname -- "$0")" && pwd)/godot"
verified_app="$HOME/Library/Caches/worldmodel/godot-4.7.2/Godot.app/Contents/MacOS/Godot"

for engine in "$verified_app" /Applications/Godot.app/Contents/MacOS/Godot "$HOME/Applications/Godot.app/Contents/MacOS/Godot"; do
  if [[ -x "$engine" ]]; then
    exec "$engine" --path "$project_dir" "$@"
  fi
done

if command -v godot >/dev/null; then
  exec godot --path "$project_dir" "$@"
fi

printf '%s\n' '未找到 Godot。请用 Godot 4.7 打开同目录下的 godot/project.godot。' >&2
exit 1
