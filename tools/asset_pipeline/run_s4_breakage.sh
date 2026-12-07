#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
kit="$root/assets/production/s4_common_kit"
rock="$kit/rock-breakage"
pine="$kit/tree-breakage"
shed=
pillar=
output="$kit/unity-breakage"
mode=all
usage() {
    printf '%s\n' '用法：bash tools/asset_pipeline/run_s4_breakage.sh [--rock 目录] [--pine 目录] [--rock-only] [--shed 目录] [--pillar 目录] [--with-buildings] [--build-only|--play-only] [--output 本地目录]'
}
while (( $# )); do
    case "$1" in
        --rock-only) pine=; shift ;;
        --with-buildings) shed="$kit/shed-breakage"; pillar="$kit/pillar-breakage"; shift ;;
        --build-only) mode=build; shift ;;
        --play-only) mode=play; shift ;;
        --rock|--pine|--shed|--pillar|--output)
            if (( $# < 2 )) || [[ "$2" == --* ]]; then usage >&2; exit 2; fi
            case "$1" in
                --rock) rock="$2" ;;
                --pine) pine="$2" ;;
                --shed) shed="$2" ;;
                --pillar) pillar="$2" ;;
                --output) output="$2" ;;
            esac
            shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

output="$(python3 - "$root" "$output" <<'PY'
import sys
from pathlib import Path

root, output = map(Path, sys.argv[1:])
area = (root / "assets/production/s4_common_kit").resolve()
output = output.resolve()
if output.parent != area or not output.name.startswith("unity-"):
    raise SystemExit("Unity 四态验收的输出须在 assets/production/s4_common_kit/unity-* 下")
output.mkdir(parents=True, exist_ok=True)
print(output)
PY
)"
lock="$output/.run-lock"
if ! mkdir "$lock" 2>/dev/null; then
    printf '另一验收进程正在使用 %s\n' "$output" >&2
    exit 2
fi
trap 'rmdir "$lock"' EXIT

app="$output/S4BreakageLab.app"
if [[ "$mode" != play ]]; then
project="$output/project"
mkdir -p "$project/Assets/Scripts" "$project/Assets/Editor"
source_project="$root/unity-client"
for directory in Packages ProjectSettings Assets/Settings; do
    mkdir -p "$project/$directory"
    rsync -a --exclude PackageManagerSettings.asset "$source_project/$directory/" "$project/$directory/"
done
install -m 0644 "$source_project/Assets/Settings.meta" "$project/Assets/Settings.meta"
for path in Editor/S4BreakageLab.cs Scripts/S4BreakageProbe.cs Scripts/S4Breakable.cs \
            Scripts/S4GroundContactProbe.cs Scripts/S4Flame.shader; do
    install -m 0644 "$source_project/Assets/$path" "$project/Assets/$path"
    install -m 0644 "$source_project/Assets/$path.meta" "$project/Assets/$path.meta"
done

python3 - "$project" "$output" "$rock" "$pine" "$shed" "$pillar" <<'PY'
import hashlib
import json
import shutil
import sys
from pathlib import Path

