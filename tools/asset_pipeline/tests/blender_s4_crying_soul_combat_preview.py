"""用固定相机预览啼魂参战候选的实际 GLB。"""

from pathlib import Path
import sys
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blender_qc import load_glb
from blender_s4_crying_soul_combat import CLIP, FPS, LAST_FRAME

candidate = Path(sys.argv[sys.argv.index("--") + 1])
load_glb(candidate / "LOD0.glb")
scene = bpy.context.scene
rig = next(obj for obj in scene.objects if obj.type == "ARMATURE")
rig.animation_data.action = None
tracks = rig.animation_data.nla_tracks
for track in tracks:
    track.mute = track.name != CLIP
start = round(tracks[CLIP].strips[0].frame_start)
scene.frame_start, scene.frame_end, scene.render.fps = start, start + LAST_FRAME - 1, FPS
scene.render.engine = "CYCLES"
scene.cycles.samples = 5
scene.cycles.use_denoising = True
scene.render.resolution_x, scene.render.resolution_y = 560, 504
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
world = bpy.data.worlds.new("Neutral Scene")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (.24, .27, .30, 1)
world.node_tree.nodes["Background"].inputs["Strength"].default_value = .52
scene.world = world
floor = bpy.data.materials.new("Neutral Ground")
floor.use_nodes = True
floor.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (.13, .14, .16, 1)
bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, -.008))
bpy.context.object.data.materials.append(floor)
for label, position, strength, size in (("Key", (-.95, -1.8, 2.2), 165, 1.05),
                                         ("Fill", (1.2, -.65, 1.72), 85, 1),
                                         ("Rim", (.4, 1.42, 1.5), 105, .64)):
    light = bpy.data.lights.new(label, "AREA")
    light.energy, light.size = strength, size
    lamp = bpy.data.objects.new(label, light)
    bpy.context.collection.objects.link(lamp)
    lamp.location = position
    lamp.rotation_euler = (Vector((0, -.35, .60)) - lamp.location).to_track_quat("-Z", "Y").to_euler()
data = bpy.data.cameras.new("Master")
data.type = "ORTHO"
scene.camera = bpy.data.objects.new("Master", data)
bpy.context.collection.objects.link(scene.camera)
scene.camera.location = (2.0, -1.72, 1.28)
scene.camera.rotation_euler = (Vector((.04, -.35, .56)) - scene.camera.location).to_track_quat("-Z", "Y").to_euler()
data.ortho_scale = 1.50
shots = candidate / "preview-frames"
shots.mkdir(exist_ok=True)
scene.render.filepath = str(shots.resolve()) + "/"
bpy.ops.render.render(animation=True)
