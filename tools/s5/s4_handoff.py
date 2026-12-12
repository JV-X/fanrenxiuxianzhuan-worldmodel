"""将 S4 已验收的地图与核心造型指纹对齐到 M2 的地标和群系编号。"""

from argparse import ArgumentParser
from hashlib import file_digest, sha256
import json
from pathlib import Path

from tools.asset_pipeline.s4_landmark_performance import verify_foreground
from tools.asset_pipeline.s4_secondary_assets import verify_admission
from worldmodel.chunks.m2_geography import LANDMARKS, M2_BIOMES


ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT / "assets"
BASELINE = ASSETS / "production/s4_common_kit/unity-landmarks-combined-spacing-1080p"
LANDMARK_IDS = {"yan-fortress-route": "yan-clan-fortress",
                "outer-sea-transport-hall-ep121": "outer-sea-transport-hall"}


def checked_file(project, folder, filename, expected, *, suffix=".glb"):
    if not isinstance(filename, str) or Path(filename).name != filename or not filename.endswith(suffix):
        raise ValueError("S4 合体资源文件名无效")
    file = project / folder / filename
    with file.open("rb") as source:
        actual = file_digest(source, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"S4 合体资源指纹与回执不符（{filename}）")
    return {"file": filename, "from_project": str(file.relative_to(project)), "sha256": actual}


def bind_secondary(source):
    raw = (source / "inputs.json").read_bytes()
    audit = source / "audit"
    verify_admission(raw, json.loads((audit / "unity-report.json").read_bytes()), audit)
    project = source / "project"
    imports = "Assets/S4SecondaryGenerated/Imports"
    levels = {}
    for row in json.loads(raw)["levels"]:
        identity = f"{row['asset']}-lod{row['lod']}"
        levels[identity] = {**checked_file(project, imports, row["file"], row["sha256"]),
                            "asset": row["asset"], "lod": row["lod"], "triangles": row["triangles"]}
    return levels, sha256(raw).hexdigest()


def bind_handoff(source=BASELINE, secondary=None):
    source = source.resolve()
    raw = (source / "inputs.json").read_bytes()
    receipt_digest = sha256(raw).hexdigest()
    manifest = json.loads(raw)
    project = source / "project"
    imports = "Assets/S4LandmarksGenerated/Imports"
    transport_imports = "Assets/OuterSeaTransportGenerated/Imports"
    for mode in ("performance", "evidence"):
        report = json.loads((source / mode / "unity-report.json").read_bytes())
        verify_foreground(report)
        if (report["status"] != "PASS" or report["inputsSha256"] != receipt_digest
                or report["activeBiomeCount"] != 8 or report["activeLandmarkCount"] != 15):
            raise ValueError(f"S4 合体复验与当前交接清单不符（{mode}）")

    biomes = {}
    landmarks = {}
    for tile in manifest["biomes"]:
        source_id = tile["id"]
        if tile["kind"] == "biome":
            if source_id in biomes:
                raise ValueError(f"S4 群系重复（{source_id}）")
            biomes[source_id] = checked_file(project, imports, tile["file"], tile["sha256"])
            continue
        if tile["kind"] != "landmark":
            raise ValueError(f"S4 地图分类未知（{source_id}）")
        world_id = LANDMARK_IDS.get(source_id, source_id)
        landmark = LANDMARKS[world_id]
        if world_id in landmarks:
            raise ValueError(f"S4 地标重复（{world_id}）")
        filename = tile.get("file", source_id + ".glb")
        expected = tile.get("sha256") or manifest["auxiliary"][filename]
        folder = transport_imports if world_id == "outer-sea-transport-hall" else imports
        landmarks[world_id] = {
            **checked_file(project, folder, filename, expected), "source_id": source_id,
            "biome": landmark.biome, "center_xz": landmark.center_xz,
            "entrance_xz": landmark.entrance_xz,
            "source_anchor": tile.get("anchorUnity"), "story_ids": landmark.story_ids,
        }
    if set(biomes) != set(M2_BIOMES) or len(landmarks) != 15:
        raise ValueError("S4 交接范围须包含 8 大群系和 15 处地标")

    characters = {}
    for model in manifest["coreCharacters"]:
        model_id = model["model"]
        source_site = model["site"]
        site = ("ancient-battlefield-ruins" if source_site == "ancient-battlefield"
                else LANDMARK_IDS.get(source_site, source_site))
        if site not in LANDMARKS or model_id in characters:
            raise ValueError(f"S4 核心造型位置或编号不符（{model_id}）")
        characters[model_id] = {**checked_file(project, imports, model_id + ".glb", model["sha256"]),
                                "landmark": site, "source_site": source_site}
    if len(characters) != 14:
        raise ValueError("S4 合体交接缺少已验收的 14 个核心造型")

    motions = {}
    for motion in manifest["coreMotions"]:
        name = motion["name"]
        motions[name] = checked_file(project, imports, f"core-{name}.fbx", motion["sha256"], suffix=".fbx")
    if set(motions) != {"idle", "walk", "run", "jump", "sword-swing", "hit-reaction"}:
        raise ValueError("S4 核心造型动作交接不完整")
    secondary_levels, secondary_digest = bind_secondary(secondary or source.parent / "unity-secondary-assets")
    return {
        "format": "s5-s4-asset-handoff-v1", "s4_inputs_sha256": receipt_digest,
        "biomes": biomes, "landmarks": landmarks, "core_characters": characters, "core_motions": motions,
        "s4_secondary_inputs_sha256": secondary_digest, "secondary_characters": secondary_levels,
        "outer_sea_dais_lods": [checked_file(project, transport_imports, filename, manifest["auxiliary"][filename])
                                for filename in ("DaisLOD0.glb", "DaisLOD1.glb", "DaisLOD2.glb")],
        "world_landmarks_without_s4_asset": sorted(LANDMARKS.keys() - landmarks.keys()),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=BASELINE)
    parser.add_argument("--secondary-source", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        report = json.dumps(bind_handoff(args.source, args.secondary_source), ensure_ascii=False, indent=2) + "\n"
        if args.output is not None:
            output = args.output.resolve()
            if output == ASSETS or not output.is_relative_to(ASSETS):
                raise ValueError("交接清单须写入本机 assets/ 下")
            with output.open("x", encoding="utf-8") as target:
                target.write(report)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"S4 地图交接校验失败（{error}）\n")
    print(report, end="")


if __name__ == "__main__":
    main()
