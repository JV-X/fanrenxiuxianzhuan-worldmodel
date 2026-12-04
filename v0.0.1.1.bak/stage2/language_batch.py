"""导出中文真值、调用本机 llama-server 和汇总独立复核。"""

import argparse
from collections import Counter
from hashlib import sha256
from ipaddress import ip_address
from itertools import islice
import json
from pathlib import Path
import re
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .language import load_language_cases
from .layouts import REGION_NAMES


REVIEW_ISSUES = frozenset({
    "negation", "reference", "scope", "tense", "order", "condition", "effort",
    "conflict", "extra", "omission", "other",
})
SYSTEM_PROMPT = (
    "你负责中文同义改写。只改写给出的原句，真值仅用来澄清原句含义，禁止把没写出来的字段、数值或动作补进句子。"
    "严格保留明确的角色、方位、地点、否定、先后、时态、动作力度，以及出手与实际命中的区别。"
    "原句有冲突或指代不明时，改写后仍保持相同冲突或相同歧义。"
    "换一种简洁自然的中文说法，只返回一个含 text 字段的 JSON 对象。"
)
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {"name": "paraphrase", "strict": True, "schema": {
        "type": "object", "properties": {"text": {"type": "string"}},
        "required": ["text"], "additionalProperties": False,
    }},
}


def _template_rows():
    for region, name in REGION_NAMES.items():
        genesis = [
            ("omitted", f"我从{name}出发。", {}),
            ("no-rain", f"我从{name}出发，那里没在下雨。", {"rain": {region: 0}}),
            ("after-rain", f"我在{name}，这里的雨刚停。", {
                "rain": {region: 0}, "recent_rain": {region: True},
            }),
            ("overcast", f"我在{name}，头顶乌云很厚。", {"cloud": {region: 0.85}}),
        ]
        for variant, text, conditions in genesis:
            yield {
                "case_id": f"template-genesis-{region}-{variant}", "mode": "genesis",
                "source": "template", "group": "regional-genesis", "text": text,
                "truth": {"status": "ready", "conditions": {"spawn_region": region, **conditions}},
            }
        play = [
            ("rain", f"只让{name}下雨。"),
            ("stop_rain", f"把{name}的雨停了，云量保留。"),
            ("clear", f"让{name}放晴。"),
            ("storm", f"让{name}起雷雨。"),
        ]
        for goal, text in play:
            yield {
                "case_id": f"template-play-{region}-{goal}", "mode": "play",
                "source": "template", "group": "regional-weather", "text": text,
                "truth": {"status": "ready", "actions": [
                    {"kind": "set_weather", "scope": "region", "region_id": region, "goal": goal},
                ]},
            }


def build_batch():
    cases = load_language_cases()
    rows = []
    for mode in ("genesis", "play"):
        for case in cases[mode]:
            rows.append({
                "case_id": case["id"], "mode": mode, "source": "authored", "group": case["group"],
                "text": case["text"], "truth": {
                    key: value for key, value in case.items() if key not in {"id", "text", "group"}
                },
            })
    return rows + list(_template_rows())


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _endpoint(url):
    parts = urlsplit(url)
    if (parts.scheme != "http" or parts.username is not None or parts.password is not None
            or parts.path not in {"", "/"} or parts.query or parts.fragment):
        raise ValueError("请输入本机 llama-server 的 HTTP 根地址")
    host = "127.0.0.1" if parts.hostname == "localhost" else parts.hostname
    try:
        address = ip_address(host)
        port = parts.port or 80
    except ValueError as error:
        raise ValueError("改写服务必须使用本机回环地址") from error
    if not address.is_loopback:
        raise ValueError("改写服务必须使用本机回环地址")
    host = f"[{address}]" if address.version == 6 else str(address)
    return f"http://{host}:{port}/v1/chat/completions"


def _candidate_hash(candidate):
    return sha256(candidate.encode("utf-8")).hexdigest()


