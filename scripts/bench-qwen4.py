#!/usr/bin/env python3
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from threading import Barrier
from time import perf_counter
from urllib.request import Request, urlopen


PROMPTS = {
    "prose": (
        "请用中文写一篇给第一次徒步的朋友看的手册。用完整段落依次讲如何查天气、"
        "选路线、准备装备、判断何时折返，最后举一个具体例子。至少写八百字。"
    ),
    "code": (
        "请写一个 Python 标准库程序，把某个目录递归扫描成 JSON 文件清单。"
        "包含类型注解、命令行解析、扩展名过滤、错误处理和使用示例。给出完整可运行代码。"
    ),
}


def request_completion(url, model, prompt, output_tokens, start_barrier):
    request = Request(
        f"{url}/v1/chat/completions",
        data=json.dumps({
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "reasoning_effort": "none",
            "chat_template_kwargs": {"enable_thinking": False},
            "temperature": 0,
            "max_tokens": output_tokens,
            "ignore_eos": True,
            "cache_prompt": False,
            "stream": True,
            "stream_options": {"include_usage": True},
        }).encode(),
        headers={"Content-Type": "application/json"},
    )
    start_barrier.wait(timeout=20)
    started = perf_counter()
    first_text = None
    usage = timings = None
    done = False
    with urlopen(request, timeout=180) as response:
        for line in response:
            if not line.startswith(b"data: "):
                continue
            data = line[6:].strip()
            if data == b"[DONE]":
                done = True
                break
            event = json.loads(data)
            if "error" in event:
                raise RuntimeError(event["error"])
            usage = event.get("usage") or usage
            timings = event.get("timings") or timings
            if first_text is None and any(
                choice.get("delta", {}).get("content") for choice in event.get("choices", [])
            ):
                first_text = perf_counter()
    ended = perf_counter()
    if not (done and first_text and usage and timings):
        raise RuntimeError("流式响应缺少正文、结束标志、用量或服务端计时")
    if usage["completion_tokens"] != output_tokens:
        raise RuntimeError(f"预期生成 {output_tokens} 个 token，实际用量为 {usage}")
    if timings.get("cache_n", 0):
        raise RuntimeError(f"压测请求意外复用了 {timings['cache_n']} 个输入 token")
    return {
        "started": started,
        "ended": ended,
        "ttft_s": first_text - started,
        "decode_tps": timings["predicted_per_second"],
        "prompt_tokens": usage["prompt_tokens"],
        "completion_tokens": usage["completion_tokens"],
        "timings": timings,
    }


def run_batch(args, clients, prompt, output_tokens):
    barrier = Barrier(clients)
    with ThreadPoolExecutor(max_workers=clients) as pool:
        pending = [
            pool.submit(request_completion, args.url, args.model, prompt, output_tokens, barrier)
            for _ in range(clients)
        ]
        return [result.result() for result in pending]


def main():
    parser = argparse.ArgumentParser(description="通过 llama.cpp 测量 Qwen4 流式文本输出")
    parser.add_argument("--url", default="http://127.0.0.1:8088")
    parser.add_argument("--model", default="qwen4-35b-a3b")
    parser.add_argument("--clients", nargs="+", type=int, default=[1, 2, 4, 8])
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--tokens", type=int, default=128)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if min(*args.clients, args.repeats, args.tokens) < 1:
        parser.error("并发数、重复次数和输出 token 数必须为正整数")
    args.url = args.url.rstrip("/")

    print("预热模型", flush=True)
    for prompt in PROMPTS.values():
        run_batch(args, 1, prompt, min(16, args.tokens))

    with args.output.open("w", encoding="utf-8") as output:
        for clients in args.clients:
            for repeat in range(1, args.repeats + 1):
                for category, prompt in PROMPTS.items():
                    rows = run_batch(args, clients, prompt, args.tokens)
                    elapsed = max(row["ended"] for row in rows) - min(row["started"] for row in rows)
                    batch = {
                        "clients": clients,
                        "repeat": repeat,
                        "category": category,
                        "batch_tps": sum(row["completion_tokens"] for row in rows) / elapsed,
                        "ttft_s": median(row["ttft_s"] for row in rows),
                        "decode_tps": median(row["decode_tps"] for row in rows),
                        "requests": rows,
                    }
                    print(json.dumps(batch, ensure_ascii=False), file=output, flush=True)
                    print(
                        f"{clients} 路 · {category} · 第 {repeat} 轮    "
                        f"首字 {batch['ttft_s']:.2f} 秒    "
                        f"单路 {batch['decode_tps']:.2f} token/秒    "
                        f"合计 {batch['batch_tps']:.2f} token/秒",
                        flush=True,
                    )


if __name__ == "__main__":
    main()
