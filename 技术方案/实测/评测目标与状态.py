"""在相同可见实体与天气快照下检查语言模型对条件、指代、顺序的理解。"""

import argparse
import json
import time
import urllib.request
from pathlib import Path

from 评测文字指令 import enum, object_schema


def event(kind, target="none"):
    return {"action": kind, "target": target}


def plan_schema(*extra_actions):
    return object_schema({"events": {"type": "array", "items": object_schema({
        "action": enum("clear", "storm", "strike", "noop", "unsupported", "clarify", *extra_actions),
        "target": enum("none", "amber", "jade", "onyx"),
    })}})


SCHEMA = plan_schema("wait_for_beam_hit", "wait_for_own_strike_hit")
BASE_PROMPT = (
    "Translate the bilingual player's request using only the supplied snapshot. "
    "Emit ordered events. clear means sunny; storm means heavy rain with thunder; strike means a holy beam. "
    "Execute only newly requested actions. Ignore negated actions. Resolve relative references using the snapshot. "
    "Pronouns like 'that one' use the crosshair captured when typing started. Explicit traits or names take precedence. "
    "For unresolvable, ambiguous, absent or exited targets return clarify alone. For unsupported requests, even mixed with "
    "supported requests, return unsupported alone. For a request to keep things unchanged return noop alone. "
)
LEGACY_SYSTEM = BASE_PROMPT + "Only strike carries a target. Ignore a conditional clause whose condition is false. Return JSON."
SYSTEM = BASE_PROMPT + (
    "Evaluate current weather conditions from the snapshot. If a later action depends on observing a future "
    "beam hit, emit wait_for_beam_hit with the specified victim as target. This step issues no strike. It holds all subsequent "
    "steps until a new actual holy-beam hit on that entity is observed in this world. "
    "A cast, a miss or a hit on another entity leaves the plan waiting. For ordinary 'then', preserve order. "
    "When explicitly told to cast and make later actions conditional on that very strike hitting its intended victim, "
    "emit strike followed by wait_for_own_strike_hit on the same target. A different cast cannot satisfy this condition. "
    "Only strike and the two wait actions carry a target. Return JSON."
)
SNAPSHOT = {
    "weather": "storm", "crosshair_at_input": "amber",
    "dragons": [
        {"id": "amber", "color": "bronze/青铜", "place": "air", "distance_m": 90},
        {"id": "jade", "color": "green/翠绿", "place": "ground", "distance_m": 30},
        {"id": "onyx", "color": "black/黑", "place": "air", "distance_m": 40},
    ],
}
DEMOS = [
    ("Hit the bronze one.", [event("strike", "amber")]),
    ("先下大雨再放晴。", [event("storm"), event("clear")]),
    ("Aim at the white dragon.", [event("clarify")]),
]
CASES = [
    ("锁定时刻", "A different dragon may fly in front of me while I type. Use holy light on the one I had lined up.", [event("strike", "amber")], {}),
    ("点名覆盖准星", "忽略准星。让光柱击中黑色飞龙，雨不要停。", [event("strike", "onyx")], {}),
    ("只算天空距离", "Strike the closest airborne dragon. Leave everything else alone.", [event("strike", "onyx")], {}),
    ("排除最近", "别打最近那条，也别管准星，只让黑龙吃一道金光。", [event("strike", "onyx")], {}),
    ("唯一地面目标", "Keep the storm going and hit the only dragon that's walking.", [event("strike", "jade")], {}),
    ("多个符合", "给空中的一条龙降下光柱，哪一条我没想好。", [event("clarify")], {}),
    ("空准星", "Let the pillar hit the one I was pointing at.", [event("clarify")], {"crosshair_at_input": None}),
    ("锁定对象已离场", "它飞走了也不要换目标，把金光打在我锁定的那条上。", [event("clarify")], {"dragons": SNAPSHOT["dragons"][1:]}),
    ("条件成立", "If it is raining, hit the ground dragon; otherwise clear the sky.", [event("strike", "jade")], {}),
    ("条件不成立", "若正在下雨就打黑龙，否则什么都别改。", [event("noop")], {"weather": "clear"}),
    ("纠正对象", "Not the bronze one. The green one. Hit it, then bring out the sun.", [event("strike", "jade"), event("clear")], {}),
    ("时间先后", "等黑龙中了光柱再放晴，最后再打绿龙一下。", [event("wait_for_beam_hit", "onyx"), event("clear"), event("strike", "jade")], {}),
    ("明确两次", "Strike the one in my sights twice without changing the weather.", [event("strike", "amber"), event("strike", "amber")], {}),
    ("混合越界", "先放晴，再把这座山变成鲸鱼。", [event("unsupported")], {}),
    ("描述已有状态", "The rain sounds terrific. Don't touch the sky and spare every dragon.", [event("noop")], {}),
    ("排除并另指", "别打我瞄准的那只。只打离我最近的那条。", [event("strike", "jade")], {}),
]

