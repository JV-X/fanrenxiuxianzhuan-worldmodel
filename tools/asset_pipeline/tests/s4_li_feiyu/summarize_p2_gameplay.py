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
    report_path = directory / "summary.json"
    report = json.loads(report_path.read_text())
    if not baseline and report["camera_occluded_frames"]:
        raise ValueError("动作机位有遮挡，详见逐帧回执。")
    if os.environ.get("S4_LFY_DRAPE") == "1":
        frames = json.loads((directory / "gameplay.json").read_text())["samples"]
        fallen = [frame for frame in frames if frame["ragdoll"]]
        report["fall_drape"] = {
            "maximum_correction_m": max(frame["robeCorrectionM"] for frame in fallen),
            "maximum_hem_frame_motion_m": max(frame["robeFrameMotionM"] for frame in fallen),
            "settled_hem_height_m": max(frame["robeHemHeightM"] for frame in fallen[-15:]),
        }
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        if not report["fall_drape"]["maximum_correction_m"] > 0:
            raise ValueError("倒地外袍修整未生效。")
