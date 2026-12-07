"""制作第 105 集金色虫群的三档可动资产及逐帧交接文件。"""

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from blender_qc import file_sha256, glb_document, object_mesh_report, pbr_check
from blender_s4_beasts import Beast, use_beast_maps


RECORD = "gold-insect-swarm-shape-ep105"
LEVELS = ((12, 54), (8, 36), (6, 18))
MOVES = {"gather": "三束聚成虫形后散开", "dash": "三束并行掠过"}
FPS = 24
SECONDS = 4
FRAMES = SECONDS * FPS + 1
PREVIEW_FLECKS_PER_INSECT = 24


@dataclass(frozen=True)
class InsectPose:
    location: tuple
    wing_angle: float
    scale: float


def smoothstep(start, end, value):
    u = max(0.0, min((value - start) / (end - start), 1.0))
    return u * u * (3 - 2 * u)


def unit(index, salt):
    return ((index + .75) * salt) % 1.0


def formation_target(index):
    branch = index % 9
    side = -1 if (index // 9 + index % 2) % 2 else 1
    phase = math.tau * unit(index, .7548776662)
    radius = math.sqrt(unit(index, .5698402910))
    s = unit(index, .618033989)
    if branch < 4:
        major = branch < 2
        x = (.42 + 2.26 * s) if major else (.36 + 1.57 * s)
        wing_height = (2.15 + .13 * s) if major else (1.75 - .63 * s)
        return np.array((side * x, .15 + .25 * radius * math.sin(phase),
                         wing_height + (.25 if major else .21) * radius * math.cos(phase)))
    if branch < 7:
        return np.array((.55 * radius * math.cos(phase), -.11 + .37 * radius * math.sin(phase),
                         1.48 + 1.24 * s))
    return np.array((side * (.30 + .29 * s), -.32 + .22 * math.sin(phase), 1.04 + .63 * s))


def swarm_sample(clip, seconds, count):
    if clip not in MOVES or not 1 <= count <= LEVELS[0][1]:
        raise ValueError("虫群动作或个体数不受支持")
    t = seconds % SECONDS
    tau = math.tau
    samples = []
    for index in range(count):
        lane = index % 3 - 1
        u = unit(index, .618033989)
        v = unit(index, .414213562)
        radius = math.sqrt(unit(index, .5698402910))
        phase = tau * unit(index, .7548776662)
        spiral = phase + tau * 2 * t / SECONDS
        scale = .22 + .40 * v
        drift = np.array((.083 * math.sin(spiral), .103 * math.cos(spiral), .085 * math.sin(spiral * 2 + phase)))
        if clip == "gather":
            approach = smoothstep(.10, 1.48, t) * (1 - smoothstep(2.55, 3.85, t))
            inflow = np.array((lane * (2.19 + .62 * (u - .5)), .18 + 1.48 * u,
                               1.10 + .55 * u + .34 * radius * math.sin(phase)))
            target = formation_target(index)
            curl = .57 * math.sin(math.pi * approach) * np.array((0, math.sin(phase), math.cos(phase)))
            location = inflow * (1 - approach) + target * approach + curl + drift
        else:
            sweep = 2.14 * math.sin(tau * (t / SECONDS - .25))
            cross_section = np.array((.89 * (u - .5), .27 * radius * math.cos(spiral),
                                      .24 * radius * math.sin(spiral)))
            center = np.array((sweep + lane * .47, lane * .55 + .44 * math.cos(tau * t / SECONDS),
                               1.70 + lane * .94 + .15 * math.sin(tau * t / SECONDS)))
            location = center + cross_section
        flap = .82 * math.sin(tau * 5 * t + phase)
        samples.append(InsectPose(tuple(location), flap, scale))
    return samples


def swarm_material(name, base, metal, roughness, *, wing=False):
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*base, 1)
    material.use_nodes = True
    surface = material.node_tree.nodes.get("Principled BSDF")
    u, v = np.meshgrid(np.linspace(0, 1, 256, endpoint=False), np.linspace(0, 1, 256, endpoint=False))
    vein = np.exp(-((np.sin(math.tau * (7 * u - 2 * v + .34 * np.sin(v * 11)))) / .24) ** 2)
    grain = .5 * np.cos(math.tau * (11 * u + 9 * v)) + .5 * np.sin(math.tau * (37 * u - 23 * v))
    base_map = np.clip((.75 + .12 * grain + .14 * vein)[..., None] * base, 0, 1)
    dx, dy = np.gradient((.004 if wing else .009) * grain + (.013 if wing else .006) * vein)
    normal = np.stack((-dx * 15, -dy * 15, np.ones_like(dx)), axis=-1)
    normal /= np.linalg.norm(normal, axis=-1, keepdims=True)
    masks = np.stack((np.ones_like(u), np.clip(roughness + .10 * grain - .08 * vein, 0, 1),
                      np.full_like(u, metal)), axis=-1)
    light = (.64 + .20 * grain + .16 * vein)[..., None] * base * np.array((1, .65, .21))
    use_beast_maps(material, base_map, normal * .5 + .5, masks, light)
    surface.inputs["Emission Strength"].default_value = 1.45 if wing else 3.45
    if wing:
        surface.inputs["Alpha"].default_value = .55
        material.surface_render_method = "DITHERED"
    return material


