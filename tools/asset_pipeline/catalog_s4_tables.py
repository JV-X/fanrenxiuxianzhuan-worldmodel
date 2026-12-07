"""核对人工选帧白名单，生成 S4 本地五张总表。"""

import argparse
import json
import re
import subprocess
from pathlib import Path

from .catalog_s0 import (
    DEFAULT_CATALOG, ROOT, frame_moments, local_file, read_json, require, validate_catalog, validate_records,
)
from .catalog_s4 import CATALOG, SOURCES, batch, inventory, source_identity, status, write_json
from .catalog_s4_review import review_index


TABLE_FOR = {
    "地点": "landmarks", "地形": "landmarks", "建筑": "landmarks",
    "角色": "characters", "妖兽": "creatures", "灵虫": "creatures",
    "法宝": "items", "道具": "items", "法术": "items", "阵法": "items", "丹药": "items",
    "事件": "timecodes",
}


def build_tables(records):
    result = {key: [] for key in ("landmarks", "characters", "creatures", "items", "timecodes")}
    for row in sorted(records, key=lambda item: (item["episode"], item["asset_id"])):
        category = TABLE_FOR[row["category"]]
        if category != "timecodes":
            result[category].append(row)
        for use, frames in (
            ("原片实证", row["evidence_layers"]["原片实证"]["frames"]), ("仅验模", row["holdout"]["frames"]),
        ):
            for frame in frames:
                timecode = {
                    **frame, "episode": row["episode"], "asset_id": row["asset_id"], "use": use,
                }
                if category == "timecodes":
                    timecode["event"] = row
                result["timecodes"].append(timecode)
    result["timecodes"].sort(key=lambda row: (row["episode"], row["seconds"], row["asset_id"]))
    return result


def check_review_source(row, video):
    require(row.get("source") == source_identity(video), f"{row['asset_id']} 原片发生变化或缺少核片时的来源记录")


def build_orders(records, estimates):
    grouped = {number: [] for number in (1, 2, 3)}
    routes = {"S": "独立设定板与建模", "A": "关键资产建模", "B": "本地素体换装", "C": "优先本地母型与 Blender"}
    for row in sorted(records, key=lambda item: (item["episode"], item["asset_id"])):
        if row["episode"] <= 17 or row["category"] == "事件":
            continue
        key, tier = row["asset_id"], row["tier"]
        points = estimates.get(key, 0 if tier in {"B", "C"} else None)
        require(points is None or type(points) is int and points >= 0, f"{key} 的预算须为非负整数或空值")
        require(tier != "B" or points == 0, f"{key} 的 B 级路线须使用本地换装")
        grouped[batch(row["episode"])].append({
            "asset_id": key, "name": row["name"], "episode": row["episode"],
            "tier": tier, "route": routes[tier], "estimated_points": points,
        })
    result = []
    for number, orders in grouped.items():
        awaiting = [row["asset_id"] for row in orders if row["estimated_points"] is None]
        result.append({
            "batch": number,
            "orders": orders,
            "awaiting_estimate": awaiting,
            "total_estimated_points": None if awaiting else sum(row["estimated_points"] for row in orders),
        })
    return result


def verified_records(root, reextract):
    pilot = read_json(root / DEFAULT_CATALOG)
    validate_catalog(pilot, root, reextract)
    baseline = pilot["assets"]
    catalog = root / CATALOG / "whitelist_reviewed.json"
    reviewed_rows = read_json(catalog)["assets"] if catalog.exists() else []
    asset_ids = {row["asset_id"] for row in baseline}
    sources = inventory(root / SOURCES)
    videos = {}
    moments = {}
    for row in reviewed_rows:
        key, number = row["asset_id"], row["episode"]
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]*", key), f"编号格式有误 {key}")
        require(key not in asset_ids, f"条目编号重复 {key}")
        require(row["category"] in TABLE_FOR, f"{key} 类别未对应总表")
        require(18 <= number <= 202 and number in sources, f"{key} 缺少 S4 原片")
        asset_ids.add(key)
        require(row["evidence_layers"]["原片实证"]["status"] == "verified", f"{key} 缺少已确认原片实证")
        check_review_source(row, sources[number])
        if number in videos:
            continue
        video = local_file(root, sources[number].relative_to(root), SOURCES)
        target = root / CATALOG / "episodes" / f"{number:03}"
        index = review_index(target, source_identity(video))
        require(index and index["episode"] == number and index["video"] == video.name, f"第 {number:03} 集联系表缺失或来源不符")
        videos[number] = video
        moments[number] = frame_moments(index)
        for path in target.glob("focus-*.json"):
            focus = read_json(path)
            require(focus["episode"] == number and focus["video"] == video.name, f"{path.name} 联系表来源不符")
            moments[number].update(frame_moments(focus))
    counts = validate_records(reviewed_rows, root, CATALOG, videos, moments, reextract)
    return baseline + reviewed_rows, counts


def coverage_gaps(episodes, verified_episodes):
    return {
        "缺原片": [row["episode"] for row in episodes if not row["source"]],
        "缺转写": [row["episode"] for row in episodes if not row["transcribed"]],
        "缺联系表": [row["episode"] for row in episodes if not row["scout_ready"]],
        "缺粗查": [row["episode"] for row in episodes if row["qwen_status"] not in {"待回看", "未找到候选"}],
        "缺白名单": [row["episode"] for row in episodes if row["episode"] not in verified_episodes],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--require-full", action="store_true", help="缺少任一集的核片步骤时返回失败")
    parser.add_argument("--reextract", action="store_true", help="按记录时间码重抽所有入库帧")
    parser.add_argument("--estimates", type=Path, help="本地资产编号到预计 Tripo 点数的 JSON 对照表")
    parser.add_argument("command", choices=("verify", "export"))
    args = parser.parse_args()
    try:
        if args.require_full:
            episodes = status(args.root)
            recorded = {row["episode"] for row in episodes if row["has_whitelist_entry"]}
            missing = {label: numbers for label, numbers in coverage_gaps(episodes, recorded).items() if numbers}
            require(not missing, f"核片仍缺 {json.dumps(missing, ensure_ascii=False)}")
        records, new_counts = verified_records(args.root, args.reextract)
        tables = build_tables(records)
        verified_episodes = {row["episode"] for row in records}
        if args.require_full:
            gaps = coverage_gaps(episodes, verified_episodes)
            missing = {label: episodes for label, episodes in gaps.items() if episodes}
            require(not missing, f"核片仍缺 {json.dumps(missing, ensure_ascii=False)}")
        if args.command == "export":
            orders = build_orders(records, read_json(args.estimates) if args.estimates else {})
            target = args.root / CATALOG / "tables"
            target.mkdir(parents=True, exist_ok=True)
            for table, rows in tables.items():
                write_json(target / f"{table}.json", rows)
            write_json(args.root / CATALOG / "work_orders.json", orders)
        result = {
            "取证覆盖集数": len({row["episode"] for row in records}), "入库条目": len(records),
            "S4新增帧": new_counts, "表行数": {table: len(rows) for table, rows in tables.items()},
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except subprocess.CalledProcessError as error:
        parser.error((error.stderr or b"").decode(errors="replace").strip() or str(error))
    except (OSError, ValueError, KeyError, TypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
