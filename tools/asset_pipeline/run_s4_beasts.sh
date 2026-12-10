#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ "${1:-}" == --crow-perch ]]; then
    shift
    exec python3 -B "$root/tools/asset_pipeline/s4_crow_perch/run.py" "$@"
fi
area="$root/assets/production/s4_common_kit"
output="$area/unity-beasts"
mode=both
tiger_armor=0
spider_shape=0
blood_jade=0
feng_xi=0
tiger_finish=
crow_finish=
spider_source="${S4_CAVE_SPIDER_ASSET_DIR:-}"
spider_lod="${S4_CAVE_SPIDER_LOD:-0}"
usage() {
    printf '%s\n' '用法：bash tools/asset_pipeline/run_s4_beasts.sh [--tiger-armor | --tiger-finish 0|1|2] [--crow-finish 0|1|2] [--spider-shape] [--blood-jade] [--feng-xi] [--build-only|--play-only] [--output 本地目录]'
    printf '%s\n' '山鸦栖落验收：bash tools/asset_pipeline/run_s4_beasts.sh --crow-perch --help'
}
while (( $# )); do
    case "$1" in
        --build-only) mode=build; shift ;;
        --play-only) mode=play; shift ;;
        --tiger-armor) tiger_armor=1; shift ;;
        --tiger-finish|--crow-finish)
            if [[ "${2:-}" != 0 && "${2:-}" != 1 && "${2:-}" != 2 ]]; then
                usage >&2
                exit 2
            fi
            if [[ "$1" == --tiger-finish ]]; then tiger_finish="$2"; else crow_finish="$2"; fi
            shift 2 ;;
        --spider-shape) spider_shape=1; shift ;;
        --blood-jade) blood_jade=1; shift ;;
        --feng-xi) feng_xi=1; shift ;;
        --output) (( $# >= 2 )) || { usage >&2; exit 2; }; output="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
if (( tiger_armor )) && [[ -n "$tiger_finish" ]]; then
    printf '%s\n' '虎形甲片版与成品候选只可选择一项' >&2
    exit 2
fi
if [[ "$spider_lod" != 0 && "$spider_lod" != 1 && "$spider_lod" != 2 ]]; then
    printf '%s\n' '赤蛛档位须为 0、1 或 2' >&2
    exit 2
fi
if (( ! spider_shape )) && [[ -n "$spider_source" || "$spider_lod" != 0 ]]; then
    printf '%s\n' '指定赤蛛候选目录或档位须使用 --spider-shape' >&2
    exit 2
fi
output="$(python3 - "$area" "$output" <<'PY'
import sys
from pathlib import Path
area, output = (Path(value).resolve() for value in sys.argv[1:])
if not output.is_relative_to(area) or not output.name.startswith("unity-beasts"):
    raise SystemExit("输出目录须位于 assets/production/s4_common_kit/unity-beasts*")
output.mkdir(parents=True, exist_ok=True)
print(output)
PY
)"
lock="$output/.run-lock"
mkdir "$lock" || { printf '另一验收进程占用 %s\n' "$output" >&2; exit 2; }
trap 'rmdir "$lock"' EXIT

project="$output/project"
app="$output/S4Beasts.app"

verify_finished_candidates() {
    python3 - "$root" "$output" "$tiger_finish" "$crow_finish" "$feng_xi" <<'PY'
import hashlib
import json
from pathlib import Path
import struct
import sys

root, output = (Path(value) for value in sys.argv[1:3])
selection = dict(zip(("tiger-puppet", "mountain-crow"), sys.argv[3:5], strict=True))
folder = root / "assets/production/s4_batch1_tiannan/beasts/finish-candidates"
inputs = json.loads((output / "inputs.json").read_text(encoding="utf-8"))
try:
    for key, number in selection.items():
        entry = next(item for item in inputs["beasts"] if item["id"] == key)
        source = root / entry["source"]
        reported_candidate = source.is_relative_to(folder / key)
        if not number and not reported_candidate:
            continue
        if not number:
            raise ValueError(f"{key} 的独立程序使用成品候选，请显式指定原档位")
        tag = f"LOD{number}"
        expected = folder / key / f"{tag}.glb"
        if source != expected:
            raise ValueError(f"{key} 的构建清单未使用 {tag} 成品候选，请重新构建")
        data = expected.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        gate = json.loads((expected.parent / "gate-a" / f"{tag}-result.json").read_text(encoding="utf-8"))
        if digest != entry["sha256"] or digest != gate["asset_sha256"] or gate["asset_status"] != "PASS":
            raise ValueError(f"{key} {tag} 的实际文件、入场指纹或 Blender 关卡 A 回执不符")
        magic, version, size, length, chunk = struct.unpack_from("<4sIII4s", data)
        if (magic, version, size, chunk) != (b"glTF", 2, len(data), b"JSON") or length > size - 20:
            raise ValueError(f"{key} {tag} 不是有效 GLB")
        glb = json.loads(data[20:20 + length])
        moves = [clip["name"] for clip in glb["animations"]]
        if len(glb["skins"]) != 1 or len(glb["skins"][0]["joints"]) != entry["expectedBones"] or moves != entry["moves"]:
            raise ValueError(f"{key} {tag} 的 GLB 骨骼或动作表与入场清单不符")
    feng = [row for row in inputs["beasts"] if row["id"].startswith("feng-xi-")]
    selected_feng = sys.argv[5] == "1"
    if not selected_feng and feng:
        raise ValueError("风希构建须显式选用 --feng-xi")
    if selected_feng:
        directory = root / "assets/production/s4_batch2_xinghai/beasts/feng-xi-avian-form/local-candidate"
        candidate = json.loads((directory / "candidate-report.json").read_bytes())
        editor = json.loads((directory / "unity-report.json").read_bytes())
        if not editor["passed"] or editor["device"] != "Metal" or len(feng) != 3 or len(editor["levels"]) != 3:
            raise ValueError("风希未完成三档 Metal 编辑器回读")
        for lod, (actual, receipt) in enumerate(zip(feng, editor["levels"], strict=True)):
            name = f"LOD{lod}"
            model = directory / f"{name}.glb"
            digest = hashlib.sha256(model.read_bytes()).hexdigest()
            if (actual["id"] != f"feng-xi-lod{lod}" or actual["source"] != model.relative_to(root).as_posix()
                or actual["sha256"] != digest or candidate["levels"][name]["sha256"] != digest
                or receipt["id"] != name or receipt["sha256"] != digest or not receipt["passed"]):
                raise ValueError(f"风希 {name} 的模型、构建输入或 Metal 回执指纹不符")
except (KeyError, OSError, StopIteration, ValueError, struct.error) as error:
    raise SystemExit(f"妖兽成品候选校验失败：{error}") from None
PY
}

if [[ "$mode" != play ]]; then
    src="$root/unity-client"
    for directory in Packages ProjectSettings Assets/Settings; do
        mkdir -p "$project/$directory"
        rsync -a --exclude PackageManagerSettings.asset "$src/$directory/" "$project/$directory/"
    done
    install -m 0644 "$src/Assets/Settings.meta" "$project/Assets/Settings.meta"
    for directory in Scripts Editor; do
        mkdir -p "$project/Assets/$directory"
        for file in "$src/Assets/$directory"/S4Beast*; do
            [[ ! -f "$file" ]] || install -m 0644 "$file" "$project/Assets/$directory/"
        done
    done
    for file in "$src/Assets/Scripts"/S0MoJiaoMotion.cs{,.meta} "$src/Assets/Scripts"/S0Ragdoll.cs{,.meta}; do
        install -m 0644 "$file" "$project/Assets/Scripts/"
    done
    python3 - "$root" "$output" "$tiger_armor" "$spider_shape" "$blood_jade" "$spider_source" "$spider_lod" "$tiger_finish" "$crow_finish" "$feng_xi" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

root, output = (Path(value) for value in sys.argv[1:3])
tiger_armor = sys.argv[3] == "1"
spider_shape = sys.argv[4] == "1"
blood_jade = sys.argv[5] == "1"
spider_source = sys.argv[6]
spider_lod = sys.argv[7]
finish = dict(zip(("tiger-puppet", "mountain-crow"), sys.argv[8:10], strict=True))
imports = output / "project/Assets/S4BeastsGenerated/Imports"
imports.mkdir(parents=True, exist_ok=True)
beast_dir = root / "assets/production/s4_batch1_tiannan/beasts"
entries = []
keys = ["tiger-puppet", "mountain-crow", "cave-spider"]
if blood_jade:
    keys.append("blood-jade-spider")
for key in keys:
    folder = beast_dir / "armor-candidates" / key if tiger_armor and key == "tiger-puppet" else beast_dir / key
    finish_lod = finish.get(key, "")
    if finish_lod:
        folder = beast_dir / "finish-candidates" / key
    shaped_spider = spider_shape and key == "cave-spider"
    if shaped_spider:
        folder = Path(spider_source).resolve() if spider_source else beast_dir / "shape-candidates" / key
        if not folder.is_relative_to(beast_dir):
            raise SystemExit("赤蛛候选目录须位于天南批 beasts 素材目录")
    if key == "blood-jade-spider":
        folder = root / "assets/production/s4_batch2_xinghai/beasts" / key
    report = json.loads((folder / "rig_prototype_report.json").read_text())
    number = finish_lod or (spider_lod if shaped_spider else "0")
    lod = report["levels"][f"LOD{number}"]
    model = folder / lod["file"]
    bone_data = lod.get("bones_blender_xyz_m", report["bones_blender_xyz_m"])
    feet = [{"chain": [f"{prefix}.{i:02}" for i in range(3)],
             "tipUnity": dict(zip(("x", "y", "z"), (-bone["tail"][0], bone["tail"][2], -bone["tail"][1])))}
            for name, bone in bone_data.items() if name.startswith("Leg") and name.endswith(".02")
            for prefix in (name[:-3],)]
    entries.append((model, {"id": key, "title": report["display_name"], "sha256": lod["sha256"],
                            "expectedBones": len(bone_data), "moves": list(report["animations"]),
                            "moveNames": list(report["animations"].values()), "feet": feet}))
    if shaped_spider:
        aura = json.loads((folder / "spider-aura.unity.json").read_text())
        if aura["model_sha256"] != report["levels"]["LOD0"]["sha256"] or len(aura["anchors"]) != 9:
            raise SystemExit("赤蛛雾焰挂点与模型指纹不符")
        if spider_lod != "0":
            alternate = folder / f"spider-aura-lod{spider_lod}.unity.json"
            aura = json.loads(alternate.read_text())
            if aura["model_sha256"] != lod["sha256"] or len(aura["anchors"]) != 9:
                raise SystemExit("赤蛛当前档的雾焰挂点与模型指纹不符")
        entries[-1][1]["aura"] = aura["anchors"]

dragon_dir = root / "assets/production/s0_benchmarks/unity-mojiao-refined/input"
contract = (dragon_dir / "MoJiao.motion.json").read_bytes()
data = json.loads(contract)
entries.append((dragon_dir / "MoJiao.glb", {"id": "mo-jiao", "title": "墨蛟", "sha256": data["model_sha256"],
                "expectedBones": len(data["chain_bones"]), "moves": [pose["name"] for pose in data["poses"]],
                "moveNames": ["盘身", "抬首甩尾"], "feet": [], "motionSha256": hashlib.sha256(contract).hexdigest()}))
if sys.argv[10] == "1":
    folder = root / "assets/production/s4_batch2_xinghai/beasts/feng-xi-avian-form/local-candidate"
    candidate = json.loads((folder / "candidate-report.json").read_bytes())
    for lod in range(3):
        level = candidate["levels"][f"LOD{lod}"]
        moves = ["wingbeat", "bank"]
        entries.append((folder / level["file"], {"id": f"feng-xi-lod{lod}", "title": f"风希兽态 LOD{lod}",
                        "sha256": level["sha256"], "expectedBones": len(candidate["bones"]),
                        "moves": moves, "moveNames": [candidate["actions"][name] for name in moves], "feet": []}))
for model, entry in entries:
    payload = model.read_bytes()
    if hashlib.sha256(payload).hexdigest() != entry["sha256"]:
        raise SystemExit(f"{entry['id']} 模型指纹与来源清单不符")
    entry["source"] = model.relative_to(root).as_posix()
    (imports / f"{entry['id']}.glb").write_bytes(payload)
(imports / "mo-jiao.motion.json").write_bytes(contract)
payload = json.dumps({"beasts": [entry for _, entry in entries]}, ensure_ascii=False, indent=2).encode() + b"\n"
(output / "inputs.json").write_bytes(payload)
(imports / "inputs.json").write_bytes(payload)
(imports / "inputs-sha.txt").write_text(hashlib.sha256(payload).hexdigest(), encoding="ascii")
PY
    verify_finished_candidates
    editor_graphics=()
    if [[ -n "$tiger_finish" || -n "$crow_finish" ]]; then
        editor_graphics=(-nographics)
    fi
    unity run "$project" --timeout 600 --log-file "$output/unity-editor.log" --no-tail \
        -- "${editor_graphics[@]+${editor_graphics[@]}}" -executeMethod S4BeastLab.Build -s4BeastPlayer "$app"
fi
if [[ "$mode" == build ]]; then
    printf '已构建非人形验收程序 %s\n' "$app"
    exit 0
fi
verify_finished_candidates
python3 - "$app/Contents/MacOS/S4Beasts" "$output" "$blood_jade" "$root" "$spider_source" "$spider_lod" <<'PY'
import hashlib
import json
import subprocess
import sys
from pathlib import Path

app, output = map(Path, sys.argv[1:3])
inputs = (output / "inputs.json").read_bytes()
entries = json.loads(inputs)["beasts"]
expected = [entry["id"] for entry in entries]
root = Path(sys.argv[4])
if sys.argv[5] or sys.argv[6] != "0":
    folder = (Path(sys.argv[5]).resolve() if sys.argv[5]
              else root / "assets/production/s4_batch1_tiannan/beasts/shape-candidates/cave-spider")
    model = folder / f"LOD{sys.argv[6]}.glb"
    spider = next((entry for entry in entries if entry["id"] == "cave-spider"), {})
    if spider.get("source") != model.relative_to(root).as_posix() or spider.get("sha256") != hashlib.sha256(model.read_bytes()).hexdigest():
        raise SystemExit("独立程序的赤蛛来源或档位指纹不符，请重新构建")
if sys.argv[3] == "1" and "blood-jade-spider" not in expected:
    raise SystemExit("独立程序未包含血玉蜘蛛，请重新构建")
report = output / "unity-report.json"
log = output / "unity-player.log"
report.unlink(missing_ok=True)
try:
    result = subprocess.run([str(app), "-screen-fullscreen", "0", "-screen-width", "1280", "-screen-height", "720",
                             "-logFile", str(log), "-s4BeastOutput", str(output)], timeout=230)
except subprocess.TimeoutExpired:
    raise SystemExit(f"非人形实机超时：{log}")
if not report.is_file():
    raise SystemExit(f"Unity 未生成报告：{log}")
verdict = json.loads(report.read_text())
if verdict["inputsSha256"] != hashlib.sha256(inputs).hexdigest():
    raise SystemExit("独立程序与输入指纹不符，请重新构建")
if verdict["status"] == "PASS" and [entry["id"] for entry in verdict["beasts"]] != expected:
    raise SystemExit("实机报告缺少输入清单中的妖兽")
if verdict["status"] == "PASS" and [entry["modelSha256"] for entry in verdict["beasts"]] != [entry["sha256"] for entry in entries]:
    raise SystemExit("实机模型指纹与输入清单不符")
print(f"Unity 非人形验收 {verdict['status']}。{report}")
sys.exit(0 if result.returncode == 0 and verdict["status"] == "PASS" else 1)
PY
