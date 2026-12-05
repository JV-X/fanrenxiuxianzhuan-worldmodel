"""用真实 GLB 导入与导出检查 Blender 关卡 A。"""

import hashlib
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import bpy


TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
import blender_qc as qc

PROFILE = {
    "dimensions_min_m": [1.9, 1.9, 1.9],
    "dimensions_max_m": [2.1, 2.1, 2.1],
    "front_axis": "-Y",
    "ground_tolerance_m": 0.02,
    "max_components": 1,
}


def add_textured_material(mesh):
    material = bpy.data.materials.new("PBR Fixture")
    if material.node_tree is None:
        material.use_nodes = True
    tree = material.node_tree
    shader = tree.nodes.get("Principled BSDF")

    def image_socket(name, color, space):
        image = bpy.data.images.new(name, width=2, height=2)
        image.generated_color = color
        image.colorspace_settings.name = space
        image.pack()
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = image
        return node.outputs["Color"]

    tree.links.new(
        image_socket("Albedo", (0.3, 0.4, 0.6, 1), "sRGB"), shader.inputs["Base Color"]
    )
    normal = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(image_socket("Normal", (0.5, 0.5, 1, 1), "Non-Color"), normal.inputs["Color"])
    tree.links.new(normal.outputs["Normal"], shader.inputs["Normal"])
    packed = tree.nodes.new("ShaderNodeSeparateColor")
    tree.links.new(
        image_socket("Metallic Roughness", (1, 0.55, 0.25, 1), "Non-Color"),
        packed.inputs["Color"],
    )
    tree.links.new(packed.outputs["Green"], shader.inputs["Roughness"])
    tree.links.new(packed.outputs["Blue"], shader.inputs["Metallic"])
    mesh.data.materials.append(material)


def add_armature(mesh):
    bpy.ops.object.armature_add(location=(0, 0, 0))
    rig = bpy.context.object
    rig.name = "Fixture Rig"
    bpy.ops.object.mode_set(mode="EDIT")
    root = rig.data.edit_bones[0]
    root.name = "Root"
    tip = rig.data.edit_bones.new("Tip")
    tip.head = root.tail
    tip.tail = (0, 0, 2)
    tip.parent = root
    tip.use_connect = True
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh.parent = rig
    modifier = mesh.modifiers.new("Skin", "ARMATURE")
    modifier.object = rig
    groups = [mesh.vertex_groups.new(name=name) for name in ("Root", "Tip")]
    for vertex in mesh.data.vertices:
        tip_weight = vertex.co.z / 2
        groups[0].add([vertex.index], 1 - tip_weight, "REPLACE")
        groups[1].add([vertex.index], tip_weight, "REPLACE")


def create_glb(path, *, textures=True, rigged=False, fragments=False, offset=0, inward=False, smooth=True):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, location=(0, 0, 1 + offset))
    mesh = bpy.context.object
    mesh.name = "Fixture"
    if inward:
        mesh.data.flip_normals()
    for polygon in mesh.data.polygons:
        polygon.use_smooth = smooth
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)
    if textures:
        add_textured_material(mesh)
    if rigged:
        # 绑定前网格以 Blender Z=0 落地，骨骼覆盖 Z=0 到 2。
        add_armature(mesh)
    if fragments:
        bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=0.07, location=(0, 0, 2.3))
        fragment = bpy.context.object
        fragment.data.materials.append(mesh.data.materials[0])
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", export_yup=True)


def visual_review(path, verdict="PASS", front_axis="-Y"):
    return {
        "asset_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "visual_verdict": verdict,
        "front_axis": front_axis,
        "findings": [{"part": "轮廓", "status": verdict.lower(), "notes": "程序样件的可控外形复核。"}],
    }


