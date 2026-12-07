"""验证噬金虫三档模型、个体聚散运动与 GLB 回读。"""

import sys
import tempfile
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_qc import glb_document, pbr_check
from blender_s4_gold_swarm import build_swarm, export_swarm, insect_meshes, swarm_sample, verify_roundtrip


def test_swarm_paths():
    start = np.array([pose.location for pose in swarm_sample("gather", 0, 54)])
    gathered = np.array([pose.location for pose in swarm_sample("gather", 1.5, 54)])
    end = np.array([pose.location for pose in swarm_sample("gather", 4, 54)])
    assert np.allclose(start, end)
    assert np.count_nonzero(np.linalg.norm(start - gathered, axis=1) > .3) >= 48
    assert np.max(np.abs(gathered[:, 0])) >= 2.25
    assert np.allclose(gathered[:18], [pose.location for pose in swarm_sample("gather", 1.5, 18)])
    stream = np.array([pose.location for pose in swarm_sample("dash", 2, 54)])
    bands = stream[np.argsort(stream[:, 2])].reshape(3, 18, 3)
    assert all(np.ptp(band[:, 2]) < .7 for band in bands)
    assert np.min(np.diff(bands[:, :, 2].mean(axis=1))) > .75
    assert np.mean(np.linalg.norm(stream - start, axis=1)) > 1
    assert np.min(stream[:, 2]) > .2


def test_roundtrip():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "swarm.glb"
        meshes = insect_meshes(2)
        root, agents = build_swarm(meshes, 18)
        export_swarm(path, root, agents)
        document = glb_document(path)
        assert {item["name"] for item in document["animations"]} == {"gather", "dash"}
        assert pbr_check(path, document, "production")["status"] == "PASS"
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
        insect = bpy.data.objects["Insect_001"]
        wing = bpy.data.objects["Insect_001_WingL"]
        for obj in bpy.context.scene.objects:
            if obj.animation_data:
                obj.animation_data.action = None
                for track in obj.animation_data.nla_tracks:
                    track.mute = track.name != "gather"
        first = round(insect.animation_data.nla_tracks["gather"].strips[0].frame_start)
        bpy.context.scene.frame_set(first)
        start, wing_start = insect.location.copy(), wing.rotation_quaternion.copy()
        bpy.context.scene.frame_set(first + 36)
        assert (insect.location - start).length > .3
        assert wing.rotation_quaternion.rotation_difference(wing_start).angle > .2
        result = verify_roundtrip(path, 18)
        assert result["motions"]["dash"]["mean_agent_travel_m"] > 4


if __name__ == "__main__":
    test_swarm_paths()
    test_roundtrip()
    print("噬金虫聚散、三束掠过、LOD 个体一致与 GLB 动作回读通过")
