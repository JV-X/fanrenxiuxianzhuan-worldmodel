import importlib.util
import unittest
from pathlib import Path

import bmesh


SCRIPT = Path(__file__).resolve().parents[1] / "blender_qc.py"


class BlenderGeometryTest(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.exists(), "缺少 Blender 几何检查脚本")
        spec = importlib.util.spec_from_file_location("blender_qc", SCRIPT)
        self.qc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.qc)

    def test_real_hole_survives_welding(self):
        mesh = bmesh.new()
        try:
            bmesh.ops.create_cube(mesh, size=2)
            mesh.faces.ensure_lookup_table()
            bmesh.ops.delete(mesh, geom=[mesh.faces[0]], context="FACES_ONLY")
            result = self.qc.inspect_mesh(mesh, 1e-6)
            self.assertEqual(result["normalized"]["boundary_edges"], 4)
            self.assertEqual(result["status"], "FAIL")
        finally:
            mesh.free()

    def test_duplicated_vertices_do_not_fail_closed_mesh(self):
        mesh = bmesh.new()
        bounds = [
            ((0, 0, 0), (0, 1, 0), (1, 0, 0)),
            ((0, 0, 0), (1, 0, 0), (0, 0, 1)),
            ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
            ((0, 1, 0), (0, 0, 0), (0, 0, 1)),
        ]
        try:
            for triangle in bounds:
                mesh.faces.new([mesh.verts.new(point) for point in triangle])
            result = self.qc.inspect_mesh(mesh, 1e-6)
            self.assertEqual(result["raw"]["boundary_edges"], 12)
            self.assertEqual(result["normalized"]["boundary_edges"], 0)
            self.assertEqual(result["face_components"], 1)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(sum(edge.is_boundary for edge in mesh.edges), 12)
            report = self.qc.summarize_asset([result])
            self.assertEqual(report, "NEEDS_VISUAL_REVIEW")
        finally:
            mesh.free()

    def test_loose_geometry_and_disconnected_components_are_visible(self):
        mesh = bmesh.new()
        try:
            bmesh.ops.create_cube(mesh, size=2)
            new_verts = bmesh.ops.create_cube(mesh, size=2)["verts"]
            bmesh.ops.translate(mesh, verts=new_verts, vec=(0, 4, 0))
            mesh.verts.new((8, 0, 0))
            result = self.qc.inspect_mesh(mesh, 1e-6)
            self.assertEqual(result["face_components"], 2)
            self.assertEqual(result["largest_component_faces"], [6, 6])
            self.assertEqual(result["normalized"]["loose_vertices"], 1)
            self.assertEqual(self.qc.summarize_asset([result]), "FAIL")
        finally:
            mesh.free()


suite = unittest.defaultTestLoader.loadTestsFromTestCase(BlenderGeometryTest)
result = unittest.TextTestRunner(verbosity=2).run(suite)
if not result.wasSuccessful():
    raise RuntimeError("Blender 几何测试失败")
