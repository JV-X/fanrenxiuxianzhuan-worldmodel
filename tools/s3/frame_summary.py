"""汇总 S3 实机帧时间，保留完整样本数和超预算帧数。"""

import argparse
import csv
import json
from math import ceil
from pathlib import Path
from statistics import fmean


def summarize(path, minimum_fps):
    with path.open(encoding="utf-8", newline="") as source:
        times = sorted(float(frame["frame_ms"]) for frame in csv.DictReader(source))
    if not times:
        raise ValueError(f"帧时间没有样本：{path}")
    budget = 1000 / minimum_fps
    limited = sum(duration > budget for duration in times)
    return {
        "samples": len(times),
        "average_fps": 1000 / fmean(times),
        "p50_ms": times[ceil(len(times) * .50) - 1],
        "p95_ms": times[ceil(len(times) * .95) - 1],
        "p99_ms": times[ceil(len(times) * .99) - 1],
        "longest_ms": times[-1],
        "target_fps": minimum_fps,
        "frames_over_budget": limited,
        "within_budget_percent": 100 * (len(times) - limited) / len(times),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--minimum-fps", type=float, default=60)
    args = parser.parse_args()
    if args.minimum_fps <= 0:
        parser.error("最低帧率必须为正数")
    print(json.dumps(summarize(args.csv, args.minimum_fps), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
