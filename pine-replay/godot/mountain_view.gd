extends Node3D

var camera: Camera3D
var rain: MultiMeshInstance3D
var fire_stream: Node3D
var tree_fire: Node3D
var scorch: MeshInstance3D
var charge: MeshInstance3D
var trunk_material: StandardMaterial3D
var canopy_material: StandardMaterial3D
var dry_canopy_color: Color
var rain_offsets: Array[Vector3] = []
var flame_tongues: Array[MeshInstance3D] = []
var cast_sparks: Array[MeshInstance3D] = []
var fire_origin: Vector3
var fire_target: Vector3
var scenery_fire_origin: Vector3
var scenery_fire_target: Vector3
var flight_mid: Vector3
var flight_avatar: Node3D
var flight_contact: MeshInstance3D
var flight_fire: Node3D
var flight_axis: MeshInstance3D
var flight_route: MeshInstance3D
var flight_start: Vector3
var flight_end: Vector3
var combat_avatar: Node3D
var sword_ray: MeshInstance3D
var sword_hit: MeshInstance3D
var combat_fire_start: Vector3
var combat_fire_end: Vector3
var fire_core: MeshInstance3D
var crow: Node3D
var crow_wings: Array[MeshInstance3D] = []
var crow_ember: MeshInstance3D
var crow_fire: MeshInstance3D
var fox: Node3D
var fox_origin: Vector3
var fox_orientation: Basis


func build(initial: Dictionary) -> void:
	_make_lighting()
	_make_terrain(initial["terrain"], initial["regions"])
	_make_lake(initial["terrain"]["lake"])
	for tree: Dictionary in initial["forest"]:
		_make_pine("Pine", tree, float(tree["shade"]))

	var entities: Dictionary = initial["entities"]
	var target := _make_pine("TargetPine", entities["pine-1"], 0.45)
	target.set_meta("entity_id", "pine-1")
	var marker_mesh := TorusMesh.new()
	marker_mesh.inner_radius = 0.9
	marker_mesh.outer_radius = 1.02
	_mesh(target, "TargetRing", marker_mesh, Vector3(0, 0.1, 0), _material(Color("#e6b775"), true))
	scorch = _cone(target, "Scorch", Vector3(0, 0.74, 0), 1.43, 0.275, 0.21, _material(Color("#211713")))
	scorch.hide()

	fox = _make_fox(_point(entities["fox-1"]["position"]), target.position)
	fox_origin = fox.position
	fox_orientation = fox.basis
	fire_origin = fox.to_global(Vector3(0, 0.73, -0.96))
	fire_target = target.position + Vector3(0, 0.95, 0)
	scenery_fire_origin = fire_origin
	scenery_fire_target = fire_target
	_make_fire(target.position)
	_make_rain(initial["regions"]["pine_valley"]["x_range"])

	camera = Camera3D.new()
	camera.name = "Camera"
	camera.fov = 58.0
	camera.far = 130.0
	add_child(camera)
	camera.make_current()


func apply_snapshot(snapshot: Dictionary, following: Dictionary, blend: float, seconds: float) -> void:
	var entities: Dictionary = snapshot["entities"]
	var tree: Dictionary = entities["pine-1"]
	var player: Dictionary = entities["han-li"]
	var next_player: Dictionary = following["entities"]["han-li"]
	camera.position = _point(player["position"]).lerp(_point(next_player["position"]), blend)
	camera.look_at(_point(player["look_at"]), Vector3.UP)

	var moisture := float(tree["moisture"])
	trunk_material.albedo_color = Color("#886049").lerp(Color("#453e32"), moisture)
	trunk_material.roughness = lerpf(0.95, 0.30, moisture)
	canopy_material.albedo_color = dry_canopy_color.lerp(Color("#203c35"), moisture)
	canopy_material.roughness = lerpf(0.88, 0.38, moisture)
	scorch.visible = tree["scorched"]
	charge.visible = entities["fox-1"]["phase"] == "charging"
	charge.scale = Vector3.ONE * (1.0 + 0.22 * sin(seconds * 12.0))
	fire_stream.visible = entities["fox-1"]["fire_target_id"] == "pine-1"
	tree_fire.visible = tree["burning"]

	if fire_stream.visible:
		for index in cast_sparks.size():
			var offset := fposmod(seconds * 2.5 + float(index) / cast_sparks.size(), 1.0)
			var wobble := Vector3(0, sin(index * 1.8) * 0.21, cos(index * 2.0) * 0.19)
			cast_sparks[index].position = fire_origin.lerp(fire_target, offset) + wobble
	if tree_fire.visible:
		for index in flame_tongues.size():
			flame_tongues[index].scale.y = 1.0 + 0.32 * sin(seconds * 15.0 + index * 2.1)

	rain.visible = float(snapshot["weather"]["pine_valley"]) > 0.0
	if rain.visible:
		for index in rain_offsets.size():
			var drop := rain_offsets[index]
			drop.y = fposmod(drop.y - seconds * 13.5, 15.0) + 0.25
			rain.multimesh.set_instance_transform(index, Transform3D(Basis.IDENTITY, drop))


