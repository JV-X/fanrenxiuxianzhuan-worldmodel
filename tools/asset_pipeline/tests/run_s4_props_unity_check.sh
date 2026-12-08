#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
props="$root/assets/production/s4_common_kit/props"
output="$props/unity-anchor-check"
case "${1:-}" in
    "") ;;
    --spirit-pouch) output="$props/unity-anchor-check-spirit-pouch"; shift ;;
    *) printf '%s\n' '用法：run_s4_props_unity_check.sh [--spirit-pouch]' >&2; exit 2 ;;
esac
if (( $# != 0 )); then exit 2; fi
project="$output/project"
mkdir -p "$project/Assets/Editor" "$project/Assets/Props" "$project/Packages" "$project/ProjectSettings"
cp "$root"/unity-client/Packages/{manifest.json,packages-lock.json} "$project/Packages/"
cp "$root/unity-client/ProjectSettings/ProjectVersion.txt" "$project/ProjectSettings/"
cp "$root/tools/asset_pipeline/tests/s4_props/PropAnchorCheck.cs" "$project/Assets/Editor/"
cp "$root/unity-client/Assets/Scripts/S4SwordFormation.cs" "$project/Assets/"
cp "$root/unity-client/Assets/Scripts/S4MotherChildBlades.cs" "$project/Assets/"
cp "$root/unity-client/Assets/Scripts/S4OuterSeaTransport.cs" "$project/Assets/"
cp "$root/unity-client/Assets/Scripts/S4IceFlameMotion.cs" "$project/Assets/"
cp "$root/unity-client/Assets/Scripts/S4IceEruption.cs" "$project/Assets/"
cp "$root/unity-client/Assets/Scripts/S4BaneLightning."{cs,shader} "$project/Assets/"
cp "$root/unity-client/Assets/Scripts/S4SpiritPouch.cs" "$project/Assets/"

manifest="$output/inputs.json"
python3 - "$props" "$project" "$manifest" <<'PY'
import hashlib
import json
import math
import sys
from pathlib import Path

props, project, output = map(Path, sys.argv[1:])
assets = {
    "xutian-ice-eruption-ep116": ("CrystalRoot", "BurstOrigin"),
    "outer-sea-transport-dais-ep121": ("ArrivalPoint", "BeamOrigin", "OuterRingPivot", "MiddleRingPivot", "InnerRingPivot"),
    "golden-mother-child-blades-ep011": ("SetPlacement", "MotherGrip", *(f"ChildBlade{i:02}" for i in range(1,9))),
    "huanglong-beam-tower-ep193": ("TowerFoot", "BeamEmitter"),
    "qianyin-array-disc-ep193": ("DiscGrip", "DiscFocus"),
    "ep003-green-vial": ("VialGrip", "VialMouth"),
    "ep016-boxed-ward-disc": ("DiscVfx", "BoxHinge"),
    "bronze-bowl-lamps-ep058": ("LampFlame",),
    "xutian-tripod-ep116": ("TripodGrip", "TripodVfx"),
    "huangling-ding-ep194": ("TripodGrip", "TripodVfx"),
    "wind-thunder-wings-ep132": ("LeftWingPivot", "RightWingPivot", "BackMount", "WingVfx"),
    "bamboo-cloud-swords-ep087": ("SwordGrip", "LightningAnchor", "BladeTip"),
    "inscribed-gold-talisman-ep042": ("TalismanGrip", "TalismanVfx"),
    "mist-trace-formation-flag-ep016": ("FlagGrip", "FlagFoot", "FlagVfx"),
    "high-grade-alchemy-furnace-ep029": ("FurnaceBase", "FurnaceMouth", "LidSeat"),
    "blue-flame-ice-lotus-ep116": ("FlameBase", "FlameCore", "FlameCrown"),
}
if output.parent.name == "unity-anchor-check-spirit-pouch":
    assets["spirit-pouch"] = ("BeltMount", "PouchGrip", "PouchMouth")
models = []
for key, anchors in assets.items():
    folder = (props / key).resolve(strict=True)
    if folder.parent != props:
        raise SystemExit(f"道具来源目录不符：{folder}")
    report = json.loads((folder / "asset_report.json").read_text(encoding="utf-8"))
    if report["asset_id"] != key or len(report["lods"]) != 3:
        raise SystemExit(f"需要三个 Blender 质检档位：{key}")
    for lod, row in enumerate(report["lods"]):
        name = f"LOD{lod}.glb"
        if row["file"] != name or set(row["anchors_gltf_m"]) != set(anchors):
            raise SystemExit(f"道具档位或挂点名称不符：{key}/{name}")
        source = (folder / name).resolve(strict=True)
        if source.parent != folder:
            raise SystemExit(f"道具 GLB 来源目录不符：{source}")
        payload = source.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != row["sha256"]:
            raise SystemExit(f"道具 GLB 与 Blender 检查报告指纹不符：{source}")
        nodes = []
        for anchor in anchors:
            x, y, z = row["anchors_gltf_m"][anchor]
            if not all(math.isfinite(item) for item in (x, y, z)):
                raise SystemExit(f"挂点坐标无效：{source}/{anchor}")
            # glTFast 用反转 X 将 glTF 右手坐标换成 Unity 左手坐标。
            nodes.append({"name": anchor, "position": {"x": -x, "y": y, "z": z}})
        path = f"Assets/Props/{key}/{name}"
        dest = project / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists() or dest.read_bytes() != payload:
            dest.write_bytes(payload)
        models.append({
            "asset": key, "lod": lod, "path": path, "sourceSha256": digest,
            "triangles": row["triangles"], "anchors": nodes,
            "effectAnchor": next((name for name in ("LampFlame", "TripodVfx", "WingVfx", "LightningAnchor",
                                                   "TalismanVfx", "FlagVfx", "FurnaceMouth", "FlameCore",
                                                   "BeamEmitter", "DiscFocus", "BeamOrigin", "BurstOrigin", "PouchMouth")
                                  if name in anchors), ""),
        })
rig = props / "dageng-sword-array-ep159"
rig_report = json.loads((rig / "asset_report.json").read_text(encoding="utf-8"))
rig_path = "Assets/Props/dageng-sword-array-ep159/formation-anchors.glb"
rig_bytes = (rig / "formation-anchors.glb").read_bytes()
if hashlib.sha256(rig_bytes).hexdigest() != rig_report["sha256"]:
    raise SystemExit("大庚剑阵挂点指纹不符")
destination = project / rig_path
destination.parent.mkdir(parents=True, exist_ok=True)
if not destination.exists() or destination.read_bytes() != rig_bytes:
    destination.write_bytes(rig_bytes)
output.write_text(json.dumps({"models": models, "formationRig": {
    "path": rig_path, "sourceSha256": rig_report["sha256"]}}, indent=2) + "\n", encoding="utf-8")
PY

report="$output/unity-prop-anchor-check.json"
rm -f "$report"
unity run "$project" --timeout 360 --log-file "$output/unity-editor.log" --no-tail \
    -- -executeMethod PropAnchorCheck.Run -s4PropManifest "$manifest" -s4PropReport "$report"
python3 - "$manifest" "$report" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

manifest, output = map(Path, sys.argv[1:])
report = json.loads(output.read_text(encoding="utf-8"))
models = json.loads(manifest.read_text(encoding="utf-8"))["models"]
checks = {(row["asset"], row["lod"], row["effectAnchor"]) for row in models if row["effectAnchor"]}
actual = {(row["asset"], row["lod"], row["anchor"]) for row in report["follow"]}
expected_pouch = {row["lod"] for row in models if row["asset"] == "spirit-pouch"}
if (not report["passed"] or actual != checks
        or {row["lod"] for row in report["spiritPouches"] if row["passed"]} != expected_pouch
        or {row["lod"] for row in report["wingPivots"]} != {0, 1, 2}
        or not all(row["instances"] == 72 and row["instancedDraws"] > 0 for row in report["swordFormations"])
        or not all(row["relocatedSwords"] == 72 and row["maximumPlacementErrorM"] < 0.0001
                   for row in report["swordFormations"])
        or {row["lod"] for row in report["swordFormations"]} != {0, 1, 2}
        or {row["lod"] for row in report["furnaceLids"]} != {0, 1, 2}
        or {row["lod"] for row in report["iceFlames"]} != {0, 1, 2}
        or {row["lod"] for row in report["iceEruptions"] if row["stones"] == 14 and row["streaks"] == 20
            and row["minimumOutwardM"] > .3 and row["crystalDriftM"] < .0001
            and row["returnErrorM"] < .0001} != {0, 1, 2}
        or next(row for row in report["iceEruptions"] if row["lod"] == 0)["burstBluePixels"] < 100
        or {row["lod"] for row in report["transportDais"] if row["lightMeshes"] == 2
            and row["minimumRingRotation"] > 10 and row["arrivalDriftM"] < .0001
            and row["returnErrorDegrees"] < .05} != {0, 1, 2}
        or next(row for row in report["transportDais"] if row["lod"] == 0)["beamBluePixels"] < 100
        or {row["lod"] for row in report["motherChildBlades"] if row["movingChildren"] == 8
            and row["movingMeshes"] == 24 and row["returnErrorM"] < 0.0001} != {0, 1, 2}
        or report["lightning"]["goldPixels"] < 100
        or report["manifestSha256"] != hashlib.sha256(manifest.read_bytes()).hexdigest()):
    raise SystemExit("Unity 道具挂点验收未通过或报告输入指纹不符")
print(f"Unity {report['unity']}：{len(report['levels'])}/{len(models)} 档导入，"
      f"{sum(len(row['anchors']) for row in report['levels'])}/"
      f"{sum(len(row['anchors']) for row in models)} 挂点对照，"
      f"{len(report['follow'])}/{len(checks)} 档粒子挂载随实体移动，"
      f"{len(report['wingPivots'])}/3 档风雷翅双翼独立驱动，"
      f"{len(report['swordFormations'])}/3 档各提交 72 柄剑，"
      f"{len(report['furnaceLids'])}/3 档独立开盖，"
      f"{len(report['iceFlames'])}/3 档冰焰核心起伏，"
      f"{len(report['iceEruptions'])}/3 档冰坑飞石爆散，"
      f"{len(report['transportDais'])}/3 档悬环启阵，"
      f"辟邪神雷 {report['lightning']['branches']} 条分叉、{report['lightning']['loops']} 条闭合雷网")
PY
