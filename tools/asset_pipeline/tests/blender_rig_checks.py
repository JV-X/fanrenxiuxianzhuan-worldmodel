"""运行：Blender -b --python-exit-code 1 --python tools/asset_pipeline/tests/blender_rig_checks.py。"""

import hashlib
import json
import math
import sys
import tempfile
from pathlib import Path

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def make_tube(name, points, radii, sides=16):
    vertices = []
    for index, point in enumerate(points):
        before = Vector(points[max(0, index - 1)])
        after = Vector(points[min(len(points) - 1, index + 1)])
        axis = (after - before).normalized()
        lateral = axis.cross(Vector((0, 0, 1))).normalized()
        if lateral.length == 0:
            lateral = Vector((1, 0, 0))
        up = lateral.cross(axis)
        for side in range(sides):
            angle = math.tau * side / sides
            radial = lateral * math.cos(angle) + up * math.sin(angle)
            vertices.append(Vector(point) + radii[index] * radial)
    faces = [tuple(range(sides - 1, -1, -1))]
    for index in range(len(points) - 1):
        for side in range(sides):
            a = index * sides + side
            b = index * sides + (side + 1) % sides
            faces.append((a, b, b + sides, a + sides))
    faces.append(tuple(range((len(points) - 1) * sides, len(points) * sides)))
    return make_mesh(name, vertices, faces)