func build_flight(fire: Dictionary) -> void:
	flight_start = _point(fire["start"])
	flight_end = _point(fire["end"])
	flight_mid = (flight_start + flight_end) * 0.5

	flight_avatar = _make_rider("FlightAvatar")
	var contact_mesh := TorusMesh.new()
	contact_mesh.inner_radius = 0.47
	contact_mesh.outer_radius = 0.58
	flight_contact = _mesh(flight_avatar, "Contact", contact_mesh, Vector3(0, 0.2, 0), _material(Color("#ffa14e"), true))
	flight_contact.rotation.x = PI / 2.0

	var axis := flight_end - flight_start
	var radius := float(fire["radius"])
	flight_fire = Node3D.new()
	flight_fire.name = "FlightFire"
	add_child(flight_fire)
	var shell := CapsuleMesh.new()
	shell.height = axis.length() + 2.0 * radius
	shell.radius = radius
	var haze := _material(Color(1.0, 0.37, 0.09, 0.32), true)
	haze.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	var volume := _mesh(flight_fire, "FireVolume", shell, flight_mid, haze)
	volume.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	volume.basis = Basis(Quaternion(Vector3.UP, axis.normalized()))
	flight_axis = _cone(flight_fire, "FireCore", flight_mid, axis.length(), 0.18, 0.09, _material(Color("#ff8249"), true))
	flight_axis.basis = volume.basis
	flight_route = _mesh(self, "FlightRoute", ImmediateMesh.new(), Vector3.ZERO, _material(Color("#85e0df"), true))
	flight_route.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	set_flight_visible(false)


func _make_rider(label: String) -> Node3D:
	var rider := Node3D.new()
	rider.name = label
	add_child(rider)
	var robe := _material(Color("#278a92"))
	var silver := _material(Color("#b8fcf1"), true)
	_cone(rider, "Robe", Vector3(0, 0.16, 0), 0.86, 0.38, 0.23, robe)
	_sphere(rider, "Head", Vector3(0, 0.77, 0), Vector3.ONE * 0.4, _material(Color("#f1c290")))
	var sword := BoxMesh.new()
	sword.size = Vector3(0.23, 0.08, 1.55)
	_mesh(rider, "Sword", sword, Vector3(0, -0.34, 0), silver)
	return rider


func build_combat(fire: Dictionary) -> void:
	combat_fire_start = _point(fire["start"])
	combat_fire_end = _point(fire["end"])
	combat_avatar = _make_rider("CombatAvatar")
	sword_ray = _cone(self, "SwordRay", Vector3.ZERO, 1.0, 0.11, 0.04, _material(Color("#9ef3ff"), true))
	sword_ray.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	sword_hit = _sphere(self, "SwordHit", Vector3.ZERO, Vector3.ONE, _material(Color("#f9cf7d"), true))
	sword_hit.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	set_combat_visible(false)


func set_combat_visible(active: bool) -> void:
	combat_avatar.visible = active
	sword_ray.hide()
	sword_hit.hide()
	fire_origin = combat_fire_start if active else scenery_fire_origin
	fire_target = combat_fire_end if active else scenery_fire_target
	_place_fire_core()
	get_node("TargetPine/TargetRing").visible = not active


