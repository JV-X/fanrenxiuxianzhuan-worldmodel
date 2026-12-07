#!/usr/bin/env bash
set -euo pipefail

usage() {
    printf '%s\n' '用法：' \
        '  bash tools/asset_pipeline/run_unity_lab.sh --baseline [--output 目录]' \
        '  bash tools/asset_pipeline/run_unity_lab.sh --environment [--input 素材目录] [--lod-input Blender验收目录] [--output 目录]' \
        '  bash tools/asset_pipeline/run_unity_lab.sh [--input 素材目录] [--lod-input Blender验收目录] [--han-li S4模型.glb] [--han-li-cloth baseline|fixed|player] [--output 目录]' \
        '默认正式交接目录为 assets/production/s0_benchmarks/unity-input。'
}

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
benchmarks="$root/assets/production/s0_benchmarks"
input="$benchmarks/unity-input"
output=
lod_input=
han_li_override=
han_li_cloth=
mode=candidate

while (( $# > 0 )); do
    case "$1" in
        --baseline) mode=baseline; shift ;;
        --environment) mode=environment; shift ;;
        --input|--lod-input|--output|--han-li|--han-li-cloth)
            if (( $# < 2 )) || [[ "$2" == --* ]]; then
                usage >&2
                exit 2
            fi
            case "$1" in
                --input) input="$2" ;;
                --lod-input) lod_input="$2" ;;
                --han-li) han_li_override="$2" ;;
                --han-li-cloth) han_li_cloth="$2" ;;
                --output) output="$2" ;;
            esac
            shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done

if [[ -n "$han_li_override" && ("$mode" != candidate || ! -f "$han_li_override" || "$han_li_override" != *.glb) ]]; then
    printf '%s\n' '--han-li 需要候选模式和带鞋尖的 GLB 模型。' >&2
    exit 2
fi

if [[ -n "$han_li_cloth" ]] && [[ -z "$han_li_override" || ! "$han_li_cloth" =~ ^(baseline|fixed|player)$ ]]; then
    printf '%s\n' '韩立宽袍验收需要 --han-li 和 baseline、fixed 或 player。' >&2
    exit 2
fi

if [[ -z "$output" ]]; then
    case "$mode" in
        baseline) output="$benchmarks/unity-baseline" ;;
        environment) output="$benchmarks/unity-environment" ;;
        candidate) output="$benchmarks/unity-acceptance" ;;
    esac
fi

project="$root/unity-client"
if command -v lsof >/dev/null && lsof -t "$project/Temp/UnityLockfile" >/dev/null 2>&1; then
    printf '%s\n' '验收场正由另一个 Unity 进程使用，请先在编辑器内保存并关闭验收工程。' >&2
    exit 2
fi
lock="$project/.unity-lab-lock"
if ! mkdir "$lock" 2>/dev/null; then
    printf '%s\n' '另一个验收脚本正在使用同一工程。' >&2
    exit 2
fi
trap 'rmdir "$lock"' EXIT
if ! command -v unity >/dev/null; then
    printf '%s\n' '找不到 Unity CLI。请在 PATH 中配置 unity。' >&2
    exit 2
fi

output="$(python3 - "$root" "$input" "$output" "$mode" "$lod_input" "$han_li_override" "$han_li_cloth" <<'PY'
import hashlib
import json
import shutil
import sys
from pathlib import Path

root, input_dir, output = (Path(value).resolve() for value in sys.argv[1:4])
mode = sys.argv[4]
benchmarks = root / "assets/production/s0_benchmarks"
default_input = benchmarks / "unity-input"
lod_input = Path(sys.argv[5]).resolve() if sys.argv[5] else (
    benchmarks / "qc/scene" if input_dir == default_input else input_dir / "LOD"
)
han_li_override = Path(sys.argv[6]).resolve(strict=True) if sys.argv[6] else None
base_models = root / "assets/phase-one/models"
han_li = root / "assets/han-li/tripo/hd"
baseline = {
    "MoJiao": base_models / "MoJiao-rigged.glb",
    "HanLi": han_li / "HanLi-game.glb",
    "FlyingSword": han_li / "FlyingSword.glb",
    "Pine": base_models / "Pine.glb",
    "RidgeRock": base_models / "RidgeRock.glb",
}
required = ("MoJiao", "HanLi", "FlyingSword", "Pine", "RidgeRock", "StoneSteps")
slots = required + tuple(f"{group}-{index:02}" for group in ("Pine", "RidgeRock") for index in range(1, 6))
generated = root / "unity-client/Assets/S0Generated"
model_dir = generated / "Imports"
motions_dir = generated / "Motions"
lod_dir = generated / "LOD"

