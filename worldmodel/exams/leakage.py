"""独立核对训练、开发、冻结考题的种子和布局族。"""

import argparse
import json
from collections.abc import Iterable, Mapping
from itertools import combinations
from pathlib import Path

from worldmodel.exams.seeds import SeedPool

SPLIT_POOLS = {
    "training": SeedPool.TRAINING,
    "development": SeedPool.DEVELOPMENT,
    "frozen": SeedPool.FROZEN,
}


def check_provenance(row: Mapping, split: str) -> None:
    seed = row.get("seed")
    layout = row.get("layout_family")
    if type(seed) is not int or seed < 0 or seed >> 61 != SPLIT_POOLS[split]:
        raise ValueError(f"{split} 种子不属于该命名空间：{seed!r}")
    if not isinstance(layout, str) or not layout or layout != layout.strip():
        raise ValueError(f"{split} 缺少有效的布局族：{layout!r}")


def audit_isolation(rows: Iterable[Mapping], frozen: Mapping) -> dict:
    seeds = {split: set() for split in SPLIT_POOLS}
    layouts = {split: set() for split in SPLIT_POOLS}

    def add(row, split):
        check_provenance(row, split)
        seeds[split].add(row["seed"])
        layouts[split].add(row["layout_family"])

    samples = 0
    for row in rows:
        split = row.get("split")
        if split not in ("training", "development"):
            raise ValueError(f"训练数据含有未知或冻结用途：{split!r}")
        add(row, split)
        samples += 1

    for group in frozen["groups"]:
        for case in group["cases"]:
            add(case, "frozen")

    for split in SPLIT_POOLS:
        if not seeds[split]:
            raise ValueError(f"{split} 缺少可核对的样本")
    for first, second in combinations(SPLIT_POOLS, 2):
        if seeds[first] & seeds[second]:
            raise ValueError(f"{first} 与 {second} 的种子有交集")
        repeated = layouts[first] & layouts[second]
        if repeated:
            raise ValueError(f"{first} 与 {second} 的布局族有交集：{sorted(repeated)}")
    return {
        "samples": samples,
        "seeds": {split: len(values) for split, values in seeds.items()},
        "layout_families": {split: len(values) for split, values in layouts.items()},
        "seed_overlaps": 0,
        "layout_family_overlaps": 0,
    }


def audit_against_frozen(rows: Iterable[Mapping]) -> dict:
    # 正式清单只在核查流程读取，制样流程只接触自己的种子和布局。
    from worldmodel.exams.grader import load_manifest

    return audit_isolation(rows, load_manifest())


def verified_manifest_rows(path: Path, manifest: Mapping) -> Iterable[dict]:
    from worldmodel.exams.generator import SAMPLE_FAMILIES, read_shard

    seen_ids = set()
    seen_shards = set()
    families = set()
    for shard in manifest["shards"]:
        name = shard["file"]
        if name in seen_shards:
            raise ValueError(f"分片重复：{name}")
        if shard.get("profile", "smoke") != manifest.get("profile", "smoke"):
            raise ValueError(f"分片配方与清单不一致：{name}")
        seen_shards.add(name)
        for row in read_shard(path.parent, shard):
            sample_id = row["id"]
            if sample_id in seen_ids:
                raise ValueError(f"样本编号重复：{sample_id}")
            seen_ids.add(sample_id)
            families.add((row["split"], row["family"]))
            yield row
    expected = {
        (split, family) for split in ("training", "development")
        for family in SAMPLE_FAMILIES
    }
    if families != expected:
        raise ValueError(f"未导出全部训练及开发样本：{sorted(expected - families)}")


def audit_manifest(path: Path) -> dict:
    from worldmodel.exams.generator import read_manifest

    path = Path(path)
    return audit_against_frozen(verified_manifest_rows(path, read_manifest(path)))


def main() -> None:
    parser = argparse.ArgumentParser(description="验证 S1 样本分片并核对冻结题隔离")
    parser.add_argument("manifest", type=Path, help="训练数据 manifest.json")
    args = parser.parse_args()
    print(json.dumps(audit_manifest(args.manifest), ensure_ascii=False))


if __name__ == "__main__":
    main()