func apply_combat_snapshot(
	snapshot: Dictionary, following: Dictionary, blend: float, seconds: float, shot: Dictionary
) -> void:
	apply_snapshot(snapshot, following, blend, seconds)
	var focus := (combat_fire_start + combat_fire_end) * 0.5
	camera.position = focus + Vector3(-3.4, 4.6, 10.3)
	camera.look_at(focus + Vector3(0, 0.35, 0), Vector3.UP)
	combat_avatar.position = _point(snapshot["entities"]["han-li"]["position"]).lerp(
		_point(following["entities"]["han-li"]["position"]), blend
	)
	if snapshot["combat"]["phase"] == "interrupted":
		charge.hide()

	update_sword(shot)


func update_sword(shot: Dictionary, hit_anchor: Vector3 = Vector3.INF) -> void:
	var visible_shot: bool = not shot.is_empty() and shot["age"] < 8
	sword_ray.visible = visible_shot
	sword_hit.visible = visible_shot and shot["result"]["hit"]
	if visible_shot:
		var ray: Array = shot["result"]["sword_ray"]
		var start := _point(ray[0])
		var end := _point(ray[1])
		if shot["result"]["hit"]:
			end = fox.position + Vector3(0, 0.85, 0) if hit_anchor == Vector3.INF else hit_anchor
		sword_ray.position = (start + end) * 0.5
		var axis := end - start
		sword_ray.basis = Basis(Quaternion(Vector3.UP, axis.normalized())).scaled_local(Vector3(1, axis.length(), 1))
		sword_hit.position = end
		sword_hit.scale = Vector3.ONE * (0.65 + float(shot["age"]) * 0.09)


func build_beasts() -> void:
	crow = Node3D.new()
	crow.name = "FireCrow"
	add_child(crow)
	var plumage := _material(Color("#50334e"))
	var warm := _material(Color("#ff9a53"), true)
	_sphere(crow, "Body", Vector3.ZERO, Vector3(0.38, 0.35, 1.05), plumage)
	_sphere(crow, "Head", Vector3(0, 0.12, -0.42), Vector3.ONE * 0.31, plumage)
	var beak := _cone(crow, "Beak", Vector3(0, 0.10, -0.64), 0.24, 0.11, 0.0, warm)
	beak.rotation.x = -PI / 2.0
	for side in [-1.0, 1.0]:
		var wing := _sphere(crow, "Wing", Vector3(float(side) * 0.47, 0, 0), Vector3(1.15, 0.12, 0.53), plumage)
		crow_wings.append(wing)
	crow_ember = _sphere(crow, "Ember", Vector3(0, 0, -0.78), Vector3.ONE * 0.34, warm)
	crow_fire = _cone(crow, "CrowFire", Vector3(0, 0, -1.44), 1.5, 0.12, 0.24, warm)
	crow_fire.rotation.x = -PI / 2.0
	crow_fire.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	crow.hide()
	if combat_avatar == null:
		build_combat({"start": [-4.1, 1.05, -1.6], "end": [0, 1.05, 0]})


func set_beasts_visible(active: bool) -> void:
	set_combat_visible(active)
	crow.visible = active
	if not active:
		fox.show()
		fox.position = fox_origin
		fox.basis = fox_orientation


