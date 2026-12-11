"""暂存 S4 三件次级成品并核对联合入场回执。"""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct

from PIL import Image


BEAST = "armored-pavilion-beast"
ASSETS = (
    ("ling-yu-ling", "凌玉灵", "s4_batch2_xinghai/character-boards/ling-yu-ling/studio-p2-finished-v1/lod"),
    ("le-shang-shi", "乐上师", "s4_batch3_mulan/character-boards/le-shang-shi/studio-p2-finished-v1/lod"),
    (BEAST, "驮亭角兽", "s4_batch3_mulan/beasts/armored-pavilion-beast/finished-local-v1"),
)
HUMAN_MOVES = ("idle", "walk", "run", "jump", "sword-swing", "hit-reaction")
BEAST_MOVES = ("run", "turn", "hit")


def moves_for(asset):
    return BEAST_MOVES if asset == BEAST else HUMAN_MOVES


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def color_hashes(data, *, skinned_only=False):
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", data)
    require((magic, version, length, kind) == (b"glTF", 2, len(data), b"JSON"), "GLB 文件头无效。")
    model = json.loads(data[20:20 + size])
    binary = memoryview(data)[28 + size:]
    materials = range(len(model["materials"]))
    if skinned_only:
        materials = {part["material"] for node in model["nodes"] if "skin" in node and "mesh" in node
                     for part in model["meshes"][node["mesh"]]["primitives"]}
    hashes = set()
    for index in materials:
        color = model["materials"][index]["pbrMetallicRoughness"]["baseColorTexture"]
        image = model["images"][model["textures"][color["index"]]["source"]]
        view = model["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        hashes.add(digest(binary[start:start + view["byteLength"]]))
    return hashes


def prepare(root, destination):
    production = root / "assets/production"
    levels, human_motions, files = [], [], {}
    for asset, title, relative in ASSETS:
        candidate = production / relative
        report_path = (candidate / "blender-report.json" if asset == BEAST else candidate.parent / "rig-report.json")
        report_data = report_path.read_bytes()
        report = json.loads(report_data)
        original = (root / report["source"]).resolve()
        require(original.is_relative_to(production), f"{title} 的原件路径超出素材目录。")
        raw = original.read_bytes()
        base_color = report["albedo_sha256"] if asset == BEAST else report["source_base_color"]["sha256"]
        require(digest(raw) == report["source_sha256"] and color_hashes(raw) == {base_color},
                f"{title} 的 Studio 原件或底色指纹不符。")
        imported_levels = {}
        if asset != BEAST:
            imported = json.loads((candidate.parent / "gameplay-check/unity-import.json").read_bytes())
            require(imported["passed"], f"{title} 未通过 Unity 三档骨架导入。")
            imported_levels = {row["level"]: row for row in imported["levels"]}
        for lod in range(3):
            file = f"{asset}-lod{lod}.glb"
            source = candidate / f"LOD{lod}.glb"
            data = source.read_bytes()
            row = report["levels"][f"LOD{lod}"]
            fingerprint = digest(data)
            require(fingerprint == row["sha256"] and color_hashes(data, skinned_only=True) == {base_color},
                    f"{title} LOD{lod} 对不上 Blender 回执或 Studio 原底色。")
            if asset == BEAST:
                require(row["body_topology"]["status"] == "PASS"
                        and row["pavilion_open_edges"] == row["mount_open_edges"] == 0,
                        f"{title} LOD{lod} 兽体、亭架或鞍座未通过闭合检查。")
                triangles = sum(row[name] for name in ("body_triangles", "pavilion_triangles", "mount_triangles"))
            else:
                require(row["meshes"] and all(mesh["status"] == "PASS" for mesh in row["meshes"]),
                        f"{title} LOD{lod} 未通过闭合检查。")
                triangles = row["triangles"]
                unity_row = imported_levels[f"LOD{lod}"]
                require(unity_row["passed"] and unity_row["sha256"] == fingerprint and unity_row["triangles"] == triangles,
                        f"{title} LOD{lod} 与 Unity 三档导入回执不符。")
            levels.append({"asset": asset, "title": title, "lod": lod, "file": file, "sha256": fingerprint,
                           "triangles": triangles, "baseColorSha256": base_color, "blenderReportSha256": digest(report_data),
                           "humanoid": asset != BEAST, "moves": moves_for(asset)})
            files[file] = source
    motion_root = production / "s0_benchmarks/unity-input/Motions"
    for motion in HUMAN_MOVES:
        file = f"{motion}.fbx"
        files[file] = motion_root / file
        human_motions.append({"name": motion, "file": file, "sha256": digest(files[file].read_bytes())})
    manifest = {"levels": levels, "humanMotions": human_motions}
    destination.mkdir(parents=True, exist_ok=True)
    for name, source in files.items():
        shutil.copyfile(source, destination / name)
    (destination / "inputs.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def verify_admission(inputs, report, output):
    require(report["inputsSha256"] == digest(inputs), "联合入场回执的构建输入指纹不符。")
    require(report["pass"] and report["standalonePlayer"] and report["graphicsDevice"] == "Metal"
            and (report["width"], report["height"]) == (1920, 1080), "需要完整的 1080p Metal 联合入场回执。")
    expected = json.loads(inputs)["levels"]
    rows = report["levels"]
    assets = [(asset, lod) for asset, *_ in ASSETS for lod in range(3)]
    require([(r["asset"], r["lod"]) for r in expected] == assets and len(rows) == len(assets), "三件成品各三档须齐备。")
    photos = [(report["overview"], report["overviewSha256"])]
    for actual, entry in zip(rows, expected, strict=True):
        asset = entry["asset"]
        label = f"{asset} LOD{entry['lod']}"
        require(all(actual[key] == entry[key] for key in ("asset", "lod", "file", "sha256")), f"{label} 的模型指纹不符。")
        require(actual["triangles"] == entry["triangles"], f"{label} 的入场面数与 Blender 回执不符。")
        require(actual["pass"] and actual["loaded"] and actual["bones"] > 0 and actual["skins"] > 0
                and actual["visiblePixels"] > 20_000 and actual["shaderErrors"] == 0
                and (actual["textureWidth"], actual["textureHeight"]) == (4096, 4096), f"{label} 模型、蒙皮或 4K 入场未通过。")
        motions = actual["motions"]
        require(tuple(motion["name"] for motion in motions) == moves_for(asset)
                and all(motion["degrees"] > .01 and motion["visiblePixels"] > 120 for motion in motions),
                f"{label} 未录齐真实动作变化。")
        if asset == BEAST:
            require(actual["pavilionVisiblePixels"] > 1000 and 0 <= actual["pavilionMountError"] < .001
                    and 0 <= actual["pavilionMountAngle"] < .1 and 0 <= actual["pavilionScaleError"] < .001
                    and actual["pavilionTravel"] > .005
                    and all(motion["pavilionTravel"] > .005 or motion["pavilionDegrees"] > 1 for motion in motions),
                    f"{label} 背亭未保持可见或跟随骨骼。")
        photos.append((actual["screenshot"], actual["screenshotSha256"]))
        photos.extend((motion["screenshot"], motion["screenshotSha256"]) for motion in motions)
    for start in range(0, len(rows), 3):
        high, middle, low = (row["triangles"] for row in rows[start:start + 3])
        require(high > middle > low > 0, f"{rows[start]['asset']} 的三档三角面数须递减。")
    require(len({name for name, _ in photos}) == len(photos), "三档实拍路径重复。")
    for photo, fingerprint in photos:
        path = output / photo
        require(Path(photo).name == photo and path.suffix == ".png", f"实拍文件名无效：{photo}")
        try:
            with Image.open(path) as image:
                require(image.format == "PNG" and image.size == (1920, 1080), f"实拍格式或分辨率无效：{photo}")
                image.verify()
        except (OSError, SyntaxError) as error:
            raise ValueError(f"联合入场实拍不完整：{photo}") from error
        require(digest(path.read_bytes()) == fingerprint, f"联合入场实拍指纹不符：{photo}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    stage = commands.add_parser("prepare")
    stage.add_argument("root", type=Path)
    stage.add_argument("destination", type=Path)
    check = commands.add_parser("verify")
    check.add_argument("inputs", type=Path)
    check.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args.root, args.destination)
        else:
            path = args.output / "unity-report.json"
            verify_admission(args.inputs.read_bytes(), json.loads(path.read_bytes()), args.output)
            print(f"S4 次级成品三件九档联合入场通过。报告 {path}")
    except (OSError, ValueError, KeyError, TypeError, struct.error) as error:
        parser.exit(1, f"S4 次级成品联合入场失败：{error}\n")