class BlenderGateTest(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self.reset_scene)
        self.path = FIXTURES_DIR / f"{self._testMethodName}.glb"

    @staticmethod
    def reset_scene():
        bpy.ops.wm.read_factory_settings(use_empty=True)

    def report(self, *, profile=PROFILE, review=None, stage="production"):
        return qc.inspect_asset(self.path, 1e-6, profile=profile, visual_review=review, stage=stage)

    def test_rigged_lods_preserve_material_skin_and_close_mesh(self):
        create_glb(self.path, rigged=True)
        review = visual_review(self.path)
        output = FIXTURES_DIR / "lods"
        result = qc.run_gate(self.path, 1e-6, profile=PROFILE, visual_review=review, lod_dir=output)
        self.assertEqual(result["asset_status"], "PASS")
        levels = [result["lods"][level] for level in ("LOD0", "LOD1", "LOD2")]
        triangles = [level["triangles"] for level in levels]
        self.assertEqual(triangles[0], 960)
        self.assertGreater(triangles[0], triangles[1])
        self.assertGreater(triangles[1], triangles[2])
        maps = result["checks"]["pbr"]["primitives"][0]["maps"]
        self.assertEqual(tuple(maps["normal"]["resolution_px"]), (2, 2))
        for level in levels:
            lod_file = output / level["file"]
            self.assertEqual(level["status"], "PASS")
            self.assertEqual(level["sha256"], hashlib.sha256(lod_file.read_bytes()).hexdigest())
            bpy.ops.wm.read_factory_settings(use_empty=True)
            bpy.ops.import_scene.gltf(filepath=str(lod_file))
            mesh = next(obj for obj in bpy.context.scene.objects if obj.type == "MESH")
            self.assertEqual({group.name for group in mesh.vertex_groups}, {"Root", "Tip"})
            self.assertTrue(all(any(group.weight > 0 for group in vertex.groups) for vertex in mesh.data.vertices))
            self.assertAlmostEqual(sum(group.weight for group in mesh.data.vertices[0].groups), 1, places=4)
            self.assertEqual(mesh.data.materials[0].name, "PBR Fixture")
            self.assertIsNotNone(next(mod for mod in mesh.modifiers if mod.type == "ARMATURE").object)
        self.assertEqual(self.report(review=None)["asset_status"], "NEEDS_VISUAL_REVIEW")

    def test_closed_mesh_rejected_by_matching_visual_evidence(self):
        create_glb(self.path)
        output = FIXTURES_DIR / "rejected_lods"
        result = qc.run_gate(
            self.path, 1e-6, profile=PROFILE, visual_review=visual_review(self.path, verdict="FAIL"),
            lod_dir=output,
        )
        self.assertEqual(result["meshes"][0]["normalized"]["boundary_edges"], 0)
        self.assertEqual(result["asset_status"], "FAIL")
        self.assertEqual(result["checks"]["visual_review"]["status"], "FAIL")
        self.assertFalse(output.exists())

    def test_hard_normal_seams_remain_closed_after_decimation(self):
        create_glb(self.path, smooth=False)
        result = qc.run_gate(
            self.path, 1e-6, profile=PROFILE, visual_review=visual_review(self.path),
            lod_dir=FIXTURES_DIR / "hard_seam_lods",
        )
        self.assertEqual(result["asset_status"], "PASS", result.get("lod_export_error"))
        self.assertGreater(result["meshes"][0]["raw"]["boundary_edges"], 0)
        self.assertEqual(result["lods"]["LOD2"]["face_components"], 1)
        self.assertLess(result["lods"]["LOD2"]["triangles"], 300)

    def test_changed_asset_cannot_reuse_pass_review(self):
        create_glb(self.path)
        review = visual_review(self.path)
        review["asset_sha256"] = "0" * 64
        self.assertEqual(self.report(review=review)["asset_status"], "NEEDS_VISUAL_REVIEW")

    def test_fragment_floor_and_scale_fail_independently(self):
        create_glb(self.path, offset=0.1, fragments=True)
        result = self.report(review=visual_review(self.path))
        self.assertEqual(result["asset_status"], "FAIL")
        self.assertEqual(result["checks"]["components"]["status"], "FAIL")
        self.assertEqual(result["checks"]["ground"]["status"], "FAIL")
        self.assertEqual(result["checks"]["dimensions"]["status"], "FAIL")

    def test_forward_mismatch_fails_with_correct_floor(self):
        create_glb(self.path)
        result = self.report(review=visual_review(self.path, front_axis="+Y"))
        self.assertEqual(result["checks"]["ground"]["status"], "PASS")
        self.assertEqual(result["checks"]["orientation"]["status"], "FAIL")

    def test_reference_preview_uses_fixed_white_balance(self):
        create_glb(self.path)
        output = FIXTURES_DIR / "neutral_preview"
        paths = qc.render_neutral_views(self.path, output, "-Y", resolution=128)
        self.assertEqual(set(paths), {"front", "back", "side"})
        for path in paths.values():
            self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        scene = bpy.context.scene
        self.assertTrue(scene.view_settings.use_white_balance)
        self.assertEqual(scene.view_settings.white_balance_temperature, 6500)

    def test_missing_maps_fail_production_and_allow_whitebox(self):
        create_glb(self.path, textures=False)
        review = visual_review(self.path)
        self.assertEqual(self.report(review=review)["checks"]["pbr"]["status"], "FAIL")
        self.assertEqual(self.report(review=review, stage="whitebox")["asset_status"], "PASS")

    def test_corrupt_embedded_normal_is_rejected(self):
        create_glb(self.path)
        data = bytearray(self.path.read_bytes())
        json_size = struct.unpack_from("<I", data, 12)[0]
        document = json.loads(data[20:20 + json_size])
        normal_index = document["materials"][0]["normalTexture"]["index"]
        image_index = document["textures"][normal_index]["source"]
        image_view = document["bufferViews"][document["images"][image_index]["bufferView"]]
        start = 28 + json_size + image_view.get("byteOffset", 0)
        length = image_view["byteLength"]
        data[start:start + length] = bytes(length)
        self.path.write_bytes(data)

        output = FIXTURES_DIR / "corrupt_texture_lods"
        result = qc.run_gate(
            self.path, 1e-6, profile=PROFILE, visual_review=visual_review(self.path), lod_dir=output,
        )
        self.assertEqual(result["checks"]["visual_review"]["status"], "PASS")
        self.assertEqual(result["checks"]["pbr"]["status"], "FAIL")
        self.assertEqual(result["checks"]["pbr"]["primitives"][0]["missing"], ["normal"])
        self.assertEqual(result["asset_status"], "FAIL")
        self.assertFalse(output.exists())

    def test_inward_shell_is_detected_and_corrected_on_export(self):
        create_glb(self.path, inward=True)
        result = qc.run_gate(
            self.path, 1e-6, profile=PROFILE, visual_review=visual_review(self.path),
            lod_dir=FIXTURES_DIR / "inward_lods",
        )
        self.assertEqual(result["asset_status"], "PASS")
        self.assertEqual(result["meshes"][0]["normalized"]["inward_components"], 1)
        lod0 = FIXTURES_DIR / "inward_lods" / result["lods"]["LOD0"]["file"]
        exported = qc.inspect_asset(lod0, 1e-6, profile=PROFILE)
        self.assertEqual(exported["meshes"][0]["normalized"]["inward_components"], 0)
        mesh = next(obj.data for obj in bpy.context.scene.objects if obj.type == "MESH")
        self.assertTrue(all(
            mesh.corner_normals[loop].vector.dot(poly.normal) > 0
            for poly in mesh.polygons for loop in poly.loop_indices
        ))
        self.assertEqual(self.report()["meshes"][0]["normalized"]["inward_components"], 1)


def run():
    global FIXTURES_DIR
    with tempfile.TemporaryDirectory() as temp_dir:
        args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
        FIXTURES_DIR = Path(args[0]).resolve() if args else Path(temp_dir)
        FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(BlenderGateTest)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        if not result.wasSuccessful():
            raise RuntimeError("Blender 关卡 A 检查失败")


if __name__ == "__main__":
    run()
