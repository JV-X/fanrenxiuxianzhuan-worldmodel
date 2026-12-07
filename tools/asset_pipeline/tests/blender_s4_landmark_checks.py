"""用 Blender 检查群系拼接、路线碰撞和斜屋面实体。"""
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_qc import object_mesh_report
from blender_s4_landmarks import BIOMES, SACRED_MOUNTAIN, TIANNAN_CORE_LANDMARKS, MeshBatch, TileScene, boundary_heights
from blender_s4_landmarks import pbr_material, ravine_crossing, sacred_walkway, terrain, terrain_height
from blender_s4_landmarks import verify_core_route, verify_flight, verify_walkability
from blender_s4_landmarks import XUTIAN_PALACE, xutian_palace
from blender_s4_landmarks import LUOYUN_BREAKTHROUGH, luoyun_breakthrough
from blender_s4_landmarks import HUANGLONG_DEFENSE, huanglong_defense
from blender_s4_landmarks import YAN_FORTRESS_ROUTE, yan_fortress_route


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

entry = MeshBatch("Solid_Entry")
entry.box((0, -13.8, -.09), (2.0, 2.2, .5))
walk = verify_core_route([ground, entry.finish(green)], ((0, -17, 0), (0, -13.65, .16)))
assert walk["core_route_m"] == 3.35
assert walk["core_route_support"] == ["Solid_Entry", "Solid_Terrain"]
assert abs(walk["core_route_max_step_m"] - .16) < .01

high_entry = MeshBatch("Solid_HighEntry")
high_entry.box((0, -13.8, .10), (2.0, 2.2, .56))
try:
    verify_core_route([ground, high_entry.finish(green)], ((0, -17, 0), (0, -13.65, .38)))
except ValueError as error:
    assert "台阶过高" in str(error)
else:
    raise AssertionError("核心路线检查未识别过高台阶")

bpy.ops.wm.read_factory_settings(use_empty=True)
ring = next(layout for layout in TIANNAN_CORE_LANDMARKS if layout.id == "bloody-forbidden-ring")
scene = TileScene(ring)
terrain(scene)
ravine_crossing(scene)
scene.finish()
ground = bpy.context.scene.objects["Solid_Terrain"]
crossing = bpy.context.scene.objects["Solid_MossyLogCrossing"]
route = ring.route[5:8]
assert boundary_heights(ring.id) == heights[0]
assert terrain_height(ring.id, 7, 0) < -2
walk = verify_core_route([ground, crossing], route)
assert crossing.name in walk["core_route_support"]
try:
    verify_core_route([ground], route)
except ValueError as error:
    assert "可走地面" in str(error) or "台阶过高" in str(error)
else:
    raise AssertionError("移除巨木后仍判定可步行越过裂谷")

bpy.ops.wm.read_factory_settings(use_empty=True)
sacred, = SACRED_MOUNTAIN
scene = TileScene(sacred)
terrain(scene)
sacred_walkway(scene)
scene.finish()
ground = bpy.context.scene.objects["Solid_Terrain"]
solids = [obj for obj in bpy.context.scene.objects if obj.name.startswith("Solid_")]
assert boundary_heights(sacred.id) == heights[0]
assert terrain_height(sacred.id, 10, -15) < -.95
walk = verify_walkability(ground, solids, sacred.route)
assert set(sacred.required_route_support) <= set(walk["core_route_support"])
assert walk["core_route_max_step_m"] <= .12
try:
    verify_core_route([obj for obj in solids if obj.name != "Solid_SacredBridgeWalk"], sacred.route)
except ValueError as error:
    assert "可走地面" in str(error)
else:
    raise AssertionError("移除高架桥梁后仍判定能从居住层走到高台")
flight = verify_flight(solids, sacred.flight)
assert flight["flight_height_change_m"] >= 10
assert flight["flight_min_capsule_clearance_m"] >= .6
block = MeshBatch("Solid_FlightTest")
block.box((0, -12, 6.7), (.8, .73, 1.52))
try:
    verify_flight([*solids, block.finish(ground.data.materials[0])], sacred.flight)
except ValueError as error:
    assert "航线" in str(error)
else:
    raise AssertionError("圣山航线未识别穿过小型高空实体")

