#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
output="${S4_CROWD_OUTPUT:-$root/assets/production/s4_common_kit/crowd}"
project="$output/UnityCheck"
mode="${1:-}"
case "$mode" in
    ''|--motion|--build-player-only|--play-only) ;;
    *) printf '%s\n' '用法：run_s4_crowd_unity_check.sh [--motion|--build-player-only|--play-only]' >&2; exit 2 ;;
esac
app="$output/S4Crowd.app"
prepare_project() {
    mkdir -p "$project/Assets/Editor" "$project/Assets/Pilot" "$project/Assets/Scripts" \
        "$project/Assets/Motions" "$project/Packages" "$project/ProjectSettings"
    cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
    cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
    mkdir -p "$project/Assets/Settings"
    rsync -a "$root/unity-client/Assets/Settings/" "$project/Assets/Settings/"
    cp "$root/unity-client/Assets/Settings.meta" "$project/Assets/Settings.meta"
    cp "$root"/unity-client/ProjectSettings/{GraphicsSettings.asset,QualitySettings.asset} "$project/ProjectSettings/"
    cp "$root/tools/asset_pipeline/tests/s4_crowd/CrowdAvatarCheck.cs" "$project/Assets/Editor/"
    for name in CrowdClothProbe CrowdSlopeGrounding CrowdMotionCheck CrowdPlayerCheck; do
        if [[ -e "$project/Assets/Editor/$name.cs" ]]; then
            mv "$project/Assets/Editor/$name.cs" "$project/Assets/Scripts/$name.cs"
            if [[ -e "$project/Assets/Editor/$name.cs.meta" ]]; then
                mv "$project/Assets/Editor/$name.cs.meta" "$project/Assets/Scripts/$name.cs.meta"
            fi
        fi
        cp "$root/tools/asset_pipeline/tests/s4_crowd/$name.cs" "$project/Assets/Scripts/"
    done
    for name in S0ShoeIk S0Ragdoll S0HitTransition S4CrowdHemClearance; do
        cp "$root/unity-client/Assets/Scripts/$name.cs" "$project/Assets/Scripts/"
    done
    if [[ "$mode" == "--motion" || "$mode" == "--build-player-only" ]]; then
        motion_source="$root/assets/production/s0_benchmarks/unity-input/Motions"
        for motion in walk run jump sword-swing hit-reaction; do
            cp "$motion_source/$motion.fbx" "$project/Assets/Motions/"
        done
    fi
    python3 - "$output" "$project" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

output, project = map(Path, sys.argv[1:])
output = output.resolve()
report_path = output / "crowd-report.json"
if not report_path.is_file():
    report_path = output / "crowd-report-samples.json"
report = json.loads(report_path.read_text(encoding="utf-8"))
samples = [row for row in report["variants"] if row["pose_check"] is not None]
if len(samples) != 5 or len({sample["recipe"]["faction"] for sample in samples}) != 5:
    raise SystemExit("需要从五个门派选出的 Blender 质检样本")
imports = project / "Assets/Pilot"
for row in samples:
    lod = row["levels"][0]
    source = (output / lod["file"]).resolve(strict=True)
    if not source.is_relative_to(output):
        raise SystemExit(f"群演素材目录不符：{source}")
    payload = source.read_bytes()
    if hashlib.sha256(payload).hexdigest() != lod["sha256"]:
        raise SystemExit(f"群演 GLB 与报告指纹不符：{source}")
    destination = imports / f"{row['recipe']['key']}.glb"
    if not destination.exists() or destination.read_bytes() != payload:
        destination.write_bytes(payload)
PY
}
if [[ "$mode" != "--play-only" ]]; then
    prepare_project
fi

if [[ "$mode" == "--build-player-only" ]]; then
    unity run "$project" --timeout 600 --log-file "$output/unity-build.log" --no-tail \
        -- -nographics -executeMethod CrowdAvatarCheck.Run -s4CrowdPlayer "$app"
    printf '已构建群演独立 Player %s\n' "$app"
    exit 0
fi

motion_args=()
report="$output/unity-avatar-check.json"
if [[ "$mode" == "--motion" ]]; then
    motion_args=(-s4CrowdMotion)
    report="$output/unity-motion-check.json"
fi
if [[ "$mode" == "--play-only" ]]; then
    report="$output/unity-player-motion-check.json"
    python3 - "$app/Contents/MacOS/S4Crowd" "$report" <<'PY'
import json
import subprocess
import sys
from pathlib import Path

app, report = (Path(value).resolve() for value in sys.argv[1:])
report.unlink(missing_ok=True)
run = subprocess.run([str(app), "-screen-fullscreen", "0", "-screen-width", "1280", "-screen-height", "720",
                      "-logFile", str(report.with_name("unity-player.log")), "-s4CrowdPlayerReport", str(report)],
                     timeout=180)
if not report.is_file():
    raise SystemExit("群演 Player 未生成实机报告")
result = json.loads(report.read_text(encoding="utf-8"))
if result.get("error"):
    raise SystemExit(result["error"])
if run.returncode and result.get("motionPassed"):
    raise SystemExit(f"群演 Player 异常退出：{run.returncode}")
PY
else
    rm -f "$report"
    unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
        -- -nographics -executeMethod CrowdAvatarCheck.Run -s4CrowdReport "$report" ${motion_args[@]+"${motion_args[@]}"}
fi
python3 - "$report" <<'PY'
import json
import sys
from pathlib import Path

report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
if not report["passed"]:
    raise SystemExit("群演 Humanoid 验收失败")
print(f"Unity {report['unity']} 群演 Humanoid 与肩部、足趾蒙皮：{len(report['rows'])}/5")
if report.get("motionRequested"):
    motions = [row["motion"] for row in report["rows"]]
    clips = [clip for motion in motions for clip in motion["clips"]]
    ground_clips = [clip for clip in clips if clip["clip"] != "sword-swing"]
    print(f"斜坡走跑跳 {sum(clip['passed'] for clip in ground_clips)}/{len(ground_clips)}，"
          f"受击倒地 {sum(motion['fall']['passed'] for motion in motions)}/{len(motions)}，"
          f"宽袍超阈 {sum(motion['clothIssues'] for motion in motions)}/{sum(clip['frames'] for clip in clips)} 帧")
    if not report["motionPassed"]:
        raise SystemExit("群演动作验收仍有未通过项，详见报告")
PY
