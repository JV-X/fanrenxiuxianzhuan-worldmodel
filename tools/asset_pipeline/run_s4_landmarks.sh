#!/usr/bin/env bash
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
python_bin="${PYTHON_BIN:-python3}"
area="$root/assets/production/s4_common_kit"
input="$area/landmark-kit"
output=""
landmarks="$root/assets/production/s4_batch1_tiannan/landmarks"
mode=both
baseline=0
extended=0
ports=0
core=0
sacred_mountain=0
combined=0
crying_soul=0
gold_swarm=0
tianlan_avatar=0
breakage=0
soul_hammer=0
full_hd=0
han_li_display=0
han_li_motion=0
tiannan_transition=0
forbidden_transition=0
star_sea_transition=0
city_gate_transition=0
spirit_pouch=0
nascent_soul=0
han_li_sword_flight=0
huangling_ding=0
xutian=0
luoyun=0
huanglong=0
yan=0
usage() {
    printf '%s\n' '用法：bash tools/asset_pipeline/run_s4_landmarks.sh [--input 群系目录] [--landmarks 天南局部地标目录] [--output 本地目录] [--baseline|--extended|--ports|--core|--sacred-mountain|--combined|--xutian-palace|--luoyun-breakthrough|--huanglong-defense|--yan-fortress] [--crying-soul] [--gold-swarm] [--tianlan-avatar] [--breakage] [--crying-soul-hammer] [--1080p] [--han-li-display] [--han-li-motion] [--han-li-sword-flight] [--tiannan-transition] [--forbidden-transition] [--star-sea-transition] [--city-gate-transition] [--spirit-pouch] [--nascent-soul] [--huangling-ding] [--build-only|--play-only]。啼魂、噬金虫、四态件、1080p、韩立展示选项和地貌过渡均需配合 --combined。锤柄验收需同时启用啼魂和四态件。韩立动作需启用韩立展示，御剑另需韩立动作。灵兽袋需启用韩立展示和啼魂。幼态元婴用于合体或落云宗独立场。黄灵鼎与天澜圣兽可用于合体或黄龙山独立场。黄龙山独立场启用天澜圣兽时自动加入正式韩立及走跑。水门与圣山脚过渡需同时启用星海北岸过渡。'
}
while (( $# )); do
    case "$1" in
        --baseline) baseline=1; shift ;;
        --extended) extended=1; shift ;;
        --ports) extended=1; ports=1; shift ;;
        --core) extended=1; ports=1; core=1; shift ;;
        --sacred-mountain) extended=1; ports=1; core=1; sacred_mountain=1; shift ;;
        --combined) extended=1; ports=1; core=1; sacred_mountain=1; combined=1; shift ;;
        --crying-soul) crying_soul=1; shift ;;
        --gold-swarm) gold_swarm=1; shift ;;
        --tianlan-avatar) tianlan_avatar=1; shift ;;
        --breakage) breakage=1; shift ;;
        --crying-soul-hammer) soul_hammer=1; shift ;;
        --1080p) full_hd=1; shift ;;
        --han-li-display) han_li_display=1; shift ;;
        --han-li-motion) han_li_motion=1; shift ;;
        --han-li-sword-flight) han_li_sword_flight=1; shift ;;
        --huangling-ding) huangling_ding=1; shift ;;
        --tiannan-transition) tiannan_transition=1; shift ;;
        --forbidden-transition) forbidden_transition=1; shift ;;
        --star-sea-transition) star_sea_transition=1; shift ;;
        --city-gate-transition) city_gate_transition=1; shift ;;
        --spirit-pouch) spirit_pouch=1; shift ;;
        --nascent-soul) nascent_soul=1; shift ;;
        --xutian-palace) xutian=1; shift ;;
        --luoyun-breakthrough) luoyun=1; shift ;;
        --huanglong-defense) huanglong=1; shift ;;
        --yan-fortress) yan=1; shift ;;
        --build-only) mode=build; shift ;;
        --play-only) mode=play; shift ;;
        --input|--landmarks|--output)
            if (( $# < 2 )) || [[ "$2" == --* ]]; then usage >&2; exit 2; fi
            case "$1" in
                --input) input="$2" ;;
                --landmarks) landmarks="$2" ;;
                --output) output="$2" ;;
            esac
            shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; exit 2 ;;
    esac
done
single_modes=$((xutian + luoyun + huanglong + yan))
if (( (baseline && extended) || (single_modes && (baseline || extended)) || single_modes > 1 ||
      ((crying_soul || gold_swarm || breakage || full_hd || han_li_display || tiannan_transition || forbidden_transition || star_sea_transition) && !combined) ||
      (city_gate_transition && !star_sea_transition) ||
      (soul_hammer && !(crying_soul && breakage)) ||
      (spirit_pouch && !(han_li_display && crying_soul)) ||
      (nascent_soul && !(combined || luoyun)) ||
      ((huangling_ding || tianlan_avatar) && !(combined || huanglong)) ||
      (han_li_sword_flight && !han_li_motion) ||
      (han_li_motion && !han_li_display) )); then
    usage >&2; exit 2
fi
if [[ -z "$output" ]]; then
    output="$area/unity-landmarks"
    if (( extended )); then output="$output-extended"; fi
    if (( ports )); then output="$output-ports"; fi
    if (( core )); then output="$output-core"; fi
    if (( sacred_mountain )); then output="$output-sacred-mountain"; fi
    if (( combined )); then output="$area/unity-landmarks-combined-transport"; fi
    if (( crying_soul )); then output="$area/unity-landmarks-combined-crying-soul"; fi
    if (( breakage )); then output="$output-breakage"; fi
    if (( soul_hammer )); then output="$output-hammer"; fi
    if (( full_hd )); then output="$output-1080p"; fi
    if (( han_li_display )); then output="$output-han-li"; fi
    if (( han_li_motion )); then output="$output-motion"; fi
    if (( tiannan_transition )); then output="$output-tiannan-transition"; fi
    if (( forbidden_transition )); then output="$output-forbidden-transition"; fi
    if (( star_sea_transition )); then output="$output-star-sea-transition"; fi
    if (( city_gate_transition )); then output="$output-city-gate-transition"; fi
    if (( spirit_pouch )); then output="$output-spirit-pouch"; fi
    if (( gold_swarm )); then output="$output-gold-swarm"; fi
    if (( xutian )); then output="$area/unity-landmarks-xutian-palace"; fi
    if (( luoyun )); then output="$area/unity-landmarks-luoyun-breakthrough"; fi
    if (( huanglong )); then output="$area/unity-landmarks-huanglong-defense"; fi
    if (( yan )); then output="$area/unity-landmarks-yan-fortress"; fi
    if (( nascent_soul )); then output="$output-nascent-soul"; fi
    if (( han_li_sword_flight )); then output="$output-sword-flight"; fi
    if (( huangling_ding )); then output="$output-huangling"; fi
    if (( tianlan_avatar )); then output="$output-tianlan"; fi
fi
output="$("$python_bin" - "$area" "$output" <<'PY'
import sys
from pathlib import Path
area, output = (Path(arg).resolve() for arg in sys.argv[1:])
if not output.is_relative_to(area) or output == area or not output.name.startswith("unity-landmark"):
    raise SystemExit("验收输出须位于 assets/production/s4_common_kit/unity-landmark*")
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

