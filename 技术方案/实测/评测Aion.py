"""评测固定来源的 Aion MLX 移植，使用提示中的 schema 和严格 JSON 判分。"""

import argparse
import json
import math
import time
from pathlib import Path
from statistics import median

import mlx.core as mx
from mlx_lm import generate, load
from mlx_lm.sample_utils import make_sampler

from 评测文字指令 import ACTION, DIRECTORY, SCENE, messages_for


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("weights", type=Path, help="已核查的 Aion 本地 MLX 模型目录")
    parser.add_argument("--output-dir", type=Path, default=DIRECTORY)
    args = parser.parse_args()
    model, tokenizer = load(str(args.weights), trust_remote_code=True)
    for examples in (False, True):
        cases = json.loads((DIRECTORY / "文字用例.json").read_text())
        if examples:
            cases.extend(json.loads((DIRECTORY / "扩展用例.json").read_text()))
        rows = []
        for case in cases:
            scene = case["mode"] == "创建"
            messages = messages_for(case, examples)
            schema = SCENE if scene else ACTION
            messages[0]["content"] += "\nOutput schema: " + json.dumps(schema, separators=(",", ":"))
            prompt = tokenizer.apply_chat_template(messages, tokenize=True, add_generation_prompt=True,
                                                   current_date="2026-11-30")
            started = time.monotonic()
            raw = generate(model, tokenizer, prompt=prompt, max_tokens=160, sampler=make_sampler(temp=0))
            seconds = round(time.monotonic() - started, 3)
            try:
                answer = json.loads(raw)
            except ValueError:
                answer = None
            expected = case["expected"] if scene else {"events": case["expected"]}
            rows.append({"case": case["name"], "mode": case["mode"], "passed": answer == expected,
                         "seconds": seconds, "answer": answer, "raw": raw})
            print(case["name"], rows[-1]["passed"], seconds, flush=True)
        times = sorted(row["seconds"] for row in rows)
        report = {"model": "aion", "backend": "MLX 4bit，提示提供 schema，自由解码",
                  "semantically_correct": sum(row["passed"] for row in rows), "count": len(rows),
                  "median_seconds": median(times), "p95_seconds": times[math.ceil(.95 * len(times)) - 1],
                  "mlx_peak_bytes": mx.get_peak_memory(), "rows": rows}
        filename = "aion-示范结果.json" if examples else "aion-结果.json"
        (args.output_dir / filename).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
