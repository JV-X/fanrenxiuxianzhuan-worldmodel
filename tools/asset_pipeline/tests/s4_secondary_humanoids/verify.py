"""复核次级人形导出的正式文件、三档回读和输入图集。"""

import argparse
import hashlib
import json
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(directory):
    report = json.loads((directory / "rig-report.json").read_text())
    levels = report["levels"]
    assert list(levels) == ["LOD0", "LOD1", "LOD2"]
    triangles = [entry["triangles"] for entry in levels.values()]
    assert triangles[0] > triangles[1] > triangles[2] > 0
    for level, result in levels.items():
        assert digest(directory / "lod" / f"{level}.glb") == result["sha256"]
        assert result["base_color"] == report["source_base_color"]
        assert result["base_color"]["size"] == [4096, 4096]
        assert result["mapped_bone_names"] == levels["LOD0"]["mapped_bone_names"]
        assert len(result["mapped_bone_names"]) >= 21
        assert result["surface_shells"] == levels["LOD0"]["surface_shells"]
        assert 1.77 <= result["height_m"] <= 1.85
        assert abs(result["bottom_m"]) < .025
        assert result["maximum_weight_error"] < 1e-5
        for mesh in result["meshes"]:
            assert mesh["status"] == "PASS"
            assert all(shell["winding"] == "outward" for shell in mesh["components"])
    assert report["source_triangles"] == report["exterior_faces_kept"] + report["exterior_faces_removed"]
    assert report["repaired_parts"]
    assert max(part["max_exterior_drift_m"] for part in report["repaired_parts"]) <= .002
    assert all(row["passed"] for row in levels["LOD0"]["blender_poses"]["poses"].values())
    assert digest(Path(report["source"])) == report["source_sha256"]
    return report


def verify_unity(directory, report, take):
    gameplay = directory / "gameplay-check"
    unity = json.loads((gameplay / "unity-import.json").read_text())
    assert unity["passed"] and len(unity["levels"]) == 3
    expected_motions = {"idle", "walk", "run", "jump", "sword-swing", "hit-reaction"}
    for level in unity["levels"]:
        reference = report["levels"][level["level"]]
        assert level["sha256"] == reference["sha256"] and level["triangles"] == reference["triangles"]
        assert level["passed"] and level["validHumanoid"] and level["humanoidBones"] == 21
    for angle in ("front", "rear"):
        run = gameplay / f"{take}-{angle}"
        raw = json.loads((run / "gameplay.json").read_text())
        summary = json.loads((run / "summary.json").read_text())
        assert raw["graphics"] == "Metal" and raw["frames"] == 360 and raw["captured"] and not raw["error"]
        assert not raw.get("diagnosticHideBoots", False)
        assert raw["sourceSha256"] == summary["source_sha256"] == report["levels"]["LOD0"]["sha256"]
        assert summary["camera_angle"] == f"{angle}-oblique" and summary["camera_occluded_frames"] == 0
        assert summary["ground_check_passed"] and summary["attack_passed"]
        assert set(summary["clip_hashes"]) == expected_motions
        for name, fingerprint in summary["clip_hashes"].items():
            assert fingerprint == digest(Path("assets/production/s0_benchmarks/unity-input/Motions") / f"{name}.fbx")
        assert (run / "gameplay.mp4").stat().st_size > 0
        assert (run / "关键帧对照.jpg").stat().st_size > 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs="+")
    parser.add_argument("--unity-take")
    args = parser.parse_args()
    for directory in args.directories:
        verified = verify(directory)
        if args.unity_take:
            verify_unity(directory, verified, args.unity_take)
        print(verified["character"], {level: result["triangles"] for level, result in verified["levels"].items()})
