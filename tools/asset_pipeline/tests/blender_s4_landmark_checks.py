"""用 Blender 检查群系拼接、路线碰撞和斜屋面实体。"""
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_qc import object_mesh_report
from blender_s4_landmarks import BIOMES, MeshBatch, TileScene, boundary_heights, pbr_material
from blender_s4_landmarks import terrain, terrain_height, verify_walkability


assert len(BIOMES) == 8
assert len({biome.id for biome in BIOMES}) == 8
heights = [boundary_heights(biome.id) for biome in BIOMES]
assert all(rows == heights[0] for rows in heights)
assert all(value == 0 for row in heights[0] for value in row)
for biome in BIOMES:
    assert abs(terrain_height(biome.id, 0, -17.0)) < 0.005

bpy.ops.wm.read_factory_settings(use_empty=True)
green = pbr_material("test", (.23, .31, .20), .8, "stone")
batch = MeshBatch("Solid_CurvedRoof")
batch.roof((0, 0, 3), 8.0, 5.0, 2.0)
roof = batch.finish(green)
result = object_mesh_report(roof, 1e-6)
assert result["status"] == "PASS" and result["normalized"]["inward_components"] == 0
assert tuple(round(v, 2) for v in result["world_bounds_xyz"]["max"]) == (4.0, 2.5, 5.0)

scene = TileScene(BIOMES[0])
terrain(scene)
scene.finish()
ground = bpy.context.scene.objects["Solid_Terrain"]
verify_walkability(ground, [ground, roof])
barrier = MeshBatch("Solid_TestBarrier")
barrier.box((0, -22, 0.8), (1, 1, 1.5))
try:
    verify_walkability(ground, [ground, barrier.finish(green)])
except ValueError as error:
    assert "Solid_TestBarrier" in str(error)
else:
    raise AssertionError("路线地面碰撞检查未识别挡路实体")

print(f"{bpy.app.version_string}：八群系边界与游路碰撞检查通过，弯屋顶为正向封闭网格")
