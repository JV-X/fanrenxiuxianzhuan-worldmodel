"""校验厉飞雨 P2 独立场的模型指纹、实拍和动作数值。"""

import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "s4_yuan_yin"))
import summarize as gameplay


if __name__ == "__main__":
    directory, actor, fingerprint, character, rig_name = sys.argv[1:]
    gameplay.CHARACTERS = {character: {
        "folder": actor, "source": f"{rig_name}/rigged.glb", "sha256": fingerprint,
    }}
    directory = Path(directory)
    baseline = os.environ.get("S4_ALLOW_FAILED_BASELINE") == "1"
    gameplay.summary(directory, baseline=baseline)
    report = json.loads((directory / "summary.json").read_text())
    if not baseline and report["camera_occluded_frames"]:
        raise ValueError("动作机位有遮挡，详见逐帧回执。")
