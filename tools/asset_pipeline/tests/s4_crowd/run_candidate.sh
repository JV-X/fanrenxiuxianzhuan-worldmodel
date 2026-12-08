#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"
candidate="${S4_CROWD_CANDIDATE:-$root/assets/production/s4_common_kit/crowd/visual-pilot/detail-v3/rig}"
evidence="${S4_CROWD_CANDIDATE_OUTPUT:-$(dirname "$candidate")/unity-continuous}"
phase="${1:---prepare}"
case "$phase" in
    --prepare|--headless|--build-player|--play-player) ;;
    *) printf '%s\n' '候选阶段为 --prepare、--headless、--build-player 或 --play-player' >&2; exit 2 ;;
esac
if [[ $# -gt 1 ]]; then
    printf '%s\n' '候选模式只接受一个阶段参数' >&2
    exit 2
fi
mkdir -p "$evidence"
evidence="$(cd "$evidence" && pwd)"
candidate="$(cd "$candidate" && pwd)"
project="$evidence/project"
app="$evidence/S4CrowdCandidate.app"
if [[ "$evidence" == "$candidate" || -L "$project" || -L "$app" ]]; then
    printf '%s\n' '候选验收需使用独立输出路径与真实工程目录' >&2
    exit 2
fi
lock="$evidence/.run-lock"
mkdir "$lock" || { printf '%s\n' '已有候选验收正在运行' >&2; exit 2; }
trap 'rmdir "$lock"' EXIT

python3 - "$root" "$candidate" "$evidence" "$phase" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

root, source, output = map(Path, sys.argv[1:4])
phase = sys.argv[4]
project = output / "project"
assets = project / "Assets"
links = {
    root / "unity-client/Packages/manifest.json": project / "Packages/manifest.json",
    root / "unity-client/Packages/packages-lock.json": project / "Packages/packages-lock.json",
}
for name in ("ProjectVersion.txt", "QualitySettings.asset", "GraphicsSettings.asset"):
    links[root / "unity-client/ProjectSettings" / name] = project / "ProjectSettings" / name
for name in ("CrowdClothProbe", "CrowdSlopeGrounding", "CrowdMotionCheck"):
    links[root / f"tools/asset_pipeline/tests/s4_crowd/{name}.cs"] = assets / "Scripts" / f"{name}.cs"
for name in ("S0ShoeIk", "S0Ragdoll", "S0HitTransition", "S4CrowdHemClearance"):
    links[root / f"unity-client/Assets/Scripts/{name}.cs"] = assets / "Scripts" / f"{name}.cs"
links[root / "unity-client/Assets/Editor/S0HumanoidPose.cs"] = assets / "Editor/S0HumanoidPose.cs"
for name in ("CandidateAudit", "CandidateContacts"):
    links[root / f"tools/asset_pipeline/tests/s4_crowd/candidate/{name}.cs"] = assets / "Scripts" / f"{name}.cs"
links[root / "tools/asset_pipeline/tests/s4_crowd/candidate/CandidateBuild.cs"] = assets / "Editor/CandidateBuild.cs"

def digest(payload):
    return sha256(payload).hexdigest()

def write_if_changed(path, payload):
    if not path.resolve().is_relative_to(project.resolve()) or path.is_symlink():
        raise SystemExit(f"候选工程目标路径无效：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.is_file() or path.read_bytes() != payload:
        path.write_bytes(payload)

raw = (source / "rig-handoff.json").read_bytes()
handoff = json.loads(raw)
if [row["lod"] for row in handoff["levels"]] != [0, 1, 2]:
    raise SystemExit("候选交接须按顺序提供三档")
manifest = {"handoffSha256": digest(raw), "levels": [], "motions": []}
payloads = []
for row in handoff["levels"]:
    lod = row["lod"]
    model = source / f"LOD{lod}.glb"
    payload = model.read_bytes()
    fingerprint = digest(payload)
    if fingerprint != row["sha256"] or row["pbr"]["status"] != "PASS":
        raise SystemExit(f"候选指纹或 PBR 交接错误：{model}")
    if type(row["triangles"]) is not int or row["triangles"] < 1:
        raise SystemExit(f"候选三角面数量无效：{model}")
    info = {"asset": f"LOD{lod}", "sourceSha256": fingerprint, "triangles": row["triangles"]}
    manifest["levels"].append(info)
    payloads.append((assets / "Pilot" / model.name, payload))
for name in ("walk", "run", "jump"):
    path = root / f"assets/production/s0_benchmarks/unity-input/Motions/{name}.fbx"
    payload = path.read_bytes()
    manifest["motions"].append({"action": name, "sourceSha256": digest(payload)})
    payloads.append((assets / "Motions" / path.name, payload))
encoded = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
if phase == "--play-player":
    build_manifest = output / "build-inputs.json"
    if not build_manifest.is_file() or build_manifest.read_bytes() != encoded:
        raise SystemExit("独立包输入与候选三档或动作不相符，须先构建当前输入")
    build_record = json.loads((output / "build-player.json").read_bytes())
    app = output / "S4CrowdCandidate.app"
    executable_name = subprocess.check_output(
        ["/usr/libexec/PlistBuddy", "-c", "Print :CFBundleExecutable", str(app / "Contents/Info.plist")],
        text=True,
    ).strip()
    if Path(executable_name).name != executable_name:
        raise SystemExit("独立包可执行文件路径无效")
    exe = app / "Contents/MacOS" / executable_name
    data = app / "Contents/Resources/Data/data.unity3d"
    if not data.is_file():
        data = app / "Contents/Resources/Data/level0"
    if build_record != {"executable": digest(exe.read_bytes()), "data": digest(data.read_bytes())}:
        raise SystemExit("独立包程序或场景数据与构建回执不一致")
else:
    (output / "inputs.json").write_bytes(encoded)
    for path, payload in payloads:
        write_if_changed(path, payload)
    for source_path, destination in links.items():
        write_if_changed(destination, source_path.read_bytes())
    settings = root / "unity-client/Assets/Settings"
    for path in settings.iterdir():
        if path.is_file():
            write_if_changed(assets / "Settings" / path.name, path.read_bytes())
    write_if_changed(assets / "Settings.meta", settings.with_suffix(".meta").read_bytes())
PY

case "$phase" in
    --prepare)
        printf '候选三档及走跑跳的指纹已校验，独立工程 %s\n' "$project"
        exit 0
        ;;
    --headless)
        report="$evidence/headless.json"
        rm -f "$report"
        status=0
        unity run "$project" --timeout 480 --log-file "$evidence/headless.log" --no-tail -- -nographics \
            -executeMethod CrowdCandidateBuild.Headless -s4CandidateInputs "$evidence/inputs.json" \
            -s4CandidateReport "$report" || status=$?
        ;;
    --build-player)
        rm -f "$evidence/build-inputs.json" "$evidence/build-player.json"
        unity run "$project" --timeout 600 --log-file "$evidence/build.log" --no-tail -- -nographics \
            -executeMethod CrowdCandidateBuild.Build -s4CandidateInputs "$evidence/inputs.json" \
            -s4CandidateBuild "$app"
        python3 - "$app" "$evidence" <<'PY'
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys

