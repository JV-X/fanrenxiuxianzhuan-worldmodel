"""按既有人形门槛核对紫灵实拍并约束绑骨指纹。"""

import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "s4_yuan_yin"))
import summarize as gameplay


if __name__ == "__main__":
    folder, actor, fingerprint = sys.argv[1:4]
    rig = sys.argv[4] if len(sys.argv) > 4 else "rig-local-v3"
    gameplay.CHARACTERS = {"zi-ling": {
        "folder": actor, "source": f"{rig}/ZiLing-P2-rigged.glb", "sha256": fingerprint,
    }}
    folder = Path(folder)
    baseline = os.environ.get("S4_ALLOW_FAILED_BASELINE") == "1"
    gameplay.summary(folder, baseline=baseline)
    if not baseline:
        report = json.loads((folder / "summary.json").read_text())
        assert report["camera_occluded_frames"] == 0, "镜头视线受挡，详见逐帧回执。"