app="$output/S4Landmarks.app"
if [[ "$mode" != play ]]; then
    project="$output/project"
    src="$root/unity-client"
    mkdir -p "$project/Assets/Scripts" "$project/Assets/Editor"
    for directory in Packages ProjectSettings Assets/Settings; do
        mkdir -p "$project/$directory"
        rsync -a --exclude PackageManagerSettings.asset "$src/$directory/" "$project/$directory/"
    done
    install -m 0644 "$src/Assets/Settings.meta" "$project/Assets/Settings.meta"
    for directory in Scripts Editor; do
        for file in "$src/Assets/$directory"/S4Landmark* "$src/Assets/$directory"/S4OuterSeaTransport*; do
            [[ -f "$file" ]] && install -m 0644 "$file" "$project/Assets/$directory/"
        done
    done
    for file in "$src/Assets/Scripts"/S4IceFlameMotion.cs{,.meta} "$src/Assets/Scripts"/S4SpiritPouch.cs{,.meta} \
                "$src/Assets/Scripts"/S4HuanglingDing.cs{,.meta}; do
        install -m 0644 "$file" "$project/Assets/Scripts/"
    done
    for file in "$src/Assets/Editor"/S0HumanoidPose.cs{,.meta}; do
        install -m 0644 "$file" "$project/Assets/Editor/"
    done
    for file in "$src/Assets/Scripts"/S0ShoeIk.cs{,.meta} "$src/Assets/Scripts"/S0SwordFlight.cs{,.meta}; do
        install -m 0644 "$file" "$project/Assets/Scripts/"
    done
    for source in S0MoJiaoMotion.cs S0Ragdoll.cs S4BeastActor.cs S4BeastAura.cs S4BeastPhysics.cs S4BeastTrial.cs \
                  TianlanPlayerEffects.cs TianlanPlayerStage.shader; do
        install -m 0644 "$src/Assets/Scripts/$source" "$src/Assets/Scripts/$source.meta" "$project/Assets/Scripts/"
    done
    for path in Editor/S4BreakageAssembly.cs Scripts/S4BreakageLane.cs Scripts/S4Breakable.cs \
                Scripts/S4GroundContactProbe.cs Scripts/S4Flame.shader; do
        install -m 0644 "$src/Assets/$path" "$project/Assets/$path"
        install -m 0644 "$src/Assets/$path.meta" "$project/Assets/$path.meta"
    done
    "$python_bin" - "$root" "$input" "$output" "$baseline" "$landmarks" "$extended" "$ports" "$core" "$sacred_mountain" "$combined" "$xutian" "$luoyun" "$huanglong" "$yan" "$crying_soul" "$breakage" "$soul_hammer" "$han_li_display" "$han_li_motion" "$tiannan_transition" "$forbidden_transition" "$star_sea_transition" "$spirit_pouch" "$nascent_soul" "$han_li_sword_flight" "$huangling_ding" "$city_gate_transition" "$gold_swarm" "$tianlan_avatar" <<'PY'
import hashlib
import json
import math
import os
import re
import struct
import sys
from pathlib import Path

root, input_dir, output = (Path(arg).resolve() for arg in sys.argv[1:4])
sys.path.insert(0, str(root / "tools/asset_pipeline"))
from s4_breakage_imports import ASSET_DIRS, prepare_breakage
from s4_gold_swarm_landmark import prepare_gold_swarm
from s4_tianlan_landmark import prepare_tianlan_avatar