def make_mesh(design, name, materials):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(design.points, [], design.faces)
    topology = bmesh.new()
    try:
        topology.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(topology, faces=list(topology.faces))
        topology.to_mesh(mesh)
    finally:
        topology.free()
    indices = {}
    for key in dict.fromkeys(design.materials):
        indices[key] = len(mesh.materials)
        mesh.materials.append(materials[key])
    uv = mesh.uv_layers.new(name="Surface")
    for face, vertices, coords, material in zip(mesh.polygons, design.faces, design.uv_faces, design.materials, strict=True):
        weights = dict(zip(vertices, coords, strict=True))
        face.material_index = indices[material]
        face.use_smooth = len(vertices) == 4
        for loop, vertex in zip(face.loop_indices, face.vertices, strict=True):
            uv.uv[loop].vector = weights[vertex]
    return mesh


def insect_meshes(lod):
    sides, _ = LEVELS[lod]
    materials = {
        "shell": swarm_material("Gold Shell", (.98, .66, .19), .63, .41),
        "joint": swarm_material("Amber Joint", (.79, .31, .055), .43, .48),
        "wing": swarm_material("Thin Amber Wing", (1.0, .84, .35), .21, .39, wing=True),
    }
    body = Beast(sides)
    body.shell("Body", (0, .028, .0), .20, .029, .048, "shell")
    body.shell("Body", (0, -.071, .006), .108, .036, .048, "shell")
    body.shell("Body", (0, -.129, .012), .076, .026, .036, "joint")
    wings = []
    for side in (-1, 1):
        body.shell("Body", (side * .025, -.143, .020), .035, .014, .013, "shell")
        body.loft("Body", (side * .013, -.153, .008), (side * .038, -.200, -.005), .010, .010,
                  "joint", ((0, .78), (.42, 1), (1, .09)))
        for leg, y in enumerate((-.080, -.039, .014)):
            body.sweep("Body", (
                ((side * .026, y, -.008), .007, .006), ((side * .06, y + .011, -.023), .007, .007),
                ((side * (.077 + .006 * leg), y + .032, -.045), .004, .004),
                ((side * .071, y + .054, -.060), .002, .002),
            ), "joint")
        wing = Beast(sides)
        for offset, sweeper, width in ((0, 0, .032), (.048, .062, .038)):
            wing.loft("Wing", (0, offset, 0), (side * (.204 - offset), .05 + sweeper, -.009),
                      width, .0037, "wing", ((0, .24), (.24, .83), (.54, 1), (.80, .76), (1, .12)),
                      direction_hint=(0, 1, 0))
        wings.append(make_mesh(wing, "Gold_Insect_Wing_L" if side == -1 else "Gold_Insect_Wing_R", materials))
    return (make_mesh(body, "Gold_Insect_Body", materials), *wings)


def scene_object(name, mesh=None, parent=None):
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.parent = parent
    return obj


def build_swarm(meshes, count):
    root = scene_object("GoldInsectSwarm")
    agents = []
    for i, pose in enumerate(swarm_sample("gather", 0, count), 1):
        insect = scene_object(f"Insect_{i:03}", meshes[0], root)
        insect.location, insect.scale = pose.location, (pose.scale,) * 3
        insect.rotation_mode = "QUATERNION"
        wings = []
        for side, mesh, label in zip((-1, 1), meshes[1:], ("L", "R"), strict=True):
            wing = scene_object(f"{insect.name}_Wing{label}", mesh, insect)
            wing.rotation_mode = "QUATERNION"
            wing.location = (side * .036, -.048, .026)
            wings.append(wing)
        agents.append((insect, *wings))
    return root, agents


