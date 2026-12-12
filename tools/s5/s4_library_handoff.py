"""复核 S4 群演、四态件及法宝，再生成 S5 可按档取用的资产清单。"""

from argparse import ArgumentParser
import json
from pathlib import Path

from tools.asset_pipeline.s4_library_integrity import LEVELS, STATES, breakage, crowd, digest, props, read
from tools.s5.s4_handoff import ASSETS


BASELINE = ASSETS / "production/s4_common_kit"


def _record(root, directory, row):
    path = (directory / row["file"]).resolve(strict=True)
    return {"file": path.relative_to(root).as_posix(), "sha256": row["sha256"]}


def bind_libraries(kit):
    kit = kit.resolve(strict=True)
    if not kit.is_relative_to(ASSETS):
        raise ValueError("S4 素材基线应位于本机 assets/ 下")
    crowd_root = kit / "crowd"
    props_root = kit / "props"
    crowd_result = crowd(crowd_root, require_library=True)
    breakage_result = breakage(kit)
    props_result = props(props_root)
    if props_result["道具园通过件数"] != 17:
        raise ValueError("S5 道具交接须包括已验收的 17 件")

    crowd_inputs = crowd_root / "crowd-report.json"
    crowd_motion = crowd_root / "unity-player-motion-check.json"
    crowd_catalog = {
        variant["recipe"]["key"]: {
            "faction": variant["recipe"]["faction"],
            "levels": [_record(kit, crowd_root, lod) for lod in variant["levels"]],
        }
        for variant in read(crowd_inputs)["variants"]
    }
    breakage_catalog = {}
    for stem in ("rock", "tree", "shed", "pillar"):
        place = kit / f"{stem}-breakage"
        row = read(place / "breakage_report.json")
        levels = (row["states"], *(row["lods"][level] for level in LEVELS[1:]))
        breakage_catalog[row["kind"]] = {
            "levels": [{state: _record(kit, place, stage[state]) for state in sorted(STATES)} for stage in levels],
            "collision": _record(kit, place, row["collision"]),
        }

    props_inputs = props_root / "unity-anchor-check-spirit-pouch/inputs.json"
    props_records = read(props_inputs)
    props_catalog = {}
    for row in sorted(props_records["models"], key=lambda item: (item["asset"], item["lod"])):
        name = row["asset"]
        item = {"file": f"LOD{row['lod']}.glb", "sha256": row["sourceSha256"]}
        props_catalog.setdefault(name, []).append(_record(kit, props_root / name, item))
    formation_name = "dageng-sword-array-ep159"
    formation = read(props_root / formation_name / "asset_report.json")

    receipts = (
        crowd_inputs, crowd_motion, crowd_root / "unity-library-check/unity-library-check.json",
        kit / "unity-breakage-buildings/inputs.json", kit / "unity-breakage-buildings/unity-report.json", props_inputs,
        props_root / "unity-anchor-check-spirit-pouch/unity-prop-anchor-check.json",
    )
    return {
        "format": "s5-s4-library-handoff-v1",
        "receipts": {path.relative_to(kit).as_posix(): digest(path) for path in receipts},
        "checks": {"群演": crowd_result, "四态件": breakage_result, "法宝": props_result},
        "crowd": crowd_catalog, "breakage": breakage_catalog, "props": props_catalog,
        "formation_anchors": {formation_name: _record(kit, props_root / formation_name, formation)},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=BASELINE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        output = args.output.resolve()
        if output == ASSETS or not output.is_relative_to(ASSETS):
            raise ValueError("交接清单应写入本机 assets/ 下")
        catalog = bind_libraries(args.source)
        with output.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps(catalog, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f"S4 全库交接校验失败（{error}）\n")
    print(f"已写入 S4 群演、四态件和法宝交接清单（{output}）")


if __name__ == "__main__":
    main()
