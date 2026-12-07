import sys
from pathlib import Path

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_s4_props import make_prop

for asset_id, wanted in (
    ("xutian-ice-eruption-ep116", {"CrystalRoot", "BurstOrigin"}),
    ("outer-sea-transport-dais-ep121", {"ArrivalPoint", "BeamOrigin", "OuterRingPivot", "MiddleRingPivot", "InnerRingPivot"}),
    ("golden-mother-child-blades-ep011", {"SetPlacement", "MotherGrip", *(f"ChildBlade{i:02}" for i in range(1,9))}),
    ("huanglong-beam-tower-ep193", {"TowerFoot", "BeamEmitter"}),
    ("qianyin-array-disc-ep193", {"DiscGrip", "DiscFocus"}),
    ("blue-flame-ice-lotus-ep116", {"FlameBase", "FlameCore", "FlameCrown"}),
    ("inscribed-gold-talisman-ep042", {"TalismanGrip", "TalismanVfx"}),
    ("mist-trace-formation-flag-ep016", {"FlagGrip", "FlagFoot", "FlagVfx"}),
    ("high-grade-alchemy-furnace-ep029", {"FurnaceBase", "FurnaceMouth", "LidSeat"}),
    ("ep003-green-vial", {"VialGrip", "VialMouth"}),
    ("ep016-boxed-ward-disc", {"DiscVfx", "BoxHinge"}),
    ("bronze-bowl-lamps-ep058", {"LampFlame"}),
    ("xutian-tripod-ep116", {"TripodGrip", "TripodVfx"}),
    ("huangling-ding-ep194", {"TripodGrip", "TripodVfx"}),
    ("wind-thunder-wings-ep132", {"LeftWingPivot", "RightWingPivot", "BackMount", "WingVfx"}),
    ("bamboo-cloud-swords-ep087", {"SwordGrip", "LightningAnchor", "BladeTip"}),
):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    objects = make_prop(asset_id, 24)
    assert {item.name for item in objects if item.type == "EMPTY"} == wanted
    if asset_id == "xutian-ice-eruption-ep116":
        assert len(bpy.data.objects["CrystalRoot"].children) == 11
        assert len(bpy.data.objects["BurstOrigin"].children) == 34
    if asset_id == "outer-sea-transport-dais-ep121":
        for prefix in ("Outer", "Middle", "Inner"):
            band = bpy.data.objects[prefix + "RuneBand"]
            assert band.parent == bpy.data.objects[prefix + "RingPivot"]
            # 任一面的中心都应位于带身，排除封死环孔的端盖。
            assert min(face.center.xy.length for face in band.data.polygons) > .65
        beam = bpy.data.objects["BeamOrigin"]
        assert {child.name for child in beam.children} == {"TransportLightCore", "TransportLightMantle"}
    if asset_id == "golden-mother-child-blades-ep011":
        mother=bpy.data.objects["MotherGrip"]
        for i in range(1,9):
            node=bpy.data.objects[f"ChildBlade{i:02}"]
            assert node.parent==mother and len(node.children)==3
    for obj in (item for item in objects if item.type == "MESH"):
        if asset_id == "blue-flame-ice-lotus-ep116":
            assert obj.parent.name == ("FlameBase" if obj.name.startswith("IcePetal") else "FlameCore")
        if asset_id == "high-grade-alchemy-furnace-ep029":
            moves_with_lid = obj.name.startswith("Lid") or "Pendant" in obj.name
            assert (obj.parent is not None) == moves_with_lid, obj.name
            if moves_with_lid:
                assert obj.parent.name == "LidSeat", obj.name
        if asset_id == "wind-thunder-wings-ep132":
            prefix = "Left" if obj.name.startswith("Left") else "Right"
            assert obj.parent.name == f"{prefix}WingPivot"
        mesh = bmesh.new()
        try:
            mesh.from_mesh(obj.data)
            assert mesh.calc_volume(signed=True) > 0, obj.name
            assert all(edge.is_manifold and edge.is_contiguous for edge in mesh.edges), obj.name
            assert obj.data.uv_layers and obj.data.materials, obj.name
        finally:
            mesh.free()

print("道具与静态特效挂点闭合检查通过")
