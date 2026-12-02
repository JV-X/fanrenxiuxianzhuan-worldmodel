"""用同一套自然语言任务测量本机 llama-server。仅使用 Python 标准库。"""

import argparse
import json
import math
import re
import time
import urllib.request
from pathlib import Path
from statistics import median


DIRECTORY = Path(__file__).resolve().parent
REQUIREMENTS = DIRECTORY.parent.parent / "需求文档" / "子模块"


def enum(*choices):
    return {"type": "string", "enum": choices}


def object_schema(fields):
    return {
        "type": "object",
        "properties": fields,
        "required": list(fields),
        "additionalProperties": False,
    }


SCENE = object_schema({
    "biome": enum("forest", "coast", "canyon", "volcano"),
    "weather": enum("clear", "overcast", "storm"),
    "flight": enum("fast", "normal"),
    "air": {"type": "boolean"},
    "ground": {"type": "boolean"},
    "fire": {"type": "boolean"},
})
ACTION = object_schema({
    "events": {"type": "array", "items": enum("clear", "storm", "strike", "noop", "unsupported")}
})
SCENE_PROMPT = (
    "Describe the requested initial 3D world using the specified JSON. "
    "biome: forest=pine forest, coast=coast/castle, canyon=snowy canyon, volcano=volcanic wastes. "
    "weather: clear=sun or default, overcast=cloud cover without explicit rainfall, storm=rain or lightning. "
    "flight: fast only when requested, otherwise normal (including slow). "
    "air=dragons in the sky, ground=dragons on the ground, fire=dragons breathing fire. "
    "Set each flag only if requested; respect explicit exclusions. Return only JSON."
)
ACTION_PROMPT = (
    "Convert a user's in-world command to the requested ordered changes only. Return JSON with events. "
    "clear=bring out sun, storm=start heavy rain/thunder, strike=hit a dragon with holy light. "
    "Leave existing conditions intact unless the user asks to change them. A negated command is not an event. "
    "If no change is requested use [noop]. If a requested change is unavailable return [unsupported] alone. "
    "Do not infer a new weather change just from mentioning existing weather. Return only JSON."
)


def input_text(case):
    source = case["input"]
    if isinstance(source, str):
        return source
    content = (REQUIREMENTS / (source["requirement"] + ".md")).read_text()
    return re.findall(r"^> (.+)$", content, re.MULTILINE)[source["quote"]]


def messages_for(case, examples):
    scene = case["mode"] == "创建"
    system = SCENE_PROMPT if scene else ACTION_PROMPT
    messages = [{"role": "system", "content": system}]
    if examples:
        if scene:
            demos = [
                ("Black clouds above a pine forest. Creatures glide aloft while others walk below, all breathing fire. Fly fast.",
                 {"biome": "forest", "weather": "overcast", "flight": "fast", "air": True, "ground": True, "fire": True}),
                ("阳光下的海岸，慢慢飞。一个生物也没有。",
                 {"biome": "coast", "weather": "clear", "flight": "normal", "air": False, "ground": False, "fire": False}),
            ]
        else:
            demos = [
                ("Sunlight on the dragons, please.", {"events": ["clear"]}),
                ("雨保持原样，让金光打中目标。", {"events": ["strike"]}),
                ("Skip the beam and bring the sun back.", {"events": ["clear"]}),
                ("造一条地铁。", {"events": ["unsupported"]}),
                ("先下雨，再放晴。", {"events": ["storm", "clear"]}),
                ("Change nothing for now.", {"events": ["noop"]}),
            ]
        for prompt, output in demos:
            messages.extend([{"role": "user", "content": prompt},
                             {"role": "assistant", "content": json.dumps(output, ensure_ascii=False)}])
    return messages + [{"role": "user", "content": input_text(case)}]


def run_case(case, url, examples):
    scene = case["mode"] == "创建"
    payload = {
        "messages": messages_for(case, examples),
        "response_format": {"type": "json_schema", "json_schema": {"name": "result", "strict": True,
                                                                    "schema": SCENE if scene else ACTION}},
        "temperature": 0, "seed": 42, "max_tokens": 160, "stream": False,
    }
    req = urllib.request.Request(url + "/v1/chat/completions", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    started = time.monotonic()
    raw = None
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            result = json.load(response)
        raw = result["choices"][0]["message"]["content"]
        answer = json.loads(raw)
        truth = case["expected"] if scene else {"events": case["expected"]}
        passed = answer == truth
        detail = {"answer": answer, "raw": raw, "usage": result.get("usage"),
                  "finish_reason": result["choices"][0].get("finish_reason")}
    except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
        passed = False
        detail = {"error": str(error), "raw": raw}
    return {"case": case["name"], "mode": case["mode"], "passed": passed,
            "seconds": round(time.monotonic() - started, 3), **detail}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:18039")
    parser.add_argument("--model", required=True, help="已加载的权重标签，仅用于记录")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--examples", action="store_true", help="加入双语示范，并追加十道新题")
    options = parser.parse_args()
    cases = json.loads((DIRECTORY / "文字用例.json").read_text())
    if options.examples:
        cases.extend(json.loads((DIRECTORY / "扩展用例.json").read_text()))
    rows = []
    for case in cases:
        row = run_case(case, options.url, options.examples)
        print(options.model, row["case"], row["passed"], row["seconds"], flush=True)
        rows.append(row)
    times = sorted(row["seconds"] for row in rows)
    report = {"model": options.model, "semantically_correct": sum(row["passed"] for row in rows),
              "count": len(rows), "median_seconds": median(times),
              "p95_seconds": times[math.ceil(.95 * len(times)) - 1], "rows": rows}
    options.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