app, output = map(Path, sys.argv[1:])
name = subprocess.check_output(
    ["/usr/libexec/PlistBuddy", "-c", "Print :CFBundleExecutable", str(app / "Contents/Info.plist")],
    text=True,
).strip()
if Path(name).name != name:
    raise SystemExit("独立包可执行文件路径无效")
exe = app / "Contents/MacOS" / name
data = app / "Contents/Resources/Data/data.unity3d"
if not data.is_file():
    data = app / "Contents/Resources/Data/level0"
def digest(path):
    with path.open("rb") as stream:
        return sha256(stream.read()).hexdigest()
receipt = {"executable": digest(exe), "data": digest(data)}
(output / "build-player.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
shutil.copyfile(output / "inputs.json", output / "build-inputs.json")
PY
        exit 0
        ;;
    --play-player)
        report="$evidence/metal.json"
        rm -f "$report"
        executable="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app/Contents/Info.plist")"
        status=0
        python3 - "$app/Contents/MacOS/$executable" "$report" "$evidence/metal.log" <<'PY' || status=$?
from pathlib import Path
import subprocess
import sys

app, report, log = map(Path, sys.argv[1:])
run = subprocess.run([str(app), "-force-metal", "-screen-fullscreen", "0",
    "-screen-width", "960", "-screen-height", "540", "-s4CandidateReport", str(report),
    "-logFile", str(log)], timeout=240)