baseline = sys.argv[4] == "1"
extended = sys.argv[6] == "1"
ports = sys.argv[7] == "1"
core = sys.argv[8] == "1"
sacred_mountain = sys.argv[9] == "1"
combined = sys.argv[10] == "1"
xutian = sys.argv[11] == "1"
luoyun = sys.argv[12] == "1"
huanglong = sys.argv[13] == "1"
yan = sys.argv[14] == "1"
crying_soul = sys.argv[15] == "1"
breakage = sys.argv[16] == "1"
soul_hammer = sys.argv[17] == "1"
tiannan_transition = sys.argv[20] == "1"
forbidden_transition = sys.argv[21] == "1"
star_sea_transition = sys.argv[22] == "1"
spirit_pouch = sys.argv[23] == "1"
nascent_soul = sys.argv[24] == "1"
han_li_sword_flight = sys.argv[25] == "1"
huangling_ding = sys.argv[26] == "1"
city_gate_transition = sys.argv[27] == "1"
gold_swarm = sys.argv[28] == "1"
tianlan_avatar = sys.argv[29] == "1"
huanglong_tianlan = huanglong and tianlan_avatar
han_li_display = sys.argv[18] == "1" or huanglong_tianlan
han_li_motion = sys.argv[19] == "1" or huanglong_tianlan
imports = output / "project/Assets/S4LandmarksGenerated/Imports"
imports.mkdir(parents=True, exist_ok=True)
names = {
    "pine-valley": "天南松桃山谷", "yue-town": "越国城镇古道",
    "forbidden-swamp": "禁地瘴沼溶洞", "ancient-battlefield": "荒原古战场",
    "star-sea": "乱星海群岛深海", "holy-mountain": "圣山修仙巨城地貌",
    "ice-fire-palace": "极寒熔岩古殿", "nether-wastes": "阴冥鬼雾荒域",
}
def append_models(folder, group, expected):
    folder = folder.resolve()
    manifest = folder / "manifest.json"
    if not manifest.is_file():
        raise SystemExit(f"缺少 {group} 素材清单 {manifest}")
    entries = json.loads(manifest.read_text(encoding="utf-8"))[group]
    seen = set()
    for entry in entries:
        key = entry["id"]
        if not re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)*", key) or key in seen:
            raise SystemExit(f"编号重复或格式错误：{key}")
        seen.add(key)
        route = entry.get("route_gltf")
        if not route or len(route) < 2 or any(len(point) != 3 for point in route):
            raise SystemExit(f"{key} 缺少足够的巡游地面航点")
        entry["routeUnity"] = [{"x": -x, "y": y, "z": z} for x, y, z in route]
        flight = entry.get("flight_gltf")
        if flight is not None or key == "celestial-sacred-mountain":
            if not flight or len(flight) < 4 or any(
                len(point) != 3 or not all(isinstance(value, (int, float)) and math.isfinite(value)
                                          for value in point) for point in flight
            ):
                raise SystemExit(f"{key} 缺少有效的飞行航点")
            entry["flightUnity"] = [{"x": -x, "y": y, "z": z} for x, y, z in flight]
        anchor = entry.get("anchor_gltf") or route[len(route) // 2]
        x, y, z = anchor
        entry["anchorUnity"] = {"x": -x, "y": y, "z": z}
        entry["kind"] = "biome" if group == "biomes" else "landmark"
        path = (folder / entry["file"]).resolve(strict=True)
        if path.suffix.lower() != ".glb" or not path.is_relative_to(folder):
            raise SystemExit(f"GLB 路径无效：{path}")
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != entry["sha256"]:
            raise SystemExit(f"GLB 指纹与清单不符：{key}")
        (imports / f"{key}.glb").write_bytes(payload)
    if seen != set(expected):
        raise SystemExit(f"{group} 编号与约定不符：{sorted(seen)}")
    return sorted(entries, key=lambda entry: list(expected).index(entry["id"]))

tiannan = Path(sys.argv[5]).resolve()
xinghai = root / "assets/production/s4_batch2_xinghai/landmarks"
mulan = root / "assets/production/s4_batch3_mulan/landmarks"
if yan or combined:
    fortress = append_models(tiannan / "yan-fortress-route", "landmarks", ("yan-fortress-route",))
if huanglong or combined:
    defense = append_models(mulan / "huanglong-defense", "landmarks", ("huanglong-defense",))
if luoyun or combined:
    cave = append_models(mulan / "luoyun-breakthrough", "landmarks", ("luoyun-breakthrough",))
if xutian or combined:
    palace = append_models(xinghai / "xutian-palace", "landmarks", ("xutian-inner-hall",))
if yan:
    biomes = fortress
    landmark_count = 1
elif huanglong:
    biomes = defense
    landmark_count = 1
elif luoyun:
    biomes = cave
    landmark_count = 1
elif xutian:
    biomes = palace
    landmark_count = 1
elif baseline:
    biomes = [{"id": key, "title": title, "scope": "baseline", "kind": "biome", "evidence": []}
              for key, title in names.items()]
    landmark_count = 0
else:
    biomes = append_models(input_dir, "biomes", names)
    towns = append_models(tiannan, "landmarks", ("yan-clan-fortress", "hundred-herb-garden", "yellow-maple-terrace"))
    biomes += fortress + towns[1:] if combined else towns
    if extended:
        biomes += append_models(xinghai, "landmarks", ("ice-fire-trial", "spirit-abyss"))
        if combined:
            biomes += cave + defense + palace
        else:
            biomes += append_models(mulan, "landmarks", ("luoyun-seclusion-cave", "huanglong-formation"))
    if ports:
        biomes += append_models(root / "assets/production/s4_batch2_xinghai/landmarks/ports", "landmarks",
                                ("coastal-mountain-port", "celestial-city-watergate"))
    if core:
        biomes += append_models(Path(sys.argv[5]).resolve() / "core-region", "landmarks",
                                ("tainan-market", "shenshou-valley", "bloody-forbidden-ring"))
    if sacred_mountain:
        biomes += append_models(root / "assets/production/s4_batch2_xinghai/landmarks/ports/sacred-mountain",
                                "landmarks", ("celestial-sacred-mountain",))
    landmark_count = len(biomes) - len(names)

sources = root / "assets/production/s4_common_kit"
auxiliary = {}
manifest = {"baseline": baseline, "landmarkCount": landmark_count, "biomes": biomes, "auxiliary": auxiliary}
if tiannan_transition:
    source = sources / "landmark-transition-tiannan"
    report = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    asset = "tiannan-pine-yue-edge.glb"
    tile_inputs = {row["id"]: row["sha256"] for row in biomes if row["id"] in ("pine-valley", "yue-town")}
    if (report["asset"] != asset or report["visual_only"] is not True or report["origin_unity_m"] != [0, 0, 0]
            or len(tile_inputs) != 2 or any(report["input_sha256"][key] != value for key, value in tile_inputs.items())):
        raise SystemExit("林缘过渡样板与当前松桃山谷或越国城镇地块不匹配。")
    model = (source / asset).read_bytes()
    sha = hashlib.sha256(model).hexdigest()
    if sha != report["glb_sha256"] or report["route_overlay_samples"] != 0:
        raise SystemExit("林缘过渡样板的指纹或道路保护带校验失败。")
    (imports / asset).write_bytes(model)
    manifest["tiannanTransition"] = {"sha256": sha, "renderers": report["glb_nodes"]}
def load_walking_transition(key, folder, asset, origin_field, tile_ids):
    source = sources / folder
    report = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    tile_inputs = {row["id"]: row["sha256"] for row in biomes if row["id"] in tile_ids}
    model = (source / asset).read_bytes()
    sha = hashlib.sha256(model).hexdigest()
    if (report["asset"] != asset or report["visual_only"] is not True or report[origin_field] != [0, 0, 0]
            or set(tile_inputs) != set(tile_ids)
            or any(report["source_sha256"].get(tile) != value for tile, value in tile_inputs.items())
            or report["sha256"] != sha or report["route_overlay_samples"] != 0 or report["water_overlay_samples"] != 0):
        raise SystemExit(f"{asset} 的地块、指纹或道路及水面保护带校验失败。")
    route = report["walk_unity_m"]
    if len(route) < 4 or any(len(point) != 3 or not all(math.isfinite(v) for v in point) for point in route):
        raise SystemExit(f"{asset} 缺少可走的实机航点。")
    (imports / asset).write_bytes(model)
    manifest[key] = {"sha256": sha, "renderers": report["renderer_count"],
                     "route": [{"x": x, "y": y, "z": z} for x, y, z in route]}
    return report

if forbidden_transition:
    load_walking_transition("forbiddenTransition", "landmark-transition-forbidden", "tiannan-pine-forbidden-edge.glb",
                            "unity_origin_m", ("pine-valley", "forbidden-swamp"))
if star_sea_transition:
    load_walking_transition("starSeaTransition", "landmark-transition-star-sea", "xinghai-star-sea-kuixing-port-edge.glb",
                            "origin_unity_m", ("star-sea", "coastal-mountain-port"))
if city_gate_transition:
    key = "cityGateTransition"
    checked = load_walking_transition(key, "landmark-transition-city-gate", "xinghai-kuixing-watergate-sacred-shore.glb",
                                      "origin_unity_m", ("coastal-mountain-port", "celestial-city-watergate",
                                                         "holy-mountain", "celestial-sacred-mountain"))
    coast = manifest["starSeaTransition"]
    route = manifest[key]["route"]
    port = {"x": 76.0, "y": 0.0, "z": -161.0}
    turn = {"x": 152.0, "y": -0.01, "z": -141.0}
    gate = {"x": 152.0, "y": 0.0, "z": -161.0}
    foot = route[-1]
    if (coast["sha256"] != checked["preceding_transition_sha256"] or coast["route"][-1] != port
            or route[0] != port or route.count(gate) != 1 or len(route) != 12
            or (foot["x"], foot["z"]) != (304.0, -156.5) or abs(foot["y"]) > 0.05):
        raise SystemExit("水门与圣山脚样板的上游星海北岸或三个入口不匹配。")
    junction = route.index(gate)
    if junction != 5 or route[junction - 1] != turn or route[junction + 1] != turn:
        raise SystemExit("水门步行路线需到达入口并沿原北支路返回旧主路。")
    views = checked.get("preview_cameras", {})
    camera_names = ("junction", "gate-walk", "sacred-foot")
    if set(views) != set(camera_names):
        raise SystemExit("水门与圣山脚样板缺少三处同机位验收坐标。")
    camera_checks = []
    for name in camera_names:
        view = views[name]
        eye, target, lens = (view[key] for key in ("eye_unity_m", "look_unity_m", "lens_mm"))
        if (any(len(point) != 3 or not all(math.isfinite(value) for value in point) for point in (eye, target))
                or eye == target or not 10 <= lens <= 100):
            raise SystemExit(f"水门与圣山脚样板机位无效：{name}")
        camera_checks.append({"name": name, "eye": dict(zip("xyz", eye)), "target": dict(zip("xyz", target)),
                              "lensMm": lens})
    manifest[key].update({"route": route[:junction + 1], "routeToSacred": route[junction:],
                          "precedingSha256": coast["sha256"], "views": camera_checks,
                          "scope": "自由视角补全。第064集魁星岛港与第074集天星城水门、圣山脚保留原地标，沿岸陆路为游戏布局。"})
if tianlan_avatar:
    manifest["tianlanAvatar"] = prepare_tianlan_avatar(root, imports)
    auxiliary.update({row["model"]: row["sha256"] for row in manifest["tianlanAvatar"]["levels"]})
if spirit_pouch:
    props = sources / "props"
    pouch = props / "spirit-pouch"
    receipt = json.loads((pouch / "asset_report.json").read_text(encoding="utf-8"))
    unity = json.loads((props / "unity-anchor-check-spirit-pouch/unity-prop-anchor-check.json").read_text(encoding="utf-8"))
    models = [row for row in unity["levels"] if row["asset"] == "spirit-pouch"]
    if (receipt["shape_provenance"] != ["小说补全", "自由视角补全"] or not unity["passed"]
            or len(models) != len(receipt["lods"]) or len(models) != 3
            or {row["lod"] for row in unity["spiritPouches"] if row["passed"]} != {0, 1, 2}):
        raise SystemExit("灵兽袋缺少补全来源、三档或道具园放出验收。")
    manifest["spiritPouch"] = []
    for lod, (row, checked) in enumerate(zip(receipt["lods"], models)):
        name = f"LOD{lod}.glb"
        data = (pouch / name).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if (row["file"] != name or checked["lod"] != lod or sha != row["sha256"]
                or sha != checked["sourceSha256"] or row["triangles"] != checked["triangles"]):
            raise SystemExit(f"灵兽袋 {name} 与 Blender 或 Unity 道具园指纹不一致。")
        model = f"spirit-pouch-LOD{lod}"
        (imports / f"{model}.glb").write_bytes(data)
        manifest["spiritPouch"].append({"model": model, "sha256": sha, "triangles": row["triangles"]})
if breakage:
    manifest["breakage"] = True
    manifest["breakageInputs"] = prepare_breakage(output / "project",
                                                 [sources / name for name in ASSET_DIRS])
if combined:
    manifest["combined"] = True
    if os.environ.get("S4_LANDMARK_CORE_CHARACTERS") == "1":
        from s4_core_landmark_inputs import prepare_core_characters
        manifest["coreCharacters"], manifest["coreMotions"] = prepare_core_characters(root, imports)
        auxiliary.update({row["model"]: row["sha256"] for row in manifest["coreCharacters"]})
    override = os.environ.get("S4_LANDMARK_CROWD_ROOT")
    crowd_root = Path(override).resolve(strict=True) if override else sources / "crowd"
    crowd_handoff = crowd_root / "crowd-report.json"
    if override or (crowd_handoff.is_file() and json.loads(crowd_handoff.read_bytes()).get("mother_inputs")):
        sys.path.insert(0, str(root))
        from tools.asset_pipeline.s4_library_integrity import crowd_landmark_sample
        model, sha, triangles = crowd_landmark_sample(crowd_root)
        payload = model.read_bytes()
        if hashlib.sha256(payload).hexdigest() != sha:
            raise SystemExit("合体群演文件在验收后发生变化。")
        (imports / "huang-feng-crowd.glb").write_bytes(payload)
        manifest["crowdSample"] = {"model": "huang-feng-crowd", "sha256": sha, "triangles": triangles}
        auxiliary["huang_feng_crowd"] = sha
    else:
        (imports / "huang-feng-crowd.glb").unlink(missing_ok=True)
    transport = xinghai / "outer-sea-transport"
    transport_manifest = json.loads((transport / "manifest.json").read_text(encoding="utf-8"))
    asset_id = "outer-sea-transport-hall-ep121"
    if transport_manifest["asset_id"] != asset_id or transport_manifest["file"] != f"{asset_id}.glb":
        raise SystemExit("外海传送厅素材编号与清单不符。")
    dais = sources / "props/outer-sea-transport-dais-ep121"
    lods = transport_manifest["dais_lods"]
    if [entry["file"] for entry in lods] != [f"LOD{i}.glb" for i in range(3)]:
        raise SystemExit("外海传送阵台缺少三档模型。")
    transport_imports = output / "project/Assets/OuterSeaTransportGenerated/Imports"
    transport_imports.mkdir(parents=True, exist_ok=True)
    models = [(transport / transport_manifest["file"], transport_manifest["file"], transport_manifest["sha256"])]
    models += [(dais / entry["file"], "Dais" + entry["file"], entry["sha256"]) for entry in lods]
    for path, filename, expected in models:
        model = path.read_bytes()
        if hashlib.sha256(model).hexdigest() != expected:
            raise SystemExit(f"外海传送厅素材指纹与清单不符：{path}")
        (transport_imports / filename).write_bytes(model)
        auxiliary[filename] = expected
    biomes.append({"id": asset_id, "title": "外海传送厅", "kind": "landmark",
                   "procedural_scope": transport_manifest["procedural_scope"]})
    manifest["landmarkCount"] += 1
if gold_swarm:
    try:
        manifest["goldSwarm"] = prepare_gold_swarm(
            xinghai.parent / "beasts/gold-insect-swarm", imports)
    except (OSError, ValueError, KeyError) as error:
        raise SystemExit(f"噬金虫原始输入未通过：{error}") from error
if crying_soul:
    soul = root / "assets/production/s4_batch2_xinghai/beasts/crying-soul-beast/combat-v1"
    combat = json.loads((soul / "beast-report.json").read_text(encoding="utf-8"))
    levels = []
    for level in range(3):
        name = f"LOD{level}"
        model = (soul / f"{name}.glb").read_bytes()
        expected = combat["levels"][name]
        sha = hashlib.sha256(model).hexdigest()
        if sha != expected["sha256"]:
            raise SystemExit(f"啼魂 {name} 模型与参战回执指纹不符。")
        json_size, chunk_type = struct.unpack_from("<I4s", model, 12)
        if model[:4] != b"glTF" or chunk_type != b"JSON":
            raise SystemExit(f"啼魂 {name} 无有效 GLB 索引。")
        asset = json.loads(model[20:20 + json_size])
        clips = {row["name"] for row in asset["animations"]}
        if clips != {"look-and-guard", "tail-sweep", "air-dive-land"}:
            raise SystemExit(f"啼魂 {name} 的三段动作不齐。")
        destination = f"crying-soul-{name}"
        (imports / f"{destination}.glb").write_bytes(model)
        levels.append({"lod": level, "model": destination, "sha256": sha,
                       "triangles": expected["triangles"], "bones": len(expected["bones_blender_xyz_m"])})
    manifest["cryingSoul"] = levels
    manifest["cryingSoulAutoLod"] = True
    if soul_hammer:
        manifest["cryingSoulHammer"] = True
if yan:
    manifest["yanFortress"] = True
if luoyun or combined or han_li_display:
    if luoyun:
        manifest["luoyunBreakthrough"] = True
    source = root / "assets/production/s4_batch1_tiannan/han-li/formal"
    report = json.loads((source / "A-report.json").read_text(encoding="utf-8"))
    expected = report["lods"]["LOD0"]["sha256"]
    model = (source / "lods/LOD0.glb").read_bytes()
    if hashlib.sha256(model).hexdigest() != expected:
        raise SystemExit("正式韩立复用资产的指纹与清单不符。")
    (imports / "luoyun-hanli.glb").write_bytes(model)
    auxiliary["luoyun-hanli"] = expected
    if nascent_soul:
        source_soul = mulan / "luoyun-breakthrough/production-nascent-soul"
        file = "luoyun-nascent-soul.glb"
        data = (source_soul / file).read_bytes()
        qc = json.loads((source_soul / "verification.json").read_text(encoding="utf-8"))
        summary = qc["模型"][file]
        cave = next(row for row in biomes if row["id"] == "luoyun-breakthrough")
        sha = hashlib.sha256(data).hexdigest()
        if (sha != summary["sha256"] or qc["未改沿用素材指纹"]["洞府地块"] != cave["sha256"]
                or qc["未改沿用素材指纹"]["旧韩立LOD0"] != expected
                or qc["独立留验帧"] != 3 or len(summary["形态键网格"]) != 3):
            raise SystemExit("小元婴、原成人静坐模型或洞府版本与留验回执不符。")
        (imports / file).write_bytes(data)
        manifest["nascentSoul"] = {"sha256": sha, "triangles": summary["三角面"]}
    if han_li_display:
        lod = report["lods"]["LOD0"]
        if report["asset_status"] != "PASS" or lod["status"] != "PASS" or len(lod["skins"]) != 1:
            raise SystemExit("韩立展示模型需要通过白模门禁与蒙皮检查。")
        manifest["hanLiDisplay"] = {"sha256": expected, "triangles": lod["triangles"],
                                    "bones": len(lod["skins"][0]), "hammerYaw": 48.0}
        if han_li_motion:
            motions = root / "assets/production/s0_benchmarks/unity-input/Motions"
            rows = []
            for motion in ("idle", "walk", "run"):
                data = (motions / f"{motion}.fbx").read_bytes()
                destination = imports / f"han-li-{motion}.fbx"
                if not destination.exists() or destination.read_bytes() != data:
                    destination.write_bytes(data)
                rows.append({"name": motion, "sha256": hashlib.sha256(data).hexdigest()})
            manifest["hanLiDisplay"]["motions"] = rows
            if han_li_sword_flight:
                stance_inputs = motions.parent
                reference = {
                    "sword": ("FlyingSword.glb", "han-li-flight-sword.glb",
                              "bc67b44b261dbdceef0a3204f3a472412fe4143c37cd5d83fac70d9079fbd686"),
                    "stance": ("Motions/sword-stance.fbx", "han-li-flight-stance.fbx",
                               "74c89c7830388a0cb679b0c086dd93f1965e74a425b7e5c5dc37cdc1562f6268"),
                }
                fingerprints = {}
                for kind, (source, export, approved) in reference.items():
                    payload = (stance_inputs / source).read_bytes()
                    if hashlib.sha256(payload).hexdigest() != approved:
                        raise SystemExit(f"御剑输入与 S0 验收指纹不一致：{source}")
                    (imports / export).write_bytes(payload)
                    fingerprints[kind] = approved
                manifest["hanLiSwordFlight"] = fingerprints
if xutian or huanglong or combined:
    if xutian or huanglong:
        manifest["xutianPalace" if xutian else "huanglongDefense"] = True
    props = sources / "props"
    ids = []
    if xutian or combined:
        ids.extend(("blue-flame-ice-lotus-ep116", "xutian-tripod-ep116"))
    if huanglong or combined:
        ids.extend(("huanglong-beam-tower-ep193", "qianyin-array-disc-ep193"))
    if huangling_ding:
        ids.append("huangling-ding-ep194")
    for asset_id in ids:
        source = props / asset_id
        report = json.loads((source / "asset_report.json").read_text(encoding="utf-8"))
        expected = report["lods"][0]["sha256"]
        model = (source / "LOD0.glb").read_bytes()
        if hashlib.sha256(model).hexdigest() != expected:
            raise SystemExit(f"地标道具指纹与清单不符：{asset_id}")
        (imports / f"{asset_id}.glb").write_bytes(model)
        auxiliary[asset_id] = expected
        if asset_id == "huangling-ding-ep194":
            placement = json.loads((mulan / "huanglong-defense/huangling-placement-candidate/placement.json")
                                   .read_text(encoding="utf-8"))

            def xyz(value):
                if len(value) != 3 or any(not isinstance(x, (int, float)) or not math.isfinite(x) for x in value):
                    raise SystemExit("黄灵鼎候选空间数据无效。")
                return dict(zip(("x", "y", "z"), value))

            interaction = placement["interaction"]
            shot = placement["shot"]
            manifest["huanglingDing"] = {
                "model": asset_id, "sha256": expected, "triangles": report["lods"][0]["triangles"],
                "origin": xyz(placement["originUnity"]), "approach": xyz(placement["approachFootUnity"]),
                "shotEye": xyz(shot["eyeUnity"]), "shotTarget": xyz(shot["targetUnity"]),
                "scale": placement["uniformScale"], "yaw": placement["yawDegrees"],
                "radius": interaction["horizontalRadiusM"], "verticalTolerance": interaction["verticalToleranceFromApproachGroundM"],
                "shotFov": shot["verticalFovDegrees"],
            }
if not (yan or luoyun or xutian or huanglong or combined):
    for source, asset_id in (("rock-breakage", "rock"), ("tree-breakage", "pine")):
        item = sources / source
        report = json.loads((item / "breakage_report.json").read_text(encoding="utf-8"))
        expected = report["states"]["intact"]["sha256"]
        model = (item / "intact.glb").read_bytes()
        if hashlib.sha256(model).hexdigest() != expected:
            raise SystemExit(f"碰撞试件与 Blender 交付校验不符：{source}")
        (imports / f"{asset_id}.glb").write_bytes(model)
        auxiliary[asset_id] = expected
    human = sources / "crowd/variants/man-lean-huangfeng-oval-1/LOD0.glb"
    if human.is_file():
        model = human.read_bytes()
        (imports / "human.glb").write_bytes(model)
        auxiliary["huang_feng_crowd"] = hashlib.sha256(model).hexdigest()
    else:
        (imports / "human.glb").unlink(missing_ok=True)
payload = json.dumps(manifest, ensure_ascii=False,
                     sort_keys=True, indent=2).encode() + b"\n"
(output / "inputs.json").write_bytes(payload)
(imports / "manifest.json").write_bytes(payload)
(imports / "manifest-sha.txt").write_text(hashlib.sha256(payload).hexdigest(), encoding="ascii")
PY
    build_timeout=420
    if (( single_modes )); then build_timeout=600; fi
    if (( combined || (huanglong && tianlan_avatar) )); then build_timeout=1500; fi
    unity run "$project" --timeout "$build_timeout" --log-file "$output/unity-editor.log" --no-tail \
        -- -executeMethod S4LandmarkLab.Build -s4LandmarkPlayer "$app"
fi
if [[ "$mode" == build ]]; then
    printf '已构建群系巡游程序：%s\n' "$app"
    exit 0
fi
"$python_bin" - "$app/Contents/MacOS/S4Landmarks" "$output" "$root" "$combined" "$xutian" "$luoyun" "$huanglong" "$yan" "$crying_soul" "$breakage" "$soul_hammer" "$full_hd" "$han_li_display" "$han_li_motion" "$tiannan_transition" "$forbidden_transition" "$star_sea_transition" "$spirit_pouch" "$nascent_soul" "$han_li_sword_flight" "$huangling_ding" "$city_gate_transition" "$gold_swarm" "$tianlan_avatar" <<'PY'
import hashlib
import json
import math
import os
import subprocess
import sys
from pathlib import Path

app, output, root = map(Path, sys.argv[1:4])
sys.argv.pop(3)
sys.path.insert(0, str(root / "tools/asset_pipeline"))
from s4_tianlan_landmark import verify_tianlan_avatar
inputs = (output / "inputs.json").read_bytes()
manifest = json.loads(inputs)
if sys.argv[3] == "1":
    integrated = {"yan-fortress-route", "xutian-inner-hall", "luoyun-breakthrough", "huanglong-defense",
                  "outer-sea-transport-hall-ep121"}
    if not manifest.get("combined") or not integrated.issubset(entry["id"] for entry in manifest["biomes"]):
        raise SystemExit("当前输出目录缺少新版合体场或精建地标，请重新构建。")
if sys.argv[4] == "1" and not manifest.get("xutianPalace"):
    raise SystemExit("当前输出目录没有虚天殿取鼎台构建结果。")
if sys.argv[5] == "1" and not manifest.get("luoyunBreakthrough"):
    raise SystemExit("当前输出目录没有落云宗结婴洞府构建结果。")
if sys.argv[6] == "1" and not manifest.get("huanglongDefense"):
    raise SystemExit("当前输出目录没有黄龙山边关阵区构建结果。")
if sys.argv[7] == "1" and not manifest.get("yanFortress"):
    raise SystemExit("当前输出目录没有燕家堡城门临河坊市构建结果。")
if sys.argv[8] == "1" and (len(manifest.get("cryingSoul", [])) != 3 or not manifest.get("cryingSoulAutoLod")):
    raise SystemExit("当前输出目录没有啼魂三档参战及自动切档验收版本，请重新构建。")
if sys.argv[9] == "1" and (not manifest.get("breakage") or len(manifest.get("breakageInputs", [])) != 52):
    raise SystemExit("当前输出目录没有四类四态件的完整输入，请重新构建。")
if sys.argv[10] == "1" and not manifest.get("cryingSoulHammer"):
    raise SystemExit("当前输出目录缺少啼魂锤柄合体场，请重新构建。")
if sys.argv[12] == "1" and not manifest.get("hanLiDisplay"):
    raise SystemExit("当前输出目录缺少正式韩立展示模型，请重新构建。")
if sys.argv[13] == "1" and not (manifest.get("hanLiDisplay") or {}).get("motions"):
    raise SystemExit("当前输出目录缺少正式韩立 Humanoid 动作，请重新构建。")
if sys.argv[14] == "1" and not manifest.get("tiannanTransition"):
    raise SystemExit("当前输出目录缺少天南林缘过渡样板，请重新构建。")
if sys.argv[15] == "1" and not manifest.get("forbiddenTransition"):
    raise SystemExit("当前输出目录缺少禁地过渡样板，请重新构建。")
if sys.argv[16] == "1" and not manifest.get("starSeaTransition"):
    raise SystemExit("当前输出目录缺少星海北岸过渡样板，请重新构建。")
if sys.argv[17] == "1" and not manifest.get("spiritPouch"):
    raise SystemExit("当前输出目录缺少灵兽袋三档，请重新构建。")
if sys.argv[18] == "1" and not manifest.get("nascentSoul"):
    raise SystemExit("当前输出目录缺少第 156 集小元婴，请重新构建。")
if sys.argv[19] == "1" and not manifest.get("hanLiSwordFlight"):
    raise SystemExit("当前输出目录缺少韩立御剑站姿，请重新构建。")
if sys.argv[20] == "1" and not manifest.get("huanglingDing"):
    raise SystemExit("当前输出目录缺少第 194 集黄灵鼎场景，请重新构建。")
if sys.argv[21] == "1" and not manifest.get("cityGateTransition"):
    raise SystemExit("当前输出目录缺少魁星岛港至水门与圣山脚过渡，请重新构建。")
if sys.argv[22] == "1" and not manifest.get("goldSwarm"):
    raise SystemExit("当前输出目录缺少冰火道石庭噬金虫试玩，请重新构建。")
if sys.argv[23] == "1":
    if not manifest.get("tianlanAvatar"):
        raise SystemExit("当前输出目录缺少黄龙山天澜圣兽试玩，请重新构建。")
    if sys.argv[6] == "1" and not (manifest.get("hanLiDisplay") or {}).get("motions"):
        raise SystemExit("当前黄龙山天澜独立包缺少正式韩立和走跑，请重新构建。")
scene_count = len(manifest["biomes"])
resolution = (1920, 1080) if sys.argv[11] == "1" else (1280, 720)
run_kind = os.environ.get("S4_LANDMARK_RUN_KIND", "combined")
if run_kind not in {"combined", "performance", "evidence"}:
    raise SystemExit("S4_LANDMARK_RUN_KIND 须为 combined、performance 或 evidence。")
if run_kind != "combined" and not manifest.get("combined"):
    raise SystemExit("独立性能和取证模式需要合体包。")
performance_only = run_kind == "performance"
if run_kind != "combined":
    output = output / run_kind
    output.mkdir(exist_ok=True)
    if performance_only and any(output.glob("*.png")):
        raise SystemExit(f"性能目录含有截图：{output}")
report = output / "unity-report.json"
report.unlink(missing_ok=True)
log = output / "unity-player.log"
timing_args = []
if performance_only:
    timing_args.append("-s4PerformanceOnly")
if run_kind == "evidence":
    timing_args.append("-s4EvidenceOnly")
target_fps = os.environ.get("S4_LANDMARK_TARGET_FPS")
vsync = manifest.get("combined") and os.environ.get("S4_LANDMARK_VSYNC") == "1"
if vsync:
    if target_fps is not None:
        raise SystemExit("合体试跑只能选择垂直同步或指定帧率上限。")
    timing_args.append("-s4RouteVSync")
if manifest.get("combined") and target_fps is not None:
    if not target_fps.isascii() or not target_fps.isdecimal() or not 60 <= int(target_fps) <= 240:
        raise SystemExit("合体测试帧率上限须为 60 至 240 的整数。")
    timing_args.extend(["-s4RouteTargetFps", target_fps])
frame_timing = performance_only or (manifest.get("combined") and os.environ.get("S4_LANDMARK_FRAME_TIMING") == "1")
if frame_timing:
    (output / "route-frame-timing.csv").unlink(missing_ok=True)
    timing_args.append("-s4RouteFrameTiming")
wall_timing_only = os.environ.get("S4_LANDMARK_WALL_TIMING_ONLY") == "1"
if wall_timing_only:
    if not performance_only:
        raise SystemExit("只记真实帧间隔的对照须使用独立性能模式。")
    timing_args.append("-s4RouteWallTimingOnly")
monitor = os.environ.get("S4_LANDMARK_FULLSCREEN_MONITOR")
screen_args = ["-screen-fullscreen", "0"]
if monitor is not None:
    if not performance_only or not monitor.isascii() or not monitor.isdecimal() or int(monitor) < 1:
        raise SystemExit("全屏显示器须指定为正整数，且仅用于独立性能对照。")
    screen_args = ["-screen-fullscreen", "1", "-monitor", monitor]
if manifest.get("tianlanAvatar"):
    for lod in range(3):
        for phase in ("idle", "fire", "mist"):
            (output / f"tianlan-map-lod{lod}-{phase}.png").unlink(missing_ok=True)
if manifest.get("cityGateTransition"):
    for name in ("junction", "gate-walk", "sacred-foot"):
        for state in ("with", "without"):
            (output / f"city-gate-transition-{name}-{state}.png").unlink(missing_ok=True)
if manifest.get("crowdSample"):
    for state in ("with", "without"):
        (output / f"huang-feng-crowd-{state}.png").unlink(missing_ok=True)
try:
    launcher = ["/usr/bin/open", "-W", "-n", "-a", str(app.parents[2]), "--args"] if manifest.get("combined") else [str(app)]
    completed = subprocess.run([*launcher, *screen_args, "-screen-width", str(resolution[0]),
                                "-screen-height", str(resolution[1]), "-logFile", str(log),
                                "-s4LandmarkOutput", str(output), *timing_args], timeout=60 + 25 * scene_count)
except subprocess.TimeoutExpired:
    raise SystemExit(f"Unity 在 {scene_count} 处巡游验收时超时：{log}")
if frame_timing and not (output / "route-frame-timing.csv").is_file():
    raise SystemExit(f"Unity 未保存合体逐帧记录：{log}")
if not report.is_file():
    raise SystemExit(f"Unity 未生成报告：{log}")
verdict = json.loads(report.read_text(encoding="utf-8"))
expected = hashlib.sha256(inputs).hexdigest()
if manifest.get("combined") and os.environ.get("S4_LANDMARK_REQUIRE_FOCUS") == "1":
    from s4_landmark_performance import verify_foreground
    try:
        verify_foreground(verdict)
    except ValueError as error:
        raise SystemExit(f"{error} 已保存回执：{report}") from error
    walks = verdict.get("walks") or []
    flight = verdict.get("flight") or {}
    if (not walks or any(walk.get("unfocusedFrames") != 0 for walk in walks)
            or flight.get("cityUnfocusedFrames", 0) or flight.get("cloudUnfocusedFrames", 0)):
        raise SystemExit(f"合体步行或飞行性能复验含失焦采样。已保存回执：{report}")
if vsync and verdict.get("vSyncCount") != 1:
    raise SystemExit("Unity 未应用请求的合体垂直同步。")
if manifest.get("combined") and target_fps is not None and verdict.get("targetFrameRate") != int(target_fps):
    raise SystemExit("Unity 未应用请求的合体测试帧率上限。")
if verdict["inputsSha256"] != expected:
    raise SystemExit("Unity 程序与当前输入清单指纹不一致，请重新构建。")
if manifest.get("combined") and verdict.get("mode") != "combined":
    raise SystemExit("Unity 程序未运行合体场验收。")
if manifest.get("combined") and (verdict.get("width"), verdict.get("height")) != resolution:
    raise SystemExit(f"Unity 实测分辨率 {verdict.get('width')}×{verdict.get('height')} 与要求 {resolution[0]}×{resolution[1]} 不一致。")
if performance_only:
    from s4_landmark_performance import verify_performance
    try:
        verify_performance(manifest, verdict, output, wall_timing_only=wall_timing_only)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise SystemExit(f"{error} 报告：{report}") from error
    print(f"Unity 无截图性能复验通过。报告 {report}")
    sys.exit(0 if completed.returncode == 0 else 1)
if run_kind == "evidence" and not verdict.get("evidenceOnly"):
    raise SystemExit("Unity 未使用独立取证模式，请重新构建。")
if crowd := manifest.get("crowdSample"):
    checked = verdict.get("crowdSample") or {}
    if (not checked.get("pass") or checked.get("sha256") != crowd["sha256"]
            or checked.get("triangles") != crowd["triangles"]
            or any(not (output / f"huang-feng-crowd-{state}.png").is_file() for state in ("with", "without"))):
        raise SystemExit(f"合体场写实群演模型或截图与当前输入不符：{report}")
if core := manifest.get("coreCharacters"):
    actual = verdict.get("coreCharacters") or []
    motions = manifest.get("coreMotions", [])
    if resolution == (1920, 1080):
        low_visibility = [f"{row['id']} ({row.get('changedPixels', 0)})" for row in actual
                          if row.get("changedPixels", 0) <= 20_000]
        if low_visibility:
            raise SystemExit(f"1080p 合体角色的可见差异须大于 20,000 像素：{', '.join(low_visibility)}。报告：{report}")
    if (len(actual) != len(core) or any(
            not row.get("pass") or row.get("sha256") != expected["sha256"]
            or row.get("id") != expected["model"]
            or (motions and ([phase.get("name") for phase in row.get("phases", [])]
                             != [motion["name"] for motion in motions]
                             or any(not phase.get("pass") or phase.get("sha256") != motion["sha256"]
                                    or not (output / phase["screenshot"]).is_file()
                                    for phase, motion in zip(row["phases"], motions))))
            or any(not (output / f"{row['id']}-{state}.png").is_file() for state in ("with", "without"))
            for row, expected in zip(actual, core))):
        raise SystemExit(f"合体核心角色与独立验收指纹或动作实拍不符：{report}")
if manifest.get("combined") and not verdict.get("transportPass"):
    failed = "、".join(walk["name"] for walk in verdict.get("walks", []) if not walk.get("pass"))
    raise SystemExit(f"合体场未通过步行登阵或传送出口验收。未通过的路线：{failed}。报告：{report}")
if manifest.get("hanLiDisplay"):
    hero = verdict.get("hanLiDisplay") or {}
    if not hero.get("pass") or any(hero.get(key) != manifest["hanLiDisplay"][key] for key in ("sha256", "triangles", "bones")):
        raise SystemExit(f"正式韩立展示模型、原碰撞体或实拍未通过：{report}")
    motions = manifest["hanLiDisplay"].get("motions")
    if motions:
        motion = verdict.get("hanLiMotion") or {}
        if not motion.get("pass") or motion.get("clips") != motions:
            raise SystemExit(f"正式韩立 Humanoid 走跑、真实骨骼或蒙皮复验未通过：{report}")
    if manifest.get("huanglongDefense"):
        phases = (verdict.get("hanLiMotion") or {}).get("phases", [])
        captures = [hero.get("screenshot"), "han-li-hidden.png", *(phase["screenshot"] for phase in phases)]
        if (not hero.get("originalController") or not hero.get("onlyFormalSkin")
                or [phase.get("state") for phase in phases] != ["walk", "run"]
                or captures != ["han-li-formal.png", "han-li-hidden.png", "han-li-walk.png", "han-li-run.png"]
                or any(not (output / name).is_file() for name in captures)):
            raise SystemExit(f"黄龙山独立场缺少正式韩立、原有碰撞体或走跑实拍：{report}")
if manifest.get("combined") and verdict.get("transportCount") != 1:
    raise SystemExit(f"合体场缺少一次传送和落脚后续走的通过记录：{report}")
if pouch := manifest.get("spiritPouch"):
    checked = verdict.get("spiritPouch") or {}
    if not checked.get("pass") or checked.get("sha256") != [row["sha256"] for row in pouch]:
        raise SystemExit(f"合体场缺少韩立腰挂、放出及同机位实拍：{report}")
if swarm := manifest.get("goldSwarm"):
    checked = verdict.get("goldSwarm") or {}
    shots = checked.get("shots") or []
    fields = ("farRejected", "elevatedRejected", "repeatedRejected", "pouchIsolated", "reset", "ended", "replayed")
    files = set()
    if (not checked.get("pass") or not all(checked.get(name) for name in fields)
            or checked.get("site") != swarm["site"] or checked.get("scope") != swarm["scope"] or len(shots) != 6):
        raise SystemExit(f"冰火道噬金虫的近距触发、隔离、复位或动作未通过：{report}")
    for level in swarm["levels"]:
        pair = [shot for shot in shots if shot["lod"] == level["lod"]]
        if len(pair) != 2 or {shot["clip"] for shot in pair} != {"gather", "dash"}:
            raise SystemExit(f"噬金虫 LOD{level['lod']} 缺少两段实拍。")
        for shot in pair:
            count = level["count"]
            if ((shot["sha256"], shot["count"], shot["wings"], shot["flecks"]) !=
                    (level["sha256"], count, 2 * count, 24 * count)
                    or shot["visibleSwarmPixels"] <= 250 or shot["visibleDustPixels"] <= 150):
                raise SystemExit(f"噬金虫原资产指纹、烟尘跟随或实拍未通过：{report}")
            for name in (shot["screenshot"], shot["baseline"]):
                if name in files or Path(name).name != name or not (output / name).is_file():
                    raise SystemExit(f"噬金虫缺少独立同机位实拍：{name}")
                files.add(name)
if tianlan := manifest.get("tianlanAvatar"):
    try:
        verify_tianlan_avatar(tianlan, verdict.get("tianlanAvatar") or {}, output)
    except (KeyError, OSError, ValueError) as error:
        raise SystemExit(f"天澜地图验收未通过：{error}。详见 {report}") from None
if soul := manifest.get("nascentSoul"):
    checked = verdict.get("nascentSoul") or {}
    if (not checked.get("pass") or checked.get("sha256") != soul["sha256"]
            or checked.get("triangles") != soul["triangles"]):
        raise SystemExit(f"落云宗未能实拍同指纹幼态元婴升起、变姿和复位：{report}")
if flight_inputs := manifest.get("hanLiSwordFlight"):
    rider = (verdict.get("manualFlight") or {}).get("sword") or {}
    if (not rider.get("pass") or rider.get("swordSha256") != flight_inputs["sword"]
            or rider.get("stanceSha256") != flight_inputs["stance"]):
        raise SystemExit(f"韩立御剑踩剑、转向或着陆姿势未通过：{report}")
if ding := manifest.get("huanglingDing"):
    checked = verdict.get("huanglingDing") or {}
    captures = checked.get("screenshots") or []
    if (not checked.get("pass") or checked.get("sha256") != ding["sha256"]
            or checked.get("triangles") != ding["triangles"] or len(captures) != 3
            or any(Path(name).name != name or not (output / name).is_file() for name in captures)):
        raise SystemExit(f"黄龙山黄灵鼎原模型、施用、双色光、复位或阵盘隔离未通过：{report}")
if manifest.get("combined"):
    flight = verdict.get("flight") or {}
    mountain = next(row for row in manifest["biomes"] if row["id"] == "celestial-sacred-mountain")
    captures = [flight.get("cityScreenshot"), *(flight.get("cloudScreenshots") or [])]
    waypoints = flight.get("cityWaypoints") or []
    if (not flight.get("pass") or len(waypoints) != len(mountain["flightUnity"])
            or flight.get("completedCityWaypoints") != len(waypoints)
            or len(captures) != 4 or len(set(captures)) != 4
            or any(not name or Path(name).name != name or not (output / name).is_file() for name in captures)):
        raise SystemExit(f"合体场缺少完整圣山飞行及穿云实拍，请重新构建并复验：{report}")
    if not (verdict.get("manualFlight") or {}).get("pass"):
        raise SystemExit(f"合体场缺少手动起飞、空中转向及落地复验：{report}")
for key, name, walk_name in (("tiannanTransition", "天南林缘", ""),
                             ("forbiddenTransition", "禁地过渡", "山脚古道转入禁地沼泽"),
                             ("starSeaTransition", "星海北岸", "星海北岸沿旧道至魁星岛港")):
    if expected_transition := manifest.get(key):
        transition = verdict.get(key) or {}
        if not transition.get("pass") or any(transition.get(field) != expected_transition[field]
                                             for field in ("sha256", "renderers")):
            raise SystemExit(f"{name}实拍、渲染节点、碰撞隔离或通行未通过：{report}")
        if "route" in expected_transition:
            walks = [row for row in verdict["walks"] if row["name"] == walk_name]
            route = expected_transition["route"]
            if (len(walks) != 1 or not walks[0]["pass"] or walks[0]["waypointsReached"] != len(route)
                    or len(walks[0]["route"]) != len(route)
                    or any(not math.isclose(actual[axis], expected[axis], abs_tol=1e-5)
                           for actual, expected in zip(walks[0]["route"], route) for axis in ("x", "y", "z"))):
                raise SystemExit(f"{name}实测航点与本地清单不一致：{report}")
if city := manifest.get("cityGateTransition"):
    result = verdict.get("cityGateTransition") or {}
    if (not result.get("pass") or result.get("colliders") != 0
            or any(result.get(key) != city[key] for key in ("sha256", "renderers", "scope"))
            or city["precedingSha256"] != (verdict.get("starSeaTransition") or {}).get("sha256")
            or not result.get("watergateReached") or not result.get("sacredFootReached")):
        raise SystemExit(f"水门与圣山脚过渡的指纹、实体隔离或端点实测未通过：{report}")
    for field, name, entered in (("route", "魁星岛港沿旧海岸路至天星城水门",
                                 ("coastal-mountain-port", "celestial-city-watergate")),
                                ("routeToSacred", "天星城水门沿旧海岸路至圣山脚木栈入口",
                                 ("celestial-city-watergate", "celestial-sacred-mountain"))):
        matches = [row for row in verdict["walks"] if row["name"] == name]
        route = city[field]
        if len(matches) != 1:
            raise SystemExit(f"缺少唯一的步行路线 {name}：{report}")
        walk = matches[0]
        if (not walk["pass"] or not walk["completed"] or walk["forwardBlockedSteps"] != 0
                or walk["unsupportedSteps"] != 0 or tuple(walk["enteredTiles"]) != entered
                or walk["waypointsReached"] != len(route) or len(walk["route"]) != len(route)
                or any(not math.isclose(a[axis], b[axis], abs_tol=1e-5)
                       for a, b in zip(walk["route"], route) for axis in "xyz")
                or math.hypot(*(walk["stoppedAt"][axis] - route[-1][axis] for axis in "xz")) > .17):
            raise SystemExit(f"{name}步行或脚下端点不符：{report}")
    photos = result.get("views", [])
    if ([photo["name"] for photo in photos] != [view["name"] for view in city["views"]]
            or any(photo["changedPixels"] <= 5000 for photo in photos)
            or any(not (output / f"city-gate-transition-{photo['name']}-{state}.png").is_file()
                   for photo in photos for state in ("with", "without"))):
        raise SystemExit(f"水门与圣山脚过渡缺少三组同机位前后实拍：{report}")
if manifest.get("breakage"):
    rows = verdict.get("breakage") or []
    if {row["asset"] for row in rows if row.get("pass")} != {"rock", "pine", "shed", "pillar"} or len(rows) != 4:
        raise SystemExit(f"四态件在合体场的碎裂、引燃或角色绕行未通过：{report}")
if manifest.get("cryingSoul"):
    soul = verdict.get("cryingSoul") or {}
    levels = soul.get("levels", [])
    actual = [(row["lod"], row["sha256"], row["triangles"], row["bones"]) for row in levels]
    expected = [(row["lod"], row["sha256"], row["triangles"], row["bones"]) for row in manifest["cryingSoul"]]
    if not soul.get("pass") or actual != expected:
        raise SystemExit(f"合体场的啼魂入场、三档参战动作或掌骨碰撞未通过：{report}")
    automatic = soul.get("autoLod") or {}
    if manifest.get("cryingSoulAutoLod") and (not automatic.get("pass")
            or len(automatic.get("boundaries", [])) != 3 or not automatic.get("motion", {}).get("pass")):
        raise SystemExit(f"合体场的啼魂自动切档、显示边界或随动碰撞未通过：{report}")
    hammer = soul.get("hammer") or {}
    if manifest.get("cryingSoulHammer") and (not hammer.get("pass")
            or hammer.get("hit", {}).get("hitCount") != 1 or hammer.get("earlyRelease", {}).get("hitCount") != 0):
        raise SystemExit(f"合体场的啼魂锤柄抓握、唯一命中或脱手反例未通过：{report}")
if manifest.get("xutianPalace") and verdict.get("mode") != "xutian-palace":
    raise SystemExit("Unity 程序未运行虚天殿取鼎台验收。")
if manifest.get("luoyunBreakthrough") and verdict.get("mode") != "luoyun-breakthrough":
    raise SystemExit("Unity 程序未运行落云宗结婴洞府验收。")
if manifest.get("huanglongDefense") and verdict.get("mode") != "huanglong-defense":
    raise SystemExit("Unity 程序未运行黄龙山边关阵区验收。")
if manifest.get("yanFortress") and verdict.get("mode") != "yan-fortress":
    raise SystemExit("Unity 程序未运行燕家堡城门临河坊市验收。")
name = next((label for key, label in (("yanFortress", "Unity 燕家堡"),
             ("huanglongDefense", "Unity 黄龙山边关阵区"), ("luoyunBreakthrough", "Unity 落云宗结婴洞府"),
             ("xutianPalace", "Unity 虚天殿取鼎台"), ("combined", "Unity 23 地块合体"))
             if manifest.get(key)), "Unity 八群系巡游")
print(f"{name} {verdict['status']}。报告 {report}")
sys.exit(0 if completed.returncode == 0 and verdict["status"] == "PASS" else 1)
PY