def apply_swarm_sample(clip, seconds, agents):
    current = swarm_sample(clip, seconds, len(agents))
    before = swarm_sample(clip, seconds - .030, len(agents))
    after = swarm_sample(clip, seconds + .030, len(agents))
    for (insect, left, right), pose, prev, nxt in zip(agents, current, before, after, strict=True):
        insect.location = pose.location
        direction = Vector(nxt.location) - Vector(prev.location)
        if direction.length > 1e-6:
            insect.rotation_quaternion = direction.to_track_quat("-Y", "Z")
        for side, wing in ((-1, left), (1, right)):
            wing.rotation_quaternion = (math.cos(pose.wing_angle / 2), 0, side * math.sin(pose.wing_angle / 2), 0)


def animate_swarm(agents):
    action_channels = [(insect, ("location", "rotation_quaternion")) for insect, *_ in agents]
    action_channels.extend((wing, ("rotation_quaternion",)) for _, *wings in agents for wing in wings)
    for clip in MOVES:
        for obj, _ in action_channels:
            obj.animation_data_create()
            obj.animation_data.action = bpy.data.actions.new(f"{clip}-{obj.name}")
        for frame in range(1, FRAMES + 1):
            apply_swarm_sample(clip, (frame - 1) / FPS, agents)
            for obj, channels in action_channels:
                for channel in channels:
                    obj.keyframe_insert(channel, frame=frame)
        for obj, _ in action_channels:
            animation = obj.animation_data
            action = animation.action
            slot = animation.action_slot
            animation.action = None
            track = animation.nla_tracks.new()
            track.name = clip
            strip = track.strips.new(action.name, 1, action)
            strip.action_slot = slot
    bpy.context.scene.frame_set(1)


def export_swarm(path, root, agents):
    scene = bpy.context.scene
    scene.render.fps = FPS
    scene.frame_start, scene.frame_end = 1, FRAMES
    animate_swarm(agents)
    bpy.ops.object.select_all(action="DESELECT")
    root.select_set(True)
    for peer in agents:
        for obj in peer:
            obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True,
                              export_animation_mode="NLA_TRACKS", export_force_sampling=True,
                              export_anim_slide_to_zero=True)


def export_insect(path, meshes):
    root = scene_object("GoldInsect", meshes[0])
    for side, label, mesh in zip((-1, 1), ("L", "R"), meshes[1:], strict=True):
        wing = scene_object(f"Wing{label}", mesh, root)
        wing.location = (side * .036, -.048, .026)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in (root, *root.children):
        obj.select_set(True)
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_animations=False)
    for obj in (*root.children, root):
        bpy.data.objects.remove(obj, do_unlink=True)


def validate_export(path, count, *, animated):
    doc = glb_document(path)
    animation_names = {row["name"] for row in doc.get("animations", [])}
    if animation_names != (set(MOVES) if animated else set()):
        raise ValueError(f"{path.name} 的动作数量不符：{sorted(animation_names)}")
    if len(doc["meshes"]) != 3:
        raise ValueError(f"{path.name} 个体之间未复用网格")
    for action in doc.get("animations", []):
        translated, rotated = set(), set()
        for channel in action["channels"]:
            target = channel["target"]
            name = doc["nodes"][target["node"]]["name"]
            inputs = doc["accessors"][action["samplers"][channel["sampler"]]["input"]]
            if target["path"] == "translation" and inputs["count"] > 2 and name.startswith("Insect_"):
                translated.add(name)
            if target["path"] == "rotation" and inputs["count"] > 2 and "_Wing" in name:
                rotated.add(name)
        if len(translated) != count or len(rotated) != 2 * count:
            raise ValueError(f"{path.name} 动作 {action['name']} 个体位移或翼拍不完整")
    pbr = pbr_check(path, doc, "production")
    if pbr["status"] != "PASS":
        raise ValueError(f"{path.name} PBR 贴图校验未通过")
    return {"file": path.name, "sha256": file_sha256(path), "pbr": pbr}


def check_parts(objects):
    triangles = components = 0
    for obj in objects:
        report = object_mesh_report(obj, 1e-6)
        if report["status"] != "PASS" or report["normalized"]["inward_components"]:
            raise ValueError(f"{obj.name} 存在开边、非流形或法线翻转")
        triangles += report["source_triangles"]
        components += report["face_components"]
    return {"triangles_per_insect": triangles, "closed_components_per_insect": components}


