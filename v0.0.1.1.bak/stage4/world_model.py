"""从训练后的参数文件加载完整世界 F 的分模块动力学。"""

import json
from pathlib import Path


FORMAT_VERSION = "stage4-full-world-v1"
COMPONENTS = {"motion", "thermal", "atmosphere", "spell", "story", "fire"}


class WorldF:
    def __init__(self, weights=None):
        self.weights = weights

    @classmethod
    def load(cls, path):
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"缺少完整世界 F 权重：{path}")
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
        if checkpoint.get("version") != FORMAT_VERSION or set(checkpoint.get("weights", {})) != COMPONENTS:
            raise ValueError("完整世界 F 权重协议不匹配")
        return cls(checkpoint["weights"])

    def save(self, path):
        if self.weights is None or set(self.weights) != COMPONENTS:
            raise ValueError("完整世界 F 尚未拟合所有分模块权重")
        Path(path).write_text(json.dumps({"version": FORMAT_VERSION, "weights": self.weights},
                                        ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")

    def untrained(self):
        """无拟合参数基线。命令、视野仍由世界发布层接收。"""
        return type(self)()