func apply_beast_snapshot(
	snapshot: Dictionary, following: Dictionary, blend: float, seconds: float, shot: Dictionary
) -> void:
	var animals: Dictionary = snapshot["beasts"]
	var next_animals: Dictionary = following["beasts"]
	var fox_state: Dictionary = animals["fox-1"]
	var crow_state: Dictionary = animals["crow-1"]
	var fox_anchor := _point(fox_state["position"]).lerp(_point(next_animals["fox-1"]["position"]), blend)
	# Recorded position is the combat centre. The low-poly mesh root is at its feet.
	fox.position = fox_anchor - Vector3(0, 0.86, 0)
	if fox_state["phase"] == "patrol":
		fox.rotation.y = -float(fox_state["heading"]) * PI / 2.0
	else:
		fox.look_at(Vector3(0, fox.position.y, 0), Vector3.UP)
	crow.position = _point(crow_state["position"]).lerp(_point(next_animals["crow-1"]["position"]), blend)
	crow.rotation.y = -float(crow_state["heading"]) * PI / 2.0
	for index in crow_wings.size():
		crow_wings[index].rotation.z = (2.0 * index - 1.0) * sin(seconds * 13.0) * 0.38
	crow_ember.visible = crow_state["phase"] == "charging"
	crow_fire.visible = crow_state["phase"] == "casting"

	fire_origin = fox_anchor + Vector3(0.5, 0.13, 0.20)
	fire_target = Vector3(0, 1.05, 0)
	_place_fire_core()
	apply_snapshot(snapshot, following, blend, seconds)
	combat_avatar.position = camera.position
	update_sword(shot, fox_anchor)

	var in_valley: bool = not snapshot["away"]
	fox.visible = in_valley
	crow.visible = in_valley
	if in_valley:
		camera.position = Vector3(-5.65, 6.5, 10.6)
		camera.look_at(Vector3(0.4, 1.7, -1.0), Vector3.UP)
	else:
		camera.position = combat_avatar.position + Vector3(7.0, 6.0, 6.0)
		camera.look_at(combat_avatar.position + Vector3(-2.8, -3.2, -1.2), Vector3.UP)
		fire_stream.hide()
		sword_ray.hide()
		sword_hit.hide()


func set_flight_visible(active: bool) -> void:
	flight_avatar.visible = active
	flight_fire.hide()
	flight_route.visible = active
	get_node("TargetPine/TargetRing").visible = not active


func set_flight_path(frames: Array) -> void:
	var route := flight_route.mesh as ImmediateMesh
	route.clear_surfaces()
	route.surface_begin(Mesh.PRIMITIVE_LINE_STRIP)
	var last := Vector3.INF
	for snapshot in frames:
		var current := _point(snapshot["position"])
		if not current.is_equal_approx(last):
			route.surface_add_vertex(current)
			last = current
	route.surface_end()


func apply_flight_snapshot(snapshot: Dictionary, following: Dictionary, blend: float, seconds: float) -> void:
	camera.position = flight_mid + Vector3(-3.4, 4.6, 10.3)
	camera.look_at(flight_mid + Vector3(0, 0.35, 0), Vector3.UP)
	flight_avatar.position = _point(snapshot["position"]).lerp(_point(following["position"]), blend)
	flight_contact.visible = snapshot["contact"]
	flight_fire.visible = snapshot["casting"]
	var flicker := 1.0 + 0.18 * sin(seconds * 24.0)
	flight_axis.scale = Vector3(flicker, 1.0, flicker)
	rain.hide()
	fire_stream.hide()
	tree_fire.hide()
	scorch.hide()
	charge.hide()
	trunk_material.albedo_color = Color("#886049")
	trunk_material.roughness = 0.95
	canopy_material.albedo_color = dry_canopy_color
	canopy_material.roughness = 0.88


func _make_lighting() -> void:
	var environment_node := WorldEnvironment.new()
	var environment := Environment.new()
	environment.background_mode = Environment.BG_SKY
	environment.sky = Sky.new()
	var sky := ProceduralSkyMaterial.new()
	sky.sky_top_color = Color("#647d91")
	sky.sky_horizon_color = Color("#bccac4")
	sky.ground_bottom_color = Color("#56686b")
	sky.ground_horizon_color = sky.sky_horizon_color
	environment.sky.sky_material = sky
	environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	environment.ambient_light_color = Color("#c8d3cb")
	environment.ambient_light_energy = 0.8
	environment_node.environment = environment
	add_child(environment_node)

	var sun := DirectionalLight3D.new()
	sun.rotation_degrees = Vector3(-52, -32, 0)
	sun.light_color = Color("#fff2d2")
	sun.light_energy = 1.0
	sun.shadow_enabled = true
	add_child(sun)


