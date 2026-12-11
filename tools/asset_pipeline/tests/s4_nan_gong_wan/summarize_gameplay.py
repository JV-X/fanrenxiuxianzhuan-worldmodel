"""复用既有人形门槛，锁定南宫婉的实拍、绑定与动作指纹。"""

import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "s4_yuan_yin"))
import summarize as gameplay


if __name__ == "__main__":
    folder, actor, fingerprint, character, rig_name = sys.argv[1:]
    gameplay.CHARACTERS = {character: {
        "folder": actor, "source": f"{rig_name}/rigged.glb", "sha256": fingerprint,
    }}
    folder = Path(folder)
    baseline = os.environ.get("S4_ALLOW_FAILED_BASELINE") == "1"
    gameplay.summary(folder, baseline=baseline)
    report_path = folder / "summary.json"
    report = json.loads(report_path.read_text())
    samples = json.loads((folder / "gameplay.json").read_text())["samples"]
    for phase, checks in report["phases"].items():
        rows = [row for row in samples if row["action"] == phase]
        checks["maximum_skirt_rise_m"] = max(row.get("skirtRiseM", 0) for row in rows)
        checks["maximum_skirt_shift_m"] = max(row.get("skirtMoveM", 0) for row in rows)
        if any("skirtFallFrameMotionM" in row for row in rows):
            checks["maximum_skirt_fall_frame_motion_m"] = max(row["skirtFallFrameMotionM"] for row in rows)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    if not baseline:
        if report["camera_occluded_frames"] != 0:
            raise ValueError("动作机位有遮挡，详见逐帧回执。")