def verify_roundtrip(path, count):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path), disable_bone_shape=True)
    scene = bpy.context.scene
    objects = [bpy.data.objects[f"Insect_{index:03}"] for index in range(1, count + 1)]
    wings = [bpy.data.objects[f"{obj.name}_Wing{side}"] for obj in objects for side in ("L", "R")]
    geometry = check_parts((objects[0], wings[0], wings[1]))
    motions = {}
    for obj in (*objects, *wings):
        obj.animation_data.action = None
    for clip, sample in (("gather", 1.5), ("dash", 2)):
        for obj in (*objects, *wings):
            for track in obj.animation_data.nla_tracks:
                track.mute = track.name != clip
        first = round(objects[0].animation_data.nla_tracks[clip].strips[0].frame_start)
        scene.frame_set(first)
        start = np.array([tuple(obj.location) for obj in objects])
        rest_wings = [wing.rotation_quaternion.copy() for wing in wings]
        scene.frame_set(first + round(sample * FPS))
        positions = np.array([tuple(obj.location) for obj in objects])
        expected = np.array([pose.location for pose in swarm_sample(clip, sample, count)])
        errors = np.linalg.norm(positions - expected, axis=1)
        travel = np.linalg.norm(positions - start, axis=1)
        # 四秒动画的首末位置和拍翼方向都应闭合。
        scene.frame_set(first + FRAMES - 1)
        seams = np.linalg.norm(np.array([tuple(obj.location) for obj in objects]) - start, axis=1)
        seams_wing = [wing.rotation_quaternion.rotation_difference(old).angle for wing, old in zip(wings, rest_wings)]
        motion = {"max_position_error_m": float(errors.max()), "max_loop_seam_m": float(seams.max()),
                  "max_loop_wing_radians": max(seams_wing), "mean_agent_travel_m": float(travel.mean()),
                  "agents_moving_over_20_cm": int(np.count_nonzero(travel > .20))}
        if (motion["max_position_error_m"] > 1e-5 or motion["max_loop_seam_m"] > 1e-5
                or motion["max_loop_wing_radians"] > 1e-4 or motion["agents_moving_over_20_cm"] < count * .75):
            raise ValueError(f"{path.name} {clip} 回读群运动不符：{motion}")
        motions[clip] = motion
    return {**geometry, "motions": motions}


def preview_camera(scene, location, target, scale):
    camera = bpy.data.cameras.new("Swarm Camera")
    scene.camera = scene_object("Swarm Camera", camera)
    camera.type, camera.ortho_scale = "ORTHO", scale
    scene.camera.location = location
    scene.camera.rotation_euler = (Vector(target) - scene.camera.location).to_track_quat("-Z", "Y").to_euler()


def preview_bloom(scene):
    group = bpy.data.node_groups.new("Swarm Glow", "CompositorNodeTree")
    group.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    output = group.nodes.new("NodeGroupOutput")
    source = group.nodes.new("CompositorNodeRLayers")
    glow = group.nodes.new("CompositorNodeGlare")
    glow.inputs["Type"].default_value = "Fog Glow"
    glow.inputs["Threshold"].default_value = .68
    glow.inputs["Strength"].default_value = .65
    group.links.new(source.outputs["Image"], glow.inputs["Image"])
    group.links.new(glow.outputs["Image"], output.inputs["Image"])
    scene.compositing_node_group = group


def preview_flecks(clip, seconds, material):
    points, faces = [], []
    positions = swarm_sample(clip, seconds, LEVELS[0][1])
    for index, pose in enumerate(positions):
        streak = .12 if clip == "dash" else .045
        for j in range(PREVIEW_FLECKS_PER_INSECT):
            k = index * PREVIEW_FLECKS_PER_INSECT + j
            phase = math.tau * (unit(k, .754877666) + seconds / 4)
            radius = .32 * math.sqrt(unit(k, .618033989))
            x, y, z = pose.location
            x += radius * math.sin(phase)
            y += .16 * math.cos(phase * 2)
            z += .71 * radius * math.cos(phase)
            d = .004 + .013 * unit(k, .414213562)
            start = len(points)
            points.extend(((x - d - streak, y, z - d * .3), (x + d, y, z), (x - d, y, z + d * .4),
                           (x - d * .5, y - d * .77, z + d * .12)))
            faces.extend(tuple(start + i for i in face) for face in ((0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0)))
    mesh = bpy.data.meshes.new("Swarm Preview Flecks")
    mesh.from_pydata(points, [], faces)
    mesh.materials.append(material)
    return scene_object("Swarm Preview Flecks", mesh)