if mode != "baseline" and not input_dir.is_dir():
    raise SystemExit(f"找不到正式素材目录 {input_dir}")
for directory in (input_dir, output):
    if directory == generated or generated in directory.parents or directory in generated.parents:
        raise SystemExit("请将验收源文件和报告放在 Unity 临时导入目录之外。")
if input_dir == output:
    raise SystemExit("素材输入和验收报告应使用各自目录。")
if root in output.parents and root / "assets" not in output.parents:
    raise SystemExit("仓库内的报告目录必须在 assets/ 中。")

sources = []
lod_provenance = []
expected_hashes = {}
for slot in slots:
    if mode == "environment" and slot in ("MoJiao", "HanLi", "FlyingSword"):
        continue
    if mode == "baseline":
        source = input_dir / "StoneSteps.glb" if slot == "StoneSteps" else baseline.get(slot)
    elif slot == "HanLi" and han_li_override is not None:
        source = han_li_override
    else:
        candidates = [input_dir / f"{slot}{extension}" for extension in (".glb", ".fbx")]
        candidates = [candidate for candidate in candidates if candidate.is_file()]
        if len(candidates) > 1:
            raise SystemExit(f"{slot} 同时存在 GLB 和 FBX，请仅保留计划使用的版本。")
        source = next(iter(candidates), None)
    if source is not None and source.is_file():
        sources.append((slot, source, model_dir / f"{slot}{source.suffix.lower()}"))
        if mode != "baseline" and slot.startswith(("Pine", "RidgeRock")):
            qc_file = lod_input / slot / "qc_report.json"
            provenance = {"slot": slot, "qcReport": str(qc_file), "status": "MISSING_QC", "levels": []}
            lod_provenance.append(provenance)
            if not qc_file.is_file():
                continue

            try:
                qc = json.loads(qc_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                provenance["status"] = "INVALID_QC"
                continue
            if not isinstance(qc, dict) or not isinstance(qc.get("lods"), dict):
                provenance["status"] = "INVALID_QC"
                continue
            source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
            if qc.get("asset_sha256") != source_hash:
                provenance["status"] = "SOURCE_HASH_MISMATCH"
                continue
            if qc.get("asset_status") != "PASS":
                provenance["status"] = "QC_NOT_PASS"
                continue

            expected_hashes[model_dir / f"{slot}{source.suffix.lower()}"] = source_hash
            bundle = []
            for level in ("LOD0", "LOD1", "LOD2"):
                lod = lod_input / slot / "lods" / f"{level}.glb"
                entry = qc.get("lods", {}).get(level, {})
                if not isinstance(entry, dict):
                    provenance["status"] = "LEVEL_NOT_PASS"
                    break
                expected_triangles = entry.get("triangles")
                expected_hash = entry.get("sha256")
                if not lod.is_file():
                    provenance["status"] = "MISSING_LEVEL"
                    break
                if (entry.get("status") != "PASS" or entry.get("file") != lod.name
                        or type(expected_triangles) is not int or expected_triangles <= 0):
                    provenance["status"] = "LEVEL_NOT_PASS"
                    break
                if hashlib.sha256(lod.read_bytes()).hexdigest() != expected_hash:
                    provenance["status"] = "LEVEL_HASH_MISMATCH"
                    break
                target = lod_dir / slot / lod.name
                expected_hashes[target] = expected_hash
                bundle.append((f"{slot}/{level}", lod, target))
                provenance["levels"].append({
                    "name": level, "expectedTriangles": expected_triangles, "sha256": expected_hash,
                })
            else:
                sources.extend(bundle)
                provenance["status"] = "MATCHED"
    elif slot in baseline and mode == "baseline":
        raise SystemExit(f"缺少旧版冒烟样本 {source}")

if mode != "environment":
    for motion in sorted((input_dir / "Motions").glob("*.fbx")):
        sources.append((motion.stem, motion, motions_dir / motion.name))
if mode == "candidate" and any(slot == "MoJiao" for slot, _, _ in sources):
    motion_contract = input_dir / "MoJiao.motion.json"
    if motion_contract.is_file():
        sources.append(("MoJiao/motion", motion_contract, model_dir / motion_contract.name))

output.mkdir(parents=True, exist_ok=True)
previous_report = output / "unity-report.json"
if previous_report.is_file():
    previous = json.loads(previous_report.read_text(encoding="utf-8"))
    for name in previous.get("screenshots", []):
        path = Path(name)
        if path.name == name and path.suffix == ".png":
            (output / path).unlink(missing_ok=True)
for name in ("unity-report.json", "inputs.json", "unity-editor.log"):
    (output / name).unlink(missing_ok=True)
if sys.argv[7]:
    (output / "han-li-cloth.json").unlink(missing_ok=True)

lod_dir.mkdir(parents=True, exist_ok=True)
for directory in (model_dir, motions_dir, *(lod_dir / slot for slot in slots if slot.startswith(("Pine", "RidgeRock")))):
    directory.mkdir(parents=True, exist_ok=True)
    pending_names = {target.name for _, _, target in sources if target.parent == directory}
    for imported in directory.iterdir():
        managed = imported.suffix.lower() in (".glb", ".fbx") or imported.name == "MoJiao.motion.json"
        if not managed or imported.name in pending_names:
            continue
        imported.unlink()
        imported.with_name(imported.name + ".meta").unlink(missing_ok=True)

manifest = []
for slot, source, target in sources:
    shutil.copyfile(source, target)
    imported_hash = hashlib.sha256(target.read_bytes()).hexdigest()
    if imported_hash != expected_hashes.get(target, imported_hash):
        raise SystemExit(f"复制期间源文件发生变化，请重跑验收：{source}")
    manifest.append({"slot": slot, "file": str(source), "sha256": imported_hash})
(output / "inputs.json").write_text(
    json.dumps({"mode": mode, "sources": manifest, "lodProvenance": lod_provenance}, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
print(output)
PY
)"

unity_args=(-executeMethod S0UnityLab.RunBatch -s0Mode "$mode" -s0Output "$output")
if [[ -n "$han_li_override" ]]; then
    unity_args+=(-s4RequireHanLiToes)
fi
if [[ -n "$han_li_cloth" ]]; then
    unity_args+=(-s4HanLiCloth "$han_li_cloth")
fi
timeout=360
if [[ "$han_li_cloth" == player ]]; then timeout=600; fi
if ! unity run "$project" --timeout "$timeout" --log-file "$output/unity-editor.log" --no-tail \
    -- "${unity_args[@]}"; then
    printf 'Unity 执行失败，日志 %s\n' "$output/unity-editor.log" >&2
    exit 1
fi

python3 - "$output" "$han_li_cloth" <<'PY'
import json
import sys
from pathlib import Path

output = Path(sys.argv[1])
report = output / "unity-report.json"
if not report.is_file():
    raise SystemExit(f"Unity 未生成验收报告。日志 {output / 'unity-editor.log'}")
result = json.loads(report.read_text(encoding="utf-8"))
print(f"Unity 验收报告 {report}")
print(f"执行模式 {result['mode']}，基础自动检查 {result['automatedStatus']}，S0 最终验收 {result['s0Status']}")
if result["automatedStatus"] != "PASS":
    sys.exit(1)
if sys.argv[2]:
    cloth = json.loads((output / "han-li-cloth.json").read_text(encoding="utf-8"))
    frames = sum(action["sampledFrames"] for action in cloth["actions"])
    failures = sum(action["overThresholdFrames"] for action in cloth["actions"])
    print(f"韩立宽袍 {cloth['mode']}：超阈 {failures}/{frames} 帧")
    if cloth["error"] or not cloth["allActionsMeasured"] or (sys.argv[2] != "baseline" and not cloth["passed"]):
        raise SystemExit(cloth["error"] or "韩立宽袍验收未通过")
PY
