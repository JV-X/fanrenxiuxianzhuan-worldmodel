"""检查洞穴赤蛛的新版头胸、贴地、挂骨及独立雾焰。"""

import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_rig import mesh_snapshot
from blender_s4_beasts import build_beast, load_pose, validate_rig
from blender_s4_spider_shape import add_spider_aura, unity_aura_contract


def test_shape_levels():
    for lod in range(3):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        rig, mesh = build_beast("cave-spider", lod, spider_shape=True)
        report = validate_rig("cave-spider", rig, mesh)
        rest = mesh_snapshot(mesh).points
        assert math.isclose(float(rest[:, 2].min()), 0, abs_tol=1e-6)
        assert len(rig.data.bones) == 29
        assert rig.data.bones["Trunk"].head_local.z < .92
        assert report["unweighted_vertices"] == 0 and report["topology"]["status"] == "PASS"
        assert set(mesh["armor_spans"]) == {"EyeShield", "Thorax", "Fang.L", "Fang.R", "ForeLeg.L", "ForeLeg.R"}
        load_pose(rig, "伏地抬足")
        raised = mesh_snapshot(mesh).points
        for name, part in mesh["armor_spans"].items():
            start, stop = part["vertices"]
            bone = part["bone"]
            group = mesh.vertex_groups[bone].index
            assert all(len(v.groups) == 1 and v.groups[0].group == group for v in mesh.data.vertices[start:stop]), name
            assert np.max(np.linalg.norm(raised[start:stop] - rest[start:stop], axis=1)) > .026 or name == "Thorax", name
        assert all(metrics["split_seam_vertices"] == 0 for metrics in report["poses"].values())


def test_aura_parenting():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig, _ = build_beast("cave-spider", 2, spider_shape=True)
    effects = add_spider_aura(rig)
    assert len(effects) == 9
    initial = {effect.name: effect.matrix_world.translation.copy() for effect in effects}
    bones = {bone.name: {"tail": list(bone.tail_local)} for bone in rig.data.bones}
    contract = unity_aura_contract(bones, "f" * 64)
    assert contract["model_sha256"] == "f" * 64
    assert len(contract["anchors"]) == len(effects)
    for anchor in contract["anchors"]:
        location = initial[f"SpiderAura_{anchor['name']}"]
        assert np.allclose(list(anchor["restUnity"].values()), (-location.x, location.z, -location.y), atol=1e-6)
    for effect in effects:
        assert effect.parent == rig and effect.parent_bone == effect["effect_anchor"]
        assert effect.data.materials[0].node_tree.nodes.get("Principled Volume") is not None
    load_pose(rig, "伏地抬足")
    for effect in effects:
        delta = (effect.matrix_world.translation - initial[effect.name]).length
        if effect.parent_bone != "Trunk":
            assert delta > .012, effect.name
        else:
            assert delta < 1e-6, effect.name


if __name__ == "__main__":
    test_shape_levels()
    test_aura_parenting()
    print("赤蛛三档闭合、全模贴地、挂骨活动及独立雾焰挂骨检查通过")
