"""比较拆开天空、降水、闪电后的生成结果，保留第一次跑分。"""

import argparse
import json
import time
import urllib.request
from pathlib import Path

from 评测文字指令 import DIRECTORY, enum, input_text, object_schema


def weather(sky, rain=False, lightning=False):
    return {"sky": sky, "rain": rain, "lightning": lightning}


SCHEMA = object_schema({
    "biome": enum("forest", "coast", "canyon", "volcano"),
    "sky": enum("blue", "cloudy", "dark_clouds"),
    "rain": {"type": "boolean"}, "lightning": {"type": "boolean"},
    "flight": enum("fast", "normal"),
    "air": {"type": "boolean"}, "ground": {"type": "boolean"}, "fire": {"type": "boolean"},
})
SYSTEM = (
    "Translate the described world literally to JSON. biome is forest (pine), coast (castle), canyon (snow), "
    "or volcano (lava). sky is blue (sun or default), cloudy (normal overcast), or dark_clouds (storm clouds or downpour). "
    "Set rain true only for explicit precipitation. Set lightning true only for explicit lightning or thunder. "
    "Storm-cloud appearance alone can be dry. Flight is fast only when explicitly requested, otherwise normal. "
    "air and ground separately record the presence of dragons airborne or on the ground. "
    "fire is true only for dragons actually breathing fire. Lava does not count. Respect exclusions."
)


def fields(biome, sky, rain, lightning, flight, air, ground, fire):
    return {"biome": biome, **weather(sky, rain, lightning), "flight": flight,
            "air": air, "ground": ground, "fire": fire}


DEMOS = [
    ("黑压压的云笼罩海岸。平静飞行。只有一条走在地上的龙。", fields("coast", "dark_clouds", False, False, "normal", False, True, False)),
    ("Fast through rainy lava fields, no dragons anywhere.", fields("volcano", "dark_clouds", True, False, "fast", False, False, False)),
    ("Sunny canyon, one fire-breathing dragon overhead and one walking.", fields("canyon", "blue", False, False, "normal", True, True, True)),
]


def cases():
    values = []
    clouds = {"原文·建世界": weather("dark_clouds"), "中文·峡谷": weather("blue"),
              "英文·海岸": weather("dark_clouds", True), "中文·火山": weather("blue"),
              "留出·岸塔": weather("blue"), "留出·雪谷": weather("cloudy"), "留出·低云森林": weather("cloudy")}
    for file in ["文字用例.json", "扩展用例.json"]:
        for row in json.loads((DIRECTORY / file).read_text()):
            if row["mode"] == "创建":
                expected = dict(row["expected"])
                del expected["weather"]
                values.append((row["name"], input_text(row), {**expected, **clouds[row["name"]]}))
    values.extend([
        ("新题·干雷", "A coastal castle under pitch-black clouds. Lightning arcs silently through the dry sky. No dragons, and a slow approach.",
         fields("coast", "dark_clouds", False, True, "normal", False, False, False)),
        ("新题·无龙熔岩", "快速掠过熔岩河。天是蓝的，只有熔岩在发光，天上地下都没有龙。", fields("volcano", "blue", False, False, "fast", False, False, False)),
        ("新题·林间两类龙", "Pines in a downpour with booming thunder. Some dragons circle and others walk between the trees. Neither group breathes fire. Fly fast.",
         fields("forest", "dark_clouds", True, True, "fast", True, True, False)),
        ("新题·无雨黑云", "阴沉的黑色风暴云下是雪谷。云里一条飞龙，地面空无一龙。它在滑翔，没有吐火，缓缓向前。", fields("canyon", "dark_clouds", False, False, "normal", True, False, False)),
    ])
    return values


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18039")
    parser.add_argument("--output", type=Path, help="复测输出文件")
    opts = parser.parse_args()
    rows = []
    for name, text, want in cases():
        messages = [{"role": "system", "content": SYSTEM}]
        for question, answer in DEMOS:
            messages.extend([{"role": "user", "content": question}, {"role": "assistant", "content": json.dumps(answer)}])
        messages.append({"role": "user", "content": text})
        payload = {"messages": messages, "temperature": 0, "seed": 42, "max_tokens": 160, "stream": False,
                   "response_format": {"type": "json_schema", "json_schema": {"name": "scene", "strict": True, "schema": SCHEMA}}}
        req = urllib.request.Request(opts.url + "/v1/chat/completions", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        start = time.monotonic()
        with urllib.request.urlopen(req, timeout=45) as response:
            raw = json.load(response)["choices"][0]["message"]["content"]
        elapsed = round(time.monotonic() - start, 3)
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        rows.append({"case": name, "input": text, "expected": want, "answer": data, "raw": raw,
                     "passed": data == want, "seconds": elapsed})
    report = {"model": opts.model, "count": len(rows), "semantically_correct": sum(x["passed"] for x in rows),
              "rows": rows}
    destination = opts.output or DIRECTORY / (opts.model + "-天气拆分.json")
    destination.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(opts.model, report["semantically_correct"], "/", len(rows), flush=True)


if __name__ == "__main__":
    main()