raise SystemExit(run.returncode)
PY
        ;;
esac
python3 - "$evidence" "$report" "$phase" "$status" <<'PY'
import json
import math
from pathlib import Path
import sys

evidence, report = map(Path, sys.argv[1:3])
phase, status = sys.argv[3], int(sys.argv[4])
if not report.is_file():
    raise SystemExit(f"未生成候选验收报告，退出码 {status}")
result = json.loads(report.read_bytes())
manifest = json.loads((evidence / ("build-inputs.json" if phase == "--play-player" else "inputs.json")).read_bytes())
if result.get("error") or result.get("handoffSha256") != manifest["handoffSha256"]:
    raise SystemExit(result.get("error") or "实测回执与候选交接不一致")
want_metal = phase == "--play-player"
if result["standalone"] != want_metal or result["graphics"] != ("Metal" if want_metal else "Null"):
    raise SystemExit("实测运行环境不符合当前验收阶段")
if result["motionInputs"] != manifest["motions"]:
    raise SystemExit("走跑跳输入指纹不一致")
rows = result["levels"]
if len(rows) != 3:
    raise SystemExit("缺少候选三档实测")
for row, planned in zip(rows, manifest["levels"], strict=True):
    if any(row[key] != planned[key] for key in ("asset", "sourceSha256", "triangles")):
        raise SystemExit(f"候选模型导入回执不一致：{row['asset']}")
    if [clip["action"] for clip in row["motions"]] != ["walk", "run", "jump"]:
        raise SystemExit(f"缺少走跑跳中的动作：{row['asset']}")
    for motion in row["motions"]:
        if motion["samples"] < 30 or motion["samples"] != motion["contactSamples"]:
            raise SystemExit(f"三角接触采样覆盖不足：{row['asset']} {motion['action']}")
        frames = motion["frames"]
        times = [frame["timeSeconds"] for frame in frames]
        evaluated = [frame["evaluatedSeconds"] for frame in frames]
        if (len(frames) != motion["samples"] or [frame["sample"] for frame in frames] != list(range(len(frames)))
                or any(not math.isfinite(value) for value in times + evaluated)
                or abs(times[0]) > 1e-6 or abs(times[-1] - motion["sourceDuration"]) > 1e-5
                or evaluated[0] != 0 or abs(evaluated[-1] - motion["sourceDuration"]) > 2e-5
                or any(second <= first for series in (times, evaluated) for first, second in zip(series, series[1:]))):
            raise SystemExit(f"采样时刻未覆盖全段或存在重复：{row['asset']} {motion['action']}")
        if want_metal and (motion["visiblePixels"] < 2000 or motion["magentaPixels"] > 14 or not (evidence / motion["screenshot"]).is_file()):
            raise SystemExit(f"Metal 无有效取景：{row['asset']} {motion['action']}")
        print(f"{row['asset']} {motion['action']}：{motion['samples']} 点，衣摆与左右裤腿新增接触帧 {motion['newContactFrames']}，"
              f"下穿 {motion['penetratedFrames']}，悬空 {motion['airborneFrames']}")
if status or not result["passed"]:
    raise SystemExit("候选连续衣摆／坡地门槛有未通过项，详见报告")
PY
