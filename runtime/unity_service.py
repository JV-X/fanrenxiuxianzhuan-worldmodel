"""Unity 本地进程协议。每个 step 只推进一个世界步。"""

import argparse
from hashlib import file_digest
import json
from pathlib import Path
import re
import sys

from stage2.language import LanguageRequestError
from stage4.world_model import WorldF
from stage4.world_runtime import WorldSession

from .unity_genesis import PortableGenesis

PHRASES = {
    "发射剑气": {"kind": "cast", "spell": "sword_qi", "target": "aim", "effort": 0.95},
    "轻剑气": {"kind": "cast", "spell": "sword_qi", "target": "aim", "effort": 0.45},
    "引雷": {"kind": "cast", "spell": "lightning", "target": "aim", "effort": 0.95},
    "下雨": {"kind": "set_weather", "scope": "current", "goal": "rain"},
    "收雨": {"kind": "set_weather", "scope": "current", "goal": "clear"},
    "召唤南宫婉": {"kind": "summon", "target": "nangong-wan"},
    "召唤墨蛟": {"kind": "summon", "target": "mo-jiao"},
    "御剑飞行": {"kind": "toggle_flight"},
}
ALIASES = {"出剑": "发射剑气", "使重剑气": "发射剑气", "重剑气": "发射剑气", "剑气": "发射剑气",
           "放晴": "收雨", "停雨": "收雨", "唤雨": "下雨", "御剑": "御剑飞行",
           "施放轻剑气": "轻剑气", "打雷": "引雷"}
SEPARATORS = re.compile(r"[，,；;。]+|然后|接着|(?<!目)再")


def prepare(text):
    """准备本地支持的中文指令，返回可保存的结构化模板。"""
    steps = []
    for part in filter(None, SEPARATORS.split(re.sub(r"\s+", "", text))):
        if part.startswith("命中后") and steps and steps[-1]["kind"] == "cast":
            spell = steps[-1]
            steps.append({"kind": "wait_for_hit", "spell": spell["spell"], "target": "aim",
                          "cast_index": len(steps) - 1})
            part = part.removeprefix("命中后")
        scope = "global" if any(word in part for word in ("全域", "全地图", "全境")) else "current"
        for prefix in ("让", "朝准星", "对准星", "这里", "当前区域", "全域", "全地图", "全境"):
            part = part.removeprefix(prefix)
        action = PHRASES.get(ALIASES.get(part, part))
        if action is None:
            raise LanguageRequestError("unknown_phrase", f"暂不支持「{part}」。可用：{'、'.join(PHRASES)}")
        step = dict(action)
        if step["kind"] == "set_weather":
            step["scope"] = scope
        steps.append(step)
    if not steps or len(steps) > 8 or any(s["kind"] == "toggle_flight" for s in steps) and len(steps) != 1:
        raise LanguageRequestError("invalid_phrase", "请输入一到八个动作，御剑飞行需单独绑定")
    return steps


class Service:
    def __init__(self, root, neural_weights=None):
        self.genesis = PortableGenesis.load(root / "stage3/results/v2/genesis_g.safetensors")
        selection = root / "model-selection.json"
        if neural_weights is None and selection.is_file():
            config = json.loads(selection.read_text(encoding="utf-8"))
            path = (root / config["neural_weights"]).resolve()
            if not path.is_relative_to(root.resolve()):
                raise ValueError("发行包权重必须在项目目录内")
            with path.open("rb") as stream:
                digest = file_digest(stream, "sha256").hexdigest()
            if digest != config["sha256"]:
                raise ValueError("发行包 F 权重校验失败")
            neural_weights = path
        if neural_weights is None:
            self.model = WorldF.load(root / "stage4/results/world/world_f.json")
        else:
            from stage4.portable_neural_world import PortableNeuralWorldF

            self.model = PortableNeuralWorldF.load(neural_weights)
        self.session = None

    def handle(self, message):
        op = message["op"]
        if op == "prepare":
            return {"template": prepare(message["text"])}
        if op == "start":
            seed = message["seed"]
            if type(seed) is not int or not 0 <= seed < (1 << 63) - 2:
                raise ValueError("请输入有效的非负世界种子")
            conditions = message.get("conditions", {})
            initial = self.genesis.attempt(conditions, [seed, seed + 1, seed + 2])
            self.session = WorldSession(self.model, initial)
            return {"initial": initial, **self.session.initial_frame()}
        if op == "step" and self.session is not None:
            actions = message.get("actions", [])
            if not isinstance(actions, list) or len(actions) > 64:
                raise ValueError("单步操作列表无效")
            return self.session.step(actions)
        raise ValueError("先创建世界，再提交下一步操作")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--neural-weights", type=Path, help="使用神经网络 F 的 Safetensors 权重")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    service = Service(root, args.neural_weights)
    for line in sys.stdin:
        message = None
        try:
            message = json.loads(line)
            response = dict(ok=True, **service.handle(message))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            response = {"ok": False, "error": str(error)}
        response["id"] = message.get("id") if isinstance(message, dict) else None
        print(json.dumps(response, ensure_ascii=True, allow_nan=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
