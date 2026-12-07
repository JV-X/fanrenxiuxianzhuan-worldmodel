"""用本地实物验证四类 Unity 模型交接及篡改拦截。"""

import hashlib
import json
import sys
import tempfile
from pathlib import Path

from mathutils import Vector

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_qc import object_mesh_report
from blender_rig import apply_dragon_pose, import_asset, measure_deformation, mesh_snapshot, reset_pose
from blender_s4_beast_inputs import prepare_unity_inputs


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_dragon_models(destination, asset, contract):
    chain = contract["chain_bones"]
    for entry in (asset["model"], *asset["levels"]):
        source = destination / entry["file"]
        meshes, rig = import_asset(source)
        assert rig is not None and len(meshes) == 1, source
        mesh = meshes[0]
        topology = object_mesh_report(mesh, 1e-6)
        assert topology["status"] == "PASS" and not topology["normalized"]["inward_components"], source
        assert topology["source_triangles"] == entry["triangles"], source

        reset_pose(rig)
        anchor = rig.pose.bones[contract["anchor_bone"]]
        rest_anchor = anchor.matrix.copy()
        rest = mesh_snapshot(mesh)
        for pose in contract["poses"]:
            rotations = [(rotation["bone"], Vector([rotation["axis_blender_world"][axis] for axis in "xyz"]),
                          rotation["degrees"]) for rotation in pose["rotations"]]
            apply_dragon_pose(rig, chain, rest_anchor, rotations)
            delta = measure_deformation(rest, mesh_snapshot(mesh))
            assert delta["max_vertex_motion_m"] > 1.0, (source, pose["name"])
            assert delta["split_seam_vertices"] == 0, (source, pose["name"], delta)
            assert (anchor.head - rest_anchor.translation).length < 1e-4, (source, pose["name"])
            print(f"{source.name} {pose['name']}：最大位移 {delta['max_vertex_motion_m']:.3f} 米，"
                  f"开缝 {delta['split_seam_vertices']} 个顶点")


def test_unity_inputs():
    original = REPO / "assets/production/s4_batch1_tiannan/beasts"
    with tempfile.TemporaryDirectory() as temporary:
        destination = Path(temporary)
        for kind in ("tiger-puppet", "mountain-crow", "cave-spider"):
            (destination / kind).symlink_to(original / kind, target_is_directory=True)
        path = prepare_unity_inputs(REPO, destination)
        data = json.loads(path.read_text(encoding="utf-8"))
        assets = {asset["id"]: asset for asset in data["assets"]}
        assert set(assets) == {"mo-jiao", "tiger-puppet", "mountain-crow", "cave-spider"}
        for kind, count in {"mo-jiao": 24, "tiger-puppet": 19, "mountain-crow": 15, "cave-spider": 29}.items():
            asset = assets[kind]
            assert len(asset["bones"]) == count, kind
            assert len(asset["motions"]["clips"]) == 2, kind
            assert [row["name"] for row in asset["levels"]] == ["LOD0", "LOD1", "LOD2"], kind
            for entry in [asset["model"], *asset["levels"]]:
                target = destination / entry["file"]
                assert target.is_file() and sha256(target) == entry["sha256"], target
        dragon = assets["mo-jiao"]
        assert dragon["source_record"] == "ep014-mo-jiao"
        assert dragon["model"]["sha256"] == "7528eb86da341bbf4aa4aa07e581c6230d01e661d101a73211641a77bf3bd874"
        assert dragon["model"]["sha256"] != dragon["levels"][0]["sha256"]
        assert [row["triangles"] for row in dragon["levels"]] == [57546, 28772, 11508]
        motion = destination / dragon["motions"]["file"]
        assert sha256(motion) == dragon["motions"]["sha256"]
        contract = json.loads(motion.read_text())
        assert contract["model_sha256"] == dragon["model"]["sha256"]
        assert dragon["s0_evidence"]["gate_b_status"] == "NEEDS_VISUAL_REVIEW"
        assert assets["mountain-crow"]["source_record"] is None
        check_dragon_models(destination, dragon, contract)

        spider = destination / "cave-spider"
        spider.unlink()
        spider.mkdir()
        for source in (original / "cave-spider").glob("*.json"):
            (spider / source.name).symlink_to(source)
        for source in (original / "cave-spider").glob("*.glb"):
            (spider / source.name).symlink_to(source)
        broken = spider / "LOD2.glb"
        broken.unlink()
        broken.write_bytes(b"incorrect model bytes")
        previous = path.read_bytes()
        try:
            prepare_unity_inputs(REPO, destination)
        except ValueError as error:
            assert "LOD2.glb" in str(error), error
        else:
            raise AssertionError("文件指纹被篡改的 LOD 仍通过了交接校验")
        assert path.read_bytes() == previous


if __name__ == "__main__":
    test_unity_inputs()
    print("四类模型、分档及动作交接校验通过，并拦截了改写后的 LOD")