def make_mesh(name, points, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, (), faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def dragon_fixture(directory):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    center = [(0.1 * math.sin(i / 8), 4 - i / 10, 0.55 + 0.16 * (i / 80) ** 5)
              for i in range(81)]
    radii = [0.025 + 0.16 * math.sin(math.pi * (i + 2) / 105) for i in range(81)]
    dragon = make_tube("DragonBody", center, radii)
    head = make_tube("DragonHead", [
        center[-3], (0, -4.1, 0.72), (0, -4.3, 0.71), (0, -4.48, 0.70),
    ], [0.11, 0.22, 0.18, 0.10])
    for obj in (dragon, head):
        for face in obj.data.polygons:
            face.use_smooth = True
    bpy.context.view_layer.update()
    low_x = min(p.co.x for obj in (dragon, head) for p in obj.data.vertices)
    high_x = max(p.co.x for obj in (dragon, head) for p in obj.data.vertices)
    low_y = min(p.co.y for obj in (dragon, head) for p in obj.data.vertices)
    high_y = max(p.co.y for obj in (dragon, head) for p in obj.data.vertices)
    low_z = min(p.co.z for obj in (dragon, head) for p in obj.data.vertices)
    center_x, center_y = (low_x + high_x) / 2, (low_y + high_y) / 2
    points = [[x - center_x, y - center_y, z - low_z] for x, y, z in center]
    points[-1] = [-center_x, -4.35 - center_y, 0.70 - low_z]
    (directory / "dragon-guide.json").write_text(json.dumps({
        "centerline_blender_m": points[::4],
        "segments": 24,
        "attachments": [{"mesh": "DragonHead", "bone": "Spine_24"}],
    }), encoding="utf-8")
    bpy.ops.wm.save_as_mainfile(filepath=str(directory / "dragon-fixture.blend"))


def human_fixture(directory):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    specs = [
        ("Hips", None, (0, 0, .88), (0, 0, 1.01)),
        ("Spine", "Hips", (0, 0, 1.01), (0, 0, 1.36)),
        ("Head", "Spine", (0, 0, 1.36), (0, 0, 1.69)),
    ]
    parts = []
    make_tube("Torso", [(0, 0, .82), (0, 0, .95), (0, 0, 1.16), (0, 0, 1.35)],
              [.15, .19, .19, .13])
    make_tube("HeadMesh", [(0, 0, 1.35), (0, -.01, 1.48), (0, -.01, 1.59), (0, 0, 1.67)],
              [.055, .12, .115, .04])
    for side, sign in (("Left", 1), ("Right", -1)):
        shoulder = (.16 * sign, 0, 1.22)
        elbow = (.36 * sign, 0, 1.04)
        hand = (.50 * sign, -.015, .87)
        tip = (.56 * sign, -.03, .82)
        hip = (.09 * sign, 0, .88)
        knee = (.12 * sign, -.03, .46)
        ankle = (.14 * sign, .04, .105)
        toes = (.14 * sign, -.105, .065)
        specs.extend([
            (f"{side}_UpperArm", "Spine", shoulder, elbow),
            (f"{side}_LowerArm", f"{side}_UpperArm", elbow, hand),
            (f"{side}_Hand", f"{side}_LowerArm", hand, tip),
            (f"{side}_UpperLeg", "Hips", hip, knee),
            (f"{side}_LowerLeg", f"{side}_UpperLeg", knee, ankle),
            (f"{side}_Foot", f"{side}_LowerLeg", ankle, toes),
        ])
        make_tube(f"{side}Arm", [shoulder, elbow, hand, tip], [.058, .048, .038, .025])
        make_tube(f"{side}Leg", [hip, knee, ankle, toes], [.078, .07, .047, .042])
        parts.append((f"sleeve_{side.lower()}", f"{side}_LowerArm", [
            (.29 * sign, 0, 1.1), (.37 * sign, 0, .99), (.45 * sign, 0, .83),
        ], [.073, .119, .141]))
        parts.append((f"hem_{side.lower()}", "Hips", [
            (.17 * sign, .012, .92), (.21 * sign, .06, .69), (.23 * sign, .13, .40),
        ], [.06, .064, .070]))
    parts.append(("hair", "Head", [
        (0, .07, 1.62), (0, .19, 1.39), (0, .22, 1.17),
    ], [.065, .045, .018]))
    for name, _, points, radii in parts:
        make_tube(name, points, radii)

    vectors = [vertex.co for mesh in bpy.context.scene.objects if mesh.type == "MESH"
               for vertex in mesh.data.vertices]
    center = [(min(point[axis] for point in vectors) + max(point[axis] for point in vectors)) / 2
              for axis in range(2)]
    center.append(min(point.z for point in vectors))

    def translated(points):
        return [[value - center[axis] for axis, value in enumerate(point)] for point in points]

    (directory / "human-guide.json").write_text(json.dumps({
        "bones": [{"name": name, "parent": parent, "points_blender_m": translated([start, end])}
                  for name, parent, start, end in specs],
        "secondary": [{"part": name, "mesh": name, "parent": parent,
                       "points_blender_m": translated(points)}
                      for name, parent, points, _ in parts],
    }, indent=2), encoding="utf-8")
    bpy.ops.wm.save_as_mainfile(filepath=str(directory / "human-fixture.blend"))


def test_open_seam(rig):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    obj = make_mesh(
        "Seam",
        [(0, 0, 0), (0, 1, 0), (1, 0, 0), (0, 0, 0), (0, 1, 0), (-1, 0, 0)],
        [(0, 1, 2), (4, 3, 5)],
    )
    bpy.context.view_layer.update()
    before = rig.mesh_snapshot(obj)
    obj.data.vertices[3].co.x -= 0.02
    obj.data.vertices[4].co.x -= 0.02
    obj.data.update()
    bpy.context.view_layer.update()
    after = rig.mesh_snapshot(obj)
    finding = rig.measure_deformation(before, after)
    assert finding["split_seam_vertices"] == 4, finding
    assert finding["split_seam_pairs"] == 2, finding
    assert abs(finding["max_seam_gap_m"] - 0.02) < 1e-5, finding
    assert finding["edge_stretch_over_1_5"] == 0, finding


def test_dragon_round_trip(rig, directory):
    dragon_fixture(directory)
    output = directory / "results"
    motion_path = output / "MoJiao.motion.json"
    report = rig.run_preflight(
        "mo-jiao", directory / "dragon-fixture.blend", output, "-y", None,
        directory / "dragon-guide.json", None, render=False, export=True, motion_json=motion_path,
    )
    assert report["status"] == "NEEDS_VISUAL_REVIEW", report
    assert report["bone_count"] == 24, report
    assert set(report["poses"]) == {"coil", "head-up-tail-sweep"}, report
    for pose in report["poses"].values():
        assert pose["joint_motion_m"] > 0.7, pose
        assert pose["meshes"]["DragonBody"]["split_seam_vertices"] == 0, pose
        assert pose["meshes"]["DragonBody"]["edge_ratio_p99"] < 1.25, pose
    coil = report["poses"]["coil"]["landmarks_blender_m"]
    sweep = report["poses"]["head-up-tail-sweep"]["landmarks_blender_m"]
    assert (Vector(coil["trunk"]) - Vector(sweep["trunk"])).length < 1e-5
    assert sweep["head"][2] > 1.0 and abs(sweep["tail_tip"][0]) > 1.0, sweep
    for extension in ("glb", "fbx"):
        objects, armature = rig.import_asset(output / f"rigged.{extension}")
        assert len(armature.data.bones) == 24
        assert not armature.animation_data or not armature.animation_data.action
        assert {obj.name for obj in objects} == {"DragonBody", "DragonHead"}
        low, high = rig.mesh_bounds(objects)
        assert abs(low.z) < 1e-5 and 8.4 < high.y - low.y < 8.6, (extension, low, high)
        head = next(obj for obj in objects if obj.name == "DragonHead")
        assert rig.mesh_bounds([head])[1].y < -3.5, extension
    motion = json.loads(motion_path.read_text(encoding="utf-8"))
    assert motion["schema"] == 1
    expected_digest = hashlib.sha256((output / "rigged.glb").read_bytes()).hexdigest()
    assert motion["model_sha256"] == expected_digest
    assert report["motion_manifest"]["model_sha256"] == expected_digest
    assert motion["chain_bones"] == [f"Spine_{i:02}" for i in range(1, 25)]
    assert motion["anchor_bone"] == "Spine_13"
    rest = motion["rest_landmarks_blender_m"]
    coil, sweep = motion["poses"]
    assert coil["name"] == "coil" and sweep["name"] == "head-up-tail-sweep"
    first_turn = coil["rotations"][0]
    assert first_turn == {"bone": "Spine_03", "axis_blender_world": {"x": 0, "y": 0, "z": 1}, "degrees": 11.5}
    for pose in (coil, sweep):
        anchor = pose["landmarks_blender_m"]["anchor_joint"]
        assert (Vector(tuple(anchor.values())) - Vector(tuple(rest["anchor_joint"].values()))).length < 1e-5
    assert sweep["landmarks_blender_m"]["head_joint"]["z"] > rest["head_joint"]["z"]


def test_rejects_geometry_modifier_before_export(rig, directory):
    dragon_fixture(directory)
    rig.run_preflight(
        "mo-jiao", directory / "dragon-fixture.blend", directory / "initial-results", "-y", None,
        directory / "dragon-guide.json", None, render=False, export=False,
    )
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        rig.select_active(obj)
        modifier = obj.modifiers.new("Raise geometry by 60 cm", "DISPLACE")
        modifier.direction = "Z"
        modifier.mid_level = 0
        modifier.strength = 0.6
        bpy.ops.object.modifier_move_up(modifier=modifier.name)
    for label, viewport, render in (("active", True, True), ("render-only", False, True),
                                     ("disabled", False, False)):
        for obj in bpy.context.scene.objects:
            if obj.type == "MESH":
                modifier = obj.modifiers["Raise geometry by 60 cm"]
                modifier.show_viewport = viewport
                modifier.show_render = render
        source = directory / f"dragon-displacement-{label}.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(source))
        output = directory / f"displacement-results-{label}"
        try:
            report = rig.run_preflight("mo-jiao", source, output, "-y", None, None, None,
                                       render=False, export=True)
        except ValueError as error:
            assert viewport or render, error
            assert "DISPLACE" in str(error) and "Raise geometry by 60 cm" in str(error), error
            assert not output.exists()
        else:
            assert not viewport and not render, "需要在预检、导出前拒绝启用的网格位移"
            assert report["status"] == "NEEDS_VISUAL_REVIEW"
            assert report["exports"] == ["rigged.glb", "rigged.fbx"]


def test_human_secondary(rig, directory):
    human_fixture(directory)
    output = directory / "human-results"
    report = rig.run_preflight(
        "han-li", directory / "human-fixture.blend", output, "-y", None,
        None, directory / "human-guide.json", render=False, export=False,
    )
    assert report["secondary_parts"] == ["hair", "hem_left", "hem_right", "sleeve_left", "sleeve_right"]
    assert not report["missing_secondary_parts"], report
    assert all(report["skin"][name]["unweighted_vertices"] == 0 for name in report["secondary_parts"])
    assert report["skin"]["Torso"]["vertices_trimmed_to_four_influences"] > 0
    assert all(report["poses"][pose]["joint_motion_m"] > 0.15
               for pose in ("arms-raised", "knee-bent", "turn")), report
    active_rig = bpy.context.view_layer.objects.active
    hair = bpy.data.objects["hair"]
    body = bpy.data.objects["Torso"]
    assert all(len(vertex.groups) <= 4 for vertex in body.data.vertices)
    before = {obj.name: rig.mesh_snapshot(obj) for obj in (hair, body)}
    rig.rotate_bone(active_rig, "hair_01", (1, 0, 0), 25)
    bpy.context.view_layer.update()
    hair_motion = rig.measure_deformation(before[hair.name], rig.mesh_snapshot(hair))
    torso_motion = rig.measure_deformation(before[body.name], rig.mesh_snapshot(body))
    assert hair_motion["max_vertex_motion_m"] > .15, hair_motion
    assert torso_motion["max_vertex_motion_m"] == 0, torso_motion
    for part in report["secondary_parts"]:
        assert active_rig.data.bones[f"{part}_02"].parent.name == f"{part}_01"


def main():
    import blender_rig as rig

    test_open_seam(rig)
    with tempfile.TemporaryDirectory() as folder:
        test_dragon_round_trip(rig, Path(folder))
        test_rejects_geometry_modifier_before_export(rig, Path(folder))
        test_human_secondary(rig, Path(folder))
    print("绑骨预检测试通过")


if __name__ == "__main__":
    options = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    if len(options) == 2 and options[0] in {"dragon", "human"}:
        output = Path(options[1]).resolve()
        output.mkdir(parents=True, exist_ok=True)
        fixture = dragon_fixture if options[0] == "dragon" else human_fixture
        fixture(output)
    else:
        main()