func _make_terrain(terrain: Dictionary, regions: Dictionary) -> void:
	var heights: Array = terrain["heights"]
	var origin: Array = terrain["origin_xz"]
	var spacing := float(terrain["spacing"])
	var points: Array[PackedVector3Array] = []
	for z in heights.size():
		var row := PackedVector3Array()
		for x in heights[z].size():
			row.append(Vector3(origin[0] + x * spacing, heights[z][x], origin[1] + z * spacing))
		points.append(row)

	var terrain_builder := SurfaceTool.new()
	terrain_builder.begin(Mesh.PRIMITIVE_TRIANGLES)
	var valley_x: Array = regions["pine_valley"]["x_range"]
	for z in points.size() - 1:
		for x in points[z].size() - 1:
			var a := points[z][x]
			var b := points[z][x + 1]
			var c := points[z + 1][x + 1]
			var d := points[z + 1][x]
			var middle := (a + c) * 0.5
			var color := Color("#526752")
			if middle.x < float(valley_x[0]):
				color = Color("#59786d")
			elif middle.x >= float(valley_x[1]):
				color = Color("#76746a")
			color = color.lightened(0.055 * (1.0 + sin(x * 2.1 + z * 2.9)))
			_triangle(terrain_builder, a, b, c, color)
			_triangle(terrain_builder, a, c, d, color.darkened(0.045))

	var material := _material(Color.WHITE)
	material.vertex_color_use_as_albedo = true
	_mesh(self, "Terrain", terrain_builder.commit(), Vector3.ZERO, material)


func _triangle(builder: SurfaceTool, a: Vector3, b: Vector3, c: Vector3, color: Color) -> void:
	var normal := (c - a).cross(b - a).normalized()
	for point in [a, b, c]:
		builder.set_normal(normal)
		builder.set_color(color)
		builder.add_vertex(point)


func _make_lake(lake: Dictionary) -> void:
	var water := _cone(self, "Lake", _point(lake["position"]), 0.04, 1.0, 1.0, _material(Color("#467b83")))
	water.scale = Vector3(float(lake["size_xz"][0]) * 0.5, 1, float(lake["size_xz"][1]) * 0.5)


func _make_pine(label: String, tree: Dictionary, shade: float) -> Node3D:
	var root := Node3D.new()
	root.name = label
	root.position = _point(tree["position"])
	add_child(root, true)

	var height := float(tree["height"])
	var bark := _material(Color("#886049"))
	_cone(root, "Trunk", Vector3(0, height * 0.35, 0), height * 0.7, height * 0.035, height * 0.014, bark)
	if label == "TargetPine":
		trunk_material = bark

	var needles := Color("#21473e").lerp(Color("#506b49"), shade)
	var canopy := _material(needles)
	if label == "TargetPine":
		canopy_material = canopy
		dry_canopy_color = needles
	for tier in 3:
		var foliage := _cone(
			root, "Foliage" + str(tier), Vector3(0, height * (0.49 + tier * 0.155), 0),
			height * (0.33 - tier * 0.025), height * (0.245 - tier * 0.051), 0.0, canopy
		)
		foliage.rotation.y = tier * 0.26 + shade * PI
	return root


func _make_fox(position_at: Vector3, aim_at: Vector3) -> Node3D:
	var fox := Node3D.new()
	fox.name = "FireFox"
	fox.position = position_at
	add_child(fox)
	fox.look_at(Vector3(aim_at.x, position_at.y, aim_at.z), Vector3.UP)

	var coat := _material(Color("#b74729"))
	var cream := _material(Color("#e7ae6e"))
	_sphere(fox, "Body", Vector3(0, 0.55, 0.18), Vector3(0.67, 0.63, 1.4), coat)
	_sphere(fox, "Head", Vector3(0, 0.77, -0.53), Vector3(0.63, 0.64, 0.66), coat)
	_sphere(fox, "Snout", Vector3(0, 0.69, -0.81), Vector3(0.34, 0.27, 0.5), cream)
	for side in [-1.0, 1.0]:
		_cone(fox, "Ear", Vector3(side * 0.2, 1.12, -0.52), 0.43, 0.16, 0.0, coat)
		for z in [-0.26, 0.52]:
			_cone(fox, "Leg", Vector3(side * 0.22, 0.23, z), 0.45, 0.075, 0.13, coat)
	var tail := _sphere(fox, "Tail", Vector3(0, 0.79, 1.06), Vector3(0.44, 0.42, 1.26), cream)
	tail.rotation.x = -0.63
	charge = _sphere(fox, "Charge", Vector3(0, 0.74, -1.08), Vector3.ONE * 0.24, _material(Color("#ffb854"), true))
	return fox