bpy.ops.wm.read_factory_settings(use_empty=True)
palace, = XUTIAN_PALACE
scene = TileScene(palace)
terrain(scene)
xutian_palace(scene)
scene.finish()
ground = bpy.context.scene.objects["Solid_Terrain"]
solids = [obj for obj in bpy.context.scene.objects if obj.name.startswith("Solid_")]
walk = verify_walkability(ground, solids, palace.route)
assert boundary_heights(palace.id) == heights[0]
assert terrain_height(palace.id, 0, 2) < -3
assert set(palace.required_route_support) <= set(walk["core_route_support"])
assert walk["core_route_max_step_m"] <= .12
anchors = {obj.name: obj.location for obj in bpy.context.scene.objects if obj.name.startswith("Mechanism_")}
assert set(anchors) == {"Mechanism_IceFlame", "Mechanism_DingRest", "Mechanism_DingRaised", "Mechanism_DingHeld"}
assert anchors["Mechanism_DingRaised"].z - anchors["Mechanism_DingRest"].z > 5
assert anchors["Mechanism_DingHeld"].y < anchors["Mechanism_DingRest"].y - 7
try:
    verify_core_route([obj for obj in solids if obj.name != "Solid_XutianRingWalk"], palace.route)
except ValueError as error:
    assert "可走地面" in str(error)
else:
    raise AssertionError("移除环坑通道后仍判定能经过取鼎台")

bpy.ops.wm.read_factory_settings(use_empty=True)
luoyun, = LUOYUN_BREAKTHROUGH
scene = TileScene(luoyun)
terrain(scene)
luoyun_breakthrough(scene)
scene.finish()
ground = bpy.context.scene.objects["Solid_Terrain"]
solids = [obj for obj in bpy.context.scene.objects if obj.name.startswith("Solid_")]
walk = verify_walkability(ground, solids, luoyun.route)
assert boundary_heights(luoyun.id) == heights[0]
assert set(luoyun.required_route_support) <= set(walk["core_route_support"])
assert walk["core_route_max_step_m"] <= .17
by_name = {obj.name: obj for obj in bpy.context.scene.objects}
assert by_name["Solid_LuoyunRoof"].type == "MESH"
assert {"Breakthrough_Dais", "Breakthrough_Soul", "Breakthrough_SkyOrigin"} <= by_name.keys()
assert by_name["Breakthrough_Soul"].location.y < by_name["Breakthrough_Dais"].location.y
assert by_name["Breakthrough_SkyOrigin"].location.z > 10
try:
    verify_core_route([obj for obj in solids if obj.name != "Solid_CaveAccessSteppingStones"], luoyun.route)
except ValueError as error:
    assert "可走地面" in str(error) or "台阶过高" in str(error)
else:
    raise AssertionError("移除过水踏石后仍判定能登上圆台")

bpy.ops.wm.read_factory_settings(use_empty=True)
defense, = HUANGLONG_DEFENSE
scene = TileScene(defense)
terrain(scene)
huanglong_defense(scene)
scene.finish()
ground = bpy.context.scene.objects["Solid_Terrain"]
solids = [obj for obj in bpy.context.scene.objects if obj.name.startswith("Solid_")]
assert boundary_heights(defense.id) == heights[0]
assert terrain_height(defense.id, 0, -12) < -3.4
walk = verify_walkability(ground, solids, defense.route)
assert set(defense.required_route_support) <= set(walk["core_route_support"])
assert walk["core_route_max_step_m"] <= .13
scene_names = {obj.name for obj in bpy.context.scene.objects}
assert {"Defense_Shield", "Defense_Disc", "Defense_TowerWest", "Defense_TowerEast", "Defense_TowerRear"} <= scene_names
try:
    verify_core_route([obj for obj in solids if obj.name != "Solid_HuanglongBridge"], defense.route)
except ValueError as error:
    assert "可走地面" in str(error) or "台阶过高" in str(error)
else:
    raise AssertionError("移除峡谷长桥后仍判定能跨谷")

bpy.ops.wm.read_factory_settings(use_empty=True)
yan, = YAN_FORTRESS_ROUTE
scene = TileScene(yan)
terrain(scene)
yan_fortress_route(scene)
scene.finish()
ground = bpy.context.scene.objects["Solid_Terrain"]
solids = [obj for obj in bpy.context.scene.objects if obj.name.startswith("Solid_")]
walk = verify_walkability(ground, solids, yan.route)
assert boundary_heights(yan.id) == heights[0]
assert terrain_height(yan.id, 0, -5) < -2
assert set(yan.required_route_support) <= set(walk["core_route_support"])
assert walk["core_route_max_step_m"] <= .13
scene_names = {obj.name for obj in bpy.context.scene.objects}
assert {"Yan_Gate", "Yan_River", "Yan_Market", "YanLanternGlass", "Solid_YanBridgeRails"} <= scene_names
try:
    verify_core_route([obj for obj in solids if obj.name != "Solid_YanTimberBridge"], yan.route)
except ValueError as error:
    assert "可走地面" in str(error) or "台阶过高" in str(error)
else:
    raise AssertionError("移除燕家堡木桥后仍判定能跨越河沟")

print(f"{bpy.app.version_string}：拼图边界、核心路线、弯屋顶、环山过木、圣山步道、虚天殿、落云宗、黄龙山和燕家堡通过")