project, output = map(Path, sys.argv[1:3])
imports = project / "Assets/S4Generated/Imports"
sources = []
kind_names = ("rock", "pine", "shed", "pillar")
expected_debris = {"rock": range(4, 7), "pine": (4,), "shed": (9,), "pillar": (4,)}
selected = {kind: Path(source).resolve() for kind, source in zip(kind_names, sys.argv[3:], strict=True) if source}
production = "pine" in selected
for kind, source in selected.items():
    report = json.loads((source / "breakage_report.json").read_text(encoding="utf-8"))
    levels = [report["states"], *(report["lods"][level] for level in ("LOD1", "LOD2"))]
    debris = levels[0]["fractured"]["closed_meshes"]
    whole = 7 if kind == "shed" else 1
    if production or kind in ("shed", "pillar"):
        if report.get("kind") != kind or debris not in expected_debris[kind] or not report.get("collision"):
            raise SystemExit(f"{kind} 缺少本轮破坏模型或低面数碰撞代理：{source}")
    if kind == "shed" and report["collision"]["shell_counts"].get("ShedIntact") != whole:
        raise SystemExit("木棚完好碰撞体必须保留七个独立闭合构件")
    for models in levels:
        if any(models[shape]["closed_meshes"] != count for shape, count in
               (("intact", whole), ("burning", whole), ("fractured", debris), ("burning_fractured", debris))):
            raise SystemExit(f"{kind} 的四态结点数跨 LOD 不一致：{source}")
    for level, states in enumerate(levels):
        for state in ("intact", "burning", "fractured", "burning_fractured"):
            record = states[state]
            glb = (source / record["file"]).resolve(strict=True)
            if not glb.is_relative_to(source):
                raise SystemExit(f"GLB 不在素材目录内：{glb}")
            payload = glb.read_bytes()
            digest = hashlib.sha256(payload).hexdigest()
            if digest != record["sha256"]:
                raise SystemExit(f"GLB 与 Blender 检查报告指纹不符：{glb}")
            target = imports / kind / f"LOD{level}" / f"{state}.glb"
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
                target.write_bytes(payload)
            sources.append({"asset": kind, "state": state, "level": level,
                            "triangles": record["triangles"], "sha256": digest,
                            "source": str(glb)})
    target = imports / kind / "collision.glb"
    collision = report.get("collision")
    if collision:
        glb = (source / collision["file"]).resolve(strict=True)
        if not glb.is_relative_to(source):
            raise SystemExit(f"碰撞 GLB 不在素材目录内：{glb}")
        payload = glb.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != collision["sha256"]:
            raise SystemExit(f"碰撞 GLB 与 Blender 检查报告指纹不符：{glb}")
        if not target.exists() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            target.write_bytes(payload)
        sources.append({"asset": kind, "state": "collision", "sha256": digest, "source": str(glb)})
    else:
        target.unlink(missing_ok=True)
for kind in set(kind_names) - selected.keys():
    shutil.rmtree(imports / kind, ignore_errors=True)
manifest = (json.dumps(sources, ensure_ascii=False, indent=2) + "\n").encode()
(output / "inputs.json").write_bytes(manifest)
(project / "Assets/S4Generated/InputManifest.sha256.txt").write_text(
    hashlib.sha256(manifest).hexdigest() + "\n", encoding="ascii")
PY

unity run "$project" --timeout 450 --log-file "$output/unity-editor.log" --no-tail \
    -- -executeMethod S4BreakageLab.Build -s4Player "$app"

fi
if [[ "$mode" == build ]]; then
    printf 'Unity 验收程序已构建，可用 --play-only 实测：%s\n' "$app"
    exit 0
fi
player="$app/Contents/MacOS/S4BreakageLab"
if [[ ! -x "$player" ]]; then
    printf 'Unity 未生成验收程序 %s\n' "$player" >&2
    exit 1
fi
python3 - "$player" "$output" <<'PY'
import hashlib
import json
import subprocess
import sys
from pathlib import Path

player, output = map(Path, sys.argv[1:])
for name in ("unity-report.json", "unity-player.log"):
    (output / name).unlink(missing_ok=True)
for kind in ("rock", "pine", "shed", "pillar"):
    for image in output.glob(f"{kind}-0*.png"):
        image.unlink()
completed = subprocess.run([str(player), "-logFile", str(output / "unity-player.log"),
                            "-screen-fullscreen", "0", "-screen-width", "1088", "-screen-height", "650",
                            "-s4Output", str(output)], timeout=120)
report = output / "unity-report.json"
if report.is_file():
    result = json.loads(report.read_text(encoding="utf-8"))
    expected = hashlib.sha256((output / "inputs.json").read_bytes()).hexdigest()
    if result.get("inputSha256") != expected:
        raise SystemExit("验收程序的内置输入指纹与当前资料不符，请重新构建")
    print(f"Unity 四态验收 {result['status']}。报告 {report}")
    if completed.returncode == 0 and result["status"] == "PASS":
        sys.exit(0)
raise SystemExit(f"Unity 验收未通过，日志 {output / 'unity-player.log'}")
PY
