"""复用多蒙皮关卡 B 数值检查并绑定本批人物指纹。"""
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "s4_yuan_yin"))
import summarize as gameplay


if __name__ == "__main__":
    gameplay.CHARACTERS = json.loads((HERE / "characters.json").read_text())
    gameplay.summary(Path(sys.argv[1]).resolve(), baseline="--baseline" in sys.argv[2:])
