import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_rig import mesh_snapshot
from blender_s4_beasts import ARCHETYPES, add_animations, build_beast, load_pose, validate_rig

for kind, limbs, tip_names in (
    ("tiger-puppet", "Leg", {"LegFront.L.02", "LegFront.R.02", "LegRear.L.02", "LegRear.R.02"}),
    ("mountain-crow", "Wing", {"Wing.L.02", "Wing.R.02"}),
    ("cave-spider", "Leg", {f"Leg{index}.{side}.02" for index in range(1, 5) for side in ("L", "R")}),
):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig, mesh = build_beast(kind, 2)
    bones = rig.data.bones
    assert {b.name for b in bones if b.name.startswith(limbs) and b.name.endswith(".02")} == tip_names
    assert len([bone for bone in bones if bone.parent is None]) == 1
    rest = mesh_snapshot(mesh)
    for pose in ARCHETYPES[kind]["moves"]:
        load_pose(rig, pose)
        moved = mesh_snapshot(mesh)
        assert np.max(np.linalg.norm(moved.points - rest.points, axis=1)) > 0.12
    report = validate_rig(kind, rig, mesh)
    assert report["unweighted_vertices"] == 0
    assert report["topology"]["status"] == "PASS"
    assert all(not p["split_seam_vertices"] and not p["edge_stretch_over_1_5"] for p in report["poses"].values())
    add_animations(kind, rig)
    tracks = rig.animation_data.nla_tracks
    assert len(tracks) == 2
    for track in tracks:
        track.mute = True
    for track in tracks:
        track.mute = False
        bpy.context.scene.frame_set(7)
        moved = mesh_snapshot(mesh)
        assert np.max(np.linalg.norm(moved.points - rest.points, axis=1)) > .12, track.name
        track.mute = True


print("四足／飞禽／多足骨骼、关节动作及闭合蒙皮测试通过")