def rewrite_row(row, url, model, *, timeout=90):
    endpoint = _endpoint(url)
    user = {"mode": row["mode"], "original": row["text"], "truth": row["truth"]}
    payload = {
        "model": model, "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
        ],
        "temperature": 0, "seed": 42, "max_tokens": 384,
        "stream": False, "response_format": RESPONSE_FORMAT,
    }
    request = Request(endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
    result = {"case_id": row["case_id"], "input": row, "endpoint": endpoint, "request": payload,
              "raw_response": None, "format_status": "request_error"}
    started = monotonic()
    try:
        opener = build_opener(ProxyHandler({}), _NoRedirect())
        with opener.open(request, timeout=timeout) as response:
            result["raw_response"] = response.read().decode("utf-8", errors="replace")
            result["http_status"] = response.status
    except HTTPError as error:
        with error:
            result["raw_response"] = error.read().decode("utf-8", errors="replace")
        result.update(http_status=error.code, error=str(error))
    except (URLError, OSError) as error:
        result["error"] = str(error)
    result["seconds"] = round(monotonic() - started, 3)
    if result.get("http_status") != 200:
        return result
    try:
        response = json.loads(result["raw_response"])
        choice = response["choices"][0]
        content = choice["message"]["content"]
        result.update(raw_content=content, finish_reason=choice.get("finish_reason"), usage=response.get("usage"))
        answer = json.loads(content)
        if not isinstance(answer, dict) or set(answer) != {"text"} or not isinstance(answer["text"], str):
            raise ValueError("回答需要且仅含字符串 text")
        candidate = answer["text"].strip()
        if not re.search(r"[\u3400-\u9fff]", candidate):
            raise ValueError("改写正文没有中文内容")
    except (ValueError, TypeError, KeyError, IndexError) as error:
        result.update(format_status="invalid", error=str(error))
    else:
        result.update(format_status="valid", candidate=candidate, candidate_sha256=_candidate_hash(candidate))
    return result


def merge_reviews(rows, decisions):
    by_case = {}
    for decision in decisions:
        case_id = decision["case_id"]
        verdict, issues = decision.get("verdict"), decision.get("issues")
        if (case_id in by_case or verdict not in {"pass", "fail"} or not isinstance(issues, list)
                or (verdict == "pass") != (not issues) or not all(issue in REVIEW_ISSUES for issue in issues)):
            raise ValueError(f"复核记录无效或重复：{case_id}")
        by_case[case_id] = decision
    checked, seen = [], set()
    formats, semantic, issue_counts = Counter(), Counter(), Counter()
    for row in rows:
        case_id = row["case_id"]
        if case_id in seen:
            raise ValueError(f"批量记录包含重复编号：{case_id}")
        seen.add(case_id)
        formats[row["format_status"]] += 1
        review = by_case.pop(case_id, None)
        if row["format_status"] != "valid":
            state = "unreviewable"
        elif row["candidate"] == row["input"]["text"].strip():
            state = "unchanged"
        else:
            state = "pending"
        if review is not None:
            if state != "pending" or review.get("candidate_sha256") != _candidate_hash(row["candidate"]):
                raise ValueError(f"复核与候选内容不匹配：{case_id}")
            state = "passed" if review["verdict"] == "pass" else "failed"
            issue_counts.update(set(review["issues"]))
        semantic[state] += 1
        checked.append({
            "case_id": case_id, "format_status": row["format_status"], "semantic_status": state,
            "candidate": row.get("candidate"), "candidate_sha256": row.get("candidate_sha256"),
            "review": review,
        })
    if by_case:
        raise ValueError(f"有复核记录找不到候选：{', '.join(sorted(by_case))}")
    return checked, {"count": len(checked), "format": dict(formats), "semantic": dict(semantic),
                     "semantic_issues": dict(sorted(issue_counts.items()))}


def read_rows(path):
    with path.open(encoding="utf-8") as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def write_rows(path, rows):
    with path.open("x", encoding="utf-8") as target:
        for row in rows:
            target.write(json.dumps(row, ensure_ascii=False) + "\n")
            target.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    export = subcommands.add_parser("export", help="导出可重复的人工真值与程序模板")
    export.add_argument("--output", required=True, type=Path)
    rewrite = subcommands.add_parser("rewrite", help="把改写请求发往本机并保存原始回答")
    rewrite.add_argument("--input", required=True, type=Path)
    rewrite.add_argument("--output", required=True, type=Path)
    rewrite.add_argument("--url", default="http://127.0.0.1:18039")
    rewrite.add_argument("--model", required=True)
    rewrite.add_argument("--limit", type=int)
    review = subcommands.add_parser("review", help="分开汇总格式检查与独立语义复核")
    review.add_argument("--input", required=True, type=Path)
    review.add_argument("--decisions", type=Path)
    review.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "export":
        write_rows(args.output, build_batch())
    elif args.command == "rewrite":
        _endpoint(args.url)
        rows = islice(read_rows(args.input), args.limit)
        write_rows(args.output, (rewrite_row(row, args.url, args.model) for row in rows))
    else:
        decisions = read_rows(args.decisions) if args.decisions else ()
        rows, summary = merge_reviews(read_rows(args.input), decisions)
        with args.output.open("x", encoding="utf-8") as target:
            json.dump({"summary": summary, "rows": rows}, target, ensure_ascii=False, indent=2)
            target.write("\n")
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main()