func _make_fire(tree_position: Vector3) -> void:
	fire_stream = Node3D.new()
	fire_stream.name = "FireStream"
	add_child(fire_stream)
	var axis := fire_target - fire_origin
	fire_core = _cone(
		fire_stream, "Core", (fire_origin + fire_target) * 0.5,
		axis.length(), 0.10, 0.22, _material(Color("#f47b37"), true)
	)
	_place_fire_core()
	var spark_material := _material(Color("#ffc464"), true)
	for index in 12:
		var spark := _sphere(fire_stream, "Spark", Vector3.ZERO, Vector3(0.28, 0.23, 0.28), spark_material)
		cast_sparks.append(spark)

	tree_fire = Node3D.new()
	tree_fire.name = "TreeFire"
	tree_fire.position = tree_position
	add_child(tree_fire)
	var hot := _material(Color("#ffb347"), true)
	var edge := _material(Color("#eb552e"), true)
	for index in 7:
		var angle := TAU * float(index) / 7.0
		var position_at := Vector3(cos(angle) * 0.34, 0.94, sin(angle) * 0.34)
		var tongue := _cone(tree_fire, "Flame", position_at, 1.75, 0.27, 0.0, hot if index % 2 == 0 else edge)
		tongue.rotation.z = 0.19 * sin(angle)
		flame_tongues.append(tongue)


func _place_fire_core() -> void:
	var axis := fire_target - fire_origin
	fire_core.position = (fire_origin + fire_target) * 0.5
	(fire_core.mesh as CylinderMesh).height = axis.length()
	fire_core.basis = Basis(Quaternion(Vector3.UP, axis.normalized()))


func _make_rain(x_range: Array) -> void:
	var random := RandomNumberGenerator.new()
	random.seed = 18
	var streak := BoxMesh.new()
	streak.size = Vector3(0.034, 0.60, 0.034)
	var material := _material(Color(0.62, 0.83, 0.97, 0.58), true)
	material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA

	rain = MultiMeshInstance3D.new()
	rain.name = "Rain"
	rain.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
	rain.material_override = material
	rain.multimesh = MultiMesh.new()
	rain.multimesh.transform_format = MultiMesh.TRANSFORM_3D
	rain.multimesh.mesh = streak
	rain.multimesh.instance_count = 780
	for index in rain.multimesh.instance_count:
		rain_offsets.append(Vector3(
			random.randf_range(x_range[0], x_range[1]),
			random.randf_range(0.0, 15.0),
			random.randf_range(-21.0, 18.0)
		))
	add_child(rain)


func _material(color: Color, flat: bool = false) -> StandardMaterial3D:
	var material := StandardMaterial3D.new()
	material.albedo_color = color
	material.roughness = 0.84
	if flat:
		material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
	return material


func _mesh(parent: Node3D, label: String, shape: Mesh, location: Vector3, material: Material) -> MeshInstance3D:
	var node := MeshInstance3D.new()
	node.name = label
	node.mesh = shape
	node.position = location
	node.material_override = material
	parent.add_child(node, true)
	return node


func _cone(parent: Node3D, label: String, location: Vector3, height: float, bottom: float, top: float, material: Material) -> MeshInstance3D:
	var shape := CylinderMesh.new()
	shape.radial_segments = 7
	shape.rings = 0
	shape.height = height
	shape.top_radius = top
	shape.bottom_radius = bottom
	return _mesh(parent, label, shape, location, material)


func _sphere(parent: Node3D, label: String, location: Vector3, size: Vector3, material: Material) -> MeshInstance3D:
	var shape := SphereMesh.new()
	shape.radial_segments = 8
	shape.rings = 4
	var mesh := _mesh(parent, label, shape, location, material)
	mesh.scale = size
	return mesh


func _point(components: Array) -> Vector3:
	return Vector3(components[0], components[1], components[2])
