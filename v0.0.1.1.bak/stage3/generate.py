"""读取 G 权重，生成并检查创世候选。"""

import argparse
import json
from pathlib import Path

from .model import GenesisG


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("weights", type=Path, help="创世模型 safetensors 权重")
    parser.add_argument("conditions", type=Path, help="结构化条件 JSON 文件")
    parser.add_argument("output", type=Path, help="通过检查的初态和尝试记录")
    parser.add_argument("--seed", type=int, nargs="+", required=True, help="按尝试顺序指定一到三个种子")
    args = parser.parse_args()

    try:
        model = GenesisG.load(args.weights)
        conditions = json.loads(args.conditions.read_text(encoding="utf-8"))
        result = model.attempt(conditions, args.seed)
    except (FileNotFoundError, ValueError) as error:
        parser.exit(2, f"{error}\n")
    with args.output.open("x", encoding="utf-8") as destination:
        json.dump(result, destination, ensure_ascii=False, indent=2, allow_nan=False)
        destination.write("\n")
    print(f"生成记录已保存到 {args.output}")
    raise SystemExit(0 if result["accepted"] is not None else 1)


if __name__ == "__main__":
    main()