def render_previews(output, render_short):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 8
    scene.cycles.use_denoising = True
    scene.render.resolution_x, scene.render.resolution_y = 792, 480
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.world = bpy.data.worlds.new("Swarm Preview Background")
    scene.world.use_nodes = True
    scene.world.node_tree.nodes["Background"].inputs["Color"].default_value = (.026, .042, .066, 1)
    scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = .44
    preview_camera(scene, (0, -11, 2.45), (0, 0, 1.65), 6.37)
    preview_bloom(scene)
    material = bpy.data.materials.new("Swarm Fleck Light")
    material.use_nodes = True
    surface = material.node_tree.nodes.get("Principled BSDF")
    surface.inputs["Base Color"].default_value = (.77, .34, .032, 1)
    surface.inputs["Emission Color"].default_value = (1, .35, .024, 1)
    surface.inputs["Emission Strength"].default_value = 2.6
    meshes = insect_meshes(0)
    _, agents = build_swarm(meshes, LEVELS[0][1])
    previous = None

    def image(clip, seconds, filename):
        nonlocal previous
        if previous is not None:
            mesh = previous.data
            bpy.data.objects.remove(previous, do_unlink=True)
            bpy.data.meshes.remove(mesh)
        apply_swarm_sample(clip, seconds, agents)
        previous = preview_flecks(clip, seconds, material)
        width, height = (8.8, 2.82) if clip == "dash" else (6.37, 2.45)
        scene.camera.location.z = height
        direction = Vector((0, 0, 1.70)) - scene.camera.location
        scene.camera.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        scene.camera.data.ortho_scale = width
        scene.render.filepath = str(output / filename)
        bpy.ops.render.render(write_still=True)

    views = {"before-gather.png": ("gather", .18), "gather.png": ("gather", 1.64), "dash.png": ("dash", 1.08)}
    for filename, (clip, seconds) in views.items():
        image(clip, seconds, filename)
    if render_short:
        frames = output / "motion-frames"
        frames.mkdir(exist_ok=True)
        scene.render.resolution_x, scene.render.resolution_y = 532, 320
        scene.cycles.samples = 4
        for index in range(48):
            clip = "gather" if index < 24 else "dash"
            image(clip, (index % 24) / 6, f"motion-frames/frame-{index:03}.png")
    return {"frames": list(views), "preview_only_flecks": LEVELS[0][1] * PREVIEW_FLECKS_PER_INSECT,
            "rendered_motion_frame_count": 48 if render_short else 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--motion-preview", action="store_true", help="另外渲染两段循环各 24 张 CPU 预览帧")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [])
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    record = next(row for row in json.loads(args.catalog.read_text())["assets"] if row["asset_id"] == RECORD)
    references = record["evidence_layers"]["原片实证"]["frames"]
    repo = Path(__file__).resolve().parents[2]
    for frame in (*references, *record["holdout"]["frames"]):
        if file_sha256(repo / frame["file"]) != frame["sha256"]:
            raise ValueError(f"第 105 集画面与备案指纹不匹配：{frame['file']}")
    report = {"source_record": RECORD, "episode": record["episode"], "production_references": references,
              "holdout": record["holdout"]["frames"], "motions": MOVES, "duration_seconds": SECONDS,
              "quality_scope": "参照第 105 集的金色虫群聚形。单虫轮廓、腿甲与触发条件为游戏补全。",
              "levels": {}}
    for lod, (_, count) in enumerate(LEVELS):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        meshes = insect_meshes(lod)
        insect, swarm = output / f"Insect_LOD{lod}.glb", output / f"Swarm_LOD{lod}.glb"
        export_insect(insect, meshes)
        root, agents = build_swarm(meshes, count)
        geometry = check_parts(agents[0])
        export_swarm(swarm, root, agents)
        report["levels"][f"LOD{lod}"] = {**geometry, "insect_count": count,
                                             "insect": validate_export(insect, 1, animated=False),
                                             "swarm": validate_export(swarm, count, animated=True),
                                             "roundtrip": verify_roundtrip(swarm, count)}
        print(f"LOD{lod} {count} 虫，单虫 {geometry['triangles_per_insect']} 三角面，两个动作", flush=True)
    if args.render or args.motion_preview:
        report["previews"] = render_previews(output, args.motion_preview)
    contract_path = output / "swarm.unity.json"
    contract = {"schema": 1, "model_root": "GoldInsectSwarm", "source_record": RECORD,
                "clips": [{"name": clip, "durationSeconds": SECONDS, "loop": True} for clip in MOVES],
                "levels": [{"agentCount": level["insect_count"], "swarmFile": level["swarm"]["file"],
                            "swarmSha256": level["swarm"]["sha256"], "insectFile": level["insect"]["file"],
                            "insectSha256": level["insect"]["sha256"]} for level in report["levels"].values()]}
    contract_path.write_text(json.dumps(contract, indent=2) + "\n", encoding="utf-8")
    report["unity_contract"] = {"file": contract_path.name, "sha256": file_sha256(contract_path)}
    (output / "swarm-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
