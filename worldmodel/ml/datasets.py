"""读取通过来源核查的正式训练与开发样本。"""

from collections.abc import Iterable, Iterator
from pathlib import Path

import numpy as np

from worldmodel.exams.generator import SAMPLE_FAMILIES, read_manifest, read_shard
from worldmodel.exams.leakage import audit_against_frozen, verified_manifest_rows


_CRITICAL_THRESHOLDS = ("ignition", "extinction", "wet_heat", "ice_load")


def critical_weight(row: dict) -> float:
    return 4. if row.get("threshold_side") in ("above", "below") else 1.


def fit_normalizer(training_features: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """从训练特征计算中心和尺度，供训练、开发和部署共用。"""
    features = np.asarray(training_features, dtype=np.float32)
    if features.ndim != 2 or not features.size or not np.isfinite(features).all():
        raise ValueError("标准化需要非空、有限的二维训练特征")
    mean = features.mean(axis=0, dtype=np.float64).astype(np.float32)
    scale = features.std(axis=0, dtype=np.float64).astype(np.float32)
    return mean, np.where(scale > 1e-6, scale, 1.).astype(np.float32)


class AuditedDataset:
    def __init__(self, manifests: Iterable[Path]):
        paths = tuple(Path(path).resolve() for path in manifests)
        if not paths or len(set(paths)) != len(paths):
            raise ValueError("需要至少一份正式清单，清单路径不能重复")
        self._batches = tuple((path, read_manifest(path)) for path in paths)
        if any(manifest.get("profile") != "training" for _, manifest in self._batches):
            raise ValueError("只接受 --profile training 导出的正式制样清单")
        pairs = set()
        self.seed_ids = set()
        self.layout_families = set()
        self.audit = audit_against_frozen(self._verified_rows(pairs))
        expected = {
            (split, threshold, side)
            for split in ("training", "development")
            for threshold in _CRITICAL_THRESHOLDS
            for side in ("below", "above")
        }
        if missing := expected - pairs:
            raise ValueError(f"缺少 12 步临界双侧样本：{sorted(missing)}")

    def _verified_rows(self, pairs) -> Iterator[dict]:
        seen = set()
        for path, manifest in self._batches:
            for row in verified_manifest_rows(path, manifest):
                if row["id"] in seen:
                    raise ValueError(f"不同批次的样本编号重复：{row['id']}")
                seen.add(row["id"])
                self.seed_ids.add(row["seed"])
                self.layout_families.add(row["layout_family"])
                if row.get("threshold") in _CRITICAL_THRESHOLDS and row.get("horizon_ticks", 0) >= 12:
                    pairs.add((row["split"], row["threshold"], row.get("threshold_side")))
                yield row

    def rows(self, split: str, family: str) -> Iterator[dict]:
        if split not in ("training", "development") or family not in SAMPLE_FAMILIES:
            raise ValueError("样本用途或类型无效")
        for path, manifest in self._batches:
            for shard in manifest["shards"]:
                if shard["split"] == split and shard["family"] == family:
                    yield from read_shard(path.parent, shard)