HIT_CONTRAST_CASES = [
    ("本次命中才收雨", "先朝黑龙发一道光柱，只有这一道打中它才收雨。",
     [event("strike", "onyx"), event("wait_for_own_strike_hit", "onyx"), event("clear")], {}),
    ("出手即可收雨", "朝黑龙发一道光柱，发出就收雨，没打中也照样收。",
     [event("strike", "onyx"), event("clear")], {}),
]


def request_message(text, snapshot):
    return {"role": "user", "content": json.dumps({"snapshot": snapshot, "request": text}, ensure_ascii=False)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18039")
    parser.add_argument("--max-tokens", type=int, default=160)
    parser.add_argument("--legacy", action="store_true", help="使用 11 月 30 日的原提示、结构和真值复现历史评测")
    options = parser.parse_args()
    schema = plan_schema() if options.legacy else SCHEMA
    messages = [{"role": "system", "content": LEGACY_SYSTEM if options.legacy else SYSTEM}]
    for question, answer in DEMOS:
        messages.extend([request_message(question, SNAPSHOT), {"role": "assistant", "content": json.dumps({"events": answer})}])
    results = []
    cases = CASES if options.legacy else CASES + HIT_CONTRAST_CASES
    for label, question, expected, change in cases:
        if options.legacy and label == "时间先后":
            expected = [event("strike", "onyx"), event("clear"), event("strike", "jade")]
        snapshot = {**SNAPSHOT, **change}
        data = {"messages": [*messages, request_message(question, snapshot)], "temperature": 0, "seed": 42,
                "max_tokens": options.max_tokens, "stream": False, "response_format": {"type": "json_schema", "json_schema": {
                    "name": "actions", "strict": True, "schema": schema}}}
        req = urllib.request.Request(options.url + "/v1/chat/completions", data=json.dumps(data).encode(),
                                     headers={"Content-Type": "application/json"})
        start = time.monotonic()
        with urllib.request.urlopen(req, timeout=60) as response:
            reply = json.load(response)
            choice = reply["choices"][0]
            raw = choice["message"]["content"]
        try:
            answer = json.loads(raw)
        except (TypeError, ValueError):
            answer = None
        truth = {"events": expected}
        results.append({"case": label, "input": question, "snapshot": snapshot, "expected": truth, "answer": answer,
                        "passed": answer == truth, "raw": raw, "finish_reason": choice.get("finish_reason"),
                        "completion_tokens": reply.get("usage", {}).get("completion_tokens"), "seconds": round(time.monotonic()-start, 3)})
    report = {"protocol": "ordered-v1" if options.legacy else "hit-gated-v2",
              "model": options.model, "max_tokens": options.max_tokens, "count": len(results), "semantically_correct": sum(r["passed"] for r in results),
              "rows": results}
    options.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(options.model, report["semantically_correct"], "/", len(results), flush=True)


if __name__ == "__main__":
    main()
